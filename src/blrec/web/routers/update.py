import asyncio
from typing import Any, Dict, Literal, Optional

from fastapi import APIRouter, HTTPException, status
from loguru import logger
from pydantic import BaseModel, ValidationError

from ... import __prog__
from ...application import Application
from ...setting.models import SettingsIn, UpdateSettings
from ...update.helpers import get_github_latest_version_string, get_latest_version_string
from ...update.manager import (
    UpdateBusyError,
    UpdateError,
    UpdateInProgressError,
    UpdateManager,
    UpdateNotAllowedError,
)
from ...utils.string import camel_case

app: Application = None  # type: ignore  # bypass flake8 F821

router = APIRouter(prefix='/api/v1/update', tags=['update'])


class ApplyUpdateRequest(BaseModel):
    mode: Literal['now', 'on_idle'] = 'on_idle'

    class Config:
        extra = 'forbid'


class UpdateSettingsPatch(BaseModel):
    auto_check: Optional[bool] = None
    check_interval_hours: Optional[int] = None
    auto_update_on_idle: Optional[bool] = None

    class Config:
        allow_population_by_field_name = True
        extra = 'forbid'

        @classmethod
        def alias_generator(cls, string: str) -> str:
            return camel_case(string)


def _require_update_manager() -> UpdateManager:
    manager = getattr(app, '_update_manager', None)
    if manager is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail='Update manager is not initialized',
        )
    return manager


@router.get('/version/latest')
async def get_latest_version() -> str:
    manager = getattr(app, '_update_manager', None)
    try:
        if manager is not None:
            if manager.latest_version:
                return manager.latest_version
            info = await manager.check_for_updates()
            return str(info.get('latest_version') or '')
        return await get_github_latest_version_string() or await get_latest_version_string(__prog__) or ''
    except asyncio.TimeoutError:
        logger.warning('Timeout error occurred while getting the latest version string')
        return ''
    except Exception as exc:
        logger.warning(f'Error occurred while getting the latest version string: {exc}')
        return ''


@router.get('/status')
async def get_update_status() -> Dict[str, Any]:
    return _require_update_manager().get_status()


@router.post('/check')
async def check_for_updates() -> Dict[str, Any]:
    return await _require_update_manager().check_for_updates()


@router.post('/apply')
async def apply_update(payload: ApplyUpdateRequest) -> Dict[str, Any]:
    manager = _require_update_manager()
    try:
        return await manager.apply_update(mode=payload.mode)
    except UpdateBusyError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except UpdateInProgressError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except (UpdateNotAllowedError, UpdateError, RuntimeError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post('/cancel')
async def cancel_scheduled_update() -> Dict[str, Any]:
    manager = _require_update_manager()
    try:
        return await manager.cancel_scheduled_update()
    except UpdateInProgressError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc


@router.patch('/settings')
async def patch_update_settings(payload: UpdateSettingsPatch) -> Dict[str, Any]:
    manager = _require_update_manager()
    raw = {k: v for k, v in payload.dict(exclude_unset=True).items() if v is not None}
    if raw:
        current = manager.get_status().get('settings') or {}
        merged = {
            'auto_check': current.get('auto_check', True),
            'check_interval_hours': current.get('check_interval_hours', 6),
            'auto_update_on_idle': current.get('auto_update_on_idle', False),
            **raw,
        }
        try:
            update_settings = UpdateSettings(**merged)
        except ValidationError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc
        await app.change_settings(SettingsIn(update=update_settings))
    return manager.get_status()
