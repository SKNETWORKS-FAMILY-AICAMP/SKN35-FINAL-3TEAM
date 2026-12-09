"""실행 단위 라벨: 이번 실행에서 읽은 사내 문서의 최고 보안등급.

툴 결과(JSON)에 나온 doc_id 를 모아 등급을 찾고 가장 높은 값을 라벨로 둔다.
발송 툴을 판정할 때 envelope.label 로 넘어가서, 받는 사람이 볼 수 없는 등급의 문서를 읽은 실행은 보내지 못한다.
고객 데이터(대출·심사 건)는 라벨에 넣지 않는다. 고객 본인 정보를 고객에게 보내는 것은 정상 업무다.
등급을 모르는 문서는 공개(1)로 본다.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any

log = logging.getLogger(__name__)

PUBLIC = 1
DocGrades = Callable[[list[str]], Awaitable[dict[str, int]]]


def doc_ids(value: Any) -> set[str]:
    """JSON 값 안의 모든 doc_id (중첩 dict·list 를 따라간다)."""
    found: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "doc_id" and isinstance(item, (str, int)) and not isinstance(item, bool):
                found.add(str(item))
            else:
                found |= doc_ids(item)
    elif isinstance(value, list):
        for item in value:
            found |= doc_ids(item)
    return found


class RunLabel:
    def __init__(self, grades: DocGrades | None = None) -> None:
        self._grades = grades
        self.level = PUBLIC
        self.sources: set[str] = set()

    async def observe(self, content: str) -> None:
        """성공한 툴 결과 하나를 본다. JSON 이 아니면 넘어간다."""
        try:
            ids = doc_ids(json.loads(content))
        except (TypeError, ValueError):
            return
        new = ids - self.sources
        if not new:
            return
        self.sources |= new
        if self._grades is None:
            return
        try:
            grades = await self._grades(sorted(new))
        except Exception:
            log.warning("문서 등급 조회 실패 (라벨은 그대로 둔다)", exc_info=True)
            return
        if grades:
            self.level = max(self.level, *(int(g) for g in grades.values()))
