from __future__ import annotations

import asyncio
import os
from contextlib import suppress
from pathlib import PurePath
from typing import TYPE_CHECKING, Any, Callable, Dict, Iterator, List, Optional, Tuple

from loguru import logger

from blrec.bili.danmaku_client import DanmakuClient
from blrec.bili.live import Live
from blrec.bili.live_monitor import LiveMonitor
from blrec.core import Recorder
from blrec.event.event_submitters import (
    LiveEventSubmitter,
    PostprocessorEventSubmitter,
    RecorderEventSubmitter,
)
from blrec.flv.metadata_injection import InjectingProgress
from blrec.hls.recovery import recover_incomplete_hls_recordings
from blrec.postprocess import (
    DeleteStrategy,
    Postprocessor,
    PostprocessorStatus,
    PostprocessQueueStore,
)
from blrec.postprocess.remux import RemuxingProgress
from blrec.utils.mixins import bind_properties

if TYPE_CHECKING:
    from blrec.disk_space import SpaceReclaimer

from .models import (
    DanmakuFileDetail,
    DanmukuFileStatus,
    RunningStatus,
    TaskStatus,
    VideoFileDetail,
    VideoFileStatus,
)

__all__ = ('RecordTask',)


def _stat_with_fallback(path: str, alt_path: str) -> Tuple[str, int, bool]:
    for candidate in (path, alt_path):
        try:
            return candidate, os.path.getsize(candidate), True
        except FileNotFoundError:
            continue
    return path, 0, False


