import asyncio
import time
from typing import Any, Dict, Iterator, Optional, Type

from loguru import logger

from blrec.bili.live import Live
from blrec.bili.live_monitor import LiveMonitor
from blrec.bili.typing import QualityNumber, StreamFormat
from blrec.event.event_emitter import EventEmitter
from blrec.setting.typing import RecordingMode
from blrec.utils.libc import malloc_trim
from blrec.utils.mixins import AsyncStoppableMixin, bind_properties

from .flv_stream_recorder_impl import FLVStreamRecorderImpl
from .hls_stream_recorder_impl import HLSStreamRecorderImpl
from .stream_recorder_impl import StreamRecorderEventListener, StreamRecorderImpl

__all__ = 'StreamRecorder', 'StreamRecorderEventListener'


class StreamRecorder(
    StreamRecorderEventListener,
    EventEmitter[StreamRecorderEventListener],
    AsyncStoppableMixin,
):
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
        fmp4_stream_timeout: int = 10,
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
        self.stream_format = stream_format
        self.recording_mode = recording_mode
        self.fmp4_stream_timeout = fmp4_stream_timeout

        cls = self._resolve_impl_class(stream_format, normalize_attr=True)
        self._impl: StreamRecorderImpl = cls(
            live=live,
            live_monitor=live_monitor,
            out_dir=out_dir,
            path_template=path_template,
            quality_number=quality_number,
            buffer_size=buffer_size,
            read_timeout=read_timeout,
            disconnection_timeout=disconnection_timeout,
            filesize_limit=filesize_limit,
            duration_limit=duration_limit,
            convert_filename_to_tw=convert_filename_to_tw,
            prefer_origin_stream=prefer_origin_stream,
        )
        self._impl.add_listener(self)

    def _resolve_impl_class(
        self, stream_format: StreamFormat, *, normalize_attr: bool = False
    ) -> Type[StreamRecorderImpl]:
        if stream_format == 'flv':
            return FLVStreamRecorderImpl
        if stream_format == 'fmp4':
            return HLSStreamRecorderImpl
        self._logger.warning(
            f'The specified stream format ({stream_format}) is '
            'unsupported, will using the stream format (flv) instead.'
        )
        if normalize_attr:
            self.stream_format = 'flv'
        return FLVStreamRecorderImpl

    @property
    def real_stream_format(self) -> Optional[StreamFormat]:
        return None if self.stopped else self._impl.stream_format

    @property
    def stopped(self) -> bool:
        return self._impl.stopped

    def has_file(self) -> bool:
        return self._impl.has_file()

    def get_files(self) -> Iterator[str]:
        yield from self._impl.get_files()

    def clear_files(self) -> None:
        self._impl.clear_files()

    def can_cut_stream(self) -> bool:
        return self._impl.can_cut_stream()

    def cut_stream(self) -> bool:
        return self._impl.cut_stream()

    def get_health_snapshot(self) -> Dict[str, Any]:
        return self._impl.get_health_snapshot()

    def reset_health_counters(self) -> None:
        self._impl.reset_health_counters()

    def clear_origin_cache(self) -> None:
        self._impl.clear_origin_cache()

    def has_cached_origin_for(self, live_start_time: int) -> bool:
        impl = getattr(self, '_impl', None)
        if impl is None or not hasattr(impl, 'has_cached_origin_for'):
            return False
        return bool(impl.has_cached_origin_for(live_start_time))

    def keepalive_cached_origin(self, live_start_time: int) -> bool:
        impl = getattr(self, '_impl', None)
        if impl is None or not hasattr(impl, 'keepalive_cached_origin'):
            return False
        return bool(impl.keepalive_cached_origin(live_start_time))

    def update_progress_bar_info(self) -> None:
        self._impl.update_progress_bar_info()

    async def _do_start(self) -> None:
        self.hls_stream_available_time = None
        stream_format = self.stream_format

        if self._live.has_no_flv_streams():
            if stream_format == 'flv':
                self._logger.warning(
                    'The specified stream format (flv) is not available, '
                    'falling back to stream format (fmp4).'
                )
                stream_format = 'fmp4'
            self.hls_stream_available_time = self.stream_available_time
        elif stream_format == 'fmp4':
            self._logger.info('Waiting for the fmp4 stream becomes available...')
            if await self._wait_fmp4_stream():
                if self.stream_available_time is not None:
                    self.hls_stream_available_time = await self._live.get_timestamp()
            else:
                self._logger.warning(
                    'The specified stream format (fmp4) is not available '
                    f'in {self.fmp4_stream_timeout} seconcds, '
                    'falling back to stream format (flv).'
                )
                stream_format = 'flv'

        self._change_impl(stream_format)
        resolver = getattr(self._impl, '_stream_url_resolver', None)
        if resolver is not None and hasattr(resolver, 'set_origin_quality_wait_sec'):
            resolver.set_origin_quality_wait_sec(max(90.0, float(self.fmp4_stream_timeout)))
        await self._impl.start()

    async def _do_stop(self) -> None:
        await self._impl.stop()
        malloc_trim(0)

    async def on_video_file_created(self, path: str, record_start_time: int) -> None:
        await self._emit('video_file_created', path, record_start_time)

    async def on_video_file_completed(self, path: str) -> None:
        await self._emit('video_file_completed', path)

    async def on_stream_recording_interrupted(self, timestamp: float, duration: float) -> None:
        await self._emit('stream_recording_interrupted', timestamp, duration)

    async def on_stream_recording_recovered(self, timestamp: float) -> None:
        await self._emit('stream_recording_recovered', timestamp)

    async def on_stream_recording_completed(self) -> None:
        await self._emit('stream_recording_completed')

    async def on_duration_lost(self, duration: float) -> None:
        await self._emit('duration_lost', duration)

    async def _wait_fmp4_stream(self) -> bool:
        end_time = time.monotonic() + self.fmp4_stream_timeout
        available = False
        while True:
            try:
                exists = await self._impl._live.has_stream_format('fmp4')
            except Exception:
                available = False
                if time.monotonic() > end_time:
                    return False
            else:
                if not exists:
                    available = False
                    if time.monotonic() > end_time:
                        return False
                elif available:
                    return True
                else:
                    available = True
            await asyncio.sleep(1)

    def _change_impl(self, stream_format: StreamFormat) -> None:
        cls = self._resolve_impl_class(stream_format)
        if self._impl.__class__ == cls:
            return

        self._impl.remove_listener(self)
        sat, hls_sat = self._impl.stream_available_time, self._impl.hls_stream_available_time
        self._impl = cls(
            live=self._impl._live,
            live_monitor=self._impl._live_monitor,
            out_dir=self._impl.out_dir,
            path_template=self._impl.path_template,
            quality_number=self._impl.quality_number,
            buffer_size=self._impl.buffer_size,
            read_timeout=self._impl.read_timeout,
            disconnection_timeout=self._impl.disconnection_timeout,
            filesize_limit=self._impl.filesize_limit,
            duration_limit=self._impl.duration_limit,
            convert_filename_to_tw=self.convert_filename_to_tw,
            prefer_origin_stream=self.prefer_origin_stream,
        )
        self._impl.add_listener(self)
        self._impl.stream_available_time = sat
        self._impl.hls_stream_available_time = hls_sat
        self._logger.debug(f'Changed stream recorder impl to {cls.__name__}')


bind_properties(
    StreamRecorder,
    '_impl',
    readonly=(
        'stream_url', 'stream_host', 'record_start_time', 'dl_total', 'dl_rate',
        'rec_elapsed', 'rec_total', 'rec_rate', 'real_quality_number', 'is_transcoded',
        'recording_path', 'metadata', 'stream_profile',
    ),
    writable=(
        'stream_available_time', 'hls_stream_available_time', 'out_dir', 'path_template',
        'quality_number', 'buffer_size', 'read_timeout', 'disconnection_timeout',
        'filesize_limit', 'duration_limit', 'convert_filename_to_tw', 'prefer_origin_stream',
    ),
)
