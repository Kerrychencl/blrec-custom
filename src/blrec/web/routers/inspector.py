from __future__ import annotations

import asyncio
import os
from contextlib import suppress
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ...application import Application
from ...inspector import (
    compare_recordings,
    find_mpv_binary,
    launch_mpv_preview,
    move_files_to_recycle_bin,
    pair_recording_folders,
)

app: Application = None  # type: ignore

router = APIRouter(
    prefix='/api/v1/inspector',
    tags=['inspector'],
)


class CompareRequest(BaseModel):
    left_paths: List[str] = Field(..., min_items=1)
    right_paths: List[str] = Field(..., min_items=1)
    left_label: str = '來源 A'
    right_label: str = 'blrec'
    deep_verify: bool = False


class ScanPairsRequest(BaseModel):
    left_dir: str
    right_dir: Optional[str] = None
    max_start_diff_sec: int = Field(600, ge=30, le=7200)
    limit: int = Field(50, ge=1, le=200)


class RecycleRequest(BaseModel):
    paths: List[str] = Field(..., min_items=1)
    include_sidecars: bool = True


class MpvPreviewRequest(BaseModel):
    path: str
    start_sec: Optional[float] = None
    duration_sec: float = 0.0
    anomalies: List[Dict[str, Any]] = Field(default_factory=list)


def _load_history_sessions_by_room() -> Dict[int, List[Dict[str, Any]]]:
    by_room: Dict[int, List[Dict[str, Any]]] = {}
    if app is None or not hasattr(app, 'get_history_sessions'):
        return by_room
    with suppress(Exception):
        res = app.get_history_sessions(limit=200, offset=0)
        for item in res.get('items') or []:
            rid = item.get('room_id')
            if rid is not None:
                by_room.setdefault(int(rid), []).append(item)
    return by_room


def _classify_end_reason(session: Dict[str, Any]) -> str:
    st = str(session.get('status') or '').strip().lower()
    is_intr = bool(session.get('is_interrupted'))
    if st == 'recording':
        return 'recording'
    if st == 'cancelled':
        return 'recorder_stopped'
    if st == 'interrupted' or is_intr:
        return 'recorder_interrupted'
    if st == 'finished':
        return 'streamer_ended'
    return 'unknown'


def _attach_reference_broadcasts(
    pairs: List[Dict[str, Any]],
    history_by_room: Optional[Dict[int, List[Dict[str, Any]]]] = None,
) -> None:
    """Attach broadcast duration & end-reason context from local history (purely informational)."""
    cache: Dict[int, List[Dict[str, Any]]] = dict(history_by_room or {})
    for pair in pairs:
        room_id = pair.get('room_id')
        start_ts = pair.get('start_ts')
        pair_live = float(pair.get('live_start_time') or 0.0)
        if not start_ts:
            continue
        start_f = float(start_ts)
        sessions: List[Dict[str, Any]] = []
        if room_id:
            rid = int(room_id)
            if rid not in cache and app is not None and hasattr(app, 'get_history_sessions'):
                with suppress(Exception):
                    res = app.get_history_sessions(room_id=rid, limit=40, offset=0)
                    cache[rid] = list(res.get('items') or [])
            sessions = cache.get(rid) or []

        matched: List[Dict[str, Any]] = []
        if pair_live > 0.0:
            for s in sessions:
                s_live = float(s.get('live_start_time') or 0.0)
                if s_live > 0.0 and abs(s_live - pair_live) <= 60.0:
                    matched.append(s)

        if not matched:
            # Match closest history session to the broadcast start (tight 300s window to avoid crossing restarts)
            anchor = pair_live if pair_live > 0.0 else start_f
            best: Optional[Dict[str, Any]] = None
            best_diff = 301.0
            for s in sessions:
                s_started = float(s.get('started_at') or 0.0)
                s_live = float(s.get('live_start_time') or 0.0)
                candidates = [t for t in (s_started, s_live) if t > 0.0]
                if not candidates:
                    continue
                diff = min(abs(anchor - t) for t in candidates)
                if diff <= 300.0 and diff < best_diff:
                    best_diff = diff
                    best = s
            if best is not None:
                matched.append(best)

        left_cnt = len(pair.get('left_paths') or [])
        right_cnt = len(pair.get('right_paths') or [])

        if not matched:
            if pair_live > 0.0:
                pair['reference_broadcast'] = {
                    'start_ts': pair_live,
                    'end_ts': None,
                    'duration_sec': None,
                    'start_source': 'official',
                    'status': '',
                    'end_reason': 'unknown',
                    'had_recorder_stop': False,
                    'has_midstream_break': left_cnt > 1 or right_cnt > 1,
                    'title': '',
                }
            continue

        matched.sort(key=lambda s: float(s.get('started_at') or 0.0))
        first_s = matched[0]
        last_s = matched[-1]

        s_started = float(first_s.get('started_at') or 0.0)
        s_live = max(
            pair_live,
            *(float(s.get('live_start_time') or 0.0) for s in matched),
        )
        use_official = s_live > 0.0 and (s_started <= 0.0 or abs(s_live - s_started) <= 43200.0)
        ref_start = s_live if use_official else s_started

        raw_end = last_s.get('ended_at')
        ref_end = float(raw_end) if raw_end is not None else None
        ref_dur = (
            round(max(0.0, ref_end - ref_start), 1)
            if (ref_end is not None and ref_end >= ref_start)
            else None
        )
        end_reason = _classify_end_reason(last_s)
        had_recorder_stop = any(
            _classify_end_reason(s) in ('recorder_stopped', 'recorder_interrupted')
            for s in matched
        )
        any_reconn = any(
            int(s.get('reconnect_count') or 0) > 0
            or int(s.get('lost_segments') or 0) > 0
            or int(s.get('stall_restart_count') or 0) > 0
            for s in matched
        )
        has_midstream_break = left_cnt > 1 or right_cnt > 1 or any_reconn or had_recorder_stop
        title = str(last_s.get('title') or first_s.get('title') or '').strip()

        pair['reference_broadcast'] = {
            'start_ts': ref_start,
            'end_ts': ref_end,
            'duration_sec': ref_dur,
            'start_source': 'official' if use_official else 'recorded',
            'status': str(last_s.get('status') or ''),
            'end_reason': end_reason,
            'had_recorder_stop': had_recorder_stop,
            'has_midstream_break': has_midstream_break,
            'title': title,
        }


