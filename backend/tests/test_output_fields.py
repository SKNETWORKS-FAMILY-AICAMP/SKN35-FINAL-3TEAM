"""워크플로 에이전트 칸의 출력 필드: 도구를 강제하지 않고 답을 마친 뒤 따로 채운다."""

from langchain.agents import create_agent
from langchain_core.messages import AIMessage
from langchain_core.tools import tool

from agents.workflow.nodes import FieldDef, output_schema
from core.middleware.output_fields import OutputFieldsMiddleware
from tests.fakes import ScriptedChatModel, call_tool


class Recorder(ScriptedChatModel):
    seen: list = []

    def bind_tools(self, tools, **kwargs):
        return self.bind(bound=len(tools), **kwargs)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.seen.append((kwargs, messages[-1].text))
        return super()._generate(messages, stop, run_manager)


@tool
def add(a: int, b: int) -> int:
    """더한다."""
    return a + b


async def test_fields_are_filled_after_a_normal_answer():
    schema = output_schema("n1", [FieldDef(key="total", type="number", description="합계"), FieldDef(key="memo", type="string")])
    model = Recorder(messages=iter([call_tool("add", {"a": 1, "b": 2}, "c1"), AIMessage("합계는 3입니다."),
                                    AIMessage('{"total": 3, "memo": "끝"}')]))
    model.seen.clear()
    agent = create_agent(model, tools=[add], middleware=[OutputFieldsMiddleware(schema)])
    state = await agent.ainvoke({"messages": [("user", "1과 2를 더해")]})

    assert state["structured_response"].model_dump() == {"total": 3.0, "memo": "끝"}
    assert state["messages"][-1].text == "합계는 3입니다."  # 옮겨 적은 JSON 은 대화에 남기지 않는다
    working, last = model.seen[:2], model.seen[2]
    assert all(kwargs.get("tool_choice") is None and "response_format" not in kwargs for kwargs, _ in working)
    assert "bound" not in last[0] and last[0]["response_format"]["type"] == "json_schema"
    assert "- total (숫자): 합계" in last[1] and "- memo (글)" in last[1]
