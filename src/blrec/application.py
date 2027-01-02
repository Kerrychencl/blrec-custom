import asyncio
import os
from contextlib import suppress
from typing import Any, Awaitable, Callable, Dict, Iterator, List, Optional, Set

import attr
import psutil
from loguru import logger

from . import __prog__, __version__
from .bili.cookie_monitor import CookieMonitor
from .bili.helpers import ensure_room_id
from .core.typing import MetaData
from .disk_space import SpaceMonitor, SpaceReclaimer
from .event.event_submitters import SpaceEventSubmitter
from .exception import ExceptionHandler, ExistsError, ForbiddenError, NotFoundError, exception_callback
from .flv.operators import StreamProfile
from .history import HistoryService, HistoryStore
from .memory_monitor import MemoryMonitor
from .postprocess import (
    ManualMergeManager,
    ManualRemuxManager,
    PostprocessQueueStore,
    PostprocessTaskStatus,
)
from .notification import (
    BarkNotifier,
    EmailNotifier,
    PushdeerNotifier,
    PushplusNotifier,
    ServerchanNotifier,
    TelegramNotifier,
)
from .setting import Settings, SettingsIn, SettingsManager, SettingsOut, TaskOptions
from .setting.typing import KeySetOfSettings
from .task import DanmakuFileDetail, RecordTaskManager, TaskData, TaskParam, VideoFileDetail
from .update.manager import UpdateManager
from .webhook import WebHookEmitter

_NOTIFIER_SPECS = (
    ('_email_notifier', EmailNotifier, 'apply_email_notification_settings'),
    ('_serverchan_notifier', ServerchanNotifier, 'apply_serverchan_notification_settings'),
    ('_pushdeer_notifier', PushdeerNotifier, 'apply_pushdeer_notification_settings'),
    ('_pushplus_notifier', PushplusNotifier, 'apply_pushplus_notification_settings'),
    ('_telegram_notifier', TelegramNotifier, 'apply_telegram_notification_settings'),
    ('_bark_notifier', BarkNotifier, 'apply_bark_notification_settings'),
)


@attr.s(auto_attribs=True, slots=True, frozen=True)
class AppInfo:
    name: str
    version: str
    pid: int
    ppid: int
    create_time: float
    cwd: str
    exe: str
    cmdline: List[str]


@attr.s(auto_attribs=True, slots=True, frozen=True)
class AppStatus:
    cpu_percent: float
    memory_percent: float
    num_threads: int


