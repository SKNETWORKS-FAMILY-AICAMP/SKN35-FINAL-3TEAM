"""채팅 첨부: 누가 볼 수 있나 · 공유와 취소 · 마지막 사용일부터 30일 보관.

첨부 = scope 'personal' 인 doc. 사내 문서 검색(knowledge/retrieval.py)에는 나오지 않고 여기 조건으로만 읽힌다.
- 올린 사람은 항상 본다. 다른 사람은 공유가 열려 있고(active) 본인 보안등급이 AI 가 판단한 등급 이상일 때만 본다.
  조건은 읽을 때마다 다시 확인하므로, 취소하거나 등급이 내려가면 바로 못 본다.
- 공유 요청은 pending 으로 쌓이고 ingest_worker 가 share_check 로 판단한다.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone

from sqlalchemy import and_, delete, exists, func, or_, select, true, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.services.agent_sharing import ShareDenied, ShareError, ShareNotFound
from app.services.auth import principal_for
from app.services.doc_intake import PERSONAL
from app.services.uploads import UNUSED_DAYS
from core.safeguard import hide_flagged
from db.models import MAX_GRADE, Chunk, Dept, Doc, DocFile, DocShare, DocVersion, IngestJob, User, UserRole
from knowledge.retrieval import doc_conditions, principal_access
from permission.contracts import DEPT_HEAD

OPEN = ("pending", "active")


def now() -> datetime:
    return datetime.now(timezone.utc)


LIBRARY_CATEGORY = "개인 문서"


def visible_to(user: User):
    """이 사용자가 볼 수 있는 살아 있는 첨부."""
    return _visible(user.id, user.dept_id, user.security_grade)


def _visible(user_id, dept_id: int | None, security_grade: int):
    """user_id 는 값이나 SQL 식 (knowledge_docs 는 로그인 id 로 찾은 하위 질의를 넘긴다)."""
    targets = [DocShare.target_user_id == user_id]
    if dept_id is not None:  # 부서가 없으면 부서 공유는 보지 않는다 (target_dept_id IS NULL 과 맞지 않게)
        targets.append(DocShare.target_dept_id == dept_id)
    shared = exists().where(
        DocShare.doc_id == Doc.id, DocShare.status == "active", DocShare.ai_grade <= security_grade, or_(*targets))
    return and_(Doc.scope == PERSONAL, Doc.deleted_at.is_(None),
                or_(Doc.category == LIBRARY_CATEGORY, Doc.last_used_at >= now() - timedelta(days=UNUSED_DAYS)),
                or_(Doc.owner_user_id == user_id, shared))


def knowledge_docs(login_id: str, dept_id: int | None, security_grade: int, dept_ids=(), dept_grades=None):
    """에이전트 지식으로 쓸 수 있는 개인 문서: 내가 '내 문서'에 올린 것 + 나에게 공유가 열린 것 (내 채팅 첨부는 뺀다).
    고르는 목록과 실행 때 검색(knowledge/retrieval.py 의 personal)이 같은 조건을 쓴다.
    실행 때는 실행자 기준이라, 개인 문서를 고정한 에이전트를 공유받은 사람은 자기에게 공유된 것만 찾는다."""
    user_id = select(User.id).where(User.login_id == login_id).scalar_subquery()
    # Additional department memberships also make department-shared personal library docs visible.
    targets = [and_(DocShare.target_user_id == user_id, DocShare.ai_grade <= security_grade)]
    all_depts = tuple(dict.fromkeys(([dept_id] if dept_id is not None else []) + list(dept_ids)))
    grades = dept_grades or {}
    targets.extend(and_(DocShare.target_dept_id == target_dept,
                        DocShare.ai_grade <= grades.get(target_dept, security_grade)) for target_dept in all_depts)
    shared = exists().where(DocShare.doc_id == Doc.id, DocShare.status == "active", or_(*targets))
    visible = and_(Doc.scope == PERSONAL, Doc.deleted_at.is_(None),
                   or_(Doc.category == LIBRARY_CATEGORY, Doc.last_used_at >= now() - timedelta(days=UNUSED_DAYS)),
                   or_(Doc.owner_user_id == user_id, shared))
    return and_(visible,
                or_(Doc.owner_user_id != user_id, Doc.category == LIBRARY_CATEGORY))


async def unreadable_docs(session: AsyncSession, reader_id: int, doc_ids: Iterable[str], owner_id: int) -> set[str]:
    """실행이 읽은 문서(doc_ids) 가운데 reader 가 지금 볼 수 없는 것. 검색과 같은 조건이라 부서·등급·공유·삭제가 바로 반영되고,
    지운 문서나 모르는 번호도 볼 수 없는 것으로 본다.
    owner 가 올린 개인 문서(첨부·내 문서)는 넣지 않는다: 부서 문서가 아니라 본인이 넘기는 것이므로 등급만 본다 (permission/store.py)."""
    wanted = {str(i) for i in doc_ids}
    numbers = {int(i) for i in wanted if i.isdecimal()}
    reader = await session.get(User, reader_id)
    if reader is None or not numbers:
        return wanted
    allowed = [and_(Doc.scope == PERSONAL, Doc.owner_user_id == owner_id), visible_to(reader)]
    principal = await principal_for(session, reader)
    if (access := principal_access(principal)) is not None:
        personal = knowledge_docs(principal.user_id, access.dept_id, access.security_grade, access.dept_ids,
                                  dict(access.dept_grades))
        allowed.append(and_(*doc_conditions(**access._asdict(), personal=personal)))
    found = await session.scalars(
        select(Doc.id).outerjoin(DocVersion, and_(DocVersion.doc_id == Doc.id, DocVersion.is_current))
        .where(Doc.id.in_(numbers), or_(*allowed)))
    return wanted - {str(i) for i in found}


def _rows():
    return (select(Doc, DocVersion, IngestJob, User.name.label("owner_name"))
            .join(DocVersion, and_(DocVersion.doc_id == Doc.id, DocVersion.is_current))
            .join(IngestJob, IngestJob.doc_version_id == DocVersion.id)
            .join(User, User.id == Doc.owner_user_id))


def attachment_out(doc: Doc, version: DocVersion, job: IngestJob, owner_name: str, user: User) -> dict:
    mine = doc.owner_user_id == user.id
    return {
        "id": doc.id, "filename": version.file_name, "owner_name": owner_name, "mine": mine,
        # processing(읽는 중) | ready | partial(못 읽은 쪽이 있어 올린 사람의 확인을 기다림) | failed
        "status": version.status, "pages": job.pages, "missing_pages": job.missing_pages or [],
        "error": job.error if version.status == "failed" else None,
        "uploaded_at": version.registered_at,
        "expires_at": None if doc.category == LIBRARY_CATEGORY else doc.last_used_at + timedelta(days=UNUSED_DAYS),
    }


async def list_attachments(session: AsyncSession, user: User) -> list[dict]:
    rows = await session.execute(_rows().where(visible_to(user), or_(
        Doc.owner_user_id == user.id, DocVersion.status == "ready")).order_by(Doc.id.desc()).limit(200))
    return [attachment_out(*row, user) for row in rows]


def library_conditions(user: User):
    return (Doc.scope == PERSONAL, Doc.category == LIBRARY_CATEGORY, Doc.deleted_at.is_(None),
            Doc.owner_user_id == user.id)


async def list_library_uploads(session: AsyncSession, user: User, q: str) -> list[dict]:
    query = _rows().where(*library_conditions(user))
    if q:
        query = query.where(DocVersion.file_name.icontains(q, autoescape=True))
    rows = await session.execute(query.order_by(Doc.id.desc()))
    return [attachment_out(*row, user) for row in rows]


async def get_attachment(session: AsyncSession, doc_id: int, user: User) -> dict:
    row = (await session.execute(_rows().where(Doc.id == doc_id, visible_to(user)))).first()
    if row is None:
        raise ShareNotFound("첨부 파일을 찾을 수 없습니다.")
    return attachment_out(*row, user)


async def touch(session: AsyncSession, doc_ids: list[int]) -> None:
    """첨부가 쓰였다 → 누가 썼든 30일을 다시 센다."""
    await session.execute(update(Doc).where(Doc.id.in_(doc_ids), Doc.scope == PERSONAL, Doc.deleted_at.is_(None))
                          .values(last_used_at=now()))


async def for_message(session: AsyncSession, doc_ids: list[int], user: User) -> list[dict]:
    """메시지에 붙일 첨부. 하나라도 다 읽지 않았으면 보내지 않는다 (정확도가 먼저)."""
    found = [await get_attachment(session, doc_id, user) for doc_id in dict.fromkeys(doc_ids)]
    for item in found:
        if item["status"] == "processing":
            raise ShareError(f"아직 읽는 중입니다: {item['filename']}")
        if item["status"] == "partial":
            raise ShareError(f"못 읽은 쪽이 있어 확인이 필요합니다: {item['filename']}")
        if item["status"] != "ready":
            raise ShareError(f"읽지 못한 파일입니다: {item['filename']}")
    if found:
        await touch(session, [item["id"] for item in found])
    return [{"file_id": str(item["id"]), "filename": item["filename"]} for item in found]


async def _owned(session: AsyncSession, doc_id: int, user: User) -> tuple[Doc, DocVersion]:
    row = (await session.execute(
        select(Doc, DocVersion).join(DocVersion, and_(DocVersion.doc_id == Doc.id, DocVersion.is_current))
        .where(Doc.id == doc_id, Doc.owner_user_id == user.id, visible_to(user)).with_for_update())).first()
    if row is None:
        raise ShareNotFound("첨부 파일을 찾을 수 없습니다.")
    return row[0], row[1]


async def accept_partial(session: AsyncSession, doc_id: int, user: User) -> None:
    """올린 사람이 '못 읽은 쪽은 빼고 쓰기'를 골랐다."""
    _, version = await _owned(session, doc_id, user)
    if version.status != "partial":
        raise ShareError("확인을 기다리는 첨부가 아닙니다.")
    version.status = "ready"


async def _erase(session: AsyncSession, condition) -> int:
    """파일·청크·임베딩을 지우고 doc 줄만 남긴다 (누가 무엇을 올리고 공유했는지 기록)."""
    ids = (await session.scalars(update(Doc).where(Doc.scope == PERSONAL, Doc.deleted_at.is_(None), condition)
                                 .values(deleted_at=now(), status="deleted").returning(Doc.id))).all()
    if ids:
        await session.execute(delete(DocVersion).where(DocVersion.doc_id.in_(ids)))  # 파일·청크·작업은 함께 지워진다
        await session.execute(update(DocShare).where(DocShare.doc_id.in_(ids), DocShare.status == "pending")
                              .values(status="denied", reason="첨부가 지워졌습니다.", decided_at=now()))
    return len(ids)


async def remove(session: AsyncSession, doc_id: int, user: User) -> None:
    if not await _erase(session, and_(Doc.id == doc_id, Doc.owner_user_id == user.id)):
        raise ShareNotFound("첨부 파일을 찾을 수 없습니다.")


async def expire(session: AsyncSession) -> int:
    return await _erase(session, and_(Doc.category != LIBRARY_CATEGORY,
                                     Doc.last_used_at < now() - timedelta(days=UNUSED_DAYS)))


# ── 첨부 읽기 (core/tools/attachment.py) ─────────────────

async def read_chunks(session: AsyncSession, doc_id: int, user: User, *, qvec: list[float] | None, offset: int,
                      limit: int) -> dict | None:
    """첨부 안에서 뜻이 가까운 순(qvec) 또는 문서 순서로 청크를 읽는다. 볼 수 없으면 None.
    total 은 읽을 수 있는 청크 수, hidden 은 지시문 판정에 걸려 숨긴 청크 수다."""
    version = (await session.execute(
        select(DocVersion).join(Doc, DocVersion.doc_id == Doc.id)
        .where(Doc.id == doc_id, DocVersion.is_current, DocVersion.status == "ready", visible_to(user)))).scalar()
    if version is None:
        return None
    readable = Chunk.flagged.is_(None) if hide_flagged() else true()  # 지시문 판정에 걸린 청크는 숨긴다
    query = select(Chunk.id, Chunk.chunk_index, Chunk.page, Chunk.heading_path, Chunk.content).where(
        Chunk.doc_version_id == version.id, readable)
    order = Chunk.chunk_index
    if qvec is not None:
        # 문서 하나 안의 청크만 정확히 비교한다. (+0 을 더해 벡터 색인을 쓰지 않게 한다: 색인은 다른 문서의 청크를 먼저 찾는다)
        order = Chunk.embedding.cosine_distance(qvec) + 0
        query = query.where(Chunk.embedding.is_not(None))
    total, hidden = (await session.execute(select(func.count().filter(readable), func.count().filter(~readable))
                                           .select_from(Chunk).where(Chunk.doc_version_id == version.id))).one()
    rows = (await session.execute(query.order_by(order, Chunk.id).offset(offset).limit(limit))).mappings().all()
    missing = await session.scalar(select(IngestJob.missing_pages).where(IngestJob.doc_version_id == version.id))
    await touch(session, [doc_id])
    return {"filename": version.file_name, "total": total, "hidden": hidden, "rows": [dict(r) for r in rows],
            "missing_pages": missing or []}


async def read_parsed(session: AsyncSession, doc_id: int, user: User) -> dict | None:
    """첨부의 파서 결과(표 칸까지). 볼 수 없으면 None. 표 조회(core/tools/table_query.py)가 쓴다.
    지시문 판정에 걸린 문단이 있는 서류는 parsed 를 비운다: 그 문단을 빼고 읽는 길은 read_chunks 뿐이다."""
    version = (await session.execute(
        select(DocVersion).join(Doc, DocVersion.doc_id == Doc.id)
        .where(Doc.id == doc_id, DocVersion.is_current, DocVersion.status == "ready", visible_to(user)))).scalar()
    if version is None:
        return None
    flagged = hide_flagged() and await session.scalar(
        select(exists().where(Chunk.doc_version_id == version.id, Chunk.flagged.is_not(None))))
    body = None if flagged else await session.scalar(
        select(DocFile.content).where(DocFile.doc_version_id == version.id, DocFile.kind == "parsed"))
    missing = await session.scalar(select(IngestJob.missing_pages).where(IngestJob.doc_version_id == version.id))
    await touch(session, [doc_id])
    return {"filename": version.file_name, "parsed": json.loads(body) if body else None, "missing_pages": missing or []}


# ── 공유 ────────────────────────────────────────────────

async def request_share(session: AsyncSession, doc_id: int, user: User, *, user_id: int | None, dept_id: int | None) -> DocShare:
    """누구에게 열지 고른다. 바로 열리지 않고 워커의 판단을 기다린다."""
    if (user_id is None) == (dept_id is None):
        raise ShareError("공유할 사람이나 부서를 하나만 골라 주세요.")
    _, version = await _owned(session, doc_id, user)
    if version.status != "ready":
        raise ShareError("다 읽은 첨부만 공유할 수 있습니다.")
    if user_id is not None:
        target = await session.get(User, user_id)
        if target is None or not target.is_active or target.id == user.id:
            raise ShareError("공유할 수 있는 사람이 아닙니다.")
        same_target = DocShare.target_user_id == user_id
    else:
        if await session.get(Dept, dept_id) is None:
            raise ShareError("공유할 부서를 찾을 수 없습니다.")
        same_target = DocShare.target_dept_id == dept_id
    previous = (await session.scalars(select(DocShare).where(DocShare.doc_id == doc_id, same_target))).all()
    if any(s.status in OPEN for s in previous):
        raise ShareError("이미 공유했거나 확인 중입니다.")
    if any(s.status == "revoked" and s.revoked_by != user.id for s in previous):
        raise ShareDenied("부서장이 취소한 공유는 다시 열 수 없습니다.")
    share = DocShare(doc_id=doc_id, requested_by=user.id, target_user_id=user_id, target_dept_id=dept_id)
    session.add(share)
    try:
        await session.flush()
    except IntegrityError as error:  # 같은 요청이 동시에 들어왔다
        raise ShareError("이미 공유했거나 확인 중입니다.") from error
    await session.refresh(share)
    return share


def _headed_by(user: User):
    """이 사용자가 장인 부서 사람이 요청한 공유."""
    requester, dept = aliased(User), aliased(Dept)  # 바깥 쿼리의 User·Dept 와 섞이지 않게
    return and_(
        exists().where(requester.id == DocShare.requested_by, dept.id == requester.dept_id, dept.head_user_id == user.id),
        exists().where(UserRole.user_id == user.id, UserRole.role == DEPT_HEAD))


def _denied_because(grade: int) -> str:
    return ("공유하면 안 되는 내용이 있거나 내용을 판단하지 못했습니다." if grade > MAX_GRADE
            else f"받는 쪽의 보안등급이 문서 등급({grade})보다 낮습니다.")


async def list_shares(session: AsyncSession, user: User, *, doc_id: int | None = None) -> list[dict]:
    """내가 연 공유 + (부서장이면) 우리 부서 사람이 연 공유. 첨부 내용은 주지 않는다."""
    owner, target, revoker = aliased(User), aliased(User), aliased(User)
    query = (select(DocShare, Doc.title, Doc.deleted_at, owner.name, target.name, Dept.name, revoker.name)
             .join(Doc, Doc.id == DocShare.doc_id).join(owner, owner.id == DocShare.requested_by)
             .outerjoin(target, target.id == DocShare.target_user_id).outerjoin(Dept, Dept.id == DocShare.target_dept_id)
             .outerjoin(revoker, revoker.id == DocShare.revoked_by)
             .where(or_(DocShare.requested_by == user.id, _headed_by(user))).order_by(DocShare.id.desc()).limit(200))
    if doc_id is not None:
        query = query.where(DocShare.doc_id == doc_id)
    return [{
        "id": s.id, "attachment_id": s.doc_id, "title": title, "requested_by": owner_name,
        "target": {"type": "user", "id": s.target_user_id, "name": target_name} if s.target_user_id
        else {"type": "dept", "id": s.target_dept_id, "name": dept_name},
        "status": "expired" if deleted_at and s.status == "active" else s.status, "ai_grade": s.ai_grade,
        "has_customer_info": s.has_customer_info, "reason": s.reason, "created_at": s.created_at,
        "denied_because": _denied_because(s.ai_grade) if s.status == "denied" and s.ai_grade else None,
        "decided_at": s.decided_at, "revoked_by": revoker_name, "revoked_at": s.revoked_at, "revoke_reason": s.revoke_reason,
    } for s, title, deleted_at, owner_name, target_name, dept_name, revoker_name in await session.execute(query)]


async def revoke_share(session: AsyncSession, share_id: int, user: User, reason: str | None) -> None:
    """올린 사람이나 그 부서장이 공유를 취소한다. 받은 사람은 바로 못 본다."""
    share = await session.scalar(select(DocShare).where(
        DocShare.id == share_id, or_(DocShare.requested_by == user.id, _headed_by(user))).with_for_update())
    if share is None:
        raise ShareNotFound("공유를 찾을 수 없습니다.")
    if share.status not in OPEN:
        raise ShareError("이미 끝난 공유입니다.")
    share.status, share.revoked_by, share.revoked_at, share.revoke_reason = "revoked", user.id, now(), reason


async def decide_share(session: AsyncSession, share_id: int, *, grade: int, customer_info: bool | None, reason: str) -> str | None:
    """코드 규칙: 판단된 등급을 볼 수 있는 사람에게만 연다. 그 사이 취소됐으면 아무것도 하지 않는다."""
    share = await session.scalar(select(DocShare).where(DocShare.id == share_id, DocShare.status == "pending")
                                 .with_for_update())
    if share is None:
        return None
    who = User.id == share.target_user_id if share.target_user_id else User.dept_id == share.target_dept_id
    allowed = await session.scalar(select(func.count()).select_from(User).where(
        who, User.is_active, User.id != share.requested_by, User.security_grade >= grade))
    share.status = "active" if allowed else "denied"
    share.ai_grade, share.has_customer_info, share.decided_at = grade, customer_info, now()
    share.reason = reason
    return share.status
