"""메일 툴 — 본인 메일만 · Gmail API 직접 조회 · 본인 계정 발송."""

import base64
import email
from datetime import datetime, timedelta, timezone

import pytest
from starlette.testclient import TestClient

from gmail_mcp.config import Settings
from fakes import CHOI, CHOI_ID, KIM, KIM_ID, LEE, LEE_ID, PARK, make_message, ts
from gmail_mcp.convert import message_from_api
from gmail_mcp.server import MODE, build_server
from gmail_mcp.service import NOT_CONNECTED, NOT_FOUND, RECONNECT, UNAVAILABLE, InvalidRequest, MailService
from gmail_mcp.store import MailStore


# ── 검색 · 읽기: 본인 메일만, Gmail 에서 바로 ──

async def test_search_reads_gmail_directly_without_copying_to_db(svc, store, kim_box):
    res = await svc.search_mail(KIM_ID)
    assert [t.thread_id for t in res.threads] == ["t2", "t1"]  # 최신순
    t2 = next(t for t in res.threads if t.thread_id == "t2")
    assert t2.message_count == 2 and t2.subject == "경비 정산 마감" and t2.sender == "sky.kim@acme.example"  # 마지막 메일
    assert {fmt for _, fmt in kim_box.thread_calls} == {"metadata"}  # 검색은 본문을 받지 않는다
    assert await store.message_ids(KIM_ID) == set()  # 플랫폼 DB 에 복사하지 않음


async def test_search_shows_preview_and_gmail_link(svc, kim_box):
    t2 = next(t for t in (await svc.search_mail(KIM_ID)).threads if t.thread_id == "t2")
    assert t2.preview == "확인했습니다"  # 마지막 메일의 Gmail 미리보기
    assert t2.link == "https://mail.google.com/mail/u/0/#all/t2"
    kim_box.add(make_message("m5", thread_id="t5", sender=PARK, to=[LEE], subject="따옴표",
                             body="It's <b>\"OK\"</b> & done", sent_at=datetime.now(timezone.utc)))
    t5 = (await svc.search_mail(KIM_ID, "따옴표")).threads[0]
    assert t5.preview == 'It\'s "OK" & done'  # Gmail 의 HTML 이스케이프를 풀어서 보여 준다


async def test_search_words(svc):
    assert [t.thread_id for t in (await svc.search_mail(KIM_ID, "경비")).threads] == ["t2"]
    assert (await svc.search_mail(KIM_ID, "없는단어")).threads == []


async def test_search_limit(svc):
    assert [t.thread_id for t in (await svc.search_mail(KIM_ID, max_results=1)).threads] == ["t2"]


async def test_cannot_read_other_employees_mail_even_with_thread_id(svc):
    with pytest.raises(InvalidRequest, match=NOT_FOUND):
        await svc.read_mail(KIM_ID, "ct1")  # 최민준의 스레드 ID 를 알아도 김하늘 토큰으로는 못 엶
    assert [t.thread_id for t in (await svc.search_mail(KIM_ID, "연봉")).threads] == []
    assert [t.thread_id for t in (await svc.search_mail(CHOI_ID, "연봉")).threads] == ["ct1"]


async def test_read_own_thread_with_bcc_of_own_sent_mail(svc):
    thread = await svc.read_mail(KIM_ID, "t2")
    assert [m.message_id for m in thread.messages] == ["m2", "m3"]
    assert thread.messages[1].bcc == [LEE]  # 본인이 보낸 메일의 숨은참조는 본인에게 보임
    assert thread.messages[1].body == "확인했습니다"


async def test_new_mail_visible_immediately(svc, kim_box):
    await svc.search_mail(KIM_ID)
    just_now = datetime.now(timezone.utc) - timedelta(seconds=1)  # 방금 도착한 메일
    kim_box.add(make_message("m9", thread_id="t9", sender=PARK, to=["sky.kim@acme.example"], subject="긴급 공지",
                             body="오늘 오후 점검", sent_at=just_now))
    assert [t.thread_id for t in (await svc.search_mail(KIM_ID, "긴급")).threads] == ["t9"]


async def test_deleted_mail_disappears_immediately(svc, kim_box):
    kim_box.remove("m1")
    assert [t.thread_id for t in (await svc.search_mail(KIM_ID)).threads] == ["t2"]
    with pytest.raises(InvalidRequest, match=NOT_FOUND):
        await svc.read_mail(KIM_ID, "t1")


class FakeHttpError(Exception):
    def __init__(self, status):
        self.resp = type("Resp", (), {"status": status})()


