import time
from asyncio import Queue, QueueFull
from collections import OrderedDict
from typing import Final, Tuple

from loguru import logger

from blrec.bili.danmaku_client import DanmakuClient, DanmakuCommand, DanmakuListener
from blrec.bili.live import Live
from blrec.bili.typing import Danmaku
from blrec.utils.mixins import StoppableMixin

from .models import DanmuMsg, GiftSendMsg, GuardBuyMsg, SuperChatMsg, UserToastMsg
from .typing import DanmakuMsg

__all__ = ('DanmakuReceiver',)


class DanmakuReceiver(DanmakuListener, StoppableMixin):
    _MAX_QUEUE_SIZE: Final[int] = 2000
    _DEDUP_MAX_SIZE: Final[int] = 512
    _TOAST_DEDUP_WINDOW_SEC: Final[float] = 5.0
    _RED_POCKET_DEDUP_WINDOW_SEC: Final[float] = 30.0

    def __init__(self, live: Live, danmaku_client: DanmakuClient) -> None:
        super().__init__()
        self._logger = logger.bind(room_id=live.room_id)
        self._danmaku_client = danmaku_client
        self._queue: Queue[DanmakuMsg] = Queue(maxsize=self._MAX_QUEUE_SIZE)
        self._recent_toasts: 'OrderedDict[Tuple[int, str, int, int], float]' = OrderedDict()
        self._recent_red_pockets: 'OrderedDict[Tuple[object, ...], float]' = OrderedDict()

    def _do_start(self) -> None:
        self._danmaku_client.add_listener(self)
        self._logger.debug('Started danmaku receiver')

    def _do_stop(self) -> None:
        self._danmaku_client.remove_listener(self)
        self._clear_queue()
        self._logger.debug('Stopped danmaku receiver')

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
            cache.move_to_end(key)
            return True
        cache[key] = now
        cache.move_to_end(key)
        while len(cache) > self._DEDUP_MAX_SIZE:
            cache.popitem(last=False)
        return False

    async def on_danmaku_received(self, danmu: Danmaku) -> None:
        cmd: str = danmu.get('cmd', '')
        if not cmd:
            return
        msgs = []

        try:
            if cmd.startswith(DanmakuCommand.DANMU_MSG.value):
                msgs = [DanmuMsg.from_danmu(danmu)]
            elif cmd == DanmakuCommand.SEND_GIFT.value:
                msgs = [GiftSendMsg.from_danmu(danmu)]
            elif cmd == DanmakuCommand.SEND_GIFT_V2.value:
                msgs = GiftSendMsg.from_danmu_v2(danmu)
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
            elif cmd == DanmakuCommand.GUARD_BUY.value:
                msgs = [GuardBuyMsg.from_danmu(danmu)]
            elif cmd == DanmakuCommand.SUPER_CHAT_MESSAGE.value:
                msgs = [SuperChatMsg.from_danmu(danmu)]
            elif cmd == DanmakuCommand.USER_TOAST_MSG.value:
                toast = UserToastMsg.from_danmu(danmu)
                toast_key = (
                    int(toast.uid),
                    str(toast.guard_level),
                    int(toast.num),
                    int(toast.price),
                )
                if self._is_recent_duplicate(
                    self._recent_toasts, toast_key, self._TOAST_DEDUP_WINDOW_SEC  # type: ignore[arg-type]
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
                    self._recent_toasts, toast_key, self._TOAST_DEDUP_WINDOW_SEC  # type: ignore[arg-type]
                ):
                    return
                msgs = [toast]
            else:
                return
        except Exception as e:
            self._logger.debug(f'Failed to parse danmaku ({cmd}): {repr(e)}')
            return

        for msg in msgs:
            try:
                self._queue.put_nowait(msg)
            except QueueFull:
                self._queue.get_nowait()  # discard the first item
                self._queue.put_nowait(msg)

    def _clear_queue(self) -> None:
        self._queue = Queue(maxsize=self._MAX_QUEUE_SIZE)
        self._recent_toasts.clear()
        self._recent_red_pockets.clear()
