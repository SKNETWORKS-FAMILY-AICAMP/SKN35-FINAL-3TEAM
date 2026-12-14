"""메일 툴의 업무 로직 — 권한 확인 · 입력 검증. MCP와 무관하게 단위 테스트한다.

권한 원칙 (개인 계정 방식, 요구사항 SYS-03 "권한 필터는 툴 내부에서 강제, LLM이 고르지 않음")
- requester_id 는 LLM이 아니라 플랫폼이 로그인 사용자 사번으로 채운다 (manifest 의 inject)
- 검색 · 읽기는 요청자 **본인 OAuth 토큰**으로 Gmail API 를 바로 호출한다.
  다른 직원의 thread_id 를 알아도 본인 메일함에 없으므로 열리지 않는다
- 발송은 요청자 **본인 계정**으로 한다
- 메일 본문을 플랫폼 DB 에 복사하지 않는다. DB 동기화(gmail-sync)는 보관이 필요할 때만 따로 돌리는 배치다
"""

from __future__ import annotations

import asyncio
import base64
import html
import logging
import re
from email.message import EmailMessage
from typing import Any

from .accounts import ClientFactory
from .config import Settings
from .convert import NO_SUBJECT, message_from_api, thread_link
from .google_auth import USER_ID_RE, AccountNotConnected
from .models import MailSearchResult, MailSummary, MailThread, SendResult
from .store import MailStore

log = logging.getLogger(__name__)

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")
THREAD_ID_RE = re.compile(r"[0-9a-zA-Z_-]{1,64}")
NOT_FOUND = "메일을 찾을 수 없거나 열람 권한이 없습니다"  # 존재 여부를 드러내지 않도록 같은 문구 사용
NOT_CONNECTED = "메일 계정이 연결되지 않았습니다. 관리자에게 메일 계정 연결을 요청하세요"
RECONNECT = "Gmail 계정 연결이 만료됐거나 메일 읽기 권한이 없습니다. 메일 계정을 다시 연결해 주세요"
UNAVAILABLE = "Gmail 메일함을 읽지 못했습니다. 잠시 후 다시 시도해 주세요"
PREVIEW_CHARS = 200  # 검색 결과 미리보기 길이 (Gmail snippet 은 보통 이보다 짧다)
FETCH_CONCURRENCY = 5  # 스레드 요약을 동시에 가져오는 수 (Gmail 사용자별 호출 한도 안에서)


class InvalidRequest(ValueError):
    """사용자(에이전트)에게 그대로 보여줘도 되는 입력 오류."""


def _gmail_error(exc: Exception) -> InvalidRequest:
    """Gmail 호출 오류 → 에이전트에게 보여줄 문구. 토큰 · 응답 내용은 문구에 넣지 않는다."""
    status = getattr(getattr(exc, "resp", None), "status", None)
    if status in (401, 403) or type(exc).__name__ == "RefreshError":
        return InvalidRequest(RECONNECT)
    return InvalidRequest(UNAVAILABLE)


