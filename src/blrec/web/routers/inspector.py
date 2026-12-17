from __future__ import annotations

import asyncio
import os
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ...application import Application
from ...inspector import (
    compare_recordings,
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
        return await loop.run_in_executor(
            None,
            lambda: pair_recording_folders(
                req.left_dir,
                right_dir,
                max_start_diff_sec=req.max_start_diff_sec,
                limit=req.limit,
            ),
        )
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
