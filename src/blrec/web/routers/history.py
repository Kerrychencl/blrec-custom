from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any, Dict, Optional

from fastapi import APIRouter, Query

from ..responses import not_found_responses

if TYPE_CHECKING:
    from ...application import Application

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
    return await asyncio.to_thread(
        app.get_history_sessions,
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
    return await asyncio.to_thread(
        app.get_history_session_detail,
        session_id,
        max_points=max_points,
    )


@router.get('/metrics')
async def get_history_metrics(
    room_id: int = Query(0, ge=0),
    session_id: Optional[int] = Query(None, ge=1),
    hours: float = Query(24.0, gt=0, le=720),
    start_ts: Optional[float] = Query(None),
    end_ts: Optional[float] = Query(None),
    max_points: int = Query(240, ge=10, le=2000),
) -> Dict[str, Any]:
    return await asyncio.to_thread(
        app.get_history_metrics,
        room_id=room_id,
        session_id=session_id,
        hours=hours,
        start_ts=start_ts,
        end_ts=end_ts,
        max_points=max_points,
    )


@router.get('/streamers/{room_id}')
async def get_streamer_history(
    room_id: int,
    days: Optional[int] = Query(None, ge=1, le=3650),
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    include_danmaku_stats: bool = Query(True),
    status: Optional[str] = Query(None),
    q: Optional[str] = Query(None),
) -> Dict[str, Any]:
    return await asyncio.to_thread(
        app.get_streamer_history,
        room_id,
        days=days,
        limit=limit,
        offset=offset,
        include_danmaku_stats=include_danmaku_stats,
        status=status,
        q=q,
    )


@router.get('/streamers/{room_id}/audience')
async def get_streamer_audience(
    room_id: int,
    q: str = Query(..., min_length=1, max_length=100),
    limit_per_session: int = Query(20, ge=1, le=100),
    max_sessions: int = Query(100, ge=1, le=500),
) -> Dict[str, Any]:
    return await asyncio.to_thread(
        app.search_streamer_audience,
        room_id,
        query=q,
        limit_per_session=limit_per_session,
        max_sessions=max_sessions,
    )
