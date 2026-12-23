"""첨부 공유 판단: AI 가 문서 등급을 매기고, 코드 규칙(attachments.decide_share)이 여는지를 정한다."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from sqlalchemy import and_, select

from app.services.attachments import decide_share
from app.services.doc_intake import UNKNOWN_GRADE
from app.services.model_usage import DbUsageStore, measure
from core.config import load_yaml
from core.models import ModelCatalog, build_chat_model, load_catalog
from db.models import Chunk, DocShare, DocVersion, User
from permission.store import load_permission_config

log = logging.getLogger(__name__)
FAILED_REASON = "AI 가 판단하지 못해 가장 높은 등급으로 봤습니다."


@dataclass(frozen=True)
class Verdict:
    grade: int
    customer_info: bool | None
    reason: str


def load_config(path: str | Path | None = None) -> dict:
    return load_yaml("share_check.yaml", path)


def check_model(config: dict, models: ModelCatalog | None = None) -> BaseChatModel:
    spec = (models or load_catalog()).get(config.get("model_id"))
    if spec.external:
        raise ValueError("공유 판단에는 외부 모델을 쓸 수 없습니다 (share_check.yaml model_id).")
    return build_chat_model(spec)


def _batches(texts: Iterable[str], size: int) -> list[str]:
    out, current = [], ""
    for text in texts:
        for start in range(0, len(text), size):
            part = text[start:start + size]
            if current and len(current) + len(part) > size:
                out.append(current)
                current = ""
            current += part + "\n\n"
    return out + [current] if current else out


def _verdict(text: str) -> Verdict:
    """모델 답 → 판단. 모양이 조금이라도 다르면 ValueError."""
    value = json.loads(text[text.index("{"):text.rindex("}") + 1])
    grade, customer = value.get("grade"), value.get("customer_info")
    if type(grade) is not int or not 1 <= grade <= 5 or type(customer) is not bool:
        raise ValueError("판단 모양이 다릅니다")
    return Verdict(grade, customer, str(value.get("reason") or "")[:500])


async def judge(model: BaseChatModel, texts: list[str], config: dict, patterns: Iterable[str]) -> Verdict:
    """문서 전체를 나눠 읽고 가장 높은 등급을 쓴다. 한 부분이라도 판단하지 못하면 가장 높은 등급."""
    worst = Verdict(1, False, "")
    for batch in _batches(texts, config["batch_chars"]):
        messages = [SystemMessage(config["system_prompt"]), HumanMessage(f"<문서>\n{batch}\n</문서>")]
        for attempt in (1, 2):
            try:
                found = _verdict((await model.ainvoke(messages)).text)
                break
            except Exception:  # 모델 서버 오류와 틀린 답 모두 다시 묻고, 그래도 안 되면 막는다
                log.warning("첨부 등급 판단 실패 (%d번째)", attempt, exc_info=True)
        else:
            return Verdict(UNKNOWN_GRADE, None, FAILED_REASON)
        customer = bool(worst.customer_info or found.customer_info)
        worst = Verdict(max(worst.grade, found.grade), customer, found.reason if found.grade > worst.grade or not worst.reason else worst.reason)
        if worst.grade == UNKNOWN_GRADE:
            break  # 더 올라갈 등급이 없다
    body = "\n".join(texts)
    customer = bool(worst.customer_info or any(re.search(p, body) for p in patterns))
    grade = max(worst.grade, config["customer_info_min_grade"]) if customer else worst.grade
    return Verdict(grade, customer, worst.reason)


async def check_pending(sessions, model_factory: Callable[[dict], BaseChatModel] = check_model) -> int:
    """확인을 기다리는 공유를 하나씩 판단한다 → 처리한 수. AI 를 부르는 동안에는 DB 를 잡고 있지 않는다."""
    async with sessions() as session:
        waiting = (await session.execute(select(DocShare.id, DocShare.doc_id, User.login_id)
                                         .join(User, User.id == DocShare.requested_by).where(DocShare.status == "pending")
                                         .order_by(DocShare.id).limit(20))).all()
    if not waiting:
        return 0
    config, patterns = load_config(), load_permission_config().mask_patterns.values()
    for share_id, doc_id, requester in waiting:
        async with sessions() as session:
            # 같은 첨부를 이미 판단했으면 그 결과를 쓴다: 낮은 등급이 나올 때까지 다시 요청하지 못하게. 판단 실패만 다시 한다
            before = (await session.execute(select(DocShare.ai_grade, DocShare.has_customer_info, DocShare.reason).where(
                DocShare.doc_id == doc_id, DocShare.status != "pending", DocShare.has_customer_info.is_not(None))
                .order_by(DocShare.id.desc()).limit(1))).first()
            texts = list((await session.scalars(select(Chunk.content).join(DocVersion, and_(
                DocVersion.id == Chunk.doc_version_id, DocVersion.is_current)).where(DocVersion.doc_id == doc_id)
                .order_by(Chunk.chunk_index))).all()) if before is None else []
        if before is not None:
            verdict = Verdict(*before)
        elif not texts:
            verdict = Verdict(UNKNOWN_GRADE, None, "판단할 내용이 없습니다.")
        else:
            try:
                async with measure(DbUsageStore(sessions), "share_check", requester):
                    verdict = await judge(model_factory(config), texts, config, patterns)
            except Exception:
                log.exception("첨부 등급 판단을 시작하지 못했습니다")
                verdict = Verdict(UNKNOWN_GRADE, None, FAILED_REASON)
        async with sessions() as session:
            status = await decide_share(session, share_id, grade=verdict.grade, customer_info=verdict.customer_info,
                                        reason=verdict.reason)
            await session.commit()
        log.info("첨부 공유 %s: %s (등급 %s)", share_id, status, verdict.grade)
    return len(waiting)
