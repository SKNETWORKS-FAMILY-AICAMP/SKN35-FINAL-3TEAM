"""워크플로 에이전트 칸의 출력 필드 채우기: 에이전트가 평소처럼 답을 마친 뒤, 그 답을 칸에 옮겨 적게 한 번 더 부른다.

전에는 출력 칸을 도구로 만들어 모델을 부를 때마다 도구 호출을 강제했다(ToolStrategy → tool_choice "required").
답 글을 쓰고 마치는 모델은 강제하면 끝낼 자리가 없어, 답을 다 쓰고도 제한 시간까지 글을 이어 쓴다
(2026-12-24 llama-server 의 Raon: 강제 2번 모두 안 끝남, 강제하지 않으면 2초). 채팅과 같은 길로 답하게 두면 답 글({{칸id.reply}})도 남는다.
옮겨 적을 때는 도구를 빼고 모델 서버의 JSON 스키마 답(response_format)을 쓴다 (OpenAI·vLLM·llama-server 공통).
맨 바깥에 붙이므로 두 번째 호출도 재시도·반출 검사·개인정보 가리기를 똑같이 지난다.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from langchain.agents.middleware import AgentMiddleware, ModelRequest, ModelResponse
from langchain.agents.structured_output import ProviderStrategy
from langchain_core.messages import AIMessage, HumanMessage
from pydantic import BaseModel

TYPE_NAMES = {str: "글", float: "숫자", bool: "예/아니오"}
INSTRUCTION = ("방금 한 답과 앞의 도구 결과를 보고 아래 칸을 채운 JSON 객체 하나만 적는다. "
               "값은 답과 도구 결과에 있는 그대로 옮기고, 없는 내용은 지어내지 않는다.\n{fields}")


def fields_text(schema: type[BaseModel]) -> str:
    """칸 이름·종류·설명. JSON 스키마를 모델에게 보여 주지 않고 답 모양만 묶는 서버가 있어 글로도 적는다."""
    return "\n".join(f"- {name} ({TYPE_NAMES.get(field.annotation, '글')})" + (f": {field.description}" if field.description else "")
                     for name, field in schema.model_fields.items())


class OutputFieldsMiddleware(AgentMiddleware):
    name = "output_fields"

    def __init__(self, schema: type[BaseModel]) -> None:
        super().__init__()
        self.schema = schema
        self.settings = ProviderStrategy(schema).to_model_kwargs()
        self.instruction = INSTRUCTION.format(fields=fields_text(schema))

    async def awrap_model_call(self, request: ModelRequest,
                               handler: Callable[[ModelRequest], Awaitable[ModelResponse]]) -> ModelResponse:
        response = await handler(request)
        answer = response.result[-1]
        if not isinstance(answer, AIMessage) or answer.tool_calls or not answer.text:
            return response  # 아직 도구를 쓰는 중이거나 답이 없다
        filled = await handler(request.override(
            messages=[*request.messages, answer, HumanMessage(self.instruction)], tools=[],
            model_settings={**request.model_settings, **self.settings}))
        return ModelResponse(result=response.result,
                             structured_response=self.schema.model_validate_json(filled.result[-1].text))
