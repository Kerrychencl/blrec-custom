from __future__ import annotations

import asyncio
import os
import re
import shutil
import tempfile
import time
import uuid
from contextlib import suppress
from datetime import datetime
from typing import Any, Callable, Dict, Iterator, List, Optional, Set, Tuple

import humanize
from loguru import logger

from blrec.bili.danmaku_client import DanmakuClient
from blrec.bili.live import Live
from blrec.bili.live_monitor import LiveEventListener, LiveMonitor
from blrec.bili.models import RoomInfo
from blrec.bili.typing import QualityNumber, StreamFormat
from blrec.event.event_emitter import EventEmitter, EventListener
from blrec.path import (
    danmaku_path,
    extra_metadata_path,
    ffmpeg_metadata_path,
    playlist_path,
    raw_danmaku_path,
    record_metadata_path,
)
from blrec.setting.typing import RecordingMode
from blrec.utils.mixins import AsyncStoppableMixin, bind_properties

from .cover_downloader import CoverDownloader, CoverDownloaderEventListener, CoverSaveStrategy
from .danmaku_dumper import DanmakuDumper, DanmakuDumperEventListener
from .danmaku_receiver import DanmakuReceiver
from .raw_danmaku_dumper import RawDanmakuDumper, RawDanmakuDumperEventListener
from .raw_danmaku_receiver import RawDanmakuReceiver
from .stream_recorder import StreamRecorder, StreamRecorderEventListener

__all__ = (
    'RecorderEventListener',
    'Recorder',
    'compile_title_filter_patterns',
    'match_title_filter',
)


def compile_title_filter_patterns(raw: str) -> Tuple[Tuple[str, re.Pattern[str]], ...]:
    if not raw:
        return ()
    compiled: List[Tuple[str, re.Pattern[str]]] = []
    normalized = raw.replace('\r\n', '\n').replace('\r', '\n')
    for lineno, raw_line in enumerate(normalized.split('\n'), start=1):
        line = raw_line.strip()
        if not line:
            continue
        try:
            compiled.append((line, re.compile(line, re.IGNORECASE)))
        except re.error as exc:
            logger.warning(
                f'Ignoring invalid title_filter_patterns regex at line {lineno} ({line!r}): {exc}'
            )
    return tuple(compiled)


def match_title_filter(
    title: str, compiled: Tuple[Tuple[str, re.Pattern[str]], ...]
) -> Optional[str]:
    if not compiled:
        return None
    text = title or ''
    for raw_pattern, pattern in compiled:
        if pattern.search(text) is not None:
            return raw_pattern
    return None


class RecorderEventListener(EventListener):
    async def on_recording_started(self, recorder: Recorder) -> None: ...
    async def on_recording_finished(self, recorder: Recorder) -> None: ...
    async def on_recording_cancelled(self, recorder: Recorder) -> None: ...
    async def on_danmaku_only_session_finished(
        self, recorder: Recorder, internal_files: List[str]
    ) -> None: ...
    async def on_video_file_created(self, recorder: Recorder, path: str) -> None: ...
    async def on_video_file_completed(self, recorder: Recorder, path: str) -> None: ...
    async def on_danmaku_file_created(self, recorder: Recorder, path: str) -> None: ...
    async def on_danmaku_file_completed(self, recorder: Recorder, path: str) -> None: ...
    async def on_raw_danmaku_file_created(self, recorder: Recorder, path: str) -> None: ...
    async def on_raw_danmaku_file_completed(self, recorder: Recorder, path: str) -> None: ...
    async def on_cover_image_downloaded(self, recorder: Recorder, path: str) -> None: ...


