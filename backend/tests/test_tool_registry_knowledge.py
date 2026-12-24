"""빌더 카탈로그의 uses_knowledge: 지식(고정 문서) 범위를 따르는 툴만 표시한다."""

from langchain.tools import ToolRuntime

from core.run_context import RunContext
from core.tools.contracts import ToolResult, ToolSpec
from core.tools.db_docs import DbFindDocsTool, DbReadDocTool, DbSearchDocsTool
from core.tools.registry import as_langchain_tool, tool_registry
from permission.contracts import Principal


class _PlainTool:
    spec = ToolSpec(name="plain_tool", description="지식과 상관없는 툴", effect="read")

    async def run(self, call):  # pragma: no cover - 카탈로그 표시만 본다
        raise NotImplementedError


def test_only_pinned_scope_tools_use_knowledge():
    registry = tool_registry([DbSearchDocsTool(embedder=None), DbReadDocTool(), DbFindDocsTool(5), _PlainTool()])
    flags = {name: bool((tool.metadata or {}).get("uses_knowledge")) for name, tool in registry.items()}
    assert flags == {"search_doc": True, "get_doc_chunk": True, "find_documents": True, "plain_tool": False}


async def test_failure_is_written_in_the_text_the_model_reads():
    """모델은 결과 글만 받으므로 실패했다는 말이 글에 있어야 한다. 성공한 결과는 그대로 둔다."""

    class Tool:
        spec = ToolSpec(name="t", description="", effect="write")

        async def run(self, call):
            return ToolResult(call.call_id, call.arguments["ok"], "시각을 정해 주세요.")

    async def run(ok):
        runtime = ToolRuntime(state={}, context=RunContext(Principal("u"), session_id="s"), config={}, stream_writer=None,
                              tool_call_id="c1", store=None)
        return await as_langchain_tool(Tool()).coroutine(runtime=runtime, ok=ok)

    failed, done = await run(False), await run(True)
    assert failed.status == "error" and "실패" in failed.text and "시각을 정해 주세요." in failed.text
    assert done.text == "시각을 정해 주세요."


def test_workflow_screen_may_leave_a_field_with_a_default_blank():
    """모델에게는 필수(늘 채우게)지만 기본값이 있는 칸은 워크플로 화면에서 선택 칸이다."""
    from agents.workflow.nodes import tool_params

    params = {p["name"]: p["required"] for p in tool_params(as_langchain_tool(DbSearchDocsTool(embedder=None)))}
    assert params == {"document": False, "query": True}
