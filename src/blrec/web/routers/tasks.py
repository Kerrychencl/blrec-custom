from itertools import islice
from typing import Any, Awaitable, Callable, Dict, List, Optional

import attr
from fastapi import APIRouter, BackgroundTasks, Body, Depends, HTTPException, status
from pydantic import BaseModel, PositiveInt, ValidationError, conint

from ...application import Application
from ...exception import ForbiddenError, NotFoundError
from ...utils.ffprobe import StreamProfile
from ..dependencies import TaskDataFilter, task_data_filter
from ..responses import (
    accepted_responses,
    confict_responses,
    created_responses,
    forbidden_responses,
    not_found_responses,
)
from ..schemas import ResponseMessage

app: Application = None  # type: ignore  # bypass flake8 F821
router = APIRouter(prefix='/api/v1/tasks', tags=['tasks'])


class TaskCustomOptionsPatch(BaseModel):
    out_dir: Optional[str] = None
    remux_to_mp4: Optional[bool] = None


class SkipCurrentLiveRequest(BaseModel):
    delete_files: bool = True
    auto_resume_on_title_change: bool = True


async def _run_maybe_bg(
    background_tasks: BackgroundTasks,
    background: bool,
    fn: Callable[..., Awaitable[None]],
    bg_msg: str,
    done_msg: str,
    *args: Any,
) -> ResponseMessage:
    if background:
        background_tasks.add_task(fn, *args)
        return ResponseMessage(message=bg_msg)
    await fn(*args)
    return ResponseMessage(message=done_msg)


@router.get('/data')
async def get_task_data(
    page: PositiveInt = 1,
    size: conint(ge=10, le=100) = 100,  # type: ignore
    filter: TaskDataFilter = Depends(task_data_filter),
) -> List[Dict[str, Any]]:
    start = (page - 1) * size
    return [attr.asdict(d) for d in islice(filter(app.get_all_task_data()), start, start + size)]


@router.get('/postprocess/queue')
async def get_postprocess_queue(
    room_id: Optional[int] = None,
    status: Optional[str] = None,
) -> List[Dict[str, Any]]:
    return app.get_postprocess_queue(room_id=room_id, status=status)


@router.get('/postprocess/failed')
async def get_failed_postprocess_tasks(
    room_id: Optional[int] = None,
) -> List[Dict[str, Any]]:
    return app.get_failed_postprocess_tasks(room_id=room_id)


@router.post(
    '/postprocess/failed/retry',
    response_model=ResponseMessage,
)
async def retry_all_failed_postprocess_tasks(
    room_id: Optional[int] = None,
) -> ResponseMessage:
    result = app.retry_all_failed_postprocess_tasks(room_id=room_id)
    requeued_count = len(result['requeued'])
    skipped_count = len(result['skipped'])
    return ResponseMessage(
        message=f'Requeued {requeued_count} failed postprocess task(s) (skipped {skipped_count})',
        data=result,
    )


@router.post(
    '/postprocess/failed/{item_id}/retry',
    response_model=ResponseMessage,
    responses={**not_found_responses, **forbidden_responses},
)
async def retry_postprocess_task(item_id: str) -> ResponseMessage:
    item = app.retry_postprocess_task(item_id)
    return ResponseMessage(
        message='Postprocess task has been re-queued for retry',
        data=item,
    )


@router.get('/{room_id}/data', responses={**not_found_responses})
async def get_one_task_data(room_id: int) -> Dict[str, Any]:
    return attr.asdict(app.get_task_data(room_id))


@router.get('/{room_id}/param', responses={**not_found_responses})
async def get_task_param(room_id: int) -> Dict[str, Any]:
    return attr.asdict(app.get_task_param(room_id))


@router.get('/{room_id}/options', responses={**not_found_responses})
async def get_task_custom_options(room_id: int) -> Dict[str, Any]:
    return app.get_task_custom_options(room_id)


