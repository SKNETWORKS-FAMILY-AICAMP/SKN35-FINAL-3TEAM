"""회사 양식 파일을 대화로 채운다. 빠진 것은 되묻고, 미심쩍은 값은 직원에게 확인받는다 (app/services/form_fills.py).

fill_document 와 다른 점: 그쪽은 조회 결과로 새 문서를 만들고, 이 도구는 이미 있는 빈 양식(DOCX·HWPX·XLSX)에 직원의 말을 옮겨 적는다.
직원의 말은 서버가 넘긴 이번 차례의 글(call.context)을 그대로 읽는다. 모델이 옮기면서 바꾸거나 보태지 못하게 인자로 받지 않는다.
결과 글은 모델을 거치지 않고 그대로 답이 된다 (data 의 answer → core/middleware/tool_reply.py). 모델이 요약하다 문서와 다른 말을 하지 않게 한다.
질문과 확인할 값은 답 아래 카드가 보여 준다 (결과의 fillable_form → 프론트 FormFillCard).
"""

from __future__ import annotations

import logging
import re

from app.services.form_fills import FormFills
from core.tools.contracts import ToolResult, ToolSpec
from permission.contracts import ToolCall

log = logging.getLogger(__name__)


def listed(fills: FormFills) -> str:
    return "; ".join(f"{form.title}(form_id: {form.form_id})" for form in fills.forms.values())


def _other_name(said: str, title: str) -> bool:
    """직원이 말한 문서 이름에 양식 이름에는 없는 낱말이 있는지. 연도·분기 같은 숫자 낱말은 따지지 않는다."""
    title = title.replace(" ", "")
    return any(word not in title for word in re.findall(r"[^\W\d_]{2,}", re.sub(r"\d+\S*", " ", said)))


class FillFormTool:
    def __init__(self, fills: FormFills) -> None:
        self.fills, self.timeout = fills, fills.settings["timeout_seconds"]
        self.spec = ToolSpec(
            name="fill_form",
            display_name="회사 양식 채우기",
            effect="write",
            domain="문서",
            description=(
                "회사 양식 파일에 직원이 말한 내용을 옮겨 적고, 빠진 것을 직원에게 묻습니다. "
                "직원이 아래 양식의 문서를 만들어 달라고 할 때, 그리고 채우는 중인 양식을 두고 직원이 답하거나 고쳐 달라고 할 때마다 부르세요. "
                "직원의 말은 이 도구가 직접 읽으므로 내용을 넘기지 말고, 정보가 모자라도 먼저 묻지 말고 바로 부르세요. "
                "이 도구의 결과가 그대로 직원에게 답으로 나가고 차례가 끝나므로, 함께 맡은 다른 일이 있으면 먼저 하고 마지막에 부르세요. "
                f"쓸 수 있는 양식: {listed(fills)}. 직원이 말한 문서가 여기 없으면 비슷한 양식을 대신 열지 마세요. "
                "그 글은 문서로 저장하는 도구로 만들고, 그런 도구가 없으면 그 양식은 없다고 답하세요. "
                "직원에게 양식을 알려 줄 때는 한국어 이름만 적고 form_id 는 적지 않습니다."
            ),
            parameters={"type": "object", "required": ["document_name", "form_id"], "additionalProperties": False, "properties": {
                "document_name": {"type": "string", "description": "직원이 만들어 달라고 한 문서 이름. 직원이 말한 그대로"},
                "form_id": {"type": "string", "enum": list(fills.forms), "description": "양식 id"}}},
        )

    async def run(self, call: ToolCall) -> ToolResult:
        form_id, said = call.arguments.get("form_id"), str(call.context.get("question") or "").strip()
        if form_id not in self.fills.forms:
            return ToolResult(call.call_id, False, f"없는 양식입니다. 쓸 수 있는 양식: {listed(self.fills)}")
        if not said:
            return ToolResult(call.call_id, False, "이 도구는 직원과 대화하는 채팅에서만 쓸 수 있습니다.")
        name, title = str(call.arguments.get("document_name") or ""), self.fills.forms[form_id].title
        if (_other_name(name, title) and self.spec.name not in (call.context.get("earlier_tools") or ())
                and not await self.fills.started(call.principal.user_id, call.session_id, form_id)):
            return ToolResult(call.call_id, False, f"직원이 말한 '{name}'과 '{title}' 양식은 이름이 달라 아직 열지 않았습니다. 다른 문서면 이 양식을 "
                                                   "쓰지 말고 글을 문서로 저장하는 도구로 만드세요. 같은 문서를 다르게 부른 것이면 한 번 더 부르세요.")
        try:
            report = await self.fills.say(call.principal.user_id, call.session_id, form_id, said,
                                          earlier=call.context.get("earlier") or ())
        except Exception:  # 모델 서버·파일 오류. 상태는 저장 전이라 그대로다
            log.exception("양식 채우기 실패: %s", form_id)
            return ToolResult(call.call_id, False, "양식을 채우지 못했습니다. 잠시 뒤 같은 말을 다시 보내 달라고 하세요.")
        view = report.view
        waiting = [f"{what} {len(view[key])}개" for key, what in (("checks", "맞는지 확인할 값"), ("questions", "여쭤볼 것")) if view[key]]
        ending = (f"아래 카드에서 {'와 '.join(waiting)}를 봐 주세요." if waiting
                  else "더 여쭤볼 것이 없으니 아래 카드에서 초안을 확인하고 받아 주세요.")
        content = f"**{report.title}**\n\n" + "\n\n".join([*report.notes, ending])
        return ToolResult(call.call_id, True, content, data={
            "document_id": report.fill["document_id"], "document_title": report.title, "file_name": report.file_name,
            "fillable_form": True, "answer": True})
