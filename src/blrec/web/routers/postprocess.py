from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any, Dict, List

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel

from ...exception import ExistsError
from ...postprocess import scan_mergeable_files, scan_remuxable_files

if TYPE_CHECKING:
    from ...application import Application

app: Application = None  # type: ignore  # bypass flake8 F821
router = APIRouter(prefix='/api/v1/postprocess', tags=['postprocess'])


class ManualRemuxRequest(BaseModel):
    source_path: str
    output_dir: str = ''
    delete_source: bool = False
    overwrite: bool = False


@router.get('/remux/scan')
async def scan_remux_files(
    dir: str = Query(..., min_length=1),
    recursive: bool = Query(False),
    limit: int = Query(200, ge=1, le=500),
) -> Dict[str, Any]:
    loop = asyncio.get_running_loop()
    try:
        return await loop.run_in_executor(
            None,
            lambda: scan_remuxable_files(dir, recursive=recursive, limit=limit),
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f'掃描資料夾失敗：{exc}',
        )


@router.post('/remux', status_code=status.HTTP_202_ACCEPTED)
async def create_manual_remux_job(req: ManualRemuxRequest) -> Dict[str, Any]:
    try:
        return app.enqueue_manual_remux(
            req.source_path,
            output_dir=req.output_dir,
            delete_source=req.delete_source,
            overwrite=req.overwrite,
        )
    except ExistsError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f'建立手動轉封裝任務失敗：{exc}',
        )


@router.get('/remux/jobs')
async def list_manual_remux_jobs() -> Dict[str, Any]:
    return {'items': app.get_manual_remux_jobs()}


class ManualMergeProbeRequest(BaseModel):
    source_paths: List[str]
    output_dir: str = ''
    output_name: str = ''


class ManualMergeRequest(BaseModel):
    source_paths: List[str]
    output_dir: str = ''
    output_name: str = ''
    merge_danmaku: bool = True
    overwrite: bool = False


@router.get('/merge/scan')
async def scan_merge_files(
    dir: str = Query(..., min_length=1),
    recursive: bool = Query(False),
    limit: int = Query(200, ge=1, le=500),
) -> Dict[str, Any]:
    loop = asyncio.get_running_loop()
    try:
        return await loop.run_in_executor(
            None,
            lambda: scan_mergeable_files(dir, recursive=recursive, limit=limit),
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f'掃描資料夾失敗：{exc}',
        )


@router.post('/merge/probe')
async def probe_manual_merge_plan(req: ManualMergeProbeRequest) -> Dict[str, Any]:
    loop = asyncio.get_running_loop()
    try:
        return await loop.run_in_executor(
            None,
            lambda: app.probe_manual_merge(
                req.source_paths,
                output_dir=req.output_dir,
                output_name=req.output_name,
            ),
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f'合併預檢失敗：{exc}',
        )


@router.post('/merge', status_code=status.HTTP_202_ACCEPTED)
async def create_manual_merge_job(req: ManualMergeRequest) -> Dict[str, Any]:
    loop = asyncio.get_running_loop()
    try:
        return await loop.run_in_executor(
            None,
            lambda: app.enqueue_manual_merge(
                req.source_paths,
                output_dir=req.output_dir,
                output_name=req.output_name,
                merge_danmaku=req.merge_danmaku,
                overwrite=req.overwrite,
            ),
        )
    except ExistsError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc))
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f'建立手動合併任務失敗：{exc}',
        )


@router.get('/merge/jobs')
async def list_manual_merge_jobs() -> Dict[str, Any]:
    return {'items': app.get_manual_merge_jobs()}