@router.patch('/{room_id}/options', responses={**not_found_responses})
async def patch_task_custom_options(
    room_id: int, payload: TaskCustomOptionsPatch
) -> Dict[str, Any]:
    kwargs: Dict[str, Any] = {}
    if 'out_dir' in payload.__fields_set__:
        kwargs['out_dir'] = payload.out_dir
    if 'remux_to_mp4' in payload.__fields_set__:
        kwargs['remux_to_mp4'] = payload.remux_to_mp4
    try:
        return await app.change_task_custom_options(room_id, **kwargs)
    except (ValueError, ValidationError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))


@router.post(
    '/{room_id}/skip-current-live',
    response_model=ResponseMessage,
    responses={**not_found_responses},
)
async def skip_current_live(
    room_id: int,
    payload: Optional[SkipCurrentLiveRequest] = Body(default=None),
) -> ResponseMessage:
    delete_files = True if payload is None else payload.delete_files
    auto_resume_on_title_change = True if payload is None else payload.auto_resume_on_title_change
    try:
        data = await app.skip_current_live(
            room_id,
            delete_files=delete_files,
            auto_resume_on_title_change=auto_resume_on_title_change,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return ResponseMessage(message='已跳過本場直播並停止錄製', data=data)


@router.delete(
    '/{room_id}/skip-current-live',
    response_model=ResponseMessage,
    responses={**not_found_responses},
)
async def cancel_skip_current_live(room_id: int) -> ResponseMessage:
    data = await app.cancel_skip_current_live(room_id)
    return ResponseMessage(message='已取消本場跳過', data=data)


@router.get('/{room_id}/metadata', responses={**not_found_responses})
async def get_task_metadata(room_id: int) -> Dict[str, Any]:
    metadata = app.get_task_metadata(room_id)
    return attr.asdict(metadata) if metadata else {}


@router.get('/{room_id}/profile', responses={**not_found_responses})
async def get_task_stream_profile(room_id: int) -> StreamProfile:
    return app.get_task_stream_profile(room_id)


@router.get('/{room_id}/videos', responses={**not_found_responses})
async def get_task_video_file_details(room_id: int) -> List[Dict[str, Any]]:
    return [attr.asdict(d) for d in app.get_task_video_file_details(room_id)]


@router.get('/{room_id}/danmakus', responses={**not_found_responses})
async def get_task_danmaku_file_details(room_id: int) -> List[Dict[str, Any]]:
    return [attr.asdict(d) for d in app.get_task_danmaku_file_details(room_id)]


@router.post('/info', response_model=ResponseMessage, responses={**not_found_responses})
async def update_all_task_infos() -> ResponseMessage:
    await app.update_all_task_infos()
    return ResponseMessage(message='All task infos have been updated')


@router.post('/{room_id}/info', response_model=ResponseMessage, responses={**not_found_responses})
async def update_task_info(room_id: int) -> ResponseMessage:
    await app.update_task_info(room_id)
    return ResponseMessage(message='The task info has been updated')


@router.get('/{room_id}/cut', response_model=ResponseMessage, responses={**not_found_responses})
async def can_cut_stream(room_id: int) -> ResponseMessage:
    ok = app.can_cut_stream(room_id)
    msg = 'The stream can been cut' if ok else 'The stream cannot been cut'
    return ResponseMessage(message=msg, data={'result': ok})


@router.post(
    '/{room_id}/cut',
    response_model=ResponseMessage,
    status_code=status.HTTP_202_ACCEPTED,
    responses={**not_found_responses, **forbidden_responses},
)
async def cut_stream(room_id: int) -> ResponseMessage:
    if not app.cut_stream(room_id):
        raise ForbiddenError('The stream cannot been cut')
    return ResponseMessage(message='The stream cutting have been triggered')


@router.post('/start', response_model=ResponseMessage, responses={**not_found_responses})
async def start_all_tasks() -> ResponseMessage:
    await app.start_all_tasks()
    return ResponseMessage(message='All tasks have been started')


@router.post('/{room_id}/start', response_model=ResponseMessage, responses={**not_found_responses})
async def start_task(room_id: int) -> ResponseMessage:
    await app.start_task(room_id)
    return ResponseMessage(message='The task has been started')


@router.post(
    '/stop',
    response_model=ResponseMessage,
    status_code=status.HTTP_202_ACCEPTED,
    responses={**accepted_responses},
)
async def stop_all_tasks(
    background_tasks: BackgroundTasks, force: bool = Body(False), background: bool = Body(False)
) -> ResponseMessage:
    return await _run_maybe_bg(
        background_tasks, background, app.stop_all_tasks,
        'Stopping all tasks on the background', 'All tasks have been stopped', force,
    )


@router.post(
    '/{room_id}/stop',
    response_model=ResponseMessage,
    status_code=status.HTTP_202_ACCEPTED,
    responses={**not_found_responses, **accepted_responses},
)
async def stop_task(
    background_tasks: BackgroundTasks, room_id: int, force: bool = Body(False), background: bool = Body(False)
) -> ResponseMessage:
    if not app.has_task(room_id):
        raise NotFoundError(f'No task for the room {room_id}')
    return await _run_maybe_bg(
        background_tasks, background, app.stop_task,
        'Stopping the task on the background', 'The task has been stopped', room_id, force,
    )


@router.post('/recorder/enable', response_model=ResponseMessage)
async def enable_all_task_recorders() -> ResponseMessage:
    await app.enable_all_task_recorders()
    return ResponseMessage(message='All task recorders have been enabled')


@router.post('/{room_id}/recorder/enable', response_model=ResponseMessage, responses={**not_found_responses})
async def enable_task_recorder(room_id: int) -> ResponseMessage:
    await app.enable_task_recorder(room_id)
    return ResponseMessage(message='The task recorder has been enabled')


@router.post(
    '/recorder/disable',
    response_model=ResponseMessage,
    status_code=status.HTTP_202_ACCEPTED,
    responses={**accepted_responses},
)
async def disable_all_task_recorders(
    background_tasks: BackgroundTasks, force: bool = Body(False), background: bool = Body(False)
) -> ResponseMessage:
    return await _run_maybe_bg(
        background_tasks, background, app.disable_all_task_recorders,
        'Disabling all task recorders on the background', 'All task recorders have been disabled', force,
    )


@router.post(
    '/{room_id}/recorder/disable',
    response_model=ResponseMessage,
    status_code=status.HTTP_202_ACCEPTED,
    responses={**not_found_responses, **accepted_responses},
)
async def disable_task_recorder(
    background_tasks: BackgroundTasks, room_id: int, force: bool = Body(False), background: bool = Body(False)
) -> ResponseMessage:
    if not app.has_task(room_id):
        raise NotFoundError(f'No task for the room {room_id}')
    return await _run_maybe_bg(
        background_tasks, background, app.disable_task_recorder,
        'Disabling the task recorder on the background', 'The task recorder has been disabled', room_id, force,
    )


@router.post(
    '/{room_id}',
    response_model=ResponseMessage,
    status_code=status.HTTP_201_CREATED,
    responses={**created_responses, **confict_responses, **forbidden_responses},
)
async def add_task(room_id: int) -> ResponseMessage:
    real_room_id = await app.add_task(room_id)
    return ResponseMessage(message='Successfully Added Task', data={'room_id': real_room_id})


@router.delete('', response_model=ResponseMessage)
async def remove_all_tasks() -> ResponseMessage:
    await app.remove_all_tasks()
    return ResponseMessage(message='All tasks have been removed')


@router.delete('/{room_id}', response_model=ResponseMessage, responses={**not_found_responses})
async def remove_task(room_id: int) -> ResponseMessage:
    await app.remove_task(room_id)
    return ResponseMessage(message='The task has been removed')
