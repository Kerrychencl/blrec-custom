from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, Query

from ...application import Application
from ..responses import not_found_responses

app: Application = None  # type: ignore  # bypass flake8 F821
router = APIRouter(prefix='/api/v1/history', tags=['history'])


@router.get('/sessions')
async def get_history_sessions(
    room_id: Optional[int] = Query(None),
    status: Optional[str] = Query(None),
    days: Optional[float] = Query(None, gt=0),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0),
) -> Dict[str, Any]:
    return app.get_history_sessions(
        room_id=room_id,
        status=status,
        days=days,
        limit=limit,
        offset=offset,
    )


@router.get('/sessions/{session_id}', responses={**not_found_responses})
async def get_history_session_detail(
    session_id: int,
    max_points: int = Query(240, ge=10, le=2000),
) -> Dict[str, Any]:
    return app.get_history_session_detail(session_id, max_points=max_points)


@router.get('/metrics')
async def get_history_metrics(
    room_id: int = Query(0, ge=0),
    session_id: Optional[int] = Query(None, ge=1),
    hours: float = Query(24.0, gt=0, le=720),
    start_ts: Optional[float] = Query(None),
    end_ts: Optional[float] = Query(None),
    max_points: int = Query(240, ge=10, le=2000),
) -> Dict[str, Any]:
    return app.get_history_metrics(
        room_id=room_id,
        session_id=session_id,
        hours=hours,
        start_ts=start_ts,
        end_ts=end_ts,
        max_points=max_points,
    )
