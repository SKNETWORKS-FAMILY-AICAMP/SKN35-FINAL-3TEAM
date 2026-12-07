"""평가용 공통: 실제 채팅 흐름(services.chat.send_message)을 그대로 돌리고, 시간·토큰·인용을 기록한다.

- 앱 코드는 바꾸지 않는다. 서비스는 build_from_env() 로 만들되 대화·알림함 등은 메모리/임시 파일에 둔다 (공용 DB 에 안 씀).
- LLM 은 실행할 때 준 LLM_BASE_URL · LLM_MODEL (예: RunPod 의 Raon). .env 값보다 먼저 쓴다.
- sandbox(): 공용 DB 에 가상 문서를 넣어 보되 끝나면 되돌린다 (트랜잭션 안에서만, 테스트와 같은 방식).
  문서 검색·열람 도구가 그 트랜잭션을 보게 바꿔 끼운다.
"""
from __future__ import annotations

import os
import re
import sys
import time
import uuid
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "apps/api/src")]

from scripts.db._env import load_dotenv

RESULTS = ROOT / "data" / "eval_results"
QUOTE_HEAD = "접근 가능한 규정에서 확인한 원문입니다."


def setup_env() -> None:
    """평가용 환경: 실제 문서 DB + 메모리 저장소. 이미 준 값(LLM_* 등)은 그대로 둔다."""
    RESULTS.mkdir(parents=True, exist_ok=True)
    scratch = RESULTS / "live"
    scratch.mkdir(exist_ok=True)
    forced = {"STORE": "memory", "AUTH_MODE": "dev", "DOC_STORE": "db",
              "PERMISSION_AUDIT_LOG_PATH": str(scratch / "audit.jsonl"), "INBOX_DB_PATH": str(scratch / "inbox.sqlite3"),
              "REVIEW_REQUEST_DB_PATH": str(scratch / "review.sqlite3"), "UPLOAD_DIR": str(scratch / "uploads")}
    if not os.environ.get("LLM_BASE_URL") or not os.environ.get("LLM_MODEL"):   # .env 값(팀 기본)으로 잘못 재지 않게
        raise SystemExit("LLM_BASE_URL · LLM_MODEL 을 실행할 때 주세요 (예: RunPod Raon)")
    for k, v in forced.items():
        os.environ[k] = v
    load_dotenv()
    if not os.environ.get("CHUNKER_TOKENIZER_PATH"):   # 가상 문서 색인용: KURE-v3 폴더의 tokenizer.json
        os.environ["CHUNKER_TOKENIZER_PATH"] = os.environ.get("EMBEDDING_MODEL_PATH", "")
    for k in ("BASE_URL", "MODEL", "API_KEY"):   # 초안 모델도 같은 서버로 (이 평가에서는 쓰지 않음)
        os.environ[f"DRAFT_LLM_{k}"] = os.environ.get(f"LLM_{k}", "")


class Recorder:
    """LLM 호출(시간·토큰·용도)과 도구 호출(시간)을 질문마다 모은다."""

    def __init__(self) -> None:
        self.llm: list[dict] = []
        self.tools: list[dict] = []
        self.sent: list[list[dict]] = []   # LLM 에 보낸 메시지 (개인정보가 넘어갔는지 볼 때)

    def reset(self) -> None:
        self.llm, self.tools, self.sent = [], [], []

    def attach(self, svc) -> None:
        client = getattr(svc.llm, "_client", None)
        if client is None:
            raise SystemExit("OpenAI 호환 LLM 이 아니라 기록할 수 없습니다 (LLM_MODEL 을 주세요)")
        create = client.chat.completions.create

        async def timed_create(**kwargs):
            started = time.perf_counter()
            resp = await create(**kwargs)
            usage = getattr(resp, "usage", None)
            first = next((m.get("content") or "" for m in kwargs.get("messages", []) if m.get("role") == "system"), "")
            self.llm.append({"seconds": round(time.perf_counter() - started, 2), "purpose": purpose(first),
                             "prompt_tokens": getattr(usage, "prompt_tokens", None),
                             "completion_tokens": getattr(usage, "completion_tokens", None)})
            self.sent.append([{"role": m.get("role"), "content": m.get("content")} for m in kwargs.get("messages", [])])
            return resp

        client.chat.completions.create = timed_create
        for tool in svc.tools._tools.values():
            run = tool.run

            async def timed_run(call, _run=run, _name=tool.spec.name):
                started = time.perf_counter()
                result = await _run(call)
                self.tools.append({"tool": _name, "seconds": round(time.perf_counter() - started, 2), "ok": result.ok})
                return result

            tool.run = timed_run


