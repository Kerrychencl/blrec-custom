import asyncio
import os
import shutil
from contextlib import suppress
from typing import Callable, List, Optional, Sequence, Tuple

from loguru import logger

from ..event.event_emitter import EventEmitter, EventListener
from ..exception import exception_callback
from ..utils.mixins import AsyncStoppableMixin, SwitchableMixin
from .helpers import is_space_enough
from .models import DiskUsage

__all__ = 'SpaceMonitor', 'SpaceEventListener'


def _volume_key(path: str) -> str:
    abs_p = os.path.abspath(os.path.expanduser(path))
    if os.name == 'nt':
        drive, _ = os.path.splitdrive(abs_p)
        if drive:
            return drive.lower()
    cur = abs_p
    while cur and not os.path.exists(cur):
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    try:
        return f'dev:{os.stat(cur).st_dev}'
    except OSError:
        return os.path.normcase(abs_p)


class SpaceEventListener(EventListener):
    async def on_space_no_enough(
        self, path: str, threshold: int, disk_usage: DiskUsage
    ) -> None:
        ...


class SpaceMonitor(
    EventEmitter[SpaceEventListener], SwitchableMixin, AsyncStoppableMixin
):
    def __init__(
        self,
        path: str,
        *,
        extra_paths: Sequence[str] = (),
        check_interval: int = 60,  # seconds
        space_threshold: int = 1073741824,  # 1GB
        early_remux_headroom: bool = True,
        extra_reserve_provider: Optional[Callable[[], int]] = None,
    ) -> None:
        super().__init__()
        self.path = path
        self._extra_paths: List[str] = []
        self.extra_paths = extra_paths
        self._check_interval = check_interval
        self.space_threshold = space_threshold
        self.early_remux_headroom = early_remux_headroom
        self.extra_reserve_provider = extra_reserve_provider
        self._monitoring: bool = False

    @property
    def extra_paths(self) -> Tuple[str, ...]:
        return tuple(self._extra_paths)

    @extra_paths.setter
    def extra_paths(self, paths: Sequence[str]) -> None:
        seen = set()
        deduped: List[str] = []
        for raw in paths or ():
            cleaned = str(raw or '').strip()
            if not cleaned:
                continue
            norm = os.path.normcase(os.path.abspath(os.path.expanduser(cleaned)))
            if norm in seen:
                continue
            seen.add(norm)
            deduped.append(cleaned)
        self._extra_paths = deduped

    def monitored_paths(self) -> List[str]:
        candidates: List[str] = []
        if self.path and str(self.path).strip():
            candidates.append(str(self.path).strip())
        candidates.extend(self._extra_paths)

        seen_volumes = set()
        resolved: List[str] = []
        for raw in candidates:
            abs_p = os.path.abspath(os.path.expanduser(raw))
            if not os.path.exists(abs_p):
                continue
            vkey = _volume_key(abs_p)
            if vkey in seen_volumes:
                continue
            seen_volumes.add(vkey)
            resolved.append(raw)
        if not resolved and self.path and str(self.path).strip():
            resolved.append(self.path)
        return resolved

    def effective_threshold(self) -> int:
        base = max(0, int(self.space_threshold))
        if not self.early_remux_headroom or self.extra_reserve_provider is None:
            return base
        try:
            extra = max(0, int(self.extra_reserve_provider()))
        except Exception as exc:
            logger.warning(f'Failed to compute active remux headroom: {repr(exc)}')
            extra = 0
        return base + extra

    @property
    def check_interval(self) -> int:
        return self._check_interval

    @check_interval.setter
    def check_interval(self, value: int) -> None:
        self._check_interval = value
        if value <= 0:
            self.disable()
        else:
            self.enable()

    def _do_enable(self) -> None:
        if self._check_interval <= 0:
            return
        asyncio.create_task(self.start())
        logger.debug('Enabled space monitor')

    def _do_disable(self) -> None:
        asyncio.create_task(self.stop())
        logger.debug('Disabled space monitor')

    async def _do_start(self) -> None:
        self._create_polling_task()

    async def _do_stop(self) -> None:
        await self._cancel_polling_task()

    def _create_polling_task(self) -> None:
        self._polling_task = asyncio.create_task(self._polling_loop())
        self._polling_task.add_done_callback(exception_callback)

    async def _cancel_polling_task(self) -> None:
        self._polling_task.cancel()
        with suppress(asyncio.CancelledError):
            await self._polling_task

    async def _polling_loop(self) -> None:
        while True:
            required = self.effective_threshold()
            for target_path in self.monitored_paths():
                try:
                    enough = is_space_enough(target_path, required)
                except OSError as exc:
                    logger.warning(f"Failed to check disk space for '{target_path}': {repr(exc)}")
                    continue
                if not enough:
                    if required > self.space_threshold:
                        extra_gb = (required - self.space_threshold) / (1024**3)
                        base_gb = self.space_threshold / (1024**3)
                        logger.warning(
                            f"No enough disk space left on '{target_path}' "
                            f'(base {base_gb:.1f} GB + active/remux headroom {extra_gb:.1f} GB)'
                        )
                    else:
                        logger.warning(f"No enough disk space left on '{target_path}'")
                    await self._emit_space_no_enough(required, path=target_path)
            await asyncio.sleep(self.check_interval)

    async def _emit_space_no_enough(
        self, required: Optional[int] = None, *, path: Optional[str] = None
    ) -> None:
        target_path = path or self.path
        usage = DiskUsage(*shutil.disk_usage(target_path))
        threshold = self.space_threshold if required is None else required
        await self._emit('space_no_enough', target_path, threshold, usage)
