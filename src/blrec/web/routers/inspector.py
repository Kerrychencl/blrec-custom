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


def _attach_reference_broadcasts(pairs: List[Dict[str, Any]]) -> None:
    """Attach optional start/end broadcast duration from local history (purely informational)."""
    if app is None or not hasattr(app, 'get_history_sessions'):
        return
    cache: Dict[int, List[Dict[str, Any]]] = {}
    for pair in pairs:
        room_id = pair.get('room_id')
        start_ts = pair.get('start_ts')
        if not room_id or not start_ts:
            continue
        rid = int(room_id)
        if rid not in cache:
            sessions: List[Dict[str, Any]] = []
            with suppress(Exception):
                res = app.get_history_sessions(room_id=rid, limit=40, offset=0)
                sessions = list(res.get('items') or [])
            cache[rid] = sessions

        best: Optional[Dict[str, Any]] = None
        best_diff = 1801.0
        for s in cache[rid]:
            s_started = float(s.get('started_at') or 0.0)
            s_live = float(s.get('live_start_time') or 0.0)
            candidates = [t for t in (s_started, s_live) if t > 0.0]
            if not candidates:
                continue
            diff = min(abs(float(start_ts) - t) for t in candidates)
            if diff <= 1800.0 and diff < best_diff:
                best_diff = diff
                best = s

        if best is None:
            continue
        s_started = float(best.get('started_at') or 0.0)
        s_live = float(best.get('live_start_time') or 0.0)
        use_official = s_live > 0.0 and abs(s_live - s_started) <= 43200.0
        ref_start = s_live if use_official else s_started
        raw_end = best.get('ended_at')
        ref_end = float(raw_end) if raw_end is not None else None
        ref_dur = (
            round(max(0.0, ref_end - ref_start), 1)
            if (ref_end is not None and ref_end >= ref_start)
            else None
        )
        pair['reference_broadcast'] = {
            'start_ts': ref_start,
            'end_ts': ref_end,
            'duration_sec': ref_dur,
            'start_source': 'official' if use_official else 'recorded',
            'status': str(best.get('status') or ''),
        }


def _resolve_default_blrec_dir() -> str:
    raw = getattr(app, '_out_dir', '') or ''
    if raw:
        return os.path.abspath(os.path.expanduser(raw))
    return os.path.abspath('.')


@router.get('/defaults')
async def get_inspector_defaults() -> Dict[str, Any]:
    return {
        'blrec_dir': _resolve_default_blrec_dir(),
    }


@router.post('/scan-pairs')
async def scan_pairs(req: ScanPairsRequest) -> Dict[str, Any]:
    right_dir = (req.right_dir or '').strip() or _resolve_default_blrec_dir()
    loop = asyncio.get_running_loop()
    try:
        res = await loop.run_in_executor(
            None,
            lambda: pair_recording_folders(
                req.left_dir,
                right_dir,
                max_start_diff_sec=req.max_start_diff_sec,
                limit=req.limit,
            ),
        )
        with suppress(Exception):
            _attach_reference_broadcasts(res.get('pairs') or [])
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
    except RuntimeError as exc:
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
            ),
        )
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f'啟動 MPV 失敗：{exc}')
