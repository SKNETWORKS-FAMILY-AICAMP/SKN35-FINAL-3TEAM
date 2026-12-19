"""빌더 카탈로그의 uses_knowledge: 지식(고정 문서) 범위를 따르는 툴만 표시한다."""

from core.tools.contracts import ToolSpec
from core.tools.db_docs import DbReadDocTool, DbSearchDocsTool
from core.tools.registry import tool_registry


class _PlainTool:
    spec = ToolSpec(name="plain_tool", description="지식과 상관없는 툴", effect="read")

    async def run(self, call):  # pragma: no cover - 카탈로그 표시만 본다
        raise NotImplementedError


def test_only_pinned_scope_tools_use_knowledge():
    registry = tool_registry([DbSearchDocsTool(embedder=None), DbReadDocTool(), _PlainTool()])
    flags = {name: bool((tool.metadata or {}).get("uses_knowledge")) for name, tool in registry.items()}
    assert flags == {"search_doc": True, "get_doc_chunk": True, "plain_tool": False}
