"""계정 연결 상태: MCP 서버가 구조화 결과로 답하든 JSON 글로 답하든 같은 상태로 읽는다."""
from app.routers.connections import reply_data
from core.tools.mcp_client import McpReply


def test_status_reads_structured_or_json_text_and_rejects_other_text():
    assert reply_data(McpReply(True, "", {"connected": True})) == {"connected": True}
    assert reply_data(McpReply(True, '{\n  "connected": false\n}')) == {"connected": False}
    assert reply_data(McpReply(True, "연결 정보를 읽지 못했습니다")) is None
    assert reply_data(McpReply(True, "[1, 2]")) is None
