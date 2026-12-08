"""금리·환율 (UC-02). 관리자 쪽이 매일 아침 수집해 시장 DB 에 넣은 값을 직원·관리자 화면에서 본다.

- GET  /api/market/history              로그인한 직원 누구나: 기간별 환율·기준금리 (검사 통과 값만)
- GET  /api/admin/market/fetches        관리자: 최근 수집 기록
- GET  /api/admin/market/held           관리자: 급변으로 보류된 값
- POST /api/admin/market/held/{id}      관리자: 보류 값 승인(approve)·버리기(discard)
"지금 수집"은 예약 작업 화면과 같은 POST /api/admin/schedules/market_collect/run 을 쓴다.
"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from contracts.permission import Principal
from routers.deps import current_user, get_services
from services.container import AppServices
from tools.market import MarketUnavailable, call_market

router = APIRouter(tags=["market"])


async def _connection(svc: AppServices):
    tool = await svc.tools.get("market_snapshot")
    connection = getattr(tool, "connection", None)
    if connection is None:
        raise HTTPException(503, "시장 데이터 서버(MARKET_MCP_URL)가 연결되어 있지 않습니다.")
    return connection


async def _call(svc: AppServices, name: str, arguments: dict) -> dict:
    try:
        return await call_market(await _connection(svc), name, arguments)
    except MarketUnavailable as exc:
        raise HTTPException(502, str(exc)) from None


def _admin(user: Principal = Depends(current_user)) -> Principal:
    if "admin" not in user.roles:
        raise HTTPException(403, "관리자만 시장 데이터 관리 화면을 볼 수 있습니다.")
    return user


@router.get("/api/market/history")
async def market_history(start: date | None = Query(None), end: date | None = Query(None),
                         user: Principal = Depends(current_user),
                         svc: AppServices = Depends(get_services)) -> dict:
    end = end or date.today()
    start = start or end - timedelta(days=30)
    if start > end:
        raise HTTPException(400, "시작일이 종료일보다 늦습니다.")
    return await _call(svc, "market_history",
                       {"requester_id": user.user_id, "start": start.isoformat(), "end": end.isoformat()})


@router.get("/api/admin/market/fetches")
async def market_fetches(limit: int = Query(30, ge=1, le=200), _: Principal = Depends(_admin),
                         svc: AppServices = Depends(get_services)) -> dict:
    return await _call(svc, "market_fetches", {"limit": limit})


@router.get("/api/admin/market/held")
async def market_held(_: Principal = Depends(_admin), svc: AppServices = Depends(get_services)) -> dict:
    return await _call(svc, "market_held_values", {})


class ReviewIn(BaseModel):
    action: Literal["approve", "discard"]


@router.post("/api/admin/market/held/{value_id}")
async def review_held(value_id: int, payload: ReviewIn, user: Principal = Depends(_admin),
                      svc: AppServices = Depends(get_services)) -> dict:
    return await _call(svc, "review_market_value",
                       {"value_id": value_id, "action": payload.action, "reviewer_id": user.user_id})
