import asyncio
import io
import os
import threading
import time
import logging
from abc import ABC, abstractmethod
from datetime import datetime
from concurrent.futures import Future
from contextlib import suppress
from threading import Event, Thread
from typing import Any, Dict, Iterator, List, Optional, Tuple, Union

import requests
import urllib3
from loguru import logger
from reactivex import abc
from reactivex.typing import StartableFactory, StartableTarget

from blrec.bili.live import Live
from blrec.bili.live_monitor import LiveMonitor
from blrec.bili.typing import QualityNumber, StreamFormat
from blrec.event.event_emitter import EventEmitter, EventListener
from blrec.flv import operators as flv_ops
from blrec.flv.operators import StreamProfile
from blrec.flv.utils import format_timestamp
from blrec.hls import operators as hls_ops
from blrec.setting.typing import RecordingMode
from blrec.utils.mixins import AsyncCooperationMixin, AsyncStoppableMixin, bind_properties
from blrec.utils.url import is_transcoded_stream_url

from . import operators as core_ops
from .metadata_provider import MetadataProvider
from .path_provider import PathProvider
from .stream_param_holder import StreamParamHolder

__all__ = ('StreamRecorderImpl',)

logging.getLogger(urllib3.__name__).setLevel(logging.WARNING)


class StreamRecorderEventListener(EventListener):
    async def on_video_file_created(self, path: str, record_start_time: int) -> None: ...
    async def on_video_file_completed(self, path: str) -> None: ...
    async def on_stream_recording_interrupted(self, timestamp: float, duration: float) -> None: ...
    async def on_stream_recording_recovered(self, timestamp: float) -> None: ...
    async def on_duration_lost(self, duration: float) -> None: ...
    async def on_stream_recording_completed(self) -> None: ...


