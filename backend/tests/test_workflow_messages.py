"""워크플로 칸 설정 오류 문장: 칸 이름을 화면에 보이는 이름으로 (inspector.tsx 의 Field label)."""

import pytest
from pydantic import ValidationError

from agents.workflow import nodes as n
from agents.workflow.compiler import _first


def test_empty_prompt_error_uses_screen_name():
    with pytest.raises(ValidationError) as error:
        n.AgentData.model_validate({"label": "a", "agent_id": 1, "version_no": 1, "task": ""})
    assert _first(error.value) == "프롬프트: 비어 있습니다"


def test_unknown_field_name_is_kept():
    with pytest.raises(ValidationError) as error:
        n.LoopData.model_validate({"label": "a", "items": "{{x}}", "agent_id": 1, "version_no": 1, "task": "t",
                                   "concurrency": 0})
    assert _first(error.value).startswith("concurrency:")