def purpose(system: str) -> str:
    """LLM 호출 용도를 시스템 프롬프트 첫머리로 구분한다."""
    head = system.strip()[:60]
    if head.startswith("사내 규정 원문 조각"):
        return "근거 고르기"
    if "계획" in head or "plan" in head.lower():
        return "계획"
    return "답 쓰기·기타"


def build(recorder: Recorder | None = None, temperature: float | None = None):
    """temperature 를 주면 모든 LLM 호출에 그 값을 넣는다 (앱 기본값을 덮어씀).
    주지 않으면 앱 기본값: 계획·근거 고르기는 LLM_PLAN_TEMPERATURE(기본 0), 답을 쓰는 호출은 서버 기본값."""
    from services.container import build_from_env
    svc = build_from_env()
    if recorder is not None:
        recorder.attach(svc)
    if temperature is not None:
        client = getattr(svc.llm, "_client", None)
        if client is None:
            raise SystemExit("OpenAI 호환 LLM 이 아니라 temperature 를 넣을 수 없습니다")
        create = client.chat.completions.create

        async def with_temperature(**kwargs):
            kwargs["temperature"] = temperature
            return await create(**kwargs)

        client.chat.completions.create = with_temperature
    return svc


def doc_tools(svc) -> list:
    from tools.db_docs import DbReadDocTool, DbSearchDocsTool
    return [t for t in svc.tools._tools.values() if isinstance(t, (DbSearchDocsTool, DbReadDocTool))]


def principal(svc, user_id: str = "E1001", **override):
    from contracts.permission import Principal
    base = svc.users.get(user_id)
    return Principal(user_id=base.user_id, roles=base.roles, attributes={**base.attributes, **override})


def new_session(p, agent_id: str | None = None):
    from services.sessions import ChatSession
    return ChatSession(str(uuid.uuid4()), p.user_id, agent_id)


def regulation_agent(p, template_id: str = "uc01-regulation"):
    """관리자 템플릿 '규정 안내'(config/agent_templates.yaml)로 만든 에이전트 — 화면에서 직원이 쓰는 규정 안내와 같다."""
    import yaml
    from services.agents import Agent
    data = yaml.safe_load((ROOT / "config" / "agent_templates.yaml").read_text(encoding="utf-8"))
    t = next(t for t in data["templates"] if t["id"] == template_id)
    return Agent(agent_id=f"eval-{template_id}", owner_user_id=p.user_id, owner_dept_id=p.attributes.get("dept_id"),
                 name=t["name"], system_prompt=t["system_prompt"], tools=tuple(t["tools"]), scope="company")


async def ask(svc, p, question: str, recorder: Recorder | None = None, session=None, agent=None) -> dict:
    """질문 하나를 실제 흐름으로 돌린다. session 을 주면 이어지는 대화, agent 를 주면 그 에이전트로."""
    from services.chat import send_message
    if recorder is not None:
        recorder.reset()
    session = session or new_session(p, agent.agent_id if agent else None)
    started = time.perf_counter()
    try:
        turn = await send_message(svc, p, session, question, agent)
        answer, stop, sources = turn.message, str(turn.stop_reason), [asdict(s) for s in turn.sources]
    except Exception as e:  # noqa: BLE001 — 통신 오류 등도 기록하고 다음 질문으로
        answer, stop, sources = f"ERROR {e!r}", "error", []
    out = {"question": question, "answer": answer, "stop": stop, "sources": sources,
           "seconds": round(time.perf_counter() - started, 2), "quotes": quotes(answer), "citations": citations(answer)}
    if recorder is not None:
        out["llm"] = list(recorder.llm)
        out["tools"] = list(recorder.tools)
    out["_session"] = session
    return out


_ESCAPED = re.compile(r"\\([\\`*_{}\[\]()<>#|])")   # harness/regulation.render_quotes 가 붙인 \ 를 뗀다


def quotes(answer: str) -> list[str]:
    """규정 모드 답의 인용 줄 ("> 원문")."""
    return [_ESCAPED.sub(r"\1", line[1:].strip()) for line in answer.splitlines() if line.startswith(">")]