class MailService:
    def __init__(self, store: MailStore, clients: ClientFactory, settings: Settings | None = None) -> None:
        self.store = store  # 계정 연결 정보(mail_account)용. 메일 검색 · 읽기에는 쓰지 않는다
        self.clients = clients
        self.settings = settings or Settings()

    @staticmethod
    def _owner(requester_id: str) -> str:
        if not USER_ID_RE.fullmatch((requester_id or "").strip()):
            raise InvalidRequest("요청자 정보가 없어 메일을 다룰 수 없습니다")
        return requester_id.strip()

    def _client(self, owner: str):
        try:
            return self.clients(owner)
        except AccountNotConnected as exc:
            raise InvalidRequest(NOT_CONNECTED) from exc

    async def search_mail(self, requester_id: str, query: str = "", max_results: int = 10) -> MailSearchResult:
        owner = self._owner(requester_id)
        query = query.strip()
        if len(query) > 200:
            raise InvalidRequest("검색어는 200자 이내로 입력하세요")
        limit = max(1, min(max_results, self.settings.max_search_results))
        client = self._client(owner)
        try:
            # 목록을 먼저 받아 토큰 갱신을 끝낸 뒤, 스레드 요약(본문 없음)만 동시에 가져온다
            thread_ids = await client.search_threads(query or None, limit)
            gate = asyncio.Semaphore(FETCH_CONCURRENCY)

            async def head(tid: str) -> dict[str, Any] | None:
                async with gate:
                    return await client.get_thread(tid, format="metadata")

            threads = await asyncio.gather(*(head(tid) for tid in thread_ids[:limit]))
        except Exception as exc:
            log.warning("메일 검색 실패 (%s): %s", owner, type(exc).__name__)
            raise _gmail_error(exc) from exc

        summaries = []
        for raw in threads:
            messages = [message_from_api(m, with_body=False) for m in (raw or {}).get("messages", [])]
            if not messages:  # 목록과 조회 사이에 지워진 스레드
                continue
            latest = messages[-1]  # Gmail 은 스레드 안 메일을 오래된 순으로 준다
            snippet = html.unescape(raw["messages"][-1].get("snippet") or "").strip()  # Gmail 은 HTML 이스케이프해서 준다
            summaries.append(MailSummary(
                thread_id=raw["id"], subject=next((m.subject for m in messages if m.subject), NO_SUBJECT),
                sender=latest.sender, sent_at=latest.sent_at, message_count=len(messages),
                preview=snippet[:PREVIEW_CHARS], link=thread_link(raw["id"])))
        return MailSearchResult(query=query, threads=summaries)

    async def read_mail(self, requester_id: str, thread_id: str) -> MailThread:
        owner = self._owner(requester_id)
        if not THREAD_ID_RE.fullmatch(thread_id or ""):
            raise InvalidRequest(NOT_FOUND)
        client = self._client(owner)  # 요청자 본인 메일함에만 붙는다
        try:
            raw = await client.get_thread(thread_id, format="full")
        except Exception as exc:
            log.warning("메일 읽기 실패 (%s): %s", owner, type(exc).__name__)
            raise _gmail_error(exc) from exc
        messages = [message_from_api(m) for m in (raw or {}).get("messages", [])]
        if not messages:
            raise InvalidRequest(NOT_FOUND)
        truncated = any(m.body_omitted for m in messages)
        limit = self.settings.max_read_body_chars
        for m in messages:
            if len(m.body) > limit:
                m.body, truncated = m.body[:limit] + " …(이하 생략)", True
        return MailThread(thread_id=thread_id, subject=next((m.subject for m in messages if m.subject), NO_SUBJECT),
                          link=thread_link(thread_id), messages=messages, truncated=truncated)

    async def send_mail(
        self, requester_id: str, to: list[str], subject: str, body: str, cc: list[str] | None = None
    ) -> SendResult:
        owner = self._owner(requester_id)
        to = self._recipients(to, "받는 사람")
        cc = self._recipients(cc or [], "참조")
        if not to:
            raise InvalidRequest("받는 사람이 최소 1명 필요합니다")
        if len(to) + len(cc) > self.settings.max_recipients:
            raise InvalidRequest(f"받는 사람과 참조는 합쳐서 {self.settings.max_recipients}명까지입니다")
        subject = subject.strip()
        if not subject or len(subject) > self.settings.max_subject_chars or "\n" in subject or "\r" in subject:
            raise InvalidRequest(f"제목은 1~{self.settings.max_subject_chars}자 한 줄로 입력하세요")
        if not body.strip() or len(body) > self.settings.max_body_chars:
            raise InvalidRequest(f"본문은 1~{self.settings.max_body_chars}자로 입력하세요")
        client = self._client(owner)  # 요청자 본인 계정

        msg = EmailMessage()
        msg["To"] = ", ".join(to)
        if cc:
            msg["Cc"] = ", ".join(cc)
        msg["Subject"] = subject
        msg["X-Agent-Requester"] = owner  # 에이전트를 통해 보낸 메일임을 메일 자체에도 남김
        msg.set_content(f"{body.rstrip()}\n\n--\n사내 AI 에이전트를 통해 발송된 메일입니다.")
        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()

        sent = await client.send_message(raw)
        status = "simulated" if sent.get("simulated") else "sent"  # 가상 메일함이면 실제로 나가지 않았음을 표시
        return SendResult(message_id=sent["id"], thread_id=sent.get("threadId", ""), status=status, to=to, cc=cc)

    def _recipients(self, addresses: list[str], label: str) -> list[str]:
        out: list[str] = []
        for raw in addresses:
            addr = raw.strip().lower()
            if not EMAIL_RE.fullmatch(addr):
                raise InvalidRequest(f"{label} 이메일 형식이 올바르지 않습니다: {raw}")
            domains = self.settings.allowed_recipient_domains
            if domains and addr.rsplit("@", 1)[1] not in domains:
                raise InvalidRequest(f"허용되지 않은 수신 도메인입니다: {addr} (허용: {', '.join(domains)})")
            if addr not in out:
                out.append(addr)
        return out