class RecordTask:
    def __init__(
        self,
        room_id: int,
        *,
        out_dir: str = '',
        path_template: str = '',
        convert_filename_to_tw: bool = False,
        cookie: str = '',
        user_agent: str = '',
        remux_to_mp4: bool = False,
        inject_extra_metadata: bool = True,
        delete_source: DeleteStrategy = DeleteStrategy.AUTO,
        space_reclaimer: Optional[SpaceReclaimer] = None,
        postprocess_queue_store: Optional[PostprocessQueueStore] = None,
        danmaku_archive_dir: Optional[str] = None,
        on_skip_state_changed: Optional[Callable[[int, Optional[Dict[str, Any]]], None]] = None,
        on_restored_danmaku_only: Optional[Callable[[int, List[str]], None]] = None,
    ) -> None:
        super().__init__()
        self._live = Live(room_id, user_agent, cookie)
        self._room_id = room_id
        self._out_dir = out_dir
        self._path_template = path_template
        self._convert_filename_to_tw = convert_filename_to_tw
        self._cookie = cookie
        self._user_agent = user_agent
        self._remux_to_mp4 = remux_to_mp4
        self._inject_extra_metadata = inject_extra_metadata
        self._delete_source = delete_source
        self._space_reclaimer = space_reclaimer
        self._postprocess_queue_store = postprocess_queue_store
        self._danmaku_archive_dir = danmaku_archive_dir
        self._on_skip_state_changed = on_skip_state_changed
        self._on_restored_danmaku_only = on_restored_danmaku_only
        self._pending_skip_state: Optional[Dict[str, Any]] = None
        self._ready = False
        self._monitor_enabled: bool = False
        self._recorder_enabled: bool = False

    @property
    def ready(self) -> bool:
        return self._ready

    @property
    def monitor_enabled(self) -> bool:
        return self._monitor_enabled

    @property
    def recorder_enabled(self) -> bool:
        return self._recorder_enabled

    @property
    def running_status(self) -> RunningStatus:
        if not self._monitor_enabled and not self._recorder_enabled:
            return RunningStatus.STOPPED
        if self._recorder.recording:
            return RunningStatus.RECORDING
        if self._postprocessor.status == PostprocessorStatus.REMUXING:
            return RunningStatus.REMUXING
        if self._postprocessor.status == PostprocessorStatus.INJECTING:
            return RunningStatus.INJECTING
        return RunningStatus.WAITING

    @property
    def status(self) -> TaskStatus:
        r, p = self._recorder, self._postprocessor
        return TaskStatus(
            monitor_enabled=self.monitor_enabled,
            recorder_enabled=self.recorder_enabled,
            running_status=self.running_status,
            stream_url=r.stream_url,
            stream_host=r.stream_host,
            dl_total=r.dl_total,
            dl_rate=r.dl_rate,
            rec_elapsed=r.rec_elapsed,
            rec_total=r.rec_total,
            rec_rate=r.rec_rate,
            danmu_total=r.danmu_total,
            danmu_rate=r.danmu_rate,
            real_stream_format=r.real_stream_format,
            real_quality_number=r.real_quality_number,
            recording_path=self.recording_path,
            postprocessor_status=p.status,
            postprocessing_path=p.postprocessing_path,
            postprocessing_progress=p.postprocessing_progress,
            is_transcoded=bool(getattr(r, 'is_transcoded', False)),
            skipping_current_live=bool(getattr(r, 'skipping_current_live', False)),
            skipped_live_start_time=getattr(r, 'skipped_live_start_time', None),
            skip_auto_resume_on_title_change=bool(getattr(r, 'skip_auto_resume_on_title_change', False)),
            title_filtered=bool(getattr(r, 'title_filtered', False)),
            matched_title_filter=getattr(r, 'matched_title_filter', None),
        )

    @property
    def video_file_details(self) -> Iterator[VideoFileDetail]:
        recording = set(self._recorder.get_recording_files())
        completed = set(self._postprocessor.get_completed_files())
        for raw_path in self._recorder.get_video_files():
            path, size, exists = _stat_with_fallback(raw_path, str(PurePath(raw_path).with_suffix('.mp4')))
            if not exists:
                status = VideoFileStatus.MISSING
            elif path in completed:
                status = VideoFileStatus.COMPLETED
            elif path in recording:
                status = VideoFileStatus.RECORDING
            elif path == self._postprocessor.postprocessing_path:
                progress = self._postprocessor.postprocessing_progress
                if isinstance(progress, RemuxingProgress):
                    status = VideoFileStatus.REMUXING
                elif isinstance(progress, InjectingProgress):
                    status = VideoFileStatus.INJECTING
                else:
                    status = VideoFileStatus.REMUXING if self._postprocessor.remux_to_mp4 else VideoFileStatus.INJECTING
            else:
                status = VideoFileStatus.UNKNOWN
            yield VideoFileDetail(path=path, size=size, status=status)

    @property
    def danmaku_file_details(self) -> Iterator[DanmakuFileDetail]:
        recording = set(self._recorder.get_recording_files())
        completed = set(self._postprocessor.get_completed_files())
        for raw_path in self._recorder.get_danmaku_files():
            path, size, exists = _stat_with_fallback(raw_path, str(PurePath(raw_path).parent.with_suffix('.xml')))
            if not exists:
                status = DanmukuFileStatus.MISSING
            elif path in completed:
                status = DanmukuFileStatus.COMPLETED
            elif path in recording:
                status = DanmukuFileStatus.RECORDING
            else:
                status = DanmukuFileStatus.UNKNOWN
            yield DanmakuFileDetail(path=path, size=size, status=status)

    @property
    def user_agent(self) -> str:
        return self._live.user_agent

    @user_agent.setter
    def user_agent(self, value: str) -> None:
        self._live.user_agent = value
        if hasattr(self, '_danmaku_client'):
            self._danmaku_client.headers = self._live.headers

    @property
    def cookie(self) -> str:
        return self._live.cookie

    @cookie.setter
    def cookie(self, value: str) -> None:
        self._live.cookie = value
        if hasattr(self, '_danmaku_client'):
            self._danmaku_client.headers = self._live.headers

    def can_cut_stream(self) -> bool:
        return self._recorder.can_cut_stream()

    def cut_stream(self) -> bool:
        return self._recorder.cut_stream()

    async def skip_current_live(
        self,
        *,
        delete_files: bool = True,
        auto_resume_on_title_change: bool = True,
    ) -> Dict[str, Any]:
        def _cleanup_postprocess(video_files: List[str]) -> None:
            if not video_files:
                return
            pp = getattr(self, '_postprocessor', None)
            if pp is not None:
                with suppress(Exception):
                    pp.cancel_pending_paths(video_files)
            if self._postprocess_queue_store is not None:
                with suppress(Exception):
                    self._postprocess_queue_store.remove_by_source_paths(video_files)

        result = await self._recorder.skip_current_live(
            delete_files=delete_files,
            auto_resume_on_title_change=auto_resume_on_title_change,
            before_delete=_cleanup_postprocess if delete_files else None,
        )
        if delete_files:
            video_files = result.get('video_files') or []
            if video_files:
                _cleanup_postprocess(list(video_files))
        result['recorder_enabled'] = self.recorder_enabled
        return result

    async def cancel_skip_current_live(self) -> Dict[str, Any]:
        result = await self._recorder.cancel_skip_current_live()
        result['recorder_enabled'] = self.recorder_enabled
        return result

    def restore_skip_state(
        self,
        *,
        live_start_time: int,
        auto_resume_on_title_change: bool = True,
        skipped_title: str = '',
        delete_files: bool = True,
    ) -> None:
        if hasattr(self, '_recorder'):
            self._recorder.restore_skip_state(
                live_start_time=live_start_time,
                auto_resume_on_title_change=auto_resume_on_title_change,
                skipped_title=skipped_title,
                delete_files=delete_files,
            )
        else:
            self._pending_skip_state = {
                'live_start_time': int(live_start_time),
                'auto_resume_on_title_change': bool(auto_resume_on_title_change),
                'skipped_title': str(skipped_title or ''),
                'delete_files': bool(delete_files),
            }

    @property
    def on_skip_state_changed(
        self,
    ) -> Optional[Callable[[int, Optional[Dict[str, Any]]], None]]:
        return self._on_skip_state_changed

    @on_skip_state_changed.setter
    def on_skip_state_changed(
        self,
        value: Optional[Callable[[int, Optional[Dict[str, Any]]], None]],
    ) -> None:
        self._on_skip_state_changed = value
        if hasattr(self, '_recorder'):
            self._recorder.on_skip_state_changed = value

    @property
    def on_restored_danmaku_only(
        self,
    ) -> Optional[Callable[[int, List[str]], None]]:
        return self._on_restored_danmaku_only

    @on_restored_danmaku_only.setter
    def on_restored_danmaku_only(
        self,
        value: Optional[Callable[[int, List[str]], None]],
    ) -> None:
        self._on_restored_danmaku_only = value
        if hasattr(self, '_recorder'):
            self._recorder.on_restored_danmaku_only = value

    def get_health_snapshot(self) -> Dict[str, Any]:
        if hasattr(self, '_recorder'):
            return self._recorder.get_health_snapshot()
        return {
            'reconnect_count': 0,
            'stall_restart_count': 0,
            'lost_segments': 0,
            'lost_duration_sec': 0.0,
        }

    async def setup(self) -> None:
        await self._live.init()
        await self._setup()
        self._ready = True

    async def destroy(self) -> None:
        await self._destroy()
        await self._live.deinit()
        self._ready = False

    async def enable_monitor(self) -> None:
        if self._monitor_enabled:
            return
        self._monitor_enabled = True
        await self._danmaku_client.start()
        self._live_monitor.enable()

    async def disable_monitor(self) -> None:
        if not self._monitor_enabled:
            return
        self._monitor_enabled = False
        self._live_monitor.disable()
        await self._danmaku_client.stop()

    async def recover_incomplete_recordings(self) -> List[str]:
        out_dir = self.out_dir if hasattr(self, '_recorder') else self._out_dir
        if not out_dir:
            return []
        loop = asyncio.get_running_loop()
        recovered = await loop.run_in_executor(
            None, recover_incomplete_hls_recordings, out_dir, self._room_id
        )
        if recovered and self.remux_to_mp4 and hasattr(self, '_postprocessor') and not self._postprocessor.stopped:
            for path in recovered:
                self._postprocessor.enqueue_video_file(path)
        return recovered

    async def enable_recorder(self) -> None:
        if self._recorder_enabled:
            return
        self._recorder_enabled = True
        await self._postprocessor.start()
        try:
            await self.recover_incomplete_recordings()
        except Exception as exc:
            logger.bind(room_id=self._room_id).warning(
                f'Failed to recover incomplete HLS recordings: {repr(exc)}'
            )
        try:
            self._postprocessor.recover_persisted_queue()
        except Exception as exc:
            logger.bind(room_id=self._room_id).warning(
                f'Failed to recover persisted postprocess queue: {repr(exc)}'
            )
        await self._recorder.start()

    def can_enqueue_postprocess(self) -> bool:
        return (
            self._ready
            and hasattr(self, '_postprocessor')
            and not self._postprocessor.stopped
        )

    def enqueue_postprocess_file(self, path: str) -> bool:
        if not self.can_enqueue_postprocess():
            return False
        return self._postprocessor.enqueue_video_file(path)

    async def disable_recorder(self, force: bool = False) -> None:
        if not self._recorder_enabled:
            return
        self._recorder_enabled = False
        if force:
            await self._postprocessor.stop()
            await self._recorder.stop()
        else:
            await self._recorder.stop()
            await self._postprocessor.stop()

    async def update_info(
        self, raise_exception: bool = False, *, force_user_info: bool = False
    ) -> bool:
        return await self._live.update_info(
            raise_exception=raise_exception, force_user_info=force_user_info
        )

    async def restart_danmaku_client(self) -> None:
        await self._danmaku_client.restart()

    @property
    def danmaku_archive_dir(self) -> Optional[str]:
        if hasattr(self, '_recorder'):
            return self._recorder.danmaku_archive_dir
        return self._danmaku_archive_dir

    @danmaku_archive_dir.setter
    def danmaku_archive_dir(self, value: Optional[str]) -> None:
        self._danmaku_archive_dir = str(value) if value else None
        if hasattr(self, '_recorder'):
            self._recorder.danmaku_archive_dir = self._danmaku_archive_dir

    async def _setup(self) -> None:
        self._danmaku_client = DanmakuClient(
            self._live.session, self._live.appapi, self._live.webapi, self._live.room_id, headers=self._live.headers
        )
        self._live_monitor = LiveMonitor(self._danmaku_client, self._live)
        self._live_event_submitter = LiveEventSubmitter(self._live_monitor)
        self._recorder = Recorder(
            self._live,
            self._danmaku_client,
            self._live_monitor,
            self._out_dir,
            self._path_template,
            convert_filename_to_tw=self._convert_filename_to_tw,
            danmaku_archive_dir=self._danmaku_archive_dir,
            on_skip_state_changed=self._on_skip_state_changed,
            on_restored_danmaku_only=self._on_restored_danmaku_only,
        )
        if self._pending_skip_state is not None:
            self._recorder.restore_skip_state(**self._pending_skip_state)
            self._pending_skip_state = None
        self._recorder_event_submitter = RecorderEventSubmitter(self._recorder)
        self._postprocessor = Postprocessor(
            self._live,
            self._recorder,
            remux_to_mp4=self._remux_to_mp4,
            inject_extra_metadata=self._inject_extra_metadata,
            delete_source=self._delete_source,
            space_reclaimer=self._space_reclaimer,
            queue_store=self._postprocess_queue_store,
        )
        self._postprocessor_event_submitter = PostprocessorEventSubmitter(self._postprocessor)

    async def _destroy(self) -> None:
        for attr_name in (
            '_postprocessor_event_submitter',
            '_postprocessor',
            '_recorder_event_submitter',
            '_recorder',
            '_live_event_submitter',
            '_live_monitor',
            '_danmaku_client',
        ):
            with suppress(AttributeError):
                delattr(self, attr_name)


