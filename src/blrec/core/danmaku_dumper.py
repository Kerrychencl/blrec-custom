import asyncio
import html
import os
from contextlib import suppress
from decimal import Decimal
from typing import Any, Iterator, List, Optional

from loguru import logger
from tenacity import AsyncRetrying, retry_if_not_exception_type, stop_after_attempt

from blrec import __github__, __prog__, __version__
from blrec.bili.live import Live
from blrec.core.models import GiftSendMsg, GuardBuyMsg, SuperChatMsg, UserToastMsg
from blrec.danmaku.io import DanmakuWriter
from blrec.danmaku.models import (
    Danmu,
    GiftSendRecord,
    GuardBuyRecord,
    Metadata,
    SuperChatRecord,
    UserToast,
)
from blrec.event.event_emitter import EventEmitter, EventListener
from blrec.exception import exception_callback, submit_exception
from blrec.logging.context import async_task_with_logger_context
from blrec.path import danmaku_path
from blrec.utils.mixins import SwitchableMixin

from .danmaku_receiver import DanmakuReceiver, DanmuMsg
from .statistics import Statistics
from .stream_recorder import StreamRecorder, StreamRecorderEventListener

__all__ = 'DanmakuDumper', 'DanmakuDumperEventListener'


class DanmakuDumperEventListener(EventListener):
    async def on_danmaku_file_created(self, path: str) -> None: ...
    async def on_danmaku_file_completed(self, path: str) -> None: ...


