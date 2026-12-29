"""채팅 첨부: 올리기 → 적재 → 읽기 → 공유 → 취소 → 30일 (실제 DB, 파서·임베딩은 가짜)."""

from __future__ import annotations

import asyncio
import json
import threading
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text, update

from app.ingest_worker import EMBED_TURN, LEASE, Job, Lanes, claim, run_job
from app.main import app
from app.routers.auth import current_user
from app.services.attachments import expire, now
from app.services.share_check import check_pending
from core.safeguard import Judge
from core.tools.attachment import DbAttachmentTool
from core.tools.db_docs import DbFindDocsTool, DbReadDocTool, DbSearchDocsTool
from langchain_core.messages import AIMessage
from db.engine import get_session
from db.models import LOCKED_GRADE, MAX_GRADE, Chunk, Dept, Doc, DocFile, DocShare, DocVersion, IngestJob, User, UserRole
from knowledge.ingestion.parser_process import ParserCrashed
from knowledge.ingestion.parsers import ParseResult
from knowledge.retrieval import search_chunks
from permission.contracts import Principal, ToolCall
from tests.conftest import needs_db
from tests.fakes import scripted
from tests.test_share_check import answer

pytestmark = needs_db


class FakeEmbedder:
    def embed_docs(self, texts):
        return [self.embed_query(t) for t in texts]

    def embed_query(self, value):
        return [1.0 if "한도" in value else 0.01, 1.0] + [0.0] * 2046


class FakeParser:
    def __init__(self, *results):
        self.results = list(results)

    def parse(self, data, name):
        result = self.results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result


def parsed(status="ok", missing=()):
    elements = [{"type": "section_header", "text": "제1조 목적", "level": 1, "page": 1, "pages": [1]},
                {"type": "text", "text": "이 문서는 시험용이다. " * 30, "page": 1, "pages": [1]},
                {"type": "section_header", "text": "제2조 한도", "level": 1, "page": 2, "pages": [2]},
                {"type": "text", "text": "한도는 오천만원이다. " * 30, "page": 2, "pages": [2]}]
    return ParseResult(status, "일부만" if missing else "", pages=3, elements=elements, markdown="본문", missing_pages=list(missing))