bind_properties(
    RecordTask,
    '_live',
    readonly=('room_info', 'user_info'),
    writable=('base_api_urls', 'base_live_api_urls', 'base_play_info_api_urls', 'hevc_strategy'),
)
bind_properties(
    RecordTask,
    '_recorder',
    readonly=(
        'real_stream_format', 'real_quality_number', 'recording_path', 'metadata', 'stream_profile',
        'skipping_current_live', 'skipped_live_start_time', 'skip_auto_resume_on_title_change',
        'title_filtered', 'matched_title_filter',
    ),
    writable=(
        'danmu_uname', 'record_gift_send', 'record_free_gifts', 'record_guard_buy', 'record_super_chat',
        'save_cover', 'cover_save_strategy', 'cover_widescreen', 'save_raw_danmaku', 'stream_format', 'recording_mode',
        'quality_number', 'fmp4_stream_timeout', 'buffer_size', 'read_timeout', 'disconnection_timeout',
        'out_dir', 'path_template', 'filesize_limit', 'duration_limit', 'convert_filename_to_tw',
        'title_filter_patterns', 'prefer_origin_stream',
    ),
)
bind_properties(
    RecordTask,
    '_postprocessor',
    writable=('remux_to_mp4', 'inject_extra_metadata', 'delete_source'),
)