class DanmakuDumper(
    EventEmitter[DanmakuDumperEventListener],
    StreamRecorderEventListener,
    SwitchableMixin,
):
    def __init__(
        self,
        live: Live,
        stream_recorder: StreamRecorder,
        danmaku_receiver: DanmakuReceiver,
        *,
        danmu_uname: bool = False,
        record_gift_send: bool = False,
        record_free_gifts: bool = False,
        record_guard_buy: bool = False,
        record_super_chat: bool = False,
    ) -> None:
        super().__init__()
        self._logger_context = {'room_id': live.room_id}
        self._logger = logger.bind(**self._logger_context)
        self._live = live
        self._stream_recorder = stream_recorder
        self._receiver = danmaku_receiver
        self.danmu_uname = danmu_uname
        self.record_gift_send = record_gift_send
        self.record_free_gifts = record_free_gifts
        self.record_guard_buy = record_guard_buy
        self.record_super_chat = record_super_chat
        self._lock: asyncio.Lock = asyncio.Lock()
        self._path: Optional[str] = None
        self._files: List[str] = []
        self._internal_mode: bool = False
        self._internal_files: List[str] = []
        self._statistics = Statistics(interval=60)
        self._last_reported_lost_duration: float = 0.0

    @property
    def danmu_total(self) -> int:
        return self._statistics.count

    @property
    def danmu_rate(self) -> float:
        return self._statistics.rate

    @property
    def elapsed(self) -> float:
        return self._statistics.elapsed

    @property
    def dumping_path(self) -> Optional[str]:
        return self._path

    def _do_enable(self) -> None:
        self._stream_recorder.add_listener(self)
        if not self._internal_files:
            self._statistics.reset()
        self._logger.debug('Enabled danmaku dumper')

    def _do_disable(self) -> None:
        self._stream_recorder.remove_listener(self)
        task = getattr(self, '_dump_task', None)
        if task is not None:
            asyncio.create_task(self._stop_dumping(task))
        self._statistics.freeze()
        self._logger.debug('Disabled danmaku dumper')

    def set_live_start_time(self, time: int) -> None:
        self._live_start_time = time

    def has_file(self) -> bool:
        return bool(self._files)

    def get_files(self) -> Iterator[str]:
        yield from self._files

    def clear_files(self) -> None:
        self._files.clear()

    def has_internal_files(self) -> bool:
        return bool(self._internal_files)

    def get_internal_files(self) -> List[str]:
        return list(self._internal_files)

    def clear_internal_files(self) -> None:
        self._internal_files.clear()

    def register_internal_file(self, path: str) -> None:
        if not path:
            return
        norm_new = os.path.normcase(os.path.abspath(path))
        for existing in self._internal_files:
            if os.path.normcase(os.path.abspath(existing)) == norm_new:
                return
        self._internal_files.append(path)

    async def detach_stream_and_stop_external(self) -> None:
        self._stream_recorder.remove_listener(self)
        with self._enabled_lock:
            self._enabled = False
        async with self._lock:
            await self._stop_dumping()
            self._path = None

    def freeze_statistics(self) -> None:
        self._statistics.freeze()

    async def start_internal_dump(self, internal_xml_path: str, record_start_time: int) -> None:
        async with self._lock:
            await self._stop_dumping()
            if self._statistics.frozen:
                self._statistics.reset()
            parent = os.path.dirname(internal_xml_path)
            if parent:
                os.makedirs(parent, exist_ok=True)
            self._internal_mode = True
            self._delta = 0.0
            self._last_reported_lost_duration = 0.0
            self._record_start_time = record_start_time
            self._stream_recording_interrupted = False
            self._path = internal_xml_path
            self.register_internal_file(internal_xml_path)
            self._dump_task = asyncio.create_task(self._do_dump(emit_events=False))
            self._dump_task.add_done_callback(exception_callback)

    async def stop_internal_dump(self) -> List[str]:
        async with self._lock:
            await self._stop_dumping()
            self._internal_mode = False
            self._path = None
            return list(self._internal_files)

    async def on_video_file_created(self, video_path: str, record_start_time: int) -> None:
        async with self._lock:
            self._internal_mode = False
            self._delta = 0.0
            self._last_reported_lost_duration = 0.0
            self._record_start_time = record_start_time
            self._stream_recording_interrupted = False
            self._path = danmaku_path(video_path)
            self._files.append(self._path)
            await self._stop_dumping()
            self._dump_task = asyncio.create_task(self._do_dump())
            self._dump_task.add_done_callback(exception_callback)

    async def on_video_file_completed(self, video_path: str) -> None:
        async with self._lock:
            await self._stop_dumping()
            self._path = None

    async def on_stream_recording_interrupted(self, timestamp: float, duration: float) -> None:
        self._interrupted_timestamp = timestamp
        self._duration = duration
        self._stream_recording_interrupted = True
        self._logger.debug(f'Stream recording interrupted, timestamp: {timestamp}, duration: {duration}')

    async def on_stream_recording_recovered(self, timestamp: float) -> None:
        self._recovered_timestamp = timestamp
        self._delta += -float(Decimal(str(timestamp)) - Decimal(str(self._interrupted_timestamp)))
        self._stream_recording_interrupted = False
        self._logger.debug(f'Stream recording recovered, timestamp: {timestamp}, delta: {self._delta}')

    async def on_duration_lost(self, duration: float) -> None:
        self._logger.debug(f'Total duration lost: ≈ {duration} s')
        reported = float(duration)
        inc = max(0.0, reported - self._last_reported_lost_duration)
        self._last_reported_lost_duration = max(self._last_reported_lost_duration, reported)
        if not self._stream_recording_interrupted and inc > 0:
            self._delta -= inc

    async def _stop_dumping(self, target: Optional[asyncio.Task[Any]] = None) -> None:
        task = target if target is not None else getattr(self, '_dump_task', None)
        if task is None:
            return
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        if getattr(self, '_dump_task', None) is task:
            with suppress(AttributeError):
                del self._dump_task  # type: ignore

    @async_task_with_logger_context
    async def _do_dump(self, *, emit_events: bool = True) -> None:
        path = self._path
        assert path is not None
        self._logger.debug('Started dumping danmaku')
        try:
            async with DanmakuWriter(path) as writer:
                self._logger.info(f"Danmaku file created: '{path}'")
                if emit_events:
                    await self._emit('danmaku_file_created', path)
                await writer.write_metadata(self._make_metadata())
                async for attempt in AsyncRetrying(
                    retry=retry_if_not_exception_type((asyncio.CancelledError)),
                    stop=stop_after_attempt(3),
                ):
                    with attempt:
                        try:
                            await self._dumping_loop(writer)
                        except Exception as e:
                            submit_exception(e)
                            raise
        finally:
            self._logger.info(f"Danmaku file completed: '{path}'")
            if emit_events:
                await self._emit('danmaku_file_completed', path)
            self._logger.debug('Stopped dumping danmaku')

    async def _dumping_loop(self, writer: DanmakuWriter) -> None:
        while True:
            msg = await self._receiver.get_message()
            if isinstance(msg, DanmuMsg):
                await writer.write_danmu(self._make_danmu(msg))
                self._statistics.submit(1)
            elif isinstance(msg, UserToastMsg):
                await writer.write_user_toast(self._make_user_toast(msg))
            elif isinstance(msg, GiftSendMsg):
                if self.record_gift_send:
                    record = self._make_gift_send_record(msg)
                    if self.record_free_gifts or not record.is_free_gift():
                        await writer.write_gift_send_record(record)
            elif isinstance(msg, GuardBuyMsg):
                if self.record_guard_buy:
                    await writer.write_guard_buy_record(self._make_guard_buy_record(msg))
            elif isinstance(msg, SuperChatMsg):
                if self.record_super_chat:
                    await writer.write_super_chat_record(self._make_super_chat_record(msg))
            else:
                self._logger.warning(f'Unsupported message type: {repr(msg)}')

    def _make_metadata(self) -> Metadata:
        r = self._live.room_info
        return Metadata(
            user_name=self._live.user_info.name,
            room_id=r.room_id,
            room_title=r.title,
            area=r.area_name,
            parent_area=r.parent_area_name,
            live_start_time=r.live_start_time,
            record_start_time=self._record_start_time,
            recorder=f'{__prog__} v{__version__} {__github__}',
        )

    def _make_danmu(self, msg: DanmuMsg) -> Danmu:
        text = html.escape(f'{msg.uname}: {msg.text}' if self.danmu_uname else msg.text, quote=False)
        return Danmu(
            stime=self._calc_stime(msg.date / 1000), mode=msg.mode, size=msg.size, color=msg.color,
            date=msg.date, pool=msg.pool, uid_hash=msg.uid_hash, uid=msg.uid, uname=msg.uname,
            dmid=msg.dmid, text=text,
        )

    def _make_gift_send_record(self, msg: GiftSendMsg) -> GiftSendRecord:
        return GiftSendRecord(
            ts=self._calc_stime(msg.timestamp), uid=msg.uid, user=msg.uname,
            giftname=msg.gift_name, giftcount=msg.count, cointype=msg.coin_type, price=msg.price,
            red_pocket=msg.is_red_pocket,
        )

    def _make_guard_buy_record(self, msg: GuardBuyMsg) -> GuardBuyRecord:
        return GuardBuyRecord(
            ts=self._calc_stime(msg.timestamp), uid=msg.uid, user=msg.uname,
            giftname=msg.gift_name, count=msg.count, price=msg.price, level=msg.guard_level,
        )

    def _make_super_chat_record(self, msg: SuperChatMsg) -> SuperChatRecord:
        return SuperChatRecord(
            ts=self._calc_stime(msg.timestamp), uid=msg.uid, user=msg.uname,
            price=msg.price * msg.rate, time=msg.time, message=msg.message,
        )

    def _make_user_toast(self, msg: UserToastMsg) -> UserToast:
        return UserToast(
            ts=self._calc_stime(msg.start_time), uid=msg.uid, user=msg.username,
            unit=msg.unit, count=msg.num, price=msg.price, role=msg.role_name,
            level=msg.guard_level, msg=msg.toast_msg,
        )

    def _calc_stime(self, timestamp: float) -> float:
        if self._stream_recording_interrupted:
            return self._duration
        return max(timestamp * 1000 - self._record_start_time * 1000 + self._delta * 1000, 0) / 1000