class StreamRecorderImpl(
    EventEmitter[StreamRecorderEventListener],
    AsyncCooperationMixin,
    AsyncStoppableMixin,
    ABC,
):
    _STALL_TIMEOUT_SEC: float = 90.0
    _STALL_RESTART_COOLDOWN_SEC: float = 600.0
    _STALL_CHECK_INTERVAL_SEC: float = 5.0

    def __init__(
        self,
        live: Live,
        live_monitor: LiveMonitor,
        out_dir: str,
        path_template: str,
        *,
        stream_format: StreamFormat = 'flv',
        recording_mode: RecordingMode = 'standard',
        quality_number: QualityNumber = 10000,
        buffer_size: Optional[int] = None,
        read_timeout: Optional[int] = None,
        disconnection_timeout: Optional[int] = None,
        filesize_limit: int = 0,
        duration_limit: int = 0,
        convert_filename_to_tw: bool = False,
        prefer_origin_stream: bool = True,
    ) -> None:
        super().__init__()
        self._logger_context = {'room_id': live.room_id}
        self._logger = logger.bind(**self._logger_context)

        self._live = live
        self._live_monitor = live_monitor
        self._session = requests.Session()
        self._recording_mode = recording_mode
        self._buffer_size = buffer_size or io.DEFAULT_BUFFER_SIZE
        self._read_timeout = read_timeout or 3
        self._filesize_limit = filesize_limit
        self._duration_limit = duration_limit

        self._stream_param_holder = StreamParamHolder(
            stream_format=stream_format, quality_number=quality_number
        )
        self._stream_url_resolver = core_ops.StreamURLResolver(
            live,
            self._session,
            live_monitor,
            self._stream_param_holder,
            prefer_origin_stream=prefer_origin_stream,
        )
        self._progress_bar = core_ops.ProgressBar(live)
        self._metadata_provider = MetadataProvider(live, self)
        self._path_provider = PathProvider(
            live,
            out_dir,
            path_template,
            convert_filename_to_tw=convert_filename_to_tw,
        )
        self._rec_statistics = core_ops.SizedStatistics()
        self._dl_statistics: Union[core_ops.StreamStatistics, core_ops.SizedStatistics]
        self._request_exception_handler = core_ops.RequestExceptionHandler(self._stream_url_resolver)
        self._connection_error_handler = core_ops.ConnectionErrorHandler(
            live, disconnection_timeout=disconnection_timeout
        )
        self._exception_handler = core_ops.ExceptionHandler()

        self._subscription: abc.DisposableBase
        self._completed: bool = False
        self._restarting: bool = False
        self._restart_lock: asyncio.Lock = asyncio.Lock()
        self._restart_done: asyncio.Event = asyncio.Event()
        self._restart_done.set()
        self._stall_stop_event: Event = Event()
        self._stall_monitor_thread: Optional[Thread] = None
        self._last_progress_count: int = 0
        self._last_progress_time: float = 0.0
        self._last_stall_restart_time: float = 0.0
        self._reconnect_count: int = 0
        self._stall_restart_count: int = 0
        self._lost_duration_sec: float = 0.0
        self._is_transcoded: bool = False
        self._threads: List[Thread] = []
        self._files: List[str] = []
        self._stream_profile: StreamProfile = {}
        self._record_start_time: Optional[int] = None
        self._stream_available_time: Optional[int] = None
        self._hls_stream_available_time: Optional[int] = None

    @property
    def record_start_time(self) -> Optional[int]:
        return self._record_start_time

    @property
    def stream_available_time(self) -> Optional[int]:
        return self._stream_available_time

    @stream_available_time.setter
    def stream_available_time(self, ts: Optional[int]) -> None:
        self._stream_available_time = ts

    @property
    def hls_stream_available_time(self) -> Optional[int]:
        return self._hls_stream_available_time

    @hls_stream_available_time.setter
    def hls_stream_available_time(self, ts: Optional[int]) -> None:
        self._hls_stream_available_time = ts

    @property
    def dl_total(self) -> int:
        return self._dl_statistics.count

    @property
    def dl_rate(self) -> float:
        return self._dl_statistics.rate

    @property
    def rec_elapsed(self) -> float:
        return self._rec_statistics.elapsed

    @property
    def rec_total(self) -> int:
        return self._rec_statistics.count

    @property
    def rec_rate(self) -> float:
        return self._rec_statistics.rate

    @property
    def recording_mode(self) -> RecordingMode:
        return self._recording_mode

    @property
    def real_quality_number(self) -> Optional[QualityNumber]:
        return None if self.stopped else self._stream_param_holder.real_quality_number

    @property
    def is_transcoded(self) -> bool:
        return self._is_transcoded

    def _update_transcoded_from_urls(self, *urls: str) -> None:
        self._is_transcoded = any(is_transcoded_stream_url(u) for u in urls if u)

    @property
    def filesize_limit(self) -> int:
        return self._filesize_limit

    @filesize_limit.setter
    def filesize_limit(self, value: int) -> None:
        self._filesize_limit = value

    @property
    def duration_limit(self) -> int:
        return self._duration_limit

    @duration_limit.setter
    def duration_limit(self, value: int) -> None:
        self._duration_limit = value

    @property
    def read_timeout(self) -> int:
        return self._read_timeout

    @read_timeout.setter
    def read_timeout(self, value: int) -> None:
        self._read_timeout = value

    @property
    def buffer_size(self) -> int:
        return self._buffer_size

    @buffer_size.setter
    def buffer_size(self, value: int) -> None:
        self._buffer_size = value

    @property
    def recording_path(self) -> Optional[str]:
        return ''

    @property
    def metadata(self) -> Optional[Union[flv_ops.MetaData, hls_ops.MetaData]]:
        return None

    @property
    def stream_profile(self) -> StreamProfile:
        return self._stream_profile

    def has_file(self) -> bool:
        return bool(self._files)

    def get_files(self) -> Iterator[str]:
        yield from iter(self._files)

    def clear_files(self) -> None:
        self._files.clear()

    def can_cut_stream(self) -> bool:
        return False

    def cut_stream(self) -> bool:
        return False

    def clear_origin_cache(self) -> None:
        self._stream_url_resolver.clear_origin_cache()

    def has_cached_origin_for(self, live_start_time: int) -> bool:
        resolver = getattr(self, '_stream_url_resolver', None)
        if resolver is None or not hasattr(resolver, 'has_cached_origin_for'):
            return False
        return bool(resolver.has_cached_origin_for(live_start_time))

    def keepalive_cached_origin(self, live_start_time: int) -> bool:
        resolver = getattr(self, '_stream_url_resolver', None)
        if resolver is None or not hasattr(resolver, 'keepalive_cached_origin'):
            return False
        return bool(resolver.keepalive_cached_origin(live_start_time))

    def update_progress_bar_info(self) -> None:
        self._progress_bar.update_bar_info()

    def get_health_snapshot(self) -> Dict[str, Any]:
        lost_segments = 0
        playlist_dumper = getattr(self, '_playlist_dumper', None)
        if playlist_dumper is not None:
            try:
                lost_segments = max(0, int(getattr(playlist_dumper, 'num_of_segments_lost', 0) or 0))
            except Exception:
                lost_segments = 0
        return {
            'reconnect_count': max(0, int(self._reconnect_count)),
            'stall_restart_count': max(0, int(self._stall_restart_count)),
            'lost_segments': lost_segments,
            'lost_duration_sec': round(max(0.0, float(self._lost_duration_sec)), 3),
        }

    def reset_health_counters(self) -> None:
        self._reconnect_count = 0
        self._stall_restart_count = 0
        self._lost_duration_sec = 0.0
        self._is_transcoded = False
        playlist_dumper = getattr(self, '_playlist_dumper', None)
        if playlist_dumper is not None and hasattr(playlist_dumper, '_num_of_segments_lost'):
            try:
                playlist_dumper._num_of_segments_lost = 0
            except Exception:
                pass

    def _reset(self) -> None:
        self._files.clear()
        self._stream_profile = {}
        self._record_start_time = None
        self._completed = False
        if not self._restarting:
            self.reset_health_counters()

    def _get_stall_timeout(self) -> float:
        raw = os.environ.get('BLREC_STALL_TIMEOUT_SEC')
        if raw is None or not raw.strip():
            return self._STALL_TIMEOUT_SEC
        try:
            return float(raw)
        except ValueError:
            self._logger.warning(f'Invalid BLREC_STALL_TIMEOUT_SEC={raw!r}, using default {self._STALL_TIMEOUT_SEC}')
            return self._STALL_TIMEOUT_SEC

    def _start_stall_monitor(self) -> None:
        timeout = self._get_stall_timeout()
        if timeout <= 0:
            return
        self._stall_stop_event.clear()
        self._last_progress_count = self._rec_statistics.count
        self._last_progress_time = time.monotonic()
        thread = Thread(
            target=self._stall_monitor_loop,
            args=(timeout,),
            daemon=True,
            name=f'StallMonitor::{self._live.room_id}',
        )
        self._stall_monitor_thread = thread
        thread.start()

    async def _stop_stall_monitor(self) -> None:
        self._stall_stop_event.set()
        thread = self._stall_monitor_thread
        self._stall_monitor_thread = None
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            await self._loop.run_in_executor(None, thread.join, 5)

    def _on_stall_restart_done(self, future: Future[Any]) -> None:
        with suppress(Exception):
            exc = future.exception()
            if exc is not None:
                self._logger.warning(f'Stall recovery restart failed: {repr(exc)}')

    def _stall_monitor_loop(self, stall_timeout: float) -> None:
        with logger.contextualize(room_id=self._live.room_id):
            while not self._stall_stop_event.wait(self._STALL_CHECK_INTERVAL_SEC):
                if self.stopped or self._restarting:
                    continue
                if self._connection_error_handler.waiting:
                    self._last_progress_time = time.monotonic()
                    continue
                count = self._rec_statistics.count
                now = time.monotonic()
                if count > self._last_progress_count:
                    self._last_progress_count = count
                    self._last_progress_time = now
                    continue
                if count <= 0 and not self._files:
                    self._last_progress_time = now
                    continue
                stalled_for = now - self._last_progress_time
                if stalled_for < stall_timeout:
                    continue
                if (
                    self._last_stall_restart_time > 0.0
                    and (now - self._last_stall_restart_time) < self._STALL_RESTART_COOLDOWN_SEC
                ):
                    continue
                self._last_stall_restart_time = now
                self._stall_restart_count += 1
                self._logger.warning(
                    f'Stream recording stalled for {stalled_for:.1f}s with no new bytes '
                    f'(rec_total={count}), restarting stream recorder...'
                )
                try:
                    future = self._run_coroutine(self.restart(keep_statistics=True))
                    future.add_done_callback(self._on_stall_restart_done)
                except RuntimeError:
                    pass
                return

    async def _stop_pipeline(self) -> None:
        await self._stop_stall_monitor()
        self._stream_param_holder.cancel()
        self._thread_factory('StreamRecorderDisposer')(self._dispose).start()
        for thread in self._threads:
            await self._loop.run_in_executor(None, thread.join, 30)
        self._threads.clear()
        self._on_stop()

    async def restart(self, *, keep_statistics: bool = True) -> None:
        if self.stopped or self._restarting or self._restart_lock.locked():
            return
        async with self._restart_lock:
            if self.stopped or self._restarting:
                return
            self._restarting = True
            self._restart_done.clear()
            self._logger.debug('Restarting stream recorder...')
            saved_files: List[str] = list(self._files) if keep_statistics else []
            dl_snap: Optional[Tuple[int, float]] = None
            rec_snap: Optional[Tuple[int, float]] = None
            try:
                if keep_statistics:
                    self._dl_statistics.freeze()
                    self._rec_statistics.freeze()
                    dl_stat = self._dl_statistics._statistics
                    rec_stat = self._rec_statistics._statistics
                    dl_snap = (dl_stat._count, dl_stat._start_time)
                    rec_snap = (rec_stat._count, rec_stat._start_time)

                await self._stop_pipeline()
                if self.stopped:
                    self._logger.debug('Stream recorder restart aborted due to stop')
                    return

                self._stream_url_resolver.reset()
                self._on_start()
                self._reset()
                if keep_statistics and saved_files:
                    self._files.extend(saved_files)
                self._run()

                if keep_statistics and dl_snap is not None and rec_snap is not None:
                    dl_count, dl_start = dl_snap
                    rec_count, rec_start = rec_snap
                    dl_stat = self._dl_statistics._statistics
                    rec_stat = self._rec_statistics._statistics
                    dl_stat._count += dl_count
                    dl_stat._last_count += dl_count
                    if dl_start > 0.0:
                        dl_stat._start_time = dl_start
                    rec_stat._count += rec_count
                    rec_stat._last_count += rec_count
                    if rec_start > 0.0:
                        rec_stat._start_time = rec_start

                self._logger.debug('Restarted stream recorder')
            finally:
                self._restarting = False
                self._restart_done.set()
                if not self.stopped and (
                    self._stall_monitor_thread is None or not self._stall_monitor_thread.is_alive()
                ):
                    self._start_stall_monitor()

    async def _do_start(self) -> None:
        self._logger.debug('Starting stream recorder...')
        self._on_start()
        self._reset()
        self._run()
        self._start_stall_monitor()
        self._logger.debug('Started stream recorder')

    async def _do_stop(self) -> None:
        self._logger.debug('Stopping stream recorder...')
        if self._restarting:
            self._stall_stop_event.set()
            await self._restart_done.wait()
        else:
            await self._stop_pipeline()
        self._logger.debug('Stopped stream recorder')

    def _on_start(self) -> None:
        pass

    def _on_stop(self) -> None:
        pass

    @abstractmethod
    def _run(self) -> None:
        raise NotImplementedError()

    def _thread_factory(self, name: str) -> StartableFactory:
        def factory(target: StartableTarget) -> Thread:
            def run() -> None:
                with logger.contextualize(room_id=self._live.room_id):
                    target()

            thread = Thread(target=run, daemon=True, name=f'{name}::{self._live.room_id}')
            self._threads.append(thread)
            return thread

        return factory

    def _dispose(self) -> None:
        if hasattr(self, '_subscription'):
            self._subscription.dispose()
        if hasattr(self, '_subscription'):
            del self._subscription
        self._on_completed()

    def _on_completed(self) -> None:
        if self._completed:
            return
        self._completed = True
        self._dl_statistics.freeze()
        self._rec_statistics.freeze()
        if not self._restarting:
            self._emit_event('stream_recording_completed')

    def _on_profile_updated(self, profile: StreamProfile) -> None:
        self._logger.debug(f'Stream profile: {profile}')
        self._stream_profile = profile

    def _on_video_file_opened(self, args: Tuple[str, int]) -> None:
        self._logger.info(f"Video file created: '{args[0]}'")
        self._files.append(args[0])
        self._record_start_time = args[1]
        self._emit_event('video_file_created', *args)

    def _on_video_file_closed(self, path: str) -> None:
        self._logger.info(f"Video file completed: '{path}'")
        self._emit_event('video_file_completed', path)

    def _on_recording_interrupted(self, args: Tuple[float, float]) -> None:
        timestamp, duration = args
        self._reconnect_count += 1
        dt = datetime.fromtimestamp(timestamp).isoformat()
        dur = format_timestamp(int(duration * 1000))
        self._logger.warning(f'Recording interrupted, datetime: {dt}, duration: {dur}')
        self._emit_event('stream_recording_interrupted', timestamp, duration)

    def _on_recording_recovered(self, timestamp: float) -> None:
        dt = datetime.fromtimestamp(timestamp).isoformat()
        self._logger.warning(f'Recording recovered, datetime: {dt}')
        self._emit_event('stream_recording_recovered', timestamp)

    def _on_duration_lost(self, duration: float) -> None:
        try:
            self._lost_duration_sec = max(self._lost_duration_sec, float(duration))
        except Exception:
            pass
        self._logger.warning(f'Total duration lost: ≈ {duration} s')
        self._emit_event('duration_lost', duration)

    def _emit_event(self, name: str, *args: Any, **kwds: Any) -> None:
        self._call_coroutine(self._emit(name, *args, **kwds))


bind_properties(
    StreamRecorderImpl,
    '_stream_url_resolver',
    readonly=('stream_url', 'stream_host'),
    writable=('prefer_origin_stream',),
)
bind_properties(
    StreamRecorderImpl,
    '_path_provider',
    writable=('out_dir', 'path_template', 'convert_filename_to_tw'),
)
bind_properties(StreamRecorderImpl, '_stream_param_holder', readonly=('stream_format',), writable=('quality_number',))
bind_properties(StreamRecorderImpl, '_connection_error_handler', writable=('disconnection_timeout',))
