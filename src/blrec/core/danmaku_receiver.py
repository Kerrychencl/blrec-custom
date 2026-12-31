import asyncio
import time
from asyncio import Queue, QueueFull
from collections import OrderedDict
from typing import Any, Dict, Final, List, Optional, Tuple

from loguru import logger

from blrec.bili.danmaku_client import DanmakuClient, DanmakuCommand, DanmakuListener
from blrec.bili.live import Live
from blrec.bili.typing import Danmaku
from blrec.exception import exception_callback
from blrec.utils.mixins import StoppableMixin

from .models import DanmuMsg, GiftSendMsg, GuardBuyMsg, SuperChatMsg, UserToastMsg
from .typing import DanmakuMsg

__all__ = ('DanmakuReceiver',)


class _BackupDanmakuBridge(DanmakuListener):
    def __init__(self, receiver: 'DanmakuReceiver') -> None:
        self._receiver = receiver

    async def on_client_connected(self) -> None:
        await self._receiver._on_line_online('backup')

    async def on_client_reconnected(self) -> None:
        await self._receiver._on_line_online('backup')

    async def on_client_disconnected(self) -> None:
        await self._receiver._on_line_offline('backup')

    async def on_error_occurred(self, error: Exception) -> None:
        self._receiver._logger.debug(f'Backup danmaku client error: {repr(error)}')
        await self._receiver._on_line_offline('backup')

    async def on_danmaku_received(self, danmu: Danmaku) -> None:
        await self._receiver._handle_danmaku(danmu, source='backup')