class Recorder(
    EventEmitter[RecorderEventListener],
    LiveEventListener,
    AsyncStoppableMixin,
    DanmakuDumperEventListener,
    RawDanmakuDumperEventListener,
    CoverDownloaderEventListener,
    StreamRecorderEventListener,
):
    def __init__(
        self,
        live: Live,
        danmaku_client: DanmakuClient,
        live_monitor: LiveMonitor,
        out_dir: str,
        path_template: str,
        *,
        stream_format: StreamFormat = 'flv',
        recording_mode: RecordingMode = 'standard',
        quality_number: QualityNumber = 10000,
        fmp4_stream_timeout: int = 10,
        buffer_size: Optional[int] = None,
        read_timeout: Optional[int] = None,
        disconnection_timeout: Optional[int] = None,
        filesize_limit: int = 0,
        duration_limit: int = 0,
        convert_filename_to_tw: bool = False,
        danmu_uname: bool = False,
        record_gift_send: bool = False,
        record_free_gifts: bool = False,
        record_guard_buy: bool = False,
        record_super_chat: bool = False,
        save_cover: bool = False,
        cover_save_strategy: CoverSaveStrategy = CoverSaveStrategy.DEFAULT,
        cover_widescreen: bool = True,
        save_raw_danmaku: bool = False,
        title_filter_patterns: str = '',
        prefer_origin_stream: bool = True,
        danmaku_archive_dir: Optional[str] = None,
        on_skip_state_changed: Optional[Callable[[int, Optional[Dict[str, Any]]], None]] = None,
        on_restored_danmaku_only: Optional[Callable[[int, List[str]], None]] = None,
    ) -> None:
        super().__init__()
        self._logger_context = {'room_id': live.room_id}
        self._logger = logger.bind(**self._logger_context)

        self._live = live
        self._danmaku_client = danmaku_client
        self._live_monitor = live_monitor
        self.save_raw_danmaku = save_raw_danmaku
        self.on_skip_state_changed = on_skip_state_changed
        self.on_restored_danmaku_only = on_restored_danmaku_only
        self._recording: bool = False
        self._stream_available: bool = False
        self._skipping_current_live: bool = False
        self._skipped_live_start_time: Optional[int] = None
        self._skip_auto_resume_on_title_change: bool = False
        self._skipped_title: str = ''
        self._skip_delete_files: bool = True
        self._last_live_start_time: int = int(getattr(getattr(live, 'room_info', None), 'live_start_time', 0) or 0)
        self._suppressing_skip_events: bool = False
        self._danmaku_archive_dir: Optional[str] = str(danmaku_archive_dir) if danmaku_archive_dir else None
        self._danmaku_only_active: bool = False
        self._internal_session_token: str = ''
        self._internal_seg_index: int = 0
        self._session_cover_files: List[str] = []
        self._session_raw_danmaku_files: List[str] = []
        self._title_filter_patterns: str = ''
        self._compiled_title_filters: Tuple[Tuple[str, re.Pattern[str]], ...] = ()
        self._title_filtered: bool = False
        self._matched_title_filter: Optional[str] = None
        self._title_filter_eval_task: Optional[asyncio.Task[None]] = None
        self._origin_keepalive_task: Optional[asyncio.Task[None]] = None
        self.title_filter_patterns = title_filter_patterns

        self._stream_recorder = StreamRecorder(
            live,
            live_monitor,
            out_dir=out_dir,
            path_template=path_template,
            stream_format=stream_format,
            recording_mode=recording_mode,
            quality_number=quality_number,
            fmp4_stream_timeout=fmp4_stream_timeout,
            buffer_size=buffer_size,
            read_timeout=read_timeout,
            disconnection_timeout=disconnection_timeout,
            filesize_limit=filesize_limit,
            duration_limit=duration_limit,
            convert_filename_to_tw=convert_filename_to_tw,
            prefer_origin_stream=prefer_origin_stream,
        )
        self._danmaku_receiver = DanmakuReceiver(live, danmaku_client)
        self._danmaku_dumper = DanmakuDumper(
            live,
            self._stream_recorder,
            self._danmaku_receiver,
            danmu_uname=danmu_uname,
            record_gift_send=record_gift_send,
            record_free_gifts=record_free_gifts,
            record_guard_buy=record_guard_buy,
            record_super_chat=record_super_chat,
        )
        self._raw_danmaku_receiver = RawDanmakuReceiver(live, danmaku_client)
        self._raw_danmaku_dumper = RawDanmakuDumper(
            live, self._stream_recorder, self._raw_danmaku_receiver
        )
        self._cover_downloader = CoverDownloader(
            live,
            self._stream_recorder,
            save_cover=save_cover,
            cover_save_strategy=cover_save_strategy,
            cover_widescreen=cover_widescreen,
        )

    @property
    def live(self) -> Live:
        return self._live

    @property
    def recording(self) -> bool:
        return self._recording

    @property
    def skipping_current_live(self) -> bool:
        return self._skipping_current_live

    @property
    def skipped_live_start_time(self) -> Optional[int]:
        return self._skipped_live_start_time

    @property
    def skip_auto_resume_on_title_change(self) -> bool:
        return self._skip_auto_resume_on_title_change

    def clear_origin_cache(self) -> None:
        self._stream_recorder.clear_origin_cache()

    @property
    def danmaku_only_active(self) -> bool:
        return self._danmaku_only_active

    @property
    def danmaku_archive_dir(self) -> str:
        if self._danmaku_archive_dir:
            return self._danmaku_archive_dir
        return os.path.join(tempfile.gettempdir(), 'blrec_danmaku_archive')

    @danmaku_archive_dir.setter
    def danmaku_archive_dir(self, value: Optional[str]) -> None:
        self._danmaku_archive_dir = str(value) if value else None

    def consume_internal_danmaku_files(self) -> List[str]:
        files = self._danmaku_dumper.get_internal_files()
        self._danmaku_dumper.clear_internal_files()
        return files

    @property
    def title_filtered(self) -> bool:
        return self._title_filtered

    @property
    def matched_title_filter(self) -> Optional[str]:
        return self._matched_title_filter

    @property
    def title_filter_patterns(self) -> str:
        return self._title_filter_patterns

    @title_filter_patterns.setter
    def title_filter_patterns(self, value: str) -> None:
        normalized = (value or '').replace('\r\n', '\n').replace('\r', '\n')
        self._title_filter_patterns = normalized
        self._compiled_title_filters = compile_title_filter_patterns(normalized)
        if not self.stopped and self._live.is_living() and not self._skipping_current_live:
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                loop = None
            if loop is not None and loop.is_running():
                if self._title_filter_eval_task is not None and not self._title_filter_eval_task.done():
                    self._title_filter_eval_task.cancel()
                self._title_filter_eval_task = loop.create_task(
                    self._reevaluate_title_filter(self._live.room_info.title)
                )

    def _clear_title_filter_state(self) -> None:
        self._title_filtered = False
        self._matched_title_filter = None

    def _match_title(self, title: Optional[str] = None) -> Optional[str]:
        target = self._live.room_info.title if title is None else title
        return match_title_filter(target, self._compiled_title_filters)

    async def _reevaluate_title_filter(self, title: str) -> None:
        try:
            if self.stopped or not self._live.is_living() or self._skipping_current_live:
                return
            matched = self._match_title(title)
            if matched is not None:
                self._title_filtered = True
                self._matched_title_filter = matched
                if self._recording:
                    self._logger.info(
                        f'Title {title!r} matched updated filter pattern ({matched!r}); '
                        'stopping recording and keeping recorded files'
                    )
                    await self._stop_recording()
            else:
                self._clear_title_filter_state()
                if not self._recording:
                    self._logger.info(
                        f'Title {title!r} no longer matches updated filter patterns; starting recording'
                    )
                    self._stream_available = True
                    await self._start_recording()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._logger.warning(f'Failed to re-evaluate title filter: {repr(exc)}')

    def _stop_origin_keepalive(self) -> None:
        task = self._origin_keepalive_task
        self._origin_keepalive_task = None
        if task is not None and not task.done():
            task.cancel()

    def _start_origin_keepalive(self, live_start_time: int) -> None:
        self._stop_origin_keepalive()
        if os.environ.get('BLREC_ORIGIN_KEEPALIVE', '1').strip().lower() in ('0', 'false', 'off', 'no'):
            return
        raw_interval = os.environ.get('BLREC_ORIGIN_KEEPALIVE_INTERVAL_SEC', '').strip()
        interval = 1500.0
        if raw_interval:
            try:
                interval = float(raw_interval)
            except ValueError:
                interval = 1500.0
        if interval <= 0:
            return
        if (
            not self._skipping_current_live
            or not self.prefer_origin_stream
            or live_start_time <= 0
            or not self._stream_recorder.has_cached_origin_for(live_start_time)
        ):
            return

        async def _keepalive_loop() -> None:
            try:
                while True:
                    await asyncio.sleep(interval)
                    if (
                        self.stopped
                        or not self._skipping_current_live
                        or not self._live.is_living()
                        or not self.prefer_origin_stream
                        or not self._stream_recorder.has_cached_origin_for(live_start_time)
                    ):
                        break
                    try:
                        ok = await asyncio.to_thread(
                            self._stream_recorder.keepalive_cached_origin, live_start_time
                        )
                    except Exception as exc:
                        self._logger.debug(f'Origin keepalive probe raised error; stopping: {repr(exc)}')
                        break
                    if not ok:
                        self._logger.debug(
                            f'Origin keepalive probe failed (live_start_time={live_start_time}); stopping'
                        )
                        break
            except asyncio.CancelledError:
                pass
            except Exception as exc:
                self._logger.debug(f'Origin keepalive task stopped unexpectedly: {repr(exc)}')

        self._origin_keepalive_task = asyncio.create_task(_keepalive_loop())

    def _notify_skip_state_changed(self, state: Optional[Dict[str, Any]]) -> None:
        cb = self.on_skip_state_changed
        if callable(cb):
            try:
                cb(int(self._live.room_id), state)
            except Exception as exc:
                self._logger.warning(f'on_skip_state_changed callback failed: {repr(exc)}')

    def restore_skip_state(
        self,
        *,
        live_start_time: int,
        auto_resume_on_title_change: bool = True,
        skipped_title: str = '',
        delete_files: bool = True,
    ) -> None:
        live_start = int(live_start_time or 0)
        if live_start <= 0:
            return
        self._skipping_current_live = True
        self._skipped_live_start_time = live_start
        self._skip_auto_resume_on_title_change = bool(auto_resume_on_title_change)
        self._skipped_title = str(skipped_title or '').strip()
        self._skip_delete_files = bool(delete_files)
        self._logger.info(
            f'Restored persisted skip_current_live state '
            f'(live_start_time={live_start}, '
            f'auto_resume_on_title_change={self._skip_auto_resume_on_title_change})'
        )

    def _clear_skip_state(self) -> None:
        was_skipping = self._skipping_current_live or self._skipped_live_start_time is not None
        self._stop_origin_keepalive()
        self._skipping_current_live = False
        self._skipped_live_start_time = None
        self._skip_auto_resume_on_title_change = False
        self._skipped_title = ''
        self._skip_delete_files = True
        if was_skipping:
            self._notify_skip_state_changed(None)

    async def _start_internal_danmaku_collection(
        self,
        live_start: int,
        *,
        preserve_external_xmls: Optional[List[str]] = None,
    ) -> List[str]:
        if self._danmaku_receiver.stopped:
            self._danmaku_receiver.start()
        self._danmaku_dumper.set_live_start_time(live_start)
        room_archive_dir = os.path.join(self.danmaku_archive_dir, str(self._live.room_id))
        os.makedirs(room_archive_dir, exist_ok=True)
        if not self._internal_session_token:
            self._internal_session_token = (
                f'live_{live_start or int(time.time())}_{uuid.uuid4().hex[:8]}'
            )
            self._internal_seg_index = 0

        if preserve_external_xmls:
            copied_sources: Set[str] = set()
            for xml_path in preserve_external_xmls:
                if not xml_path or not xml_path.lower().endswith('.xml'):
                    continue
                norm_key = os.path.normcase(os.path.abspath(xml_path))
                if norm_key in copied_sources:
                    continue
                copied_sources.add(norm_key)
                try:
                    if os.path.isfile(xml_path) and os.path.getsize(xml_path) > 0:
                        seg_path = os.path.join(
                            room_archive_dir,
                            f'tmp_{self._internal_session_token}_seg{self._internal_seg_index}.xml',
                        )
                        self._internal_seg_index += 1
                        shutil.copy2(xml_path, seg_path)
                        self._danmaku_dumper.register_internal_file(seg_path)
                except OSError as exc:
                    self._logger.warning(
                        f"Failed to preserve external danmaku '{xml_path}' to internal archive: {repr(exc)}"
                    )

        next_path = os.path.join(
            room_archive_dir,
            f'tmp_{self._internal_session_token}_seg{self._internal_seg_index}.xml',
        )
        self._internal_seg_index += 1
        await self._danmaku_dumper.start_internal_dump(next_path, int(time.time()))
        self._danmaku_only_active = True
        return self._danmaku_dumper.get_internal_files()

    def _maybe_clear_skip_for_new_live(self, live: Live, *, live_began: bool = False) -> bool:
        if not self._skipping_current_live:
            return True
        new_live_start_time = int(live.room_info.live_start_time or 0)
        if (
            self._skipped_live_start_time is not None
            and new_live_start_time > 0
            and new_live_start_time != self._skipped_live_start_time
        ):
            self._logger.info(
                f'live_start_time changed ({self._skipped_live_start_time} -> {new_live_start_time}); '
                'auto-clearing skip_current_live'
            )
            self._clear_skip_state()
            return True
        if live_began and self._skipped_live_start_time is None:
            self._logger.info('New live began after skip without live_start_time; auto-clearing skip_current_live')
            self._clear_skip_state()
            return True
        return False

    @staticmethod
    def _collect_skip_cleanup_candidates(
        video_files: List[str],
        danmaku_files: List[str],
        raw_danmaku_files: List[str],
        cover_files: List[str],
    ) -> List[str]:
        candidates: List[str] = []
        seen: Set[str] = set()

        def _add(path: Optional[str]) -> None:
            if not path:
                return
            key = os.path.normcase(os.path.abspath(path))
            if key not in seen:
                seen.add(key)
                candidates.append(path)

        for vpath in video_files:
            stem, _ = os.path.splitext(vpath)
            _add(vpath)
            _add(playlist_path(vpath))
            _add(danmaku_path(vpath))
            _add(raw_danmaku_path(vpath))
            _add(f'{stem}.raw.xml')
            _add(record_metadata_path(vpath))
            _add(extra_metadata_path(vpath))
            _add(ffmpeg_metadata_path(vpath))
            _add(f'{stem}.ffmpeg.meta')
            _add(f'{stem}.part.mp4')
            for ext in ('jpg', 'jpeg', 'png', 'webp'):
                _add(f'{stem}.{ext}')
                _add(f'{stem}_orig.{ext}')

        for p in (*danmaku_files, *raw_danmaku_files, *cover_files):
            _add(p)

        return candidates

    async def _delete_file_with_retry(self, path: str) -> bool:
        for attempt in range(4):
            try:
                if not os.path.isfile(path):
                    return False
                os.remove(path)
                return True
            except FileNotFoundError:
                return False
            except PermissionError:
                if attempt < 3:
                    await asyncio.sleep(0.05 * (attempt + 1))
                else:
                    raise
        return False

    async def skip_current_live(
        self,
        *,
        delete_files: bool = True,
        auto_resume_on_title_change: bool = True,
        before_delete: Optional[Callable[[List[str]], None]] = None,
    ) -> Dict[str, Any]:
        if not self._recording and not self._live.is_living():
            raise ValueError('房間目前未開播且未在錄製中，無法跳過本場')

        if self._skipping_current_live and not self._recording:
            self._skip_auto_resume_on_title_change = bool(auto_resume_on_title_change)
            self._skip_delete_files = bool(delete_files)
            if not self._skipped_title:
                self._skipped_title = str(self._live.room_info.title or '').strip()
            if self._skipped_live_start_time:
                self._notify_skip_state_changed(
                    {
                        'live_start_time': float(self._skipped_live_start_time),
                        'auto_resume_on_title_change': self._skip_auto_resume_on_title_change,
                        'skipped_title': self._skipped_title,
                        'delete_files': self._skip_delete_files,
                    }
                )
            return {
                'skipping_current_live': True,
                'skipped_live_start_time': self._skipped_live_start_time,
                'auto_resume_on_title_change': self._skip_auto_resume_on_title_change,
                'delete_files': bool(delete_files),
                'deleted_files': [],
                'failed_deletes': [],
                'video_files': [],
                'internal_danmaku_active': self._danmaku_only_active,
                'internal_danmaku_files': self._danmaku_dumper.get_internal_files(),
            }

        live_start = int(self._live.room_info.live_start_time or 0)
        if live_start > 0:
            self._last_live_start_time = live_start
        self._skipping_current_live = True
        self._skipped_live_start_time = live_start if live_start > 0 else None
        self._skip_auto_resume_on_title_change = bool(auto_resume_on_title_change)
        self._skipped_title = str(self._live.room_info.title or '').strip()
        self._skip_delete_files = bool(delete_files)
        self._logger.info(
            f'Skipping current live (live_start_time={self._skipped_live_start_time}, '
            f'delete_files={delete_files}, auto_resume_on_title_change={self._skip_auto_resume_on_title_change})'
        )

        video_files: List[str] = list(self._stream_recorder.get_files())
        rec_path = self._stream_recorder.recording_path
        if rec_path and rec_path not in video_files:
            video_files.append(rec_path)
        danmaku_files: List[str] = list(self._danmaku_dumper.get_files())
        raw_danmaku_files: List[str] = list(self._session_raw_danmaku_files)
        cover_files: List[str] = list(self._session_cover_files)

        if self._recording:
            self._cover_downloader.disable()
            self._suppressing_skip_events = bool(delete_files)
            try:
                self._recording = False
                await self._stream_recorder.stop()
                if self.save_raw_danmaku:
                    self._raw_danmaku_dumper.disable()
                    with suppress(Exception):
                        await self._raw_danmaku_dumper._stop_dumping()
                    self._raw_danmaku_receiver.stop()
                await self._danmaku_dumper.detach_stream_and_stop_external()
                self._stream_recorder.remove_listener(self)
                self._stream_recorder.reset_health_counters()
            finally:
                self._suppressing_skip_events = False

            for p in self._stream_recorder.get_files():
                if p not in video_files:
                    video_files.append(p)
            for p in self._danmaku_dumper.get_files():
                if p not in danmaku_files:
                    danmaku_files.append(p)
            for p in self._session_raw_danmaku_files:
                if p not in raw_danmaku_files:
                    raw_danmaku_files.append(p)
            for p in self._session_cover_files:
                if p not in cover_files:
                    cover_files.append(p)

        await self._start_internal_danmaku_collection(
            live_start,
            preserve_external_xmls=danmaku_files if delete_files else None,
        )

        self._stream_recorder.clear_files()
        self._danmaku_dumper.clear_files()
        self._session_raw_danmaku_files.clear()
        self._session_cover_files.clear()

        deleted_files: List[str] = []
        failed_deletes: List[str] = []
        if delete_files:
            if before_delete is not None and video_files:
                with suppress(Exception):
                    before_delete(list(video_files))
            candidates = self._collect_skip_cleanup_candidates(
                video_files, danmaku_files, raw_danmaku_files, cover_files
            )
            for path in candidates:
                if not os.path.isfile(path):
                    continue
                try:
                    if await self._delete_file_with_retry(path):
                        deleted_files.append(path)
                        self._logger.info(f"Deleted skipped-live artifact: '{path}'")
                except Exception as exc:
                    failed_deletes.append(path)
                    self._logger.warning(f"Failed to delete skipped-live artifact '{path}': {repr(exc)}")

        if live_start > 0:
            self._start_origin_keepalive(live_start)

        if self._skipped_live_start_time:
            self._notify_skip_state_changed(
                {
                    'live_start_time': float(self._skipped_live_start_time),
                    'auto_resume_on_title_change': self._skip_auto_resume_on_title_change,
                    'skipped_title': self._skipped_title,
                    'delete_files': self._skip_delete_files,
                }
            )

        return {
            'skipping_current_live': self._skipping_current_live,
            'skipped_live_start_time': self._skipped_live_start_time,
            'auto_resume_on_title_change': self._skip_auto_resume_on_title_change,
            'delete_files': bool(delete_files),
            'deleted_files': deleted_files,
            'failed_deletes': failed_deletes,
            'video_files': video_files,
            'internal_danmaku_active': self._danmaku_only_active,
            'internal_danmaku_files': self._danmaku_dumper.get_internal_files(),
        }

    async def cancel_skip_current_live(self) -> Dict[str, Any]:
        was_skipping = self._skipping_current_live
        self._stop_origin_keepalive()
        self._clear_skip_state()
        preserve_internal = False
        if self._danmaku_only_active:
            await self._danmaku_dumper.stop_internal_dump()
            self._danmaku_only_active = False
            preserve_internal = True
        resumed = False
        if not self.stopped and not self._recording and self._live.is_living():
            self._stream_available = True
            await self._start_recording(preserve_internal_danmaku=preserve_internal)
            resumed = True
        if was_skipping:
            self._logger.info(f'Cancelled skip_current_live (resumed_recording={resumed})')
        return {
            'skipping_current_live': False,
            'skipped_live_start_time': None,
            'resumed_recording': resumed,
        }

    def get_recording_files(self) -> Iterator[str]:
        if self._stream_recorder.recording_path:
            yield self._stream_recorder.recording_path
        if self._danmaku_dumper.dumping_path:
            yield self._danmaku_dumper.dumping_path

    def get_video_files(self) -> Iterator[str]:
        yield from self._stream_recorder.get_files()

    def get_danmaku_files(self) -> Iterator[str]:
        yield from self._danmaku_dumper.get_files()

    def can_cut_stream(self) -> bool:
        return self._stream_recorder.can_cut_stream()

    def cut_stream(self) -> bool:
        return self._stream_recorder.cut_stream()

    def get_health_snapshot(self) -> Dict[str, Any]:
        return self._stream_recorder.get_health_snapshot()

    async def on_live_began(self, live: Live) -> None:
        self._logger.info('The live has began')
        new_live_start = int(live.room_info.live_start_time or 0)
        if (
            new_live_start > 0
            and self._last_live_start_time > 0
            and new_live_start != self._last_live_start_time
        ):
            self._stream_recorder.clear_origin_cache()
        if new_live_start > 0:
            self._last_live_start_time = new_live_start
        if not self._maybe_clear_skip_for_new_live(live, live_began=True):
            self._logger.info('Skipping current live; ignoring live_began for same live_start_time')
            return
        if self._danmaku_only_active:
            await self._finish_danmaku_only_session()
        matched = self._match_title(live.room_info.title)
        if matched is not None:
            self._title_filtered = True
            self._matched_title_filter = matched
            self._logger.info(
                f'Skipping recording on live_began because title matched filter pattern ({matched!r}): {live.room_info.title!r}'
            )
            return
        self._clear_title_filter_state()
        self._live.reset_hevc_fallback()
        self._print_live_info()
        await self._start_recording()

    async def on_live_ended(self, live: Live) -> None:
        self._logger.info('The live has ended')
        self._stop_origin_keepalive()
        was_danmaku_only = self._danmaku_only_active
        self._clear_title_filter_state()
        self._live.reset_hevc_fallback()
        self._stream_recorder.clear_origin_cache()
        self._last_live_start_time = 0
        await asyncio.sleep(3)
        if was_danmaku_only or self._danmaku_only_active:
            await self._finish_danmaku_only_session()
        if self._skipping_current_live:
            self._logger.info('Live ended; auto-clearing skip_current_live')
            self._clear_skip_state()
        self._stream_available = False
        self._stream_recorder.stream_available_time = None
        await self._stop_recording()
        self._print_waiting_message()

    async def on_live_stream_available(self, live: Live) -> None:
        self._logger.debug('The live stream becomes available')
        if self._skipping_current_live:
            if not self._maybe_clear_skip_for_new_live(live):
                self._logger.debug('Skipping current live; ignoring live_stream_available')
                return
            if self._danmaku_only_active:
                await self._finish_danmaku_only_session()
        matched = self._match_title(live.room_info.title)
        if matched is not None:
            self._title_filtered = True
            self._matched_title_filter = matched
            self._logger.info(
                f'Skipping recording on live_stream_available because title matched filter pattern ({matched!r}): {live.room_info.title!r}'
            )
            return
        self._clear_title_filter_state()
        self._stream_available = True
        self._stream_recorder.stream_available_time = await live.get_timestamp()
        if not self._recording:
            await self._start_recording()
            return
        await self._stream_recorder.start()

    async def on_live_stream_reset(self, live: Live) -> None:
        self._logger.warning('The live stream has been reset')
        self._stop_origin_keepalive()
        new_live_start = int(live.room_info.live_start_time or 0)
        prev_live_start = self._last_live_start_time or (self._skipped_live_start_time or 0)
        if new_live_start > 0 and prev_live_start > 0 and new_live_start != prev_live_start:
            self._stream_recorder.clear_origin_cache()
        if new_live_start > 0:
            self._last_live_start_time = new_live_start
        if self._skipping_current_live:
            if not self._maybe_clear_skip_for_new_live(live):
                self._logger.debug('Skipping current live (same live_start_time); ignoring live_stream_reset')
                return
            if self._danmaku_only_active:
                await self._finish_danmaku_only_session()
        matched = self._match_title(live.room_info.title)
        if matched is not None:
            self._title_filtered = True
            self._matched_title_filter = matched
            self._logger.info(
                f'Skipping recording on live_stream_reset because title matched filter pattern ({matched!r}): {live.room_info.title!r}'
            )
            return
        self._clear_title_filter_state()
        if not self._recording:
            self._stream_available = True
            await self._start_recording()

    async def on_room_changed(self, room_info: RoomInfo) -> None:
        self._print_changed_room_info(room_info)
        self._stream_recorder.update_progress_bar_info()
        if not self.stopped and self._live.is_living() and self._skipping_current_live:
            if self._skip_auto_resume_on_title_change:
                new_title = str(room_info.title or '').strip()
                if new_title and new_title != self._skipped_title:
                    matched = self._match_title(new_title)
                    if matched is None:
                        self._logger.info(
                            f'Title changed during skip_current_live '
                            f'({self._skipped_title!r} -> {new_title!r}); auto-resuming recording'
                        )
                        await self.cancel_skip_current_live()
                    else:
                        self._logger.info(
                            f'Title changed during skip_current_live '
                            f'({self._skipped_title!r} -> {new_title!r}), '
                            f'still matched filter pattern ({matched!r}); keeping skip'
                        )
                        self._skipped_title = new_title
                        if self._skipped_live_start_time:
                            self._notify_skip_state_changed(
                                {
                                    'live_start_time': float(self._skipped_live_start_time),
                                    'auto_resume_on_title_change': self._skip_auto_resume_on_title_change,
                                    'skipped_title': self._skipped_title,
                                    'delete_files': self._skip_delete_files,
                                }
                            )
            return
        if not self.stopped and self._live.is_living() and not self._skipping_current_live:
            matched = self._match_title(room_info.title)
            if matched is not None:
                self._title_filtered = True
                self._matched_title_filter = matched
                if self._recording:
                    self._logger.info(
                        f'Room title changed to {room_info.title!r}, matched filter pattern ({matched!r}); '
                        'stopping recording and keeping recorded files'
                    )
                    await self._stop_recording()
                else:
                    self._logger.info(
                        f'Room title changed to {room_info.title!r}, matched filter pattern ({matched!r}); '
                        'continuing to skip recording'
                    )
            else:
                self._clear_title_filter_state()
                if not self._recording:
                    self._logger.info(
                        f'Room title changed to {room_info.title!r}, no longer matched filter patterns; '
                        'starting recording'
                    )
                    self._stream_available = True
                    await self._start_recording()

    async def on_video_file_created(self, path: str, record_start_time: int) -> None:
        if self._suppressing_skip_events:
            return
        await self._emit('video_file_created', self, path)

    async def on_video_file_completed(self, path: str) -> None:
        if self._suppressing_skip_events:
            return
        await self._emit('video_file_completed', self, path)

    async def on_danmaku_file_created(self, path: str) -> None:
        if self._suppressing_skip_events:
            return
        await self._emit('danmaku_file_created', self, path)

    async def on_danmaku_file_completed(self, path: str) -> None:
        if self._suppressing_skip_events:
            return
        await self._emit('danmaku_file_completed', self, path)

    async def on_raw_danmaku_file_created(self, path: str) -> None:
        if path and path not in self._session_raw_danmaku_files:
            self._session_raw_danmaku_files.append(path)
        if self._suppressing_skip_events:
            return
        await self._emit('raw_danmaku_file_created', self, path)

    async def on_raw_danmaku_file_completed(self, path: str) -> None:
        if self._suppressing_skip_events:
            return
        await self._emit('raw_danmaku_file_completed', self, path)

    async def on_cover_image_downloaded(self, path: str) -> None:
        if path and path not in self._session_cover_files:
            self._session_cover_files.append(path)
        if self._suppressing_skip_events:
            return
        await self._emit('cover_image_downloaded', self, path)

    async def on_stream_recording_completed(self) -> None:
        self._logger.debug('Stream recording completed')
        await self._stop_recording()

    async def _do_start(self) -> None:
        for emitter in (self._live_monitor, self._danmaku_dumper, self._raw_danmaku_dumper, self._cover_downloader):
            emitter.add_listener(self)
        self._logger.debug('Started recorder')
        self._print_live_info()
        if self._live.is_living():
            keep_skip = (
                self._skipping_current_live
                and not self._maybe_clear_skip_for_new_live(self._live)
            )
            if keep_skip and self._skip_auto_resume_on_title_change and self._skipped_title:
                current_title = str(self._live.room_info.title or '').strip()
                if current_title and current_title != self._skipped_title:
                    matched = self._match_title(current_title)
                    if matched is None:
                        self._logger.info(
                            f'Title changed during downtime while skipping '
                            f'({self._skipped_title!r} -> {current_title!r}); auto-resuming recording'
                        )
                        self._clear_skip_state()
                        keep_skip = False
                    else:
                        self._logger.info(
                            f'Title changed during downtime while skipping '
                            f'({self._skipped_title!r} -> {current_title!r}), '
                            f'still matched filter pattern ({matched!r}); keeping skip'
                        )
                        self._skipped_title = current_title
                        live_start_for_notify = (
                            self._skipped_live_start_time
                            or int(self._live.room_info.live_start_time or 0)
                        )
                        if live_start_for_notify:
                            self._notify_skip_state_changed(
                                {
                                    'live_start_time': float(live_start_for_notify),
                                    'auto_resume_on_title_change': self._skip_auto_resume_on_title_change,
                                    'skipped_title': self._skipped_title,
                                    'delete_files': self._skip_delete_files,
                                }
                            )
            if keep_skip:
                live_start = int(self._live.room_info.live_start_time or 0)
                if live_start > 0:
                    self._last_live_start_time = live_start
                if not self._skipped_title:
                    self._skipped_title = str(self._live.room_info.title or '').strip()
                self._logger.info(
                    'Skipping current live (restored/active skip state); '
                    'starting internal danmaku-only collection without video recording'
                )
                if not self._danmaku_only_active:
                    internal_files = await self._start_internal_danmaku_collection(live_start)
                else:
                    internal_files = self._danmaku_dumper.get_internal_files()
                if live_start > 0:
                    self._start_origin_keepalive(live_start)
                cb = self.on_restored_danmaku_only
                if callable(cb):
                    try:
                        cb(int(self._live.room_id), list(internal_files))
                    except Exception as exc:
                        self._logger.warning(f'on_restored_danmaku_only callback failed: {repr(exc)}')
            else:
                if self._danmaku_only_active:
                    await self._finish_danmaku_only_session()
                matched = self._match_title()
                if matched is not None:
                    self._title_filtered = True
                    self._matched_title_filter = matched
                    self._logger.info(
                        f'Skipping recording because title matched filter pattern ({matched!r}): {self._live.room_info.title!r}'
                    )
                else:
                    self._clear_title_filter_state()
                    self._stream_available = True
                    await self._start_recording()
        else:
            if self._skipping_current_live:
                self._logger.info('Live is not active on startup; clearing stale skip_current_live state')
                self._clear_skip_state()
            self._clear_title_filter_state()
            self._print_waiting_message()

    async def _finish_danmaku_only_session(self) -> None:
        if not self._danmaku_only_active:
            return
        internal_files = await self._danmaku_dumper.stop_internal_dump()
        self._danmaku_receiver.stop()
        self._danmaku_only_active = False
        self._internal_session_token = ''
        self._internal_seg_index = 0
        self._logger.info(
            f'Danmaku-only session finished ({len(internal_files)} internal segment(s))'
        )
        await self._emit('danmaku_only_session_finished', self, internal_files)
        self._danmaku_dumper.clear_internal_files()
        self._danmaku_dumper.freeze_statistics()

    async def _do_stop(self) -> None:
        self._stop_origin_keepalive()
        if self._title_filter_eval_task is not None and not self._title_filter_eval_task.done():
            self._title_filter_eval_task.cancel()
        self._clear_title_filter_state()
        if self._danmaku_only_active:
            await self._finish_danmaku_only_session()
        await self._stop_recording()
        for emitter in (self._live_monitor, self._danmaku_dumper, self._raw_danmaku_dumper, self._cover_downloader):
            emitter.remove_listener(self)
        self._logger.debug('Stopped recorder')

    async def _start_recording(self, *, preserve_internal_danmaku: bool = False) -> None:
        if self._recording:
            return
        if not preserve_internal_danmaku:
            if self._danmaku_only_active:
                await self._finish_danmaku_only_session()
            else:
                self._danmaku_dumper.clear_internal_files()
                self._internal_session_token = ''
                self._internal_seg_index = 0
        self._clear_title_filter_state()
        self._recording = True
        if self.save_raw_danmaku:
            self._raw_danmaku_dumper.enable()
            self._raw_danmaku_receiver.start()
        self._danmaku_dumper.enable()
        if self._danmaku_receiver.stopped:
            self._danmaku_receiver.start()
        self._stream_recorder.reset_health_counters()
        self._stream_recorder.add_listener(self)
        self._cover_downloader.enable()

        await self._prepare()
        if self._stream_available:
            await self._stream_recorder.start()

        self._logger.info('Started recording')
        await self._emit('recording_started', self)

    async def _stop_recording(self) -> None:
        if not self._recording:
            return
        self._recording = False
        await self._stream_recorder.stop()
        if self.save_raw_danmaku:
            self._raw_danmaku_dumper.disable()
            self._raw_danmaku_receiver.stop()
        self._danmaku_dumper.disable()
        self._danmaku_receiver.stop()
        self._cover_downloader.disable()
        self._stream_recorder.remove_listener(self)

        if self._stopped:
            self._logger.info('Recording Cancelled')
            await self._emit('recording_cancelled', self)
        else:
            self._logger.info('Recording Finished')
            await self._emit('recording_finished', self)
        self._danmaku_dumper.clear_internal_files()
        self._internal_session_token = ''
        self._internal_seg_index = 0
        self._stream_recorder.reset_health_counters()

    async def _prepare(self) -> None:
        self._danmaku_dumper.set_live_start_time(self._live.room_info.live_start_time)
        self._danmaku_dumper.clear_files()
        self._stream_recorder.clear_files()
        self._session_cover_files.clear()
        self._session_raw_danmaku_files.clear()

    def _print_waiting_message(self) -> None:
        self._logger.info('Waiting... until the live starts')

    def _print_live_info(self) -> None:
        r, u = self._live.room_info, self._live.user_info
        start = str(datetime.fromtimestamp(r.live_start_time)) if r.live_start_time > 0 else 'NULL'
        self._logger.info(
            f'\n================================== User Info ==================================\n'
            f'user id          : {u.uid}\nuser name        : {u.name}\ngender           : {u.gender}\n'
            f'---------------------------------- Room Info ----------------------------------\n'
            f'title            : {r.title}\ncover            : {r.cover}\n'
            f'online           : {humanize.intcomma(r.online)}\nlive status      : {r.live_status.name}\n'
            f'live start time  : {start}\nroom id          : {r.room_id}\n'
            f"short room id    : {r.short_room_id or 'NULL'}\narea id          : {r.area_id}\n"
            f'area name        : {r.area_name}\nparent area id   : {r.parent_area_id}\n'
            f'parent area name : {r.parent_area_name}\ntags             : {r.tags}\n'
            f'description      :\n{r.description}\n'
            f'===============================================================================\n'
        )

    def _print_changed_room_info(self, r: RoomInfo) -> None:
        self._logger.info(
            f'\n================================= Room Change =================================\n'
            f'title            : {r.title}\narea id          ：{r.area_id}\n'
            f'area name        : {r.area_name}\nparent area id   : {r.parent_area_id}\n'
            f'parent area name : {r.parent_area_name}\n'
            f'===============================================================================\n'
        )


bind_properties(
    Recorder,
    '_stream_recorder',
    readonly=(
        'real_stream_format', 'real_quality_number', 'stream_url', 'stream_host', 'is_transcoded',
        'dl_total', 'dl_rate', 'rec_elapsed', 'rec_total', 'rec_rate',
        'recording_path', 'metadata', 'stream_profile',
    ),
    writable=(
        'stream_format', 'recording_mode', 'quality_number', 'fmp4_stream_timeout',
        'buffer_size', 'read_timeout', 'disconnection_timeout',
        'out_dir', 'path_template', 'filesize_limit', 'duration_limit', 'convert_filename_to_tw',
        'prefer_origin_stream',
    ),
)
bind_properties(
    Recorder,
    '_danmaku_dumper',
    readonly=('danmu_total', 'danmu_rate'),
    writable=('danmu_uname', 'record_gift_send', 'record_free_gifts', 'record_guard_buy', 'record_super_chat'),
)
bind_properties(
    Recorder, '_cover_downloader', writable=('save_cover', 'cover_save_strategy', 'cover_widescreen')
)
