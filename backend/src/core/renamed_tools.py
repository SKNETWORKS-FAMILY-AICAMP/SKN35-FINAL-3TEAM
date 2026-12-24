"""없애거나 합친 도구: 저장된 에이전트 설정에 남은 예전 ID 를 지금 ID 로 읽는다 (config/tools.yaml 의 renamed_tools).

에이전트 설정은 게시 버전마다 DB 에 그대로 남는다. 도구를 없앨 때 직원들의 에이전트를 일일이 고치지 않도록,
DB 에서 읽고 쓰는 자리 한 곳(db/models.py 의 AgentSpecJSON)에서 바꾼다.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from functools import cache
from typing import Any

from core.config import load_yaml


@cache
def renamed_tools() -> Mapping[str, str]:
    """예전 도구 ID → 지금 도구 ID."""
    return load_yaml("tools.yaml").get("renamed_tools") or {}


def _current(names: Any) -> Any:
    if not isinstance(names, Sequence) or isinstance(names, str):
        return names
    return list(dict.fromkeys(renamed_tools().get(n, n) if isinstance(n, str) else n for n in names))


def with_current_tools(spec: Any) -> Any:
    """에이전트 설정의 도구 목록(서브에이전트 것 포함)을 지금 ID 로. 바꿀 것이 없으면 받은 값을 그대로 돌려준다."""
    if not isinstance(spec, Mapping):
        return spec
    out = dict(spec)
    if "tools" in out:
        out["tools"] = _current(out["tools"])
    if isinstance(out.get("subagents"), list):
        out["subagents"] = [{**item, "tools": _current(item["tools"])} if isinstance(item, Mapping) and "tools" in item else item
                            for item in out["subagents"]]
    return out if out != spec else spec