@pytest.mark.parametrize("error,message", [
    (FakeHttpError(403), RECONNECT),  # 읽기 권한(gmail.readonly) 없는 토큰
    (type("RefreshError", (Exception,), {})(), RECONNECT),  # 리프레시 토큰 만료
    (ConnectionError("Gmail 연결 실패"), UNAVAILABLE),
])
async def test_gmail_errors_are_reported_not_hidden(svc, kim_box, error, message):
    async def fail(*a, **k):
        raise error
    kim_box.search_threads = fail
    kim_box.get_thread = fail
    with pytest.raises(InvalidRequest, match=message):
        await svc.search_mail(KIM_ID, "경비")
    with pytest.raises(InvalidRequest, match=message):
        await svc.read_mail(KIM_ID, "t2")


async def test_not_connected_account(svc):
    with pytest.raises(InvalidRequest, match=NOT_CONNECTED):
        await svc.search_mail(LEE_ID)
    with pytest.raises(InvalidRequest, match=NOT_CONNECTED):
        await svc.send_mail(LEE_ID, [PARK], "제목", "본문")


async def test_read_mail_truncates_long_body(store, clients):
    svc = MailService(store, clients, Settings(max_read_body_chars=3))
    thread = await svc.read_mail(KIM_ID, "t1")
    assert thread.truncated and thread.messages[0].body.startswith("12월")


@pytest.mark.parametrize("requester", ["", "../etc", "a b"])
async def test_requester_required(svc, requester):
    with pytest.raises(InvalidRequest, match="요청자"):
        await svc.search_mail(requester)


# ── 발송: 본인 계정으로 ──

def sent_message(box):
    return email.message_from_bytes(base64.urlsafe_b64decode(box.sent[-1]))


async def test_send_mail_uses_requesters_own_account(svc, kim_box, choi_box):
    res = await svc.send_mail(KIM_ID, [" Doyun.Lee@acme.example "], "회의 일정", "내일 10시", cc=[PARK])
    assert res.to == [LEE] and res.cc == [PARK] and res.status == "sent"
    assert len(kim_box.sent) == 1 and choi_box.sent == []  # 김하늘 계정으로만 발송
    msg = sent_message(kim_box)
    assert msg["X-Agent-Requester"] == KIM_ID
    # 받은편지함에서 다시 읽으면 에이전트가 보낸 메일인지 알 수 있다 (메일 트리거가 자기 메일에 다시 돌지 않게)
    raw = make_message("m", thread_id="t", sender=KIM, to=[LEE], subject="회의 일정", body="내일 10시", sent_at=ts(1))
    assert message_from_api(raw).by_agent is False
    raw["payload"]["headers"] += [{"name": k, "value": v} for k, v in msg.items() if k.startswith("X-")]
    assert message_from_api(raw).by_agent is True
    assert "사내 AI 에이전트를 통해 발송" in msg.get_payload(decode=True).decode("utf-8")


@pytest.mark.parametrize("to,subject,body,msg", [
    ([], "제목", "본문", "최소 1명"),
    (["not-an-email"], "제목", "본문", "형식"),
    ([LEE], "", "본문", "제목"),
    ([LEE], "줄바꿈\nBcc: x@evil.com", "본문", "제목"),  # 헤더 주입 방지
    ([LEE], "제목", " ", "본문"),
])
async def test_send_mail_validation(svc, kim_box, to, subject, body, msg):
    with pytest.raises(InvalidRequest, match=msg):
        await svc.send_mail(KIM_ID, to, subject, body)
    assert kim_box.sent == []


async def test_send_mail_recipient_limits(store, clients):
    svc = MailService(store, clients, Settings(max_recipients=2,
                                               allowed_recipient_domains=("acme.example",)))
    with pytest.raises(InvalidRequest, match="2명"):
        await svc.send_mail(KIM_ID, [LEE, PARK, CHOI], "제목", "본문")
    with pytest.raises(InvalidRequest, match="허용되지 않은 수신 도메인"):
        await svc.send_mail(KIM_ID, ["someone@gmail.com"], "제목", "본문")


# ── 서버 상태 페이지 ──

def test_health_and_root_page(clients, tmp_path):
    # TestClient 는 별도 이벤트 루프에서 요청을 처리해서, 루프에 묶이는 PostgreSQL 연결 풀과는 같이 쓰지 않는다 → SQLite 고정
    svc = MailService(MailStore(tmp_path / "mail.sqlite3"), clients, Settings())
    app = build_server(svc).streamable_http_app()
    with TestClient(app) as client:
        body = client.get("/health").json()
        page = client.get("/")
    assert body["status"] == "ok" and body["mode"] == MODE and "connected_accounts" in body
    assert page.status_code == 200 and "정상 실행 중" in page.text
    assert all(name in page.text for name in ("search_mail", "read_mail", "send_mail"))