@pytest.fixture
async def world(db_sessions, monkeypatch):
    monkeypatch.setattr("knowledge.ingestion.chunkers.tokens.count", lambda value: len(value) // 2)
    async with db_sessions() as s:
        # 다른 줄이 섞이지 않게 (끝나면 되돌린다)
        await s.execute(text("DELETE FROM ingest_job"))
        team, other = Dept(name="시험팀"), Dept(name="다른팀")
        s.add_all([team, other])
        await s.flush()
        users = {name: User(login_id=f"t-{name}", name=name, dept_id=dept.id, security_grade=grade) for name, dept, grade in (
            ("owner", team, 2), ("head", team, 3), ("peer", other, 3), ("junior", other, 1), ("otherhead", other, 3))}
        s.add_all(users.values())
        await s.flush()
        team.head_user_id, other.head_user_id = users["head"].id, users["otherhead"].id
        s.add_all([UserRole(role="dept_head", user_id=users["head"].id), UserRole(role="dept_head", user_id=users["otherhead"].id)])
        await s.commit()
    who = {}

    async def session():
        async with db_sessions() as s:
            yield s

    app.dependency_overrides[get_session] = session
    app.dependency_overrides[current_user] = lambda: who["user"]
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
        async def call(name, method, path, **kw):
            who["user"] = users[name]
            return await client.request(method, f"/api{path}", **kw)

        async def upload(name="owner", result=None):
            made = await call(name, "POST", "/attachments", files={"file": ("서류.pdf", b"%PDF-1.4 test")})
            assert made.status_code == 202 and made.json()["status"] == "processing"
            if result is not None:
                await run_job(db_sessions, await claim(db_sessions), FakeParser(result), FakeEmbedder())
            return made.json()["id"]

        async def read(name, doc_id, **args):
            tool = DbAttachmentTool(FakeEmbedder(), session_factory=db_sessions)
            return await tool.run(ToolCall("c", "parse_doc", {"file_id": str(doc_id), **args}, Principal(f"t-{name}"), "s"))

        yield SimpleNamespace(call=call, upload=upload, read=read, sessions=db_sessions, users=users, team=team, other=other)
    app.dependency_overrides.clear()


async def test_upload_ingest_and_read(world):
    doc_id = await world.upload()
    assert not (await world.read("owner", doc_id)).ok  # 다 읽기 전에는 답에 쓰지 않는다
    await run_job(world.sessions, await claim(world.sessions), FakeParser(parsed()), FakeEmbedder())
    assert (await world.call("owner", "GET", f"/attachments/{doc_id}")).json()["status"] == "ready"
    whole = (await world.read("owner", doc_id)).data
    assert whole["total_passages"] == len(whole["passages"]) >= 2 and whole["next_offset"] is None
    assert "한도" in (await world.read("owner", doc_id, query="한도 얼마")).data["passages"][0]["text"]
    # 남에게는 없는 것처럼 보이고, 사내 문서 검색에도 나오지 않는다
    assert not (await world.read("peer", doc_id)).ok
    assert (await world.call("peer", "GET", f"/attachments/{doc_id}")).status_code == 404
    async with world.sessions() as s:
        rows = await search_chunks(s, FakeEmbedder().embed_query("한도"), dept_id=world.team.id, security_grade=MAX_GRADE, k=50)
        assert doc_id not in {r["doc_id"] for r in rows}


async def test_library_upload_keeps_original_private_and_survives_attachment_expiry(world):
    original = b"%PDF-1.4 library test"
    uploaded = await world.call("owner", "POST", "/document-uploads", files={"file": ("library.pdf", original)})
    assert uploaded.status_code == 202
    item = uploaded.json()
    assert item["expires_at"] is None
    doc_id = item["id"]
    path = f"/document-uploads/{doc_id}/download"
    assert (await world.call("peer", "GET", path)).status_code == 404

    await run_job(world.sessions, await claim(world.sessions, "attachment"), FakeParser(parsed()), FakeEmbedder())
    async with world.sessions() as session:
        await session.execute(update(Doc).where(Doc.id == doc_id).values(last_used_at=now() - timedelta(days=31)))
        await expire(session)
        await session.commit()

    listing = await world.call("owner", "GET", "/document-uploads", params={"q": "library"})
    assert [(row["id"], row["status"]) for row in listing.json()] == [(doc_id, "ready")]
    assert (await world.call("owner", "GET", path)).content == original


async def test_personal_docs_as_agent_knowledge(world):
    """'내 문서'에 올린 문서·공유받은 문서를 지식으로 고르고, 검색은 실행자 기준으로 한다 (고정하지 않아도 찾는다)."""
    uploaded = await world.call("owner", "POST", "/document-uploads", files={"file": ("지식.pdf", b"%PDF-1.4 k")})
    lib = uploaded.json()["id"]
    await run_job(world.sessions, await claim(world.sessions, "attachment"), FakeParser(parsed()), FakeEmbedder())
    chat = await world.upload(result=parsed())

    async def listed(name):
        return {d["id"]: d["scope"] for d in (await world.call(name, "GET", "/knowledge/documents")).json()}

    async def call(name, tool, arguments, pinned):
        user = world.users[name]
        principal = Principal(user.login_id, (), {"dept_id": user.dept_id, "security_grade": user.security_grade})
        context = {"knowledge": pinned} if pinned is not None else {}
        return await tool.run(ToolCall("c", tool.spec.name, arguments, principal, "s", context=context))

    async def found(name, pinned):
        result = await call(name, DbSearchDocsTool(FakeEmbedder(), session_factory=world.sessions), {"query": "한도"}, pinned)
        return {int(m["doc_id"]): m["chunk_id"] for m in result.data["matches"]}

    # 고르는 목록: 내가 '내 문서'에 올린 것만 (내 채팅 첨부는 빼고), 남에게는 안 보인다
    mine = await listed("owner")
    assert mine.get(lib) == "personal" and chat not in mine
    assert lib not in await listed("peer")
    # 검색: 볼 수 있는 사람만. 고정하지 않은 전체 검색에도 내 문서는 들어가고, 내 채팅 첨부는 빠진다
    hits = await found("owner", [lib])
    assert set(hits) == {lib}
    unpinned = await found("owner", None)
    assert lib in unpinned and chat not in unpinned
    assert await found("peer", [lib]) == {}  # 에이전트를 공유받아도 내 문서는 못 찾는다
    assert lib not in await found("peer", None)
    assert not (await call("peer", DbReadDocTool(session_factory=world.sessions), {"chunk_id": hits[lib]}, [lib])).ok

    # 공유가 열리면 그 사람도 고르고 찾는다 (같은 부서의 다른 사람은 여전히 못 찾는다)
    async with world.sessions() as s:
        s.add(DocShare(doc_id=lib, requested_by=world.users["owner"].id, target_user_id=world.users["peer"].id,
                       status="active", ai_grade=1))
        await s.commit()
    assert (await listed("peer")).get(lib) == "personal"
    assert set(await found("peer", [lib])) == {lib}
    assert lib in await found("peer", None)
    assert (await call("peer", DbReadDocTool(session_factory=world.sessions), {"chunk_id": hits[lib]}, [lib])).ok
    assert await found("junior", [lib]) == {} and lib not in await found("junior", None)


async def test_find_documents_lists_only_what_the_person_can_see(world):
    """문서 찾기: 검색과 같은 권한 안에서 제목·부서·등록일로 목록을 준다. 고정한 문서가 있으면 그 안에서만.
    공용 DB 에 이미 있는 문서가 걸리지 않게, 돌릴 때마다 새로 만든 표시를 제목에 붙이고 그 표시로 찾는다."""
    mark = uuid4().hex[:10]
    async with world.sessions() as s:
        owner, team, other = world.users["owner"].id, world.team.id, world.other.id
        docs = {}
        for key, title, scope, grade, dept, day in (
                ("rule", f"{mark} 여비 지급 규정", "company", 1, team, 1), ("dept", f"{mark} 여비 정산 안내", "dept", 1, team, 5),
                ("secret", f"{mark} 여비 특별 지침", "company", 3, other, 9)):
            docs[key] = doc = Doc(owner_user_id=owner, owner_dept_id=dept, title=title, category="내규", scope=scope, security_grade=grade)
            s.add(doc)
            await s.flush()
            s.add(DocVersion(doc_id=doc.id, version=1, file_name="a.pdf", mime_type="application/pdf", storage_path="x", status="ready",
                             sha256=key.ljust(64, "0"), registered_at=datetime(2026, 11, day, 15, 30, tzinfo=timezone.utc)))
        await s.commit()
        ids = {key: str(doc.id) for key, doc in docs.items()}

    async def find(name, pinned=None, **args):
        user = world.users[name]
        principal = Principal(user.login_id, (), {"dept_id": user.dept_id, "security_grade": user.security_grade})
        context = {"knowledge": pinned} if pinned is not None else {}
        result = await DbFindDocsTool(2, session_factory=world.sessions).run(
            ToolCall("c", "find_documents", {"title": f"{mark} 여비", **args}, principal, "s", context=context))
        return result.ok, result.data, [d["doc_id"] for d in (result.data or {}).get("documents", [])]

    ok, data, found = await find("owner")  # 2등급: 3등급 문서는 있는지도 모른다. 최근 등록한 순서
    assert ok and found == [ids["dept"], ids["rule"]] and data["total"] == 2
    assert data["documents"][0] == {"doc_id": ids["dept"], "title": f"{mark} 여비 정산 안내", "kind": "부서 문서", "category": "내규",
                                    "department": "시험팀", "registered_on": "2026-11-06"}  # 한국 날짜
    assert (await find("peer"))[2] == [ids["secret"], ids["rule"]]  # 다른 부서의 부서 문서는 안 보인다
    assert (await find("head"))[1]["total"] == 3 and "3개 가운데 최근 2개" in (await find("head"))[1]["note"]
    assert (await find("owner", title=f"{mark}여비지급"))[2] == [ids["rule"]]  # 띄어쓰기가 달라도 찾는다
    assert (await find("owner", department="시험팀", from_date="2026-11-06", to_date="2026-11-06"))[2] == [ids["dept"]]
    assert (await find("owner", department="다른팀"))[2] == []
    ok, data, found = await find("owner", [docs["rule"].id, docs["secret"].id])
    assert found == [ids["rule"]] and "연결한 문서 안에서만" in data["note"]
    assert not (await find("owner", from_date="11월 6일"))[0]
    assert not (await find("owner", from_date="2026-11-06", to_date="2026-11-01"))[0]


async def test_missing_pages_wait_for_owner(world):
    doc_id = await world.upload(result=parsed("partial", [3]))
    state = (await world.call("owner", "GET", f"/attachments/{doc_id}")).json()
    assert (state["status"], state["missing_pages"]) == ("partial", [3])
    assert not (await world.read("owner", doc_id)).ok
    assert (await world.call("owner", "POST", f"/attachments/{doc_id}/accept-partial")).json()["status"] == "ready"
    assert (await world.read("owner", doc_id)).data["missing_pages"] == [3]


async def test_parser_crash_retries_once_then_fails(world):
    doc_id = await world.upload()
    job = await claim(world.sessions)
    await run_job(world.sessions, job, FakeParser(ParserCrashed("멈춤")), FakeEmbedder())
    assert (await world.call("owner", "GET", f"/attachments/{doc_id}")).json()["status"] == "processing"
    again = await claim(world.sessions)
    assert again.attempts == 2
    await run_job(world.sessions, again, FakeParser(ParserCrashed("멈춤")), FakeEmbedder())
    state = (await world.call("owner", "GET", f"/attachments/{doc_id}")).json()
    assert (state["status"], state["error"]) == ("failed", "멈춤")
    assert await claim(world.sessions) is None


async def test_dead_worker_is_replaced_and_its_late_result_ignored(world):
    doc_id = await world.upload()
    dead = await claim(world.sessions)
    assert await claim(world.sessions) is None
    async with world.sessions() as s:
        await s.execute(update(IngestJob).values(heartbeat_at=now() - LEASE * 2))
        await s.commit()
    alive = await claim(world.sessions)
    await run_job(world.sessions, dead, FakeParser(parsed("partial", [1])), FakeEmbedder())
    await run_job(world.sessions, alive, FakeParser(parsed()), FakeEmbedder())
    assert (await world.call("owner", "GET", f"/attachments/{doc_id}")).json()["status"] == "ready"


async def test_locked_or_unjudged_attachment_opens_to_nobody(world):
    """접속 정보처럼 공유하면 안 되는 것과 판단하지 못한 것은 팀장에게도 열리지 않는다."""
    for says in ([answer(LOCKED_GRADE)], [AIMessage("몰라요"), AIMessage("몰라요")]):
        doc_id = await world.upload(result=parsed())
        path = f"/attachments/{doc_id}/shares"
        assert (await world.call("owner", "POST", path, json={"user_id": world.users["head"].id})).status_code == 202
        await check_pending(world.sessions, lambda _: scripted(*says))
        assert not (await world.read("head", doc_id)).ok
        assert (await world.read("owner", doc_id)).ok
        share = next(s for s in (await world.call("owner", "GET", "/attachments/shares")).json() if s["attachment_id"] == doc_id)
        assert share["status"] == "denied" and "공유하면 안 되는" in share["denied_because"]


async def test_share_rule_head_view_and_revoke(world):
    doc_id = await world.upload(result=parsed())
    path = f"/attachments/{doc_id}/shares"
    u = {name: user.id for name, user in world.users.items()}
    assert (await world.call("peer", "POST", path, json={"user_id": u["junior"]})).status_code == 404
    assert (await world.call("owner", "POST", path, json={"dept_id": world.other.id})).status_code == 202
    assert (await world.call("owner", "POST", path, json={"dept_id": world.other.id})).status_code == 409
    assert (await world.call("owner", "POST", path, json={"user_id": u["junior"]})).status_code == 202
    assert not (await world.read("peer", doc_id)).ok  # 판단 전에는 열리지 않는다
    calls = []
    await check_pending(world.sessions, lambda _: calls.append(1) or scripted(answer(3)))
    assert len(calls) == 1  # 같은 첨부는 한 번만 판단한다
    assert (await world.read("peer", doc_id)).ok
    assert not (await world.read("junior", doc_id)).ok  # 부서에 열렸어도 본인 등급이 낮으면 못 본다

    shares = (await world.call("head", "GET", "/attachments/shares")).json()
    by_type = {s["target"]["type"]: s for s in shares}
    assert by_type["dept"]["status"] == "active" and by_type["dept"]["ai_grade"] == 3
    assert by_type["user"]["status"] == "denied" and "보안등급" in by_type["user"]["denied_because"]
    assert (await world.call("otherhead", "GET", "/attachments/shares")).json() == []
    revoke = f"/attachments/shares/{by_type['dept']['id']}/revoke"
    assert (await world.call("otherhead", "POST", revoke, json={})).status_code == 404
    assert (await world.call("head", "POST", revoke, json={"reason": "외부 공유 금지"})).status_code == 204
    assert not (await world.read("peer", doc_id)).ok
    assert (await world.read("owner", doc_id)).ok
    assert (await world.call("owner", "POST", path, json={"dept_id": world.other.id})).status_code == 403


async def test_thirty_days_restart_when_anyone_reads(world):
    doc_id = await world.upload(result=parsed())
    await world.call("owner", "POST", f"/attachments/{doc_id}/shares", json={"user_id": world.users["peer"].id})
    await check_pending(world.sessions, lambda _: scripted(answer(2)))

    async def last_used(days):
        async with world.sessions() as s:
            await s.execute(update(Doc).where(Doc.id == doc_id).values(last_used_at=now() - timedelta(days=days)))
            await s.commit()

    await last_used(15)
    assert (await world.read("peer", doc_id)).ok  # 공유받은 사람이 써도 다시 30일
    async with world.sessions() as s:
        assert now() - await s.scalar(select(Doc.last_used_at).where(Doc.id == doc_id)) < timedelta(minutes=1)
        await expire(s)
        assert await s.scalar(select(Doc.deleted_at).where(Doc.id == doc_id)) is None
        await s.commit()
    await last_used(31)
    assert not (await world.read("owner", doc_id)).ok
    async with world.sessions() as s:
        version = await s.scalar(select(DocVersion.id).where(DocVersion.doc_id == doc_id))
        await expire(s)
        await s.commit()
        for model in (Chunk, DocFile):
            assert await s.scalar(select(func.count()).select_from(model).where(model.doc_version_id == version)) == 0
        assert await s.scalar(select(func.count()).select_from(DocShare).where(DocShare.doc_id == doc_id)) == 1  # 기록은 남는다


async def test_library_documents_need_scope_and_wait_behind_attachments(world):
    files = {"file": ("규정.pdf", b"%PDF-1.4 rule")}
    form = {"security_grade": "1", "category": "내규"}
    assert (await world.call("head", "POST", "/knowledge/documents", files=files, data=form)).status_code == 422  # 공개 범위를 꼭 고른다
    assert (await world.call("owner", "POST", "/knowledge/documents", files=files, data={**form, "scope": "dept"})).status_code == 403
    assert (await world.call("head", "POST", "/knowledge/documents", files=files, data={**form, "scope": "company"})).status_code == 403
    made = await world.call("head", "POST", "/knowledge/documents", files=files, data={**form, "scope": "dept"})
    assert made.status_code == 202
    attachment = await world.upload()
    first = await claim(world.sessions)
    async with world.sessions() as s:
        assert await s.scalar(select(DocVersion.doc_id).where(DocVersion.id == first.version_id)) == attachment
    await run_job(world.sessions, await claim(world.sessions), FakeParser(parsed()), FakeEmbedder())
    titles = lambda r: [d["title"] for d in r.json()]  # noqa: E731
    assert "규정" in titles(await world.call("owner", "GET", "/knowledge/documents?q=규정"))
    assert "규정" not in titles(await world.call("peer", "GET", "/knowledge/documents?q=규정"))


async def test_passages_hidden_by_the_check_are_reported(world, monkeypatch):
    """지시문 판정에 걸려 숨긴 문단이 있으면 몇 개인지 알린다. 없다고 하거나 비었다고 답하지 않게. 끝까지 읽으면 next_offset 도 끝난다."""
    async def upload(caught):
        async def classify(piece):
            return "A1" if caught in piece else "SAFE"

        made = await world.upload()
        await run_job(world.sessions, await claim(world.sessions), FakeParser(parsed()), FakeEmbedder(), judge=Judge(classify))
        return made

    some = (await world.read("owner", await upload("오천만원"), offset=0)).data
    assert "문단 1개" in some["hidden_note"] and "오천만원" not in json.dumps(some["passages"], ensure_ascii=False)
    assert some["total_passages"] == len(some["passages"]) and some["next_offset"] is None
    every = (await world.read("owner", await upload(""))).data
    assert every["passages"] == [] and every["next_offset"] is None and "비어 있는 것은 아닙니다" in every["hidden_note"]
    assert "hidden_note" not in (await world.read("owner", await world.upload(result=parsed()))).data


async def test_small_file_finishes_while_big_one_is_read(world):
    """큰 첨부를 먼저 맡았어도 작은 첨부가 끼어들어 먼저 끝난다. 사내 문서는 한 번에 하나만 맡는다."""
    big, small = parsed(), parsed()
    big.elements = [{"type": "section_header" if i % 2 == 0 else "text", "level": 1, "page": 1, "pages": [1],
                     "text": f"제{i}조 큰문서" if i % 2 == 0 else "큰문서 본문이다. " * 30} for i in range(80)]
    small_waiting, turns = threading.Event(), []

    class ByName:
        def parse(self, data, name):
            if name == "작은.pdf":
                return small
            return big

    class Turns(FakeEmbedder):
        def embed_docs(self, texts):
            turns.append(("큰" if "큰문서" in texts[0] else "작은", len(texts)))
            if len(turns) == 1:
                small_waiting.wait(10)  # 큰 첨부의 첫 차례 동안 작은 첨부가 올라온다
            return super().embed_docs(texts)

    async def put(name):
        made = await world.call("owner", "POST", "/attachments", files={"file": (name, b"%PDF-1.4 " + name.encode())})
        return made.json()["id"]

    lanes = Lanes(world.sessions, ByName(), Turns(), None, lanes=2)
    big_id = await put("큰.pdf")
    assert await lanes.step()
    small_id = await put("작은.pdf")
    assert await lanes.step() and not await lanes.step()  # 자리가 다 찼다
    asyncio.get_running_loop().call_later(0.5, small_waiting.set)
    await asyncio.gather(*lanes.running)
    whose = [who for who, _ in turns]
    assert whose[0] == whose[-1] == "큰" and "작은" in whose and max(n for _, n in turns) <= EMBED_TURN
    for doc_id in (big_id, small_id):
        assert (await world.call("owner", "GET", f"/attachments/{doc_id}")).json()["status"] == "ready"
    async with world.sessions() as s:
        done = dict((await s.execute(select(DocVersion.doc_id, IngestJob.finished_at)
                                     .join(IngestJob, IngestJob.doc_version_id == DocVersion.id))).all())
    assert done[small_id] < done[big_id]

    # 사내 문서 하나가 도는 동안 다음 사내 문서는 기다리고, 첨부는 바로 맡는다
    small_waiting.clear()
    turns.clear()
    form = {"security_grade": "1", "category": "내규", "scope": "dept"}
    for name in ("규정1.pdf", "규정2.pdf"):
        assert (await world.call("head", "POST", "/knowledge/documents", files={"file": (name, b"%PDF-1.4 " + name.encode())},
                                 data=form)).status_code == 202
    assert await lanes.step() and not await lanes.step()
    await put("작은.pdf")
    assert await lanes.step()
    small_waiting.set()
    await asyncio.gather(*lanes.running)
    assert await lanes.step()  # 이제 두 번째 사내 문서
    await asyncio.gather(*lanes.running)
    assert not await lanes.step() and not lanes.running


async def test_worker_starts_lanes_and_stops_cleanly(monkeypatch):
    """serve 가 줄에서 맡은 일을 lanes 개까지 같이 돌리고, 끝낼 때 돌던 일을 멈추고 파서를 닫는다 (DB 없이)."""
    from app import ingest_worker
    from app.settings import settings

    started, cancelled, closed = [], [], []

    async def claim_next(sessions, only=None):
        return Job(len(started) + 1, 1, 1, "서류.pdf")

    async def work(sessions, job, *args):
        started.append(job.id)
        try:
            await asyncio.sleep(60)
        finally:
            cancelled.append(job.id)

    async def nothing(*args):
        return False

    @asynccontextmanager
    async def no_db():
        raise ConnectionError
        yield

    monkeypatch.setattr(ingest_worker, "claim", claim_next)
    monkeypatch.setattr(ingest_worker, "run_job", work)
    monkeypatch.setattr(ingest_worker, "check_pending", nothing)
    monkeypatch.setattr(ingest_worker, "dispose_engine", nothing)
    monkeypatch.setattr(ingest_worker, "ParserProcess", lambda: SimpleNamespace(close=lambda: closed.append(1)))
    monkeypatch.setattr("knowledge.ingestion.embedders.KureEmbedder", FakeEmbedder)
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(1.5):
            await ingest_worker.serve(sessions=no_db)
    assert len(started) == len(cancelled) == settings().ingest_lanes > 1 and closed == [1]


async def test_message_is_refused_until_attachment_is_ready(world):
    from app.services.agent_sharing import ShareError
    from app.services.attachments import for_message
    from app.services.uploads import attachment_context, split_attachment_context

    doc_id = await world.upload()
    async with world.sessions() as s:
        with pytest.raises(ShareError, match="읽는 중"):
            await for_message(s, [doc_id], world.users["owner"])
    await run_job(world.sessions, await claim(world.sessions), FakeParser(parsed()), FakeEmbedder())
    async with world.sessions() as s:
        files = await for_message(s, [doc_id], world.users["owner"])
        await s.commit()
    content, shown = split_attachment_context(attachment_context("요약해 줘", files))
    assert content == "요약해 줘" and shown == files and json.dumps(files)


async def test_part_of_a_table_points_to_table_query(world, monkeypatch):
    """표가 있는 서류를 일부만 읽었으면 세기·고르기는 표 조회 도구로 하라고 알린다. 표가 없는 서류에는 붙이지 않는다."""
    result = parsed()
    result.elements.append({"type": "table", "page": 3, "pages": [3], "heading_path": [], "text": "", "table": {"rows": 3, "cols": 2, "cells": [
        {"r": r, "c": c, "rs": 1, "cs": 1, "text": f"{r}{c}"} for r in range(3) for c in range(2)]}})
    doc_id, plain = await world.upload(result=result), await world.upload(result=parsed())
    whole = (await world.read("owner", doc_id, offset=0)).data
    assert "query_table" in whole["table_hint"] and "before_answer" not in whole
    assert "table_hint" not in (await world.read("owner", plain, offset=0)).data
    monkeypatch.setattr("core.tools.attachment.PAGE_SIZE", 1)
    part = (await world.read("owner", doc_id, offset=whole["total_passages"] - 1)).data
    assert "query_table" in part["before_answer"] and list(part)[-1] == "before_answer"


async def test_first_read_without_query_starts_near_the_question(world, monkeypatch):
    """긴 서류를 query 없이 처음 부르면 이번 사용자 말과 가까운 문단부터, offset=0 이면 앞에서부터 차례로."""
    monkeypatch.setattr("core.tools.attachment.PAGE_SIZE", 1)
    doc_id = await world.upload(result=parsed())

    async def read(**context_and_args):
        context = {"question": context_and_args.pop("question")} if "question" in context_and_args else {}
        tool = DbAttachmentTool(FakeEmbedder(), session_factory=world.sessions)
        return (await tool.run(ToolCall("c", "parse_doc", {"file_id": str(doc_id), **context_and_args},
                                        Principal("t-owner"), "s", context=context))).data

    near = await read(question="한도가 얼마야?")
    assert "한도" in near["passages"][0]["text"] and near["next_offset"] == 0 and "offset=0" in near["hint"]
    first = await read(question="한도가 얼마야?", offset=0)
    assert "시험용" in first["passages"][0]["text"] and first["next_offset"] == 1
    assert "시험용" in (await read())["passages"][0]["text"]  # 사용자 말을 모르면 예전처럼 앞에서부터
    found = await read(query="한도")  # query 순서의 다음 위치를 next_offset 으로 주면 query 를 빼고 이어 읽어 앞 문단을 건너뛴다
    assert "한도" in found["passages"][0]["text"] and found["next_offset"] == 0 and "offset=1" in found["hint"]


async def test_search_in_attachment_reranks_like_company_search(world, monkeypatch):
    """서류 안 검색도 내규 검색처럼 가까운 후보를 리랭커가 다시 줄 세운다. 이어 읽어도 같은 문단이 또 나오거나 빠지지 않는다."""
    monkeypatch.setattr("core.tools.attachment.PAGE_SIZE", 2)
    result = parsed()
    result.elements = [e for i in range(1, 8) for e in (
        {"type": "section_header", "text": f"제{i}조 항목{i}", "level": 1, "page": i, "pages": [i]},
        {"type": "text", "text": f"항목{i} 내용이다. " * 30, "page": i, "pages": [i]})]
    doc_id = await world.upload(result=result)
    asked = []

    class Reverse:
        def rerank(self, question, rows, keep):
            asked.append((question, len(rows), {r["title"] for r in rows}))
            return [{**r, "rerank_score": float(i)} for i, r in enumerate(reversed(rows))][:keep]

    class Broken:
        def rerank(self, question, rows, keep):
            raise RuntimeError("모델을 불러오지 못했습니다")

    async def read(reranker=None, question=None, **args):
        tool = DbAttachmentTool(FakeEmbedder(), session_factory=world.sessions, reranker=reranker, candidates=3)
        found = await tool.run(ToolCall("c", "parse_doc", {"file_id": str(doc_id), **args}, Principal("t-owner"), "s",
                                        context={"question": question} if question else {}))
        assert found.ok
        return [p["chunk_id"] for p in found.data["passages"]]

    async def pages(reranker=None):
        return [chunk for offset in range(0, 8, 2) for chunk in await read(reranker, query="항목", offset=offset)]

    near = await pages()
    assert len(near) == len(set(near)) == 7
    assert await pages(Reverse()) == near[:3][::-1] + near[3:]  # 앞쪽 후보 3개만 순서가 바뀌고 7개가 한 번씩 나온다
    assert asked == [("항목", 3, {"서류.pdf"})] * 2  # 후보를 지난 뒤로는 다시 읽히지 않는다
    assert await pages(Broken()) == near
    assert await read(Reverse(), question="항목") == near[:3][::-1][:2]  # 사용자 말로 찾은 첫 읽기도 같다
    asked.clear()
    in_order = await read(Reverse(), offset=0)
    assert in_order == sorted(in_order, key=int) and not asked  # 앞에서부터 차례로 읽을 때는 순서를 바꾸지 않는다
