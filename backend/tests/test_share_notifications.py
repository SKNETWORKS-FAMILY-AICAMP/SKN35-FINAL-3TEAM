from types import SimpleNamespace

from app.services.agent_sharing import _share_notice
from db.models import AgentShareRequest, Notification


def test_share_notice_is_a_durable_notification_attached_to_transaction():
    added = []
    session = SimpleNamespace(add=added.append)
    request = AgentShareRequest(id=42, requester_id=7, requested_scope="dept")
    agent = SimpleNamespace(id=19)

    _share_notice(session, user_id=3, kind="share_request", title="에이전트 공유 요청",
                  body="김하나 (과장) 님이 '검토 도우미' 에이전트의 부서 공유를 요청했습니다.",
                  request=request, agent=agent, status="pending")

    assert len(added) == 1
    alert = added[0]
    assert isinstance(alert, Notification)
    assert (alert.user_id, alert.kind, alert.title) == (3, "share_request", "에이전트 공유 요청")
    assert alert.payload == {"key": "share:42:pending:3", "share_request_id": 42, "agent_id": 19, "status": "pending"}