class Application:
    def __init__(self, settings: Settings) -> None:
        self._out_dir = settings.output.out_dir
        self._settings_manager = SettingsManager(self, settings)
        self._task_manager = RecordTaskManager(self._settings_manager)
        self._manual_remux_manager = ManualRemuxManager(
            history_store_provider=lambda: getattr(self, '_history_store', None),
            active_recording_paths_provider=self._collect_active_recording_paths,
        )
        self._manual_merge_manager = ManualMergeManager(
            active_recording_paths_provider=self._collect_active_recording_paths,
        )
        self._exiting: bool = False
        self._process = psutil.Process(os.getpid())
        self._process.cpu_percent()

    def _collect_active_recording_paths(self) -> List[str]:
        paths: List[str] = []
        tasks_map = getattr(self._task_manager, '_tasks', None)
        if not isinstance(tasks_map, dict):
            return paths
        for task in list(tasks_map.values()):
            recorder = getattr(task, '_recorder', None)
            if recorder is not None:
                get_rec_files = getattr(recorder, 'get_recording_files', None)
                if callable(get_rec_files):
                    with suppress(Exception):
                        for p in get_rec_files():
                            if p:
                                paths.append(p)
                stream_rec = getattr(recorder, '_stream_recorder', None)
                rec_path = getattr(stream_rec, 'recording_path', None) if stream_rec is not None else None
                if rec_path:
                    paths.append(rec_path)
                recorder_rec_path = getattr(recorder, 'recording_path', None)
                if recorder_rec_path:
                    paths.append(recorder_rec_path)
            task_rec_path = getattr(task, 'recording_path', None)
            if task_rec_path:
                paths.append(task_rec_path)
        return paths

    @property
    def info(self) -> AppInfo:
        p = self._process
        with p.oneshot():
            return AppInfo(
                name=__prog__, version=__version__, pid=p.pid, ppid=p.ppid(),
                create_time=p.create_time(), cwd=p.cwd(), exe=p.exe(), cmdline=p.cmdline(),
            )

    @property
    def status(self) -> AppStatus:
        p = self._process
        with p.oneshot():
            return AppStatus(
                cpu_percent=p.cpu_percent(), memory_percent=p.memory_percent(), num_threads=p.num_threads()
            )

    def get_cookie_status(self) -> Dict[str, Any]:
        monitor = getattr(self, '_cookie_monitor', None)
        if monitor is not None:
            return monitor.get_status()
        return {
            'has_cookie': False,
            'expiry_ts': None,
            'expiry_at': None,
            'remaining_days': None,
            'login_status': 'unknown',
            'last_checked_at': None,
        }

    def run(self) -> None:
        asyncio.run(self._run())

    async def _run(self) -> None:
        self._loop = asyncio.get_running_loop()
        await self.launch()
        try:
            self._interrupt_event = asyncio.Event()
            await self._interrupt_event.wait()
        finally:
            await self.exit()

    async def launch(self) -> None:
        self._exiting = False
        self._settings_manager.apply_logging_settings()
        logger.info('Launching Application...')
        self._setup()
        logger.debug(f'Default umask {os.umask(0o000)}')
        logger.info(f'Launched Application v{__version__}')
        space_gb = self._space_monitor.space_threshold / (1024**3)
        tg_space = bool(self._telegram_notifier.enabled and self._telegram_notifier.notify_space)
        mem_cfg = self._memory_monitor.config
        logger.info(
            'Runtime config: '
            f"hevc_rooms={os.environ.get('BLREC_HEVC_ROOMS', '') or 'none'}, "
            f"hls_hedge_ms={os.environ.get('BLREC_HLS_HEDGE_MS', '500')}, "
            f"multi_cdn={os.environ.get('BLREC_MULTI_CDN', '1')}, "
            f"cover_16_9={os.environ.get('BLREC_COVER_16_9_MODE', 'blur')}, "
            f"ipv4={os.environ.get('BLREC_IPV4', '0')}, "
            f'space_threshold={space_gb:.0f}GB, '
            f'tg_space_notify={tg_space}, '
            'cookie_monitor=on, '
            f"memory_monitor={'on' if mem_cfg.enabled else 'off'}, "
            f"memory_auto_restart={'on' if mem_cfg.auto_restart else 'off'}"
        )
        self._cookie_monitor.start()
        self._memory_monitor.start()
        self._update_manager.start()
        self._history_service.start()
        self._loading_task = asyncio.create_task(self._task_manager.load_all_tasks())
        self._loading_task.add_done_callback(exception_callback)
        self._loading_task.add_done_callback(lambda _: delattr(self, '_loading_task'))

    async def exit(self) -> None:
        logger.info('Exiting Application...')
        await self._exit()
        logger.info('Exited Application')

    async def abort(self) -> None:
        logger.info('Aborting Application...')
        await self._exit(force=True)
        logger.info('Aborted Application')

    async def _exit(self, force: bool = False) -> None:
        if self._exiting:
            return
        self._exiting = True
        try:
            if hasattr(self, '_update_manager'):
                await self._update_manager.stop()
                del self._update_manager
            if hasattr(self, '_memory_monitor'):
                await self._memory_monitor.stop()
                del self._memory_monitor
            if hasattr(self, '_cookie_monitor'):
                await self._cookie_monitor.stop()
                del self._cookie_monitor
            if hasattr(self, '_loading_task'):
                self._loading_task.cancel()
                with suppress(asyncio.CancelledError):
                    await self._loading_task
            await self._task_manager.stop_all_tasks(force=force)
            await self._task_manager.destroy_all_tasks()
            if hasattr(self, '_history_service'):
                if hasattr(self, '_postprocess_queue_store'):
                    self._postprocess_queue_store.remove_listener(
                        self._history_service.on_postprocess_item_updated
                    )
                await self._history_service.stop()
                del self._history_service
            self._destroy()
        finally:
            self._exiting = False

    async def restart(self) -> None:
        logger.info('Restarting Application...')
        await self.exit()
        await self.launch()
        logger.info('Restarted Application')

    def has_task(self, room_id: int) -> bool:
        return self._task_manager.has_task(room_id)

    async def add_task(self, room_id: int) -> int:
        room_id = await ensure_room_id(room_id)
        if self._task_manager.has_task(room_id):
            raise ExistsError(f'a task for the room {room_id} is already existed')
        settings = self._settings_manager.find_task_settings(room_id) or (
            await self._settings_manager.add_task_settings(room_id)
        )
        await self._task_manager.add_task(settings)
        return room_id

    async def _logged_op(
        self, doing: str, done: str, *steps: Callable[[], Awaitable[None]]
    ) -> None:
        logger.info(f'{doing}...')
        for step in steps:
            await step()
        logger.info(f'Successfully {done}')

    async def remove_task(self, room_id: int) -> None:
        await self._logged_op(
            f'Removing task {room_id}', f'removed task {room_id}',
            lambda: self._task_manager.remove_task(room_id),
            lambda: self._settings_manager.remove_task_settings(room_id),
        )

    async def remove_all_tasks(self) -> None:
        await self._logged_op(
            'Removing all tasks', 'removed all tasks',
            self._task_manager.remove_all_tasks,
            self._settings_manager.remove_all_task_settings,
        )

    async def start_task(self, room_id: int) -> None:
        await self._logged_op(
            f'Starting task {room_id}', f'started task {room_id}',
            lambda: self._task_manager.start_task(room_id),
            lambda: self._settings_manager.mark_task_enabled(room_id),
        )

    async def stop_task(self, room_id: int, force: bool = False) -> None:
        await self._logged_op(
            f'Stopping task {room_id}', f'stopped task {room_id}',
            lambda: self._task_manager.stop_task(room_id, force),
            lambda: self._settings_manager.mark_task_disabled(room_id),
        )

    async def start_all_tasks(self) -> None:
        await self._logged_op(
            'Starting all tasks', 'started all tasks',
            self._task_manager.start_all_tasks,
            self._settings_manager.mark_all_tasks_enabled,
        )

    async def stop_all_tasks(self, force: bool = False) -> None:
        await self._logged_op(
            'Stopping all tasks', 'stopped all tasks',
            lambda: self._task_manager.stop_all_tasks(force),
            self._settings_manager.mark_all_tasks_disabled,
        )

    async def enable_task_monitor(self, room_id: int) -> None:
        await self._logged_op(
            f'Enabling monitor for task {room_id}', f'enabled monitor for task {room_id}',
            lambda: self._task_manager.enable_task_monitor(room_id),
            lambda: self._settings_manager.mark_task_monitor_enabled(room_id),
        )

    async def disable_task_monitor(self, room_id: int) -> None:
        await self._logged_op(
            f'Disabling monitor for task {room_id}', f'disabled monitor for task {room_id}',
            lambda: self._task_manager.disable_task_monitor(room_id),
            lambda: self._settings_manager.mark_task_monitor_disabled(room_id),
        )

    async def enable_all_task_monitors(self) -> None:
        await self._logged_op(
            'Enabling monitors for all tasks', 'enabled monitors for all tasks',
            self._task_manager.enable_all_task_monitors,
            self._settings_manager.mark_all_task_monitors_enabled,
        )

    async def disable_all_task_monitors(self) -> None:
        await self._logged_op(
            'Disabling monitors for all tasks', 'disabled monitors for all tasks',
            self._task_manager.disable_all_task_monitors,
            self._settings_manager.mark_all_task_monitors_disabled,
        )

    async def enable_task_recorder(self, room_id: int) -> None:
        await self._logged_op(
            f'Enabling recorder for task {room_id}', f'enabled recorder for task {room_id}',
            lambda: self._task_manager.enable_task_recorder(room_id),
            lambda: self._settings_manager.mark_task_recorder_enabled(room_id),
        )

    async def disable_task_recorder(self, room_id: int, force: bool = False) -> None:
        await self._logged_op(
            f'Disabling recorder for task {room_id}', f'disabled recorder for task {room_id}',
            lambda: self._task_manager.disable_task_recorder(room_id, force),
            lambda: self._settings_manager.mark_task_recorder_disabled(room_id),
        )

    async def enable_all_task_recorders(self) -> None:
        await self._logged_op(
            'Enabling recorders for all tasks', 'enabled recorders for all tasks',
            self._task_manager.enable_all_task_recorders,
            self._settings_manager.mark_all_task_recorders_enabled,
        )

    async def disable_all_task_recorders(self, force: bool = False) -> None:
        await self._logged_op(
            'Disabling recorders for all tasks', 'disabled recorders for all tasks',
            lambda: self._task_manager.disable_all_task_recorders(force),
            self._settings_manager.mark_all_task_recorders_disabled,
        )

    def get_task_data(self, room_id: int) -> TaskData:
        return self._task_manager.get_task_data(room_id)

    def get_all_task_data(self) -> Iterator[TaskData]:
        yield from self._task_manager.get_all_task_data()

    def get_task_param(self, room_id: int) -> TaskParam:
        return self._task_manager.get_task_param(room_id)

    def get_task_metadata(self, room_id: int) -> Optional[MetaData]:
        return self._task_manager.get_task_metadata(room_id)

    def get_task_stream_profile(self, room_id: int) -> StreamProfile:
        return self._task_manager.get_task_stream_profile(room_id)

    def get_task_video_file_details(self, room_id: int) -> Iterator[VideoFileDetail]:
        yield from self._task_manager.get_task_video_file_details(room_id)

    def get_task_danmaku_file_details(self, room_id: int) -> Iterator[DanmakuFileDetail]:
        yield from self._task_manager.get_task_danmaku_file_details(room_id)

    def can_cut_stream(self, room_id: int) -> bool:
        return self._task_manager.can_cut_stream(room_id)

    def cut_stream(self, room_id: int) -> bool:
        return self._task_manager.cut_stream(room_id)

    async def skip_current_live(
        self,
        room_id: int,
        *,
        delete_files: bool = True,
        auto_resume_on_title_change: bool = True,
    ) -> Dict[str, Any]:
        result = await self._task_manager.skip_current_live(
            room_id,
            delete_files=delete_files,
            auto_resume_on_title_change=auto_resume_on_title_change,
        )
        service = getattr(self, '_history_service', None)
        if delete_files:
            video_files = result.get('video_files') or []
            queue_store = getattr(self, '_postprocess_queue_store', None)
            if queue_store is not None and video_files:
                with suppress(Exception):
                    queue_store.remove_by_source_paths(video_files)
            if service is not None:
                service.mark_session_danmaku_only(
                    room_id,
                    deleted_video_paths=video_files,
                    internal_danmaku_files=result.get('internal_danmaku_files') or [],
                )
        elif service is not None:
            service.mark_session_skipped_keep_files(
                room_id,
                internal_danmaku_files=result.get('internal_danmaku_files') or [],
            )
        return {
            'room_id': room_id,
            'skipping_current_live': bool(result.get('skipping_current_live', True)),
            'skipped_live_start_time': result.get('skipped_live_start_time'),
            'auto_resume_on_title_change': bool(
                result.get('auto_resume_on_title_change', auto_resume_on_title_change)
            ),
            'recorder_enabled': bool(result.get('recorder_enabled', False)),
            'delete_files': bool(delete_files),
            'kept_files': (not delete_files),
            'deleted_files': list(result.get('deleted_files') or []),
            'failed_deletes': list(result.get('failed_deletes') or []),
            'internal_danmaku_active': bool(result.get('internal_danmaku_active', False)),
        }

    async def cancel_skip_current_live(self, room_id: int) -> Dict[str, Any]:
        service = getattr(self, '_history_service', None)
        if service is not None:
            service.resume_skipped_session(room_id)
        result = await self._task_manager.cancel_skip_current_live(room_id)
        return {
            'room_id': room_id,
            'skipping_current_live': bool(result.get('skipping_current_live', False)),
            'skipped_live_start_time': result.get('skipped_live_start_time'),
            'recorder_enabled': bool(result.get('recorder_enabled', False)),
            'resumed_recording': bool(result.get('resumed_recording', False)),
        }

    async def update_task_info(self, room_id: int) -> None:
        await self._logged_op(
            f'Updating info for task {room_id}', f'updated info for task {room_id}',
            lambda: self._task_manager.update_task_info(room_id),
        )

    async def update_all_task_infos(self) -> None:
        await self._logged_op(
            'Updating info for all tasks', 'updated info for all tasks',
            self._task_manager.update_all_task_infos,
        )

    def get_settings(
        self, include: Optional[KeySetOfSettings] = None, exclude: Optional[KeySetOfSettings] = None
    ) -> SettingsOut:
        return self._settings_manager.get_settings(include, exclude)

    async def change_settings(self, settings: SettingsIn) -> SettingsOut:
        return await self._settings_manager.change_settings(settings)

    def get_task_options(self, room_id: int) -> TaskOptions:
        return self._settings_manager.get_task_options(room_id)

    async def change_task_options(self, room_id: int, options: TaskOptions) -> TaskOptions:
        return await self._settings_manager.change_task_options(room_id, options)

    def get_task_custom_options(self, room_id: int) -> Dict[str, Any]:
        return self._settings_manager.get_task_custom_options(room_id)

    async def change_task_custom_options(
        self, room_id: int, **kwargs: Any
    ) -> Dict[str, Any]:
        return await self._settings_manager.change_task_custom_options(room_id, **kwargs)

    def enqueue_manual_remux(
        self,
        source_path: str,
        *,
        output_dir: str = '',
        delete_source: bool = False,
        overwrite: bool = False,
    ) -> Dict[str, Any]:
        return self._manual_remux_manager.enqueue(
            source_path,
            output_dir=output_dir,
            delete_source=delete_source,
            overwrite=overwrite,
        )

    def get_manual_remux_jobs(self) -> List[Dict[str, Any]]:
        return self._manual_remux_manager.list_jobs()

    def probe_manual_merge(
        self,
        source_paths: List[str],
        *,
        output_dir: str = '',
        output_name: str = '',
    ) -> Dict[str, Any]:
        return self._manual_merge_manager.probe(
            source_paths,
            output_dir=output_dir,
            output_name=output_name,
        )

    def enqueue_manual_merge(
        self,
        source_paths: List[str],
        *,
        output_dir: str = '',
        output_name: str = '',
        merge_danmaku: bool = True,
        overwrite: bool = False,
    ) -> Dict[str, Any]:
        return self._manual_merge_manager.enqueue(
            source_paths,
            output_dir=output_dir,
            output_name=output_name,
            merge_danmaku=merge_danmaku,
            overwrite=overwrite,
        )

    def get_manual_merge_jobs(self) -> List[Dict[str, Any]]:
        return self._manual_merge_manager.list_jobs()

    def _resolve_postprocess_queue_path(self) -> str:
        env_path = os.environ.get('BLREC_POSTPROCESS_QUEUE_PATH', '').strip()
        if env_path:
            return os.path.abspath(os.path.expanduser(env_path))
        settings_path = getattr(self._settings_manager._settings, '_path', '')
        if settings_path:
            base_dir = os.path.dirname(os.path.abspath(settings_path))
            return os.path.join(base_dir, 'postprocess_queue.json')
        return os.path.join(os.path.abspath(self._out_dir or '.'), '.blrec_postprocess_queue.json')

    def _resolve_history_db_path(self) -> str:
        env_path = os.environ.get('BLREC_HISTORY_DB_PATH', '').strip()
        if env_path:
            return os.path.abspath(os.path.expanduser(env_path))
        settings_path = getattr(self._settings_manager._settings, '_path', '')
        if settings_path:
            base_dir = os.path.dirname(os.path.abspath(settings_path))
            return os.path.join(base_dir, 'history.db')
        return os.path.join(os.path.abspath(self._out_dir or '.'), '.blrec_history.db')

    def get_history_sessions(
        self,
        *,
        room_id: Optional[int] = None,
        status: Optional[str] = None,
        days: Optional[float] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Dict[str, Any]:
        service = getattr(self, '_history_service', None)
        if service is None:
            return {
                'items': [],
                'total': 0,
                'limit': limit,
                'offset': offset,
                'summary': {
                    'total_sessions': 0,
                    'interrupted_count': 0,
                    'finished_count': 0,
                    'cancelled_count': 0,
                    'recording_count': 0,
                    'danmaku_only_count': 0,
                    'total_bytes': 0,
                },
                'rooms': [],
            }
        return service.list_sessions(
            room_id=room_id,
            status=status,
            days=days,
            limit=limit,
            offset=offset,
        )

    def get_history_session_detail(
        self, session_id: int, *, max_points: int = 240
    ) -> Dict[str, Any]:
        service = getattr(self, '_history_service', None)
        if service is None:
            raise NotFoundError(f'No history session found for id {session_id}')
        detail = service.get_session_detail(session_id, max_points=max_points)
        if detail is None:
            raise NotFoundError(f'No history session found for id {session_id}')
        return detail

    def get_history_metrics(
        self,
        *,
        room_id: int = 0,
        session_id: Optional[int] = None,
        hours: float = 24.0,
        start_ts: Optional[float] = None,
        end_ts: Optional[float] = None,
        max_points: int = 240,
    ) -> Dict[str, Any]:
        service = getattr(self, '_history_service', None)
        if service is None:
            return {
                'room_id': room_id,
                'session_id': session_id,
                'start_ts': start_ts,
                'end_ts': end_ts,
                'points': [],
                'stats': {
                    'avg_dl_rate': 0.0,
                    'peak_dl_rate': 0.0,
                    'avg_rec_rate': 0.0,
                    'peak_rec_rate': 0.0,
                    'sample_count': 0,
                },
            }
        return service.query_metrics(
            room_id=room_id,
            session_id=session_id,
            hours=hours,
            start_ts=start_ts,
            end_ts=end_ts,
            max_points=max_points,
        )

    def _get_live_streamer_meta(self, room_id: int) -> Dict[str, Any]:
        meta: Dict[str, Any] = {
            'user_name': '',
            'uid': 0,
            'face': '',
            'area_name': '',
            'parent_area_name': '',
            'live_status': 0,
        }
        with suppress(Exception):
            td = self._task_manager.get_task_data(room_id)
            meta['user_name'] = str(getattr(td.user_info, 'name', '') or '')
            meta['uid'] = int(getattr(td.user_info, 'uid', 0) or 0)
            meta['face'] = str(getattr(td.user_info, 'face', '') or '')
            meta['area_name'] = str(getattr(td.room_info, 'area_name', '') or '')
            meta['parent_area_name'] = str(getattr(td.room_info, 'parent_area_name', '') or '')
            meta['live_status'] = int(getattr(td.room_info, 'live_status', 0) or 0)
        return meta

    def get_streamer_history(
        self,
        room_id: int,
        *,
        days: Optional[int] = None,
        limit: int = 100,
        offset: int = 0,
        include_danmaku_stats: bool = True,
        status: Optional[str] = None,
        q: Optional[str] = None,
    ) -> Dict[str, Any]:
        live_meta = self._get_live_streamer_meta(room_id)
        service = getattr(self, '_history_service', None)
        if service is None:
            return {
                'room_id': int(room_id),
                'user_name': live_meta['user_name'],
                'uid': live_meta['uid'],
                'face': live_meta['face'],
                'area_name': live_meta['area_name'],
                'parent_area_name': live_meta['parent_area_name'],
                'live_status': live_meta['live_status'],
                'summary': {
                    'total_sessions': 0,
                    'finished_count': 0,
                    'interrupted_count': 0,
                    'cancelled_count': 0,
                    'recording_count': 0,
                    'danmaku_only_count': 0,
                    'total_duration_sec': 0.0,
                    'total_bytes': 0,
                    'total_danmu': 0,
                    'avg_interacting_users': None,
                    'total_unique_interacting_users': None,
                    'sessions_with_danmaku_xml': 0,
                    'active_days_365': 0,
                },
                'calendar': [],
                'sessions': [],
                'total': 0,
                'limit': limit,
                'offset': offset,
            }
        return service.get_streamer_history(
            room_id,
            days=days,
            limit=limit,
            offset=offset,
            include_danmaku_stats=include_danmaku_stats,
            live_meta=live_meta,
            status=status,
            q=q,
        )

    def search_streamer_audience(
        self,
        room_id: int,
        *,
        query: str,
        limit_per_session: int = 20,
        max_sessions: int = 100,
    ) -> Dict[str, Any]:
        service = getattr(self, '_history_service', None)
        if service is None:
            return {
                'room_id': int(room_id),
                'query': str(query or '').strip(),
                'matched_users': [],
                'total_messages': 0,
                'matched_session_count': 0,
                'scanned_session_count': 0,
                'sessions': [],
            }
        return service.search_streamer_audience(
            room_id,
            query=query,
            limit_per_session=limit_per_session,
            max_sessions=max_sessions,
        )

    def get_postprocess_queue(
        self, *, room_id: Optional[int] = None, status: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        store = getattr(self, '_postprocess_queue_store', None)
        if store is None:
            return []
        return [item.to_dict() for item in store.list_items(room_id=room_id, status=status)]

    def get_failed_postprocess_tasks(
        self, *, room_id: Optional[int] = None
    ) -> List[Dict[str, Any]]:
        return self.get_postprocess_queue(
            room_id=room_id, status=PostprocessTaskStatus.FAILED.value
        )

    def retry_postprocess_task(self, item_id: str) -> Dict[str, Any]:
        store = getattr(self, '_postprocess_queue_store', None)
        if store is None:
            raise ForbiddenError('Postprocess queue store is not initialized')
        existing = store.get_item(item_id)
        if existing is None:
            raise NotFoundError(f'No postprocess task found for id {item_id!r}')
        if not self._task_manager.can_enqueue_postprocess(existing.room_id):
            raise ForbiddenError(
                f'Postprocessor for room {existing.room_id} is not running; '
                'enable recorder for the room before retrying'
            )
        item, err = store.prepare_retry(item_id)
        if item is None:
            raise ForbiddenError(err or 'Cannot retry postprocess task')
        if not self._task_manager.enqueue_postprocess_file(item.room_id, item.source_path):
            raise ForbiddenError(f'Failed to enqueue postprocess task for room {item.room_id}')
        return item.to_dict()

    def retry_all_failed_postprocess_tasks(
        self, *, room_id: Optional[int] = None
    ) -> Dict[str, Any]:
        store = getattr(self, '_postprocess_queue_store', None)
        if store is None:
            return {'requeued': [], 'skipped': []}
        failed_items = store.list_items(
            room_id=room_id, status=PostprocessTaskStatus.FAILED.value
        )
        requeued: List[Dict[str, Any]] = []
        skipped: List[Dict[str, Any]] = []
        for entry in failed_items:
            if not self._task_manager.can_enqueue_postprocess(entry.room_id):
                skipped.append(
                    {
                        'id': entry.id,
                        'room_id': entry.room_id,
                        'source_path': entry.source_path,
                        'reason': f'Postprocessor for room {entry.room_id} is not running',
                    }
                )
                continue
            item, err = store.prepare_retry(entry.id)
            if item is None:
                skipped.append(
                    {
                        'id': entry.id,
                        'room_id': entry.room_id,
                        'source_path': entry.source_path,
                        'reason': err or 'Cannot retry',
                    }
                )
                continue
            if self._task_manager.enqueue_postprocess_file(item.room_id, item.source_path):
                requeued.append(item.to_dict())
            else:
                skipped.append(
                    {
                        'id': entry.id,
                        'room_id': entry.room_id,
                        'source_path': entry.source_path,
                        'reason': f'Failed to enqueue for room {entry.room_id}',
                    }
                )
        return {'requeued': requeued, 'skipped': skipped}

    def _collect_protected_record_paths(self) -> List[str]:
        paths: List[str] = []
        seen: Set[str] = set()

        def _add(p: Optional[str]) -> None:
            if not p:
                return
            key = os.path.normcase(os.path.abspath(p))
            if key not in seen:
                seen.add(key)
                paths.append(p)

        if hasattr(self, '_postprocess_queue_store'):
            for p in self._postprocess_queue_store.get_protected_paths():
                _add(p)

        tasks_map = getattr(self._task_manager, '_tasks', None)
        if isinstance(tasks_map, dict):
            for task in list(tasks_map.values()):
                _add(getattr(task, 'recording_path', None))
        return paths

    def _estimate_remux_headroom_bytes(self) -> int:
        total = 0
        for p in self._collect_protected_record_paths():
            try:
                if os.path.isfile(p):
                    total += os.path.getsize(p)
            except OSError:
                continue
        return int(total * 1.2)

    async def _notify_overflow_alert(self, message: str) -> None:
        title = 'blrec 備用硬碟搬移警告'
        for attr_name, _, _ in _NOTIFIER_SPECS:
            notifier = getattr(self, attr_name, None)
            if notifier is None or not getattr(notifier, 'enabled', False):
                continue
            provider = getattr(notifier, 'provider', None)
            send_fn = getattr(provider, 'send_message', None)
            if not callable(send_fn):
                continue
            try:
                await send_fn(title, message, 'text')
            except Exception as exc:
                logger.warning(f'Failed to send overflow alert via {attr_name}: {repr(exc)}')

    def _setup(self) -> None:
        self._exception_handler = ExceptionHandler()
        self._exception_handler.enable()
        self._postprocess_queue_store = PostprocessQueueStore(
            self._resolve_postprocess_queue_path()
        )
        self._history_store = HistoryStore(self._resolve_history_db_path())
        self._task_manager.danmaku_archive_dir = self._history_store.danmaku_archive_dir
        self._history_service = HistoryService(self._history_store, self._task_manager)

        def _handle_skip_state_changed(
            room_id: int, state: Optional[Dict[str, Any]]
        ) -> None:
            store = getattr(self, '_history_store', None)
            if store is None:
                return
            if state is None:
                store.clear_room_skip_state(room_id)
            else:
                store.save_room_skip_state(
                    room_id,
                    live_start_time=float(state.get('live_start_time') or 0.0),
                    auto_resume_on_title_change=bool(
                        state.get('auto_resume_on_title_change', True)
                    ),
                    skipped_title=str(state.get('skipped_title') or ''),
                    delete_files=bool(state.get('delete_files', True)),
                )

        def _handle_restored_danmaku_only(
            room_id: int, internal_files: List[str]
        ) -> None:
            service = getattr(self, '_history_service', None)
            if service is None:
                return
            service.attach_restored_danmaku_only_session(
                room_id, internal_danmaku_files=internal_files
            )

        self._task_manager.on_skip_state_changed = _handle_skip_state_changed
        self._task_manager.on_restored_danmaku_only = _handle_restored_danmaku_only
        with suppress(Exception):
            self._task_manager.set_initial_skip_states(
                self._history_store.load_all_room_skip_states()
            )
        self._postprocess_queue_store.add_listener(
            self._history_service.on_postprocess_item_updated
        )
        self._space_monitor = SpaceMonitor(
            self._out_dir,
            extra_reserve_provider=self._estimate_remux_headroom_bytes,
        )
        self._settings_manager.apply_space_monitor_settings()
        self._space_monitor.enable()
        self._space_event_submitter = SpaceEventSubmitter(self._space_monitor)
        self._space_reclaimer = SpaceReclaimer(
            self._space_monitor,
            self._out_dir,
            protected_paths_provider=self._collect_protected_record_paths,
            on_overflow_alert=self._notify_overflow_alert,
        )
        self._settings_manager.apply_space_reclaimer_settings()
        self._space_reclaimer.enable()
        self._task_manager.space_reclaimer = self._space_reclaimer
        self._task_manager.postprocess_queue_store = self._postprocess_queue_store
        for attr_name, cls, apply_name in _NOTIFIER_SPECS:
            setattr(self, attr_name, cls())
            getattr(self._settings_manager, apply_name)()
        self._webhook_emitter = WebHookEmitter()
        self._settings_manager.apply_webhooks_settings()
        self._webhook_emitter.enable()
        self._cookie_monitor = CookieMonitor(self._settings_manager, self._telegram_notifier)
        self._memory_monitor = MemoryMonitor(
            self,
            self._task_manager,
            [
                self._telegram_notifier,
                self._email_notifier,
                self._serverchan_notifier,
                self._pushdeer_notifier,
                self._pushplus_notifier,
                self._bark_notifier,
            ],
        )
        self._update_manager = UpdateManager(self)
        self._settings_manager.apply_update_settings()
        self._manual_remux_manager.start()
        self._manual_merge_manager.start()

    def _destroy(self) -> None:
        self._manual_merge_manager.stop()
        self._manual_remux_manager.stop()
        self._task_manager.space_reclaimer = None
        self._task_manager.postprocess_queue_store = None
        self._task_manager.on_skip_state_changed = None
        self._task_manager.on_restored_danmaku_only = None
        for attr_name in ('_space_reclaimer', '_space_monitor', '_webhook_emitter', '_exception_handler'):
            getattr(self, attr_name).disable()
            delattr(self, attr_name)
        del self._space_event_submitter
        if hasattr(self, '_history_store'):
            self._history_store.close()
            del self._history_store
        if hasattr(self, '_postprocess_queue_store'):
            del self._postprocess_queue_store
        for attr_name, _, _ in _NOTIFIER_SPECS:
            getattr(self, attr_name).disable()
            delattr(self, attr_name)
