import asyncio
import random
import time
from contextlib import suppress
from typing import Any, Dict, Optional

from loguru import logger

from blrec.exception import exception_callback
from blrec.logging.context import async_task_with_logger_context

from ..event.event_emitter import EventEmitter, EventListener
from ..history.danmaku_index import _RED_POCKET_KEYWORDS, _guard_event_months
from ..utils.mixins import SwitchableMixin
from .danmaku_client import DanmakuClient, DanmakuCommand, DanmakuListener
from .helpers import extract_formats
from .live import Live
from .models import LiveStatus, RoomInfo
from .typing import Danmaku

__all__ = 'LiveMonitor', 'LiveEventListener'


class LiveEventListener(EventListener):
    async def on_live_status_changed(self, current_status: LiveStatus, previous_status: LiveStatus) -> None: ...
    async def on_live_began(self, live: Live) -> None: ...
    async def on_live_ended(self, live: Live) -> None: ...
    async def on_live_stream_available(self, live: Live) -> None: ...
    async def on_live_stream_reset(self, live: Live) -> None: ...
    async def on_room_changed(self, room_info: RoomInfo) -> None: ...
    async def on_offline_revenue_received(self, live: Live, payload: Dict[str, Any]) -> None: ...


class LiveMonitor(EventEmitter[LiveEventListener], DanmakuListener, SwitchableMixin):
    def __init__(self, danmaku_client: DanmakuClient, live: Live) -> None:
        super().__init__()
        self._logger_context = {'room_id': live.room_id}
        self._logger = logger.bind(**self._logger_context)
        self._danmaku_client = danmaku_client
        self._live = live

    def _init_status(self) -> None:
        self._previous_status = self._live.room_info.live_status
        living = self._live.is_living()
        self._status_count = 2 if living else 0
        self._stream_available = living
        self._last_live_start_time = int(self._live.room_info.live_start_time or 0) if living else 0

    def _do_enable(self) -> None:
        self._init_status()
        self._danmaku_client.add_listener(self)
        self._polling_task = asyncio.create_task(self._poll_live_status())
        self._polling_task.add_done_callback(exception_callback)
        self._logger.debug('Enabled live monitor')

    def _do_disable(self) -> None:
        self._danmaku_client.remove_listener(self)
        polling = getattr(self, '_polling_task', None)
        checking = getattr(self, '_checking_task', None)
        if polling is not None:
            asyncio.create_task(self._cancel_task('_polling_task', polling))
        if checking is not None:
            asyncio.create_task(self._cancel_task('_checking_task', checking))
        self._logger.debug('Disabled live monitor')

    def _start_checking(self) -> None:
        task = asyncio.create_task(self._check_if_stream_available())
        self._checking_task = task
        task.add_done_callback(exception_callback)
        asyncio.get_running_loop().call_later(
            1800, lambda t=task: asyncio.create_task(self._cancel_task('_checking_task', t))
        )

    async def _cancel_task(self, attr_name: str, target: Optional[asyncio.Task[Any]] = None) -> None:
        task = target if target is not None else getattr(self, attr_name, None)
        if task is None:
            return
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        if getattr(self, attr_name, None) is task:
            with suppress(AttributeError):
                delattr(self, attr_name)

    async def on_client_reconnected(self) -> None:
        self._logger.info('The Danmaku Client Reconnected')
        await self._live.update_room_info()
        current_status = self._live.room_info.live_status
        if current_status == self._previous_status:
            if current_status == LiveStatus.LIVE:
                self._logger.debug('Simulating stream reset event')
                await self._handle_status_change(current_status)
        elif current_status == LiveStatus.LIVE:
            self._logger.debug('Simulating live began event')
            await self._handle_status_change(current_status)
            self._logger.debug('Simulating live stream available event')
            await self._handle_status_change(current_status)
        else:
            self._logger.debug('Simulating live ended event')
            await self._handle_status_change(current_status)

    async def on_danmaku_received(self, danmu: Danmaku) -> None:
        cmd = danmu.get('cmd', '')
        if cmd == DanmakuCommand.LIVE.value:
            await self._live.update_room_info()
            await self._handle_status_change(LiveStatus.LIVE)
        elif cmd == DanmakuCommand.PREPARING.value:
            await self._live.update_room_info()
            await self._handle_status_change(LiveStatus.ROUND if danmu.get('round') == 1 else LiveStatus.PREPARING)
        elif cmd == DanmakuCommand.ROOM_CHANGE.value:
            await self._live.update_room_info()
            await self._emit('room_changed', self._live.room_info)
        elif not self._live.is_living():
            try:
                await self._handle_offline_revenue(str(cmd or ''), danmu)
            except Exception as e:
                self._logger.debug(f'Failed to parse offline revenue danmaku ({cmd}): {repr(e)}')

    @staticmethod
    def _is_red_pocket_gift_name(gift_name: str, uname: str) -> bool:
        name = str(gift_name or '').strip()
        if name in ('红包', '紅包'):
            return True
        if any(kw in name for kw in _RED_POCKET_KEYWORDS):
            return True
        if str(uname or '').strip() == '哔哩哔哩直播' and ('红包' in name or '紅包' in name):
            return True
        return False

    @staticmethod
    def _parse_guard_level(raw_level: Any, role_name: str = '') -> int:
        try:
            lvl = int(str(raw_level or '').strip())
            if lvl in (1, 2, 3):
                return lvl
        except (TypeError, ValueError):
            pass
        text = str(role_name or '').strip()
        if '总督' in text or '總督' in text:
            return 1
        if '提督' in text:
            return 2
        if '舰长' in text or '艦長' in text:
            return 3
        return 0

    async def _handle_offline_revenue(self, cmd: str, danmu: Danmaku) -> None:
        import blrec.setting  # noqa: F401
        from blrec.core.models import GiftSendMsg, GuardBuyMsg, SuperChatMsg, UserToastMsg

        cmd_base = cmd.split(':', 1)[0]
        if cmd_base == 'POPULARITY_RED_POCKET_NEW':
            return
        room_id = int(self._live.room_id)
        user_name = str(getattr(self._live.user_info, 'name', '') or '')

        if cmd_base == 'GUARD_BUY':
            msg = GuardBuyMsg.from_danmu(danmu)
            guard_level = self._parse_guard_level(msg.guard_level, msg.gift_name)
            guard_months = max(1, int(msg.count or 1))
            revenue_yuan = round((int(msg.price or 0) * guard_months) / 1000.0, 2)
            event_ts = float(msg.timestamp) if msg.timestamp > 0 else time.time()
            payload = {
                'room_id': room_id,
                'user_name': user_name,
                'event_ts': event_ts,
                'kind': 'guard',
                'uid': int(msg.uid or 0),
                'sender_name': str(msg.uname or ''),
                'title': str(msg.gift_name or '').strip(),
                'guard_level': guard_level,
                'guard_months': guard_months,
                'count': guard_months,
                'revenue_yuan': revenue_yuan,
                'source_cmd': 'guard',
                'dedup_key': f'guard:{room_id}:{msg.uid}:{guard_level}:{int(event_ts)}:{guard_months}',
            }
            await self._emit('offline_revenue_received', self._live, payload)
            return

        if cmd_base in ('USER_TOAST_MSG', 'USER_TOAST_MSG_V2'):
            msg = (
                UserToastMsg.from_danmu(danmu)
                if cmd_base == 'USER_TOAST_MSG'
                else UserToastMsg.from_danmu_v2(danmu)
            )
            guard_level = self._parse_guard_level(msg.guard_level, msg.role_name)
            guard_months = _guard_event_months(msg.num, msg.unit)
            revenue_yuan = round(int(msg.price or 0) / 1000.0, 2)
            event_ts = float(msg.start_time) if msg.start_time > 0 else time.time()
            title = str(msg.toast_msg or msg.role_name or '').strip()
            payload = {
                'room_id': room_id,
                'user_name': user_name,
                'event_ts': event_ts,
                'kind': 'guard',
                'uid': int(msg.uid or 0),
                'sender_name': str(msg.username or ''),
                'title': title,
                'guard_level': guard_level,
                'guard_months': guard_months,
                'count': guard_months,
                'revenue_yuan': revenue_yuan,
                'source_cmd': 'toast_v2' if cmd_base == 'USER_TOAST_MSG_V2' else 'toast',
                'dedup_key': f'toast:{room_id}:{msg.uid}:{guard_level}:{int(event_ts)}:{guard_months}:{int(msg.price or 0)}',
            }
            await self._emit('offline_revenue_received', self._live, payload)
            return

        if cmd_base == 'SUPER_CHAT_MESSAGE':
            msg = SuperChatMsg.from_danmu(danmu)
            revenue_yuan = round(float(msg.price or 0.0), 2)
            if revenue_yuan <= 0.0:
                return
            event_ts = float(msg.timestamp) if msg.timestamp > 0 else time.time()
            data = danmu.get('data') or {}
            sc_id = str(data.get('id') or '').strip()
            title = str(msg.message or msg.gift_name or '醒目留言').strip()
            dedup_key = (
                f'sc:{room_id}:{sc_id}'
                if sc_id
                else f'sc:{room_id}:{msg.uid}:{int(event_ts)}:{int(round(revenue_yuan * 100))}:{title[:32]}'
            )
            payload = {
                'room_id': room_id,
                'user_name': user_name,
                'event_ts': event_ts,
                'kind': 'sc',
                'uid': int(msg.uid or 0),
                'sender_name': str(msg.uname or ''),
                'title': title,
                'guard_level': 0,
                'guard_months': 0,
                'count': max(1, int(msg.count or 1)),
                'revenue_yuan': revenue_yuan,
                'source_cmd': 'sc',
                'dedup_key': dedup_key,
            }
            await self._emit('offline_revenue_received', self._live, payload)
            return

        if cmd_base in ('SEND_GIFT', 'SEND_GIFT_V2'):
            msgs = (
                [GiftSendMsg.from_danmu(danmu)]
                if cmd_base == 'SEND_GIFT'
                else GiftSendMsg.from_danmu_v2(danmu)
            )
            for msg in msgs:
                if str(msg.coin_type or '').strip().lower() != 'gold':
                    continue
                if int(msg.price or 0) <= 0 or msg.is_red_pocket:
                    continue
                if self._is_red_pocket_gift_name(msg.gift_name, msg.uname):
                    continue
                count = max(1, int(msg.count or 1))
                revenue_yuan = round((int(msg.price) * count) / 1000.0, 2)
                if revenue_yuan <= 0.0:
                    continue
                event_ts = float(msg.timestamp) if msg.timestamp > 0 else time.time()
                dedup_key = (
                    f'gift:{room_id}:{msg.tid}'
                    if msg.tid
                    else f'gift:{room_id}:{msg.uid}:{int(event_ts)}:{msg.gift_name}:{count}:{int(msg.price)}'
                )
                payload = {
                    'room_id': room_id,
                    'user_name': user_name,
                    'event_ts': event_ts,
                    'kind': 'gift',
                    'uid': int(msg.uid or 0),
                    'sender_name': str(msg.uname or ''),
                    'title': str(msg.gift_name or '').strip(),
                    'guard_level': 0,
                    'guard_months': 0,
                    'count': count,
                    'revenue_yuan': revenue_yuan,
                    'source_cmd': 'gift',
                    'dedup_key': dedup_key,
                }
                await self._emit('offline_revenue_received', self._live, payload)

    async def _handle_status_change(self, current_status: LiveStatus) -> None:
        prev_status = self._previous_status
        self._previous_status = current_status
        self._logger.debug(f'Live status changed from {prev_status.name} to {current_status.name}')
        await self._emit('live_status_changed', current_status, prev_status)

        if current_status != LiveStatus.LIVE:
            self._status_count = 0
            self._stream_available = False
            self._last_live_start_time = 0
            if prev_status == LiveStatus.LIVE:
                await self._emit('live_ended', self._live)
            await self._cancel_task('_checking_task')
        else:
            new_live_start_time = int(self._live.room_info.live_start_time or 0)
            prev_live_start_time = getattr(self, '_last_live_start_time', 0)
            live_start_changed = (
                new_live_start_time > 0
                and prev_live_start_time > 0
                and new_live_start_time != prev_live_start_time
            )
            if new_live_start_time > 0:
                self._last_live_start_time = new_live_start_time
            self._status_count += 1
            if self._status_count == 1:
                assert prev_status != LiveStatus.LIVE
                await self._live.update_user_info(force=True)
                await self._emit('live_began', self._live)
                self._start_checking()
            elif self._status_count == 2:
                assert prev_status == LiveStatus.LIVE
                if live_start_changed:
                    self._logger.info(
                        f'Detected live_start_time change ({prev_live_start_time} -> {new_live_start_time}); '
                        'emitting live_stream_reset'
                    )
                    await self._emit('live_stream_reset', self._live)
            elif self._status_count > 2:
                assert prev_status == LiveStatus.LIVE
                await self._emit('live_stream_reset', self._live)

        self._logger.debug(f'Number of sequential LIVE status: {self._status_count}')

    async def check_live_status(self) -> None:
        self._logger.debug('Checking live status...')
        try:
            await self._check_live_status()
        except Exception as e:
            self._logger.warning(f'Failed to check live status: {repr(e)}')
        self._logger.debug('Done checking live status')

    async def _check_live_status(self) -> None:
        await self._live.update_room_info()
        current_status = self._live.room_info.live_status
        if current_status != self._previous_status:
            await self._handle_status_change(current_status)
        else:
            if current_status == LiveStatus.LIVE:
                new_live_start_time = int(self._live.room_info.live_start_time or 0)
                prev_live_start_time = getattr(self, '_last_live_start_time', 0)
                if (
                    new_live_start_time > 0
                    and prev_live_start_time > 0
                    and new_live_start_time != prev_live_start_time
                ):
                    self._logger.info(
                        f'Detected live_start_time change during polling '
                        f'({prev_live_start_time} -> {new_live_start_time}); emitting live_stream_reset'
                    )
                    self._last_live_start_time = new_live_start_time
                    await self._emit('live_stream_reset', self._live)
                elif new_live_start_time > 0:
                    self._last_live_start_time = new_live_start_time
            await self._live.update_user_info()

    @async_task_with_logger_context
    async def _poll_live_status(self) -> None:
        self._logger.debug('Started polling live status')
        while True:
            try:
                await asyncio.sleep(600 + random.randrange(-60, 60))
                await self._check_live_status()
            except asyncio.CancelledError:
                self._logger.debug('Cancelled polling live status')
                break
            except Exception as e:
                self._logger.warning(f'Failed to poll live status: {repr(e)}')
        self._logger.debug('Stopped polling live status')

    @async_task_with_logger_context
    async def _check_if_stream_available(self) -> None:
        self._logger.debug('Started checking if stream available')
        while True:
            try:
                streams = await self._live.get_live_streams()
                if streams:
                    self._logger.debug('live stream available')
                    self._stream_available = True
                    self._live._no_flv_stream = not extract_formats(streams, 'flv')
                    await self._emit('live_stream_available', self._live)
                    break
            except asyncio.CancelledError:
                self._logger.debug('Cancelled checking if stream available')
                break
            except Exception as e:
                self._logger.warning(f'Failed to check if stream available: {repr(e)}')
            await asyncio.sleep(1)
        self._logger.debug('Stopped checking if stream available')
