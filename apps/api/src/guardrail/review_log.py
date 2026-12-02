"""가드레일 사람 결정 기록 (HITL). 표시를 보고 사람이 무엇을 정했는지 남긴다.

한 줄 = 한 결정. 예: 주의 표시가 있는 역할 지시를 사유와 함께 저장, 공유 요청, 승인·반려.
파일: GUARDRAIL_REVIEW_LOG_PATH (기본 logs/guardrail_reviews.jsonl, git 제외).
DB(audit_log)로 옮길 때는 event_type 을 'guardrail_review' 로 같은 필드를 쓴다.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

log = logging.getLogger(__name__)


async def record(event: str, *, user_id: str, review: dict, agent_id: str | None = None,
                 reason: str = "", **extra) -> None:
    """event: prompt_saved | share_requested | share_approved | share_rejected 등."""
    path = Path(os.environ.get("GUARDRAIL_REVIEW_LOG_PATH", "logs/guardrail_reviews.jsonl"))
    line = json.dumps({"ts": datetime.now(timezone.utc).isoformat(), "event": event, "user_id": user_id,
                       "agent_id": agent_id, "level": review.get("level"), "flags": review.get("flags", []),
                       "reason": reason, **extra}, ensure_ascii=False) + "\n"

    def append() -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as f:
            f.write(line)

    try:
        await asyncio.to_thread(append)
    except OSError:  # 기록 실패로 저장·공유를 막지는 않는다
        log.warning("가드레일 결정 기록 실패 (%s)", event, exc_info=True)