def blocks(answer: str) -> list[dict]:
    """인용 묶음마다 (출처 제목, 위치, 인용 줄들). render_quotes 모양: 인용 줄들 → "근거: 제목 · 위치"."""
    out, pending = [], []
    for line in answer.splitlines():
        if line.startswith(">"):
            pending.append(_ESCAPED.sub(r"\1", line[1:].strip()))
        elif line.startswith("근거:"):
            title, _, location = line[len("근거:"):].strip().partition(" · ")
            out.append({"title": title.strip(), "location": location.strip(), "quotes": pending})
            pending = []
    return out


def citations(answer: str) -> list[dict]:
    """규정 모드 답의 출처 줄 ("근거: 문서 · 위치")."""
    out = []
    for line in answer.splitlines():
        if line.startswith("근거:"):
            body = line[len("근거:"):].strip()
            title, _, location = body.partition(" · ")
            out.append({"title": title.strip(), "location": location.strip()})
    return out


def compact(text: str) -> str:
    return "".join(text.split())


@asynccontextmanager
async def sandbox(svc):
    """공용 DB 트랜잭션을 열고, 문서 도구가 그 안을 보게 한다. 끝나면 모두 되돌린다."""
    from db.engine import get_engine
    from sqlalchemy.ext.asyncio import AsyncSession

    conn = await get_engine().connect()
    tx = await conn.begin()
    tools = doc_tools(svc)
    saved = [t.session_factory for t in tools]

    def factory():
        return AsyncSession(bind=conn, join_transaction_mode="create_savepoint")

    for t in tools:
        t.session_factory = factory
    try:
        yield conn, factory
    finally:
        for t, f in zip(tools, saved):
            t.session_factory = f
        await tx.rollback()
        await conn.close()


def embedder(svc):
    """검색 도구가 미리 올린 KURE-v3 (가상 문서 색인에도 같은 것을 쓴다)."""
    from tools.db_docs import DbSearchDocsTool
    tool = next(t for t in doc_tools(svc) if isinstance(t, DbSearchDocsTool))
    tool.embedder._ready.wait()
    return tool.embedder._embedder


async def add_doc(factory, svc, *, title: str, articles: list[str], scope: str = "company", grade: int = 1,
                  dept_id: int = 1, domain: str | None = None, status: str = "active") -> tuple[int, int]:
    """가상 문서 하나를 sandbox 안에 넣고 실제 임베딩으로 색인한다. (doc_id, doc_version_id)"""
    from knowledge.ingestion.indexer import index_doc_version
    from sqlalchemy import text

    async with factory() as s:
        uid = await s.scalar(text("SELECT min(id) FROM users"))
        doc_id = await s.scalar(text(
            "INSERT INTO doc (owner_user_id, owner_dept_id, title, category, scope, security_grade, domain, status) "
            "VALUES (:u, :d, :t, '내규', :s, :g, :dom, :st) RETURNING id"),
            {"u": uid, "d": dept_id, "t": title, "s": scope, "g": grade, "dom": domain, "st": status})
        version_id = await add_version(s, doc_id, 1)
        await index_doc_version(s, version_id, parsed(title, articles), embedder=embedder(svc))
        await s.commit()
    return doc_id, version_id


async def add_version(s, doc_id: int, version: int, current: bool = True) -> int:
    from sqlalchemy import text
    return await s.scalar(text(
        "INSERT INTO doc_version (doc_id, version, is_current, file_name, mime_type, storage_path, sha256) "
        "VALUES (:d, :v, :c, :f, 'application/hwp+zip', :p, :h) RETURNING id"),
        {"d": doc_id, "v": version, "c": current, "f": f"eval_{doc_id}_{version}.hwpx",
         "p": f"docs/eval_{doc_id}_{version}.hwpx", "h": uuid.uuid4().hex * 2})


def parsed(title: str, articles: list[str]) -> dict:
    """파서 결과 모양 (조마다 문단 하나, 줄바꿈은 항·호 경계)."""
    def el(kind, text):
        return {"type": kind, "text": text, "page": 1, "pages": [1], "bbox": None, "heading_path": []}
    return {"status": "ok", "file_name": f"{title}.hwpx", "elements": [el("title", title), *(el("text", a) for a in articles)]}