class DanmakuReceiver(DanmakuListener, StoppableMixin):
    _MAX_QUEUE_SIZE: Final[int] = 2000
    _DEDUP_MAX_SIZE: Final[int] = 2048
    _TOAST_DEDUP_WINDOW_SEC: Final[float] = 5.0
    _RED_POCKET_DEDUP_WINDOW_SEC: Final[float] = 30.0
    _DANMU_DEDUP_WINDOW_SEC: Final[float] = 30.0
    _DANMU_WS_TOLERANCE_MS: Final[int] = 500
    _DANMU_HISTORY_TOLERANCE_MS: Final[int] = 2000
    _GIFT_DEDUP_WINDOW_SEC: Final[float] = 30.0
    _GUARD_DEDUP_WINDOW_SEC: Final[float] = 30.0
    _SC_DEDUP_WINDOW_SEC: Final[float] = 120.0
    _SC_TOLERANCE_SEC: Final[int] = 5
    _BACKUP_HOST: Final[str] = 'broadcastlv.chat.bilibili.com'
    _BACKFILL_MIN_GAP_SEC: Final[float] = 1.0
    _BACKFILL_TIMEOUT_SEC: Final[float] = 5.0

    def __init__(self, live: Live, danmaku_client: DanmakuClient) -> None:
        super().__init__()
        self._live = live
        self._logger = logger.bind(room_id=live.room_id)
        self._danmaku_client = danmaku_client
        self._queue: Queue[DanmakuMsg] = Queue(maxsize=self._MAX_QUEUE_SIZE)
        self._recent_toasts: 'OrderedDict[Tuple[object, ...], float]' = OrderedDict()
        self._recent_red_pockets: 'OrderedDict[Tuple[object, ...], float]' = OrderedDict()
        self._recent_danmu: 'OrderedDict[Tuple[object, ...], List[Tuple[int, float]]]' = OrderedDict()
        self._recent_gifts: 'OrderedDict[Tuple[object, ...], float]' = OrderedDict()
        self._recent_gift_counts: 'OrderedDict[Tuple[object, ...], Tuple[Dict[str, int], int, float]]' = OrderedDict()
        self._recent_guards: 'OrderedDict[Tuple[object, ...], float]' = OrderedDict()
        self._recent_super_chats: 'OrderedDict[Tuple[object, ...], List[Tuple[int, float]]]' = OrderedDict()
        self._backup_client: Optional[DanmakuClient] = None
        self._backup_bridge: Optional[_BackupDanmakuBridge] = None
        self._backup_start_task: Optional[asyncio.Task[Any]] = None
        self._primary_online: bool = False
        self._backup_online: bool = False
        self._both_offline_since: Optional[float] = None
        self._backfill_task: Optional[asyncio.Task[Any]] = None

    def _do_start(self) -> None:
        self._danmaku_client.add_listener(self)
        if hasattr(self._danmaku_client, 'set_priority'):
            self._danmaku_client.set_priority(True)
        self._primary_online = bool(getattr(self._danmaku_client, 'is_connected', True))
        self._backup_online = False
        self._both_offline_since = None
        self._ensure_backup_client()
        self._logger.debug('Started danmaku receiver')

    def _do_stop(self) -> None:
        self._danmaku_client.remove_listener(self)
        if hasattr(self._danmaku_client, 'set_priority'):
            self._danmaku_client.set_priority(False)
        self._stop_backup_client()
        if self._backfill_task is not None:
            self._backfill_task.cancel()
            self._backfill_task = None
        self._both_offline_since = None
        self._clear_queue()
        self._logger.debug('Stopped danmaku receiver')

    def _ensure_backup_client(self) -> None:
        if self._stopped:
            return
        if not isinstance(self._danmaku_client, DanmakuClient):
            return
        if self._backup_client is not None:
            return
        if self._danmaku_client.connected_host == self._BACKUP_HOST:
            return
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return
        backup = DanmakuClient(
            self._danmaku_client.session,
            self._danmaku_client.appapi,
            self._danmaku_client.webapi,
            self._live.room_id,
            headers=dict(self._danmaku_client.headers),
            pinned_host=self._BACKUP_HOST,
            token_provider=lambda: self._danmaku_client.danmu_token,
            silent_errors=True,
            priority=True,
        )
        bridge = _BackupDanmakuBridge(self)
        backup.add_listener(bridge)
        self._backup_client = backup
        self._backup_bridge = bridge
        self._backup_start_task = asyncio.create_task(self._start_backup_client(backup))
        self._backup_start_task.add_done_callback(exception_callback)

    async def _start_backup_client(self, backup: DanmakuClient) -> None:
        try:
            await backup.start()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self._logger.debug(f'Failed to start backup danmaku client: {repr(exc)}')

    def _stop_backup_client(self) -> None:
        if self._backup_start_task is not None:
            self._backup_start_task.cancel()
            self._backup_start_task = None
        backup = self._backup_client
        bridge = self._backup_bridge
        self._backup_client = None
        self._backup_bridge = None
        self._backup_online = False
        if backup is not None:
            if bridge is not None:
                backup.remove_listener(bridge)
            try:
                asyncio.get_running_loop()
            except RuntimeError:
                pass
            else:
                task = asyncio.create_task(backup.stop())
                task.add_done_callback(exception_callback)

    async def on_client_connected(self) -> None:
        await self._on_line_online('primary')

    async def on_client_reconnected(self) -> None:
        await self._on_line_online('primary')

    async def on_client_disconnected(self) -> None:
        await self._on_line_offline('primary')

    async def on_error_occurred(self, error: Exception) -> None:
        await self._on_line_offline('primary')

    async def on_client_host_switched(self, host: str) -> None:
        if not self.stopped and host.lower() != self._BACKUP_HOST:
            self._ensure_backup_client()

    async def _on_line_online(self, line: str) -> None:
        if line == 'primary':
            self._primary_online = True
            if (
                not self.stopped
                and getattr(self._danmaku_client, 'connected_host', None) != self._BACKUP_HOST
            ):
                self._ensure_backup_client()
        elif line == 'backup':
            self._backup_online = True

        if self._both_offline_since is not None:
            gap_start = self._both_offline_since
            gap_end = time.time()
            self._both_offline_since = None
            if (gap_end - gap_start) >= self._BACKFILL_MIN_GAP_SEC and not self.stopped:
                self._schedule_backfill(gap_start - 2.0, gap_end + 1.0)

    async def _on_line_offline(self, line: str) -> None:
        if line == 'primary':
            self._primary_online = False
        elif line == 'backup':
            self._backup_online = False

        if not self._primary_online and not self._backup_online:
            if self._both_offline_since is None:
                self._both_offline_since = time.time()

    def _schedule_backfill(self, start_sec: float, end_sec: float) -> None:
        if self._backfill_task is not None and not self._backfill_task.done():
            return
        self._backfill_task = asyncio.create_task(self._backfill_gap(start_sec, end_sec))
        self._backfill_task.add_done_callback(exception_callback)

    async def _backfill_gap(self, start_sec: float, end_sec: float) -> None:
        webapi = getattr(self._live, 'webapi', None) or getattr(self._danmaku_client, 'webapi', None)
        if webapi is None:
            return
        room_id = self._live.room_id
        recovered: List[Tuple[float, DanmakuMsg]] = []

        if hasattr(webapi, 'get_danmaku_history'):
            try:
                hist_data = await asyncio.wait_for(
                    webapi.get_danmaku_history(room_id),
                    timeout=self._BACKFILL_TIMEOUT_SEC,
                )
                if isinstance(hist_data, dict):
                    for bucket in ('room', 'admin'):
                        items = hist_data.get(bucket) or []
                        if not isinstance(items, list):
                            continue
                        for item in items:
                            dm = DanmuMsg.from_history(item)
                            if dm is None:
                                continue
                            ts_sec = dm.date / 1000.0
                            if start_sec <= ts_sec <= end_sec:
                                recovered.append((ts_sec, dm))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._logger.debug(f'Danmaku history backfill failed: {repr(exc)}')

        if hasattr(webapi, 'get_super_chat_list'):
            try:
                sc_data = await asyncio.wait_for(
                    webapi.get_super_chat_list(room_id),
                    timeout=self._BACKFILL_TIMEOUT_SEC,
                )
                if isinstance(sc_data, dict):
                    sc_items = sc_data.get('list') or []
                    if isinstance(sc_items, list):
                        for item in sc_items:
                            sc = SuperChatMsg.from_message_list(item)
                            if sc is None:
                                continue
                            ts_sec = float(sc.timestamp)
                            if start_sec <= ts_sec <= end_sec:
                                recovered.append((ts_sec, sc))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._logger.debug(f'Super chat backfill failed: {repr(exc)}')

        if self.stopped or not recovered:
            return

        recovered.sort(key=lambda pair: pair[0])
        added = 0
        for _, msg in recovered:
            if self._enqueue_if_unique(msg, from_history=True):
                added += 1
        if added > 0:
            self._logger.info(
                f'Backfilled {added} danmaku/SC messages for dual-offline gap '
                f'({start_sec:.1f}..{end_sec:.1f})'
            )

    async def get_message(self) -> DanmakuMsg:
        return await self._queue.get()

    def _is_recent_duplicate(
        self,
        cache: 'OrderedDict[Tuple[object, ...], float]',
        key: Tuple[object, ...],
        window_sec: float,
    ) -> bool:
        now = time.monotonic()
        while cache:
            oldest_key, oldest_ts = next(iter(cache.items()))
            if now - oldest_ts > window_sec:
                cache.pop(oldest_key, None)
            else:
                break
        prev_ts = cache.get(key)
        if prev_ts is not None and now - prev_ts <= window_sec:
            return True
        cache[key] = now
        cache.move_to_end(key)
        while len(cache) > self._DEDUP_MAX_SIZE:
            cache.popitem(last=False)
        return False

    def _is_recent_timestamp_duplicate(
        self,
        cache: 'OrderedDict[Tuple[object, ...], List[Tuple[int, float]]]',
        key: Tuple[object, ...],
        ts_val: int,
        tolerance: int,
        window_sec: float,
    ) -> bool:
        now = time.monotonic()
        while cache:
            oldest_key, entries = next(iter(cache.items()))
            if not entries or now - entries[-1][1] > window_sec:
                cache.pop(oldest_key, None)
            else:
                break
        entries = cache.get(key)
        if entries is not None:
            fresh = [(t, seen) for (t, seen) in entries if now - seen <= window_sec]
            if fresh:
                for prev_ts, _ in fresh:
                    if abs(ts_val - prev_ts) <= tolerance:
                        cache[key] = fresh
                        return True
                fresh.append((ts_val, now))
                cache[key] = fresh[-16:]
                cache.move_to_end(key)
                return False
            cache.pop(key, None)
        cache[key] = [(ts_val, now)]
        cache.move_to_end(key)
        while len(cache) > self._DEDUP_MAX_SIZE:
            cache.popitem(last=False)
        return False

    def _is_recent_gift_count_duplicate(
        self,
        key: Tuple[object, ...],
        source: str,
        window_sec: float,
    ) -> bool:
        now = time.monotonic()
        cache = self._recent_gift_counts
        while cache:
            oldest_key, (_, _, oldest_ts) = next(iter(cache.items()))
            if now - oldest_ts > window_sec:
                cache.pop(oldest_key, None)
            else:
                break
        entry = cache.get(key)
        if entry is None or now - entry[2] > window_sec:
            cache[key] = ({source: 1}, 1, now)
            cache.move_to_end(key)
            while len(cache) > self._DEDUP_MAX_SIZE:
                cache.popitem(last=False)
            return False
        counts, emitted, _ = entry
        new_count = counts.get(source, 0) + 1
        counts[source] = new_count
        if new_count > emitted:
            cache[key] = (counts, new_count, now)
            cache.move_to_end(key)
            return False
        cache[key] = (counts, emitted, now)
        cache.move_to_end(key)
        return True

    def _enqueue_if_unique(
        self,
        msg: DanmakuMsg,
        *,
        from_history: bool = False,
        skip_gift_dedup: bool = False,
        source: str = 'primary',
    ) -> bool:
        if isinstance(msg, DanmuMsg):
            uid_int = int(msg.uid)
            if uid_int != 0:
                key: Tuple[object, ...] = (uid_int, msg.text)
            else:
                key = (0, msg.uname or msg.uid_hash, msg.text)
            tolerance = (
                self._DANMU_HISTORY_TOLERANCE_MS
                if from_history
                else self._DANMU_WS_TOLERANCE_MS
            )
            if self._is_recent_timestamp_duplicate(
                self._recent_danmu,
                key,
                int(msg.date),
                tolerance,
                self._DANMU_DEDUP_WINDOW_SEC,
            ):
                return False
        elif isinstance(msg, GiftSendMsg):
            if not skip_gift_dedup:
                if msg.tid:
                    if self._is_recent_duplicate(
                        self._recent_gifts,
                        ('tid', msg.tid),
                        self._GIFT_DEDUP_WINDOW_SEC,
                    ):
                        return False
                else:
                    gift_key: Tuple[object, ...] = (
                        int(msg.uid),
                        msg.gift_name,
                        int(msg.count),
                        msg.coin_type,
                        int(msg.price),
                        int(msg.timestamp),
                    )
                    if self._is_recent_gift_count_duplicate(
                        gift_key, source, self._GIFT_DEDUP_WINDOW_SEC
                    ):
                        return False
        elif isinstance(msg, GuardBuyMsg):
            guard_key: Tuple[object, ...] = (
                int(msg.uid),
                int(msg.guard_level),
                int(msg.count),
                int(msg.price),
                int(msg.timestamp),
            )
            if self._is_recent_duplicate(
                self._recent_guards, guard_key, self._GUARD_DEDUP_WINDOW_SEC
            ):
                return False
        elif isinstance(msg, SuperChatMsg):
            sc_key: Tuple[object, ...] = (int(msg.uid), int(msg.price), msg.message)
            if self._is_recent_timestamp_duplicate(
                self._recent_super_chats,
                sc_key,
                int(msg.timestamp),
                self._SC_TOLERANCE_SEC,
                self._SC_DEDUP_WINDOW_SEC,
            ):
                return False

        try:
            self._queue.put_nowait(msg)
        except QueueFull:
            self._queue.get_nowait()  # discard the first item
            self._queue.put_nowait(msg)
        return True

    async def on_danmaku_received(self, danmu: Danmaku) -> None:
        await self._handle_danmaku(danmu, source='primary')

    async def _handle_danmaku(self, danmu: Danmaku, *, source: str = 'primary') -> None:
        cmd: str = danmu.get('cmd', '')
        if not cmd:
            return
        msgs: List[DanmakuMsg] = []
        skip_gift_dedup = False

        try:
            if cmd.startswith(DanmakuCommand.DANMU_MSG.value):
                msgs = [DanmuMsg.from_danmu(danmu)]
            elif cmd == DanmakuCommand.SEND_GIFT.value:
                msgs = [GiftSendMsg.from_danmu(danmu)]
            elif cmd == DanmakuCommand.SEND_GIFT_V2.value:
                msgs = list(GiftSendMsg.from_danmu_v2(danmu))
            elif cmd == DanmakuCommand.POPULARITY_RED_POCKET_NEW.value:
                gift = GiftSendMsg.from_red_pocket(danmu)
                data = danmu.get('data') or {}
                lot_id = data.get('lot_id')
                rp_key: Tuple[object, ...] = (
                    ('lot', str(lot_id))
                    if lot_id not in (None, '', 0)
                    else ('rp', int(gift.uid), int(gift.price), int(gift.timestamp))
                )
                if self._is_recent_duplicate(
                    self._recent_red_pockets, rp_key, self._RED_POCKET_DEDUP_WINDOW_SEC
                ):
                    return
                msgs = [gift]
                skip_gift_dedup = True
            elif cmd == DanmakuCommand.GUARD_BUY.value:
                msgs = [GuardBuyMsg.from_danmu(danmu)]
            elif cmd == DanmakuCommand.SUPER_CHAT_MESSAGE.value:
                msgs = [SuperChatMsg.from_danmu(danmu)]
            elif cmd == DanmakuCommand.USER_TOAST_MSG.value:
                toast = UserToastMsg.from_danmu(danmu)
                toast_key: Tuple[object, ...] = (
                    int(toast.uid),
                    str(toast.guard_level),
                    int(toast.num),
                    int(toast.price),
                )
                if self._is_recent_duplicate(
                    self._recent_toasts, toast_key, self._TOAST_DEDUP_WINDOW_SEC
                ):
                    return
                msgs = [toast]
            elif cmd == DanmakuCommand.USER_TOAST_MSG_V2.value:
                toast = UserToastMsg.from_danmu_v2(danmu)
                toast_key = (
                    int(toast.uid),
                    str(toast.guard_level),
                    int(toast.num),
                    int(toast.price),
                )
                if self._is_recent_duplicate(
                    self._recent_toasts, toast_key, self._TOAST_DEDUP_WINDOW_SEC
                ):
                    return
                msgs = [toast]
            else:
                return
        except Exception as e:
            self._logger.debug(f'Failed to parse danmaku ({cmd}): {repr(e)}')
            return

        for msg in msgs:
            self._enqueue_if_unique(msg, skip_gift_dedup=skip_gift_dedup, source=source)

    def _clear_queue(self) -> None:
        self._queue = Queue(maxsize=self._MAX_QUEUE_SIZE)
        self._recent_toasts.clear()
        self._recent_red_pockets.clear()
        self._recent_danmu.clear()
        self._recent_gifts.clear()
        self._recent_gift_counts.clear()
        self._recent_guards.clear()
        self._recent_super_chats.clear()
