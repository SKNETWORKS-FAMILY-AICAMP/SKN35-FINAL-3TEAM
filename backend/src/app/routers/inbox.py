"""Personal notifications produced by the existing agent tools."""

import asyncio
from datetime import datetime

from fastapi import APIRouter, HTTPException, Request

from app.routers.auth import CurrentUser

router = APIRouter(prefix="/api/inbox", tags=["inbox"])

# 알림에서 바로 갈 곳: 승인·공유 요청·저절로 돈 워크플로 실행의 결과
LINKS = ("thread_id", "approval_id", "share_request_id", "workflow_id", "workflow_run_id", "workflow_run_status", "trigger")


@router.get("")
async def list_inbox(user: CurrentUser, request: Request):
    alerts, legacy = await asyncio.gather(
        request.app.state.inbox.list(user.login_id), request.app.state.legacy_inbox.list(user.login_id),
    )
    alerts.extend({**alert, "alert_id": f"local:{alert['alert_id']}"} for alert in legacy)
    alerts.sort(key=lambda alert: datetime.fromisoformat(alert["created_at"]), reverse=True)
    result = []
    for alert in alerts:
        payload = alert.get("payload") or {}
        result.append({key: alert[key] for key in ("alert_id", "kind", "title", "created_at", "read_at")}
                      | {"counts": payload.get("counts", {}),
                         "payload": {key: payload[key] for key in LINKS if payload.get(key)}})
    return result


@router.get("/unread-count")
async def unread_count(user: CurrentUser, request: Request):
    counts = await asyncio.gather(request.app.state.inbox.unread_count(user.login_id),
                                  request.app.state.legacy_inbox.unread_count(user.login_id))
    return {"unread": sum(counts)}


def _store(request: Request, alert_id: str):
    local = alert_id.startswith("local:")
    key = alert_id.removeprefix("local:")
    if not key.isascii() or not key.isdigit() or len(key) > 19 or int(key) > 2**63 - 1:
        raise HTTPException(404, "알림을 찾을 수 없습니다.")
    return (request.app.state.legacy_inbox if local else request.app.state.inbox), key


@router.get("/{alert_id}")
async def open_alert(alert_id: str, user: CurrentUser, request: Request):
    store, key = _store(request, alert_id)
    alert = await store.open(user.login_id, key)
    if alert is None:
        raise HTTPException(404, "알림을 찾을 수 없습니다.")
    return {**alert, "alert_id": alert_id}


@router.delete("/{alert_id}", status_code=204)
async def delete_alert(alert_id: str, user: CurrentUser, request: Request):
    store, key = _store(request, alert_id)
    if not await store.delete(user.login_id, key):
        raise HTTPException(404, "알림을 찾을 수 없습니다.")