def _resolve_default_blrec_dir() -> str:
    raw = getattr(app, '_out_dir', '') or ''
    if raw:
        return os.path.abspath(os.path.expanduser(raw))
    return os.path.abspath('.')


def _resolve_configured_mpv_path() -> str:
    settings = getattr(app, '_settings', None)
    if settings is None:
        mgr = getattr(app, '_settings_manager', None)
        settings = getattr(mgr, '_settings', None) or getattr(mgr, 'settings', None)
    raw = getattr(getattr(settings, 'output', None), 'mpv_path', '') or ''
    return str(raw).strip().strip('"').strip("'")


@router.get('/defaults')
async def get_inspector_defaults() -> Dict[str, Any]:
    configured = _resolve_configured_mpv_path()
    resolved = find_mpv_binary(preferred_path=configured) or ''
    env_path = (os.environ.get('BLREC_MPV_PATH') or '').strip().strip('"').strip("'")
    if configured and resolved == configured:
        mpv_source = 'setting'
    elif env_path and resolved == env_path:
        mpv_source = 'env'
    elif resolved:
        mpv_source = 'path'
    else:
        mpv_source = 'none'
    return {
        'blrec_dir': _resolve_default_blrec_dir(),
        'mpv_path': configured,
        'mpv_resolved': resolved,
        'mpv_source': mpv_source,
    }


@router.post('/scan-pairs')
async def scan_pairs(req: ScanPairsRequest) -> Dict[str, Any]:
    right_dir = (req.right_dir or '').strip() or _resolve_default_blrec_dir()
    loop = asyncio.get_running_loop()
    history_by_room = _load_history_sessions_by_room()
    try:
        res = await loop.run_in_executor(
            None,
            lambda: pair_recording_folders(
                req.left_dir,
                right_dir,
                max_start_diff_sec=req.max_start_diff_sec,
                limit=req.limit,
                history_sessions_by_room=history_by_room,
            ),
        )
        with suppress(Exception):
            _attach_reference_broadcasts(res.get('pairs') or [], history_by_room)
        return res
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f'掃描配對失敗：{exc}')


@router.post('/compare')
async def compare_files(req: CompareRequest) -> Dict[str, Any]:
    loop = asyncio.get_running_loop()
    try:
        result = await loop.run_in_executor(
            None,
            lambda: compare_recordings(
                req.left_paths,
                req.right_paths,
                left_label=req.left_label,
                right_label=req.right_label,
                deep_verify=req.deep_verify,
            ),
        )
        return result.to_dict()
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f'驗片比對失敗：{exc}')


@router.post('/recycle')
async def recycle_files(req: RecycleRequest) -> Dict[str, Any]:
    loop = asyncio.get_running_loop()
    try:
        return await loop.run_in_executor(
            None,
            lambda: move_files_to_recycle_bin(
                req.paths,
                include_sidecars=req.include_sidecars,
            ),
        )
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f'移至資源回收桶失敗：{exc}')


@router.post('/mpv-preview')
async def mpv_preview(req: MpvPreviewRequest) -> Dict[str, Any]:
    loop = asyncio.get_running_loop()
    try:
        return await loop.run_in_executor(
            None,
            lambda: launch_mpv_preview(
                req.path,
                anomalies=req.anomalies,
                start_sec=req.start_sec,
                duration_sec=req.duration_sec,
                mpv_path=_resolve_configured_mpv_path(),
            ),
        )
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f'啟動 MPV 失敗：{exc}')
