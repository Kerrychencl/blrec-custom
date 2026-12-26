from __future__ import annotations

import asyncio
import os
import shutil
import time
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Dict, Iterable, List, Optional, Set, Tuple

from loguru import logger
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_none

from ..utils.mixins import SwitchableMixin
from .helpers import (
    delete_file,
    ensure_overflow_dir,
    is_same_volume,
    is_space_enough,
    move_file_to_overflow,
)
from .space_monitor import DiskUsage, SpaceEventListener, SpaceMonitor

__all__ = ('SpaceReclaimer',)


@dataclass(frozen=True)
class _FileEntry:
    path: str
    mtime: float
    atime: float


@dataclass
class _RecordGroup:
    videos: List[_FileEntry] = field(default_factory=list)
    auxiliaries: List[_FileEntry] = field(default_factory=list)


_VIDEO_SUFFIX_SET = frozenset(('.mp4', '.flv', '.m4s', '.ts'))
_AUX_SUFFIX_SET = frozenset(('.xml', '.jsonl', '.json', '.m3u8', '.jpg', '.png', '.meta'))
_COMPOUND_AUX_SUFFIXES = (
    '.flv.meta.json',
    '.m4s.meta.json',
    '.mp4.meta.json',
    '.meta.json',
    '.part.mp4',
    '.flv.meta',
    '.m4s.meta',
    '.mp4.meta',
)


def _classify_record_filename(filename: str) -> Optional[Tuple[str, bool]]:
    lower = filename.lower()
    for suffix in _COMPOUND_AUX_SUFFIXES:
        if lower.endswith(suffix) and len(filename) > len(suffix):
            return filename[: -len(suffix)], False
    stem, ext = os.path.splitext(filename)
    if not stem:
        return None
    ext_lower = ext.lower()
    if ext_lower in _VIDEO_SUFFIX_SET:
        return stem, True
    if ext_lower in _AUX_SUFFIX_SET:
        return stem, False
    return None


def _build_excluded_keys(
    exclude_paths: Optional[Iterable[str]],
) -> Tuple[Set[str], Set[Tuple[str, str]]]:
    excluded_abs: Set[str] = set()
    excluded_groups: Set[Tuple[str, str]] = set()
    if not exclude_paths:
        return excluded_abs, excluded_groups
    for raw_path in exclude_paths:
        if not raw_path:
            continue
        abs_path = os.path.abspath(raw_path)
        excluded_abs.add(os.path.normcase(abs_path))
        dir_path, filename = os.path.split(abs_path)
        classified = _classify_record_filename(filename)
        if classified is not None:
            stem = classified[0]
        else:
            stem, _ = os.path.splitext(filename)
        if stem:
            excluded_groups.add((os.path.normcase(dir_path), os.path.normcase(stem)))
    return excluded_abs, excluded_groups


def _scan_record_groups(root_path: str) -> Dict[Tuple[str, str], _RecordGroup]:
    groups: Dict[Tuple[str, str], _RecordGroup] = {}
    if not root_path or not os.path.isdir(root_path):
        return groups

    stack = [root_path]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                            continue
                        if not entry.is_file(follow_symlinks=False):
                            continue
                        classified = _classify_record_filename(entry.name)
                        if classified is None:
                            continue
                        stem, is_video = classified
                        st = entry.stat(follow_symlinks=False)
                        item = _FileEntry(path=entry.path, mtime=st.st_mtime, atime=st.st_atime)
                        group = groups.setdefault((current, stem), _RecordGroup())
                        if is_video:
                            group.videos.append(item)
                        else:
                            group.auxiliaries.append(item)
                    except OSError:
                        continue
        except OSError:
            continue

    return groups


def _cleanup_empty_subdirs(root_path: str) -> int:
    if not root_path or not os.path.isdir(root_path):
        return 0
    root_norm = os.path.normcase(os.path.abspath(root_path))
    removed = 0
    for dirpath, _dirnames, _filenames in os.walk(root_path, topdown=False):
        if os.path.normcase(os.path.abspath(dirpath)) == root_norm:
            continue
        with suppress(OSError):
            os.rmdir(dirpath)
            removed += 1
    return removed


class SpaceReclaimer(SpaceEventListener, SwitchableMixin):
    _MIN_REC_TTL: int = 3600
    _MIN_OVERFLOW_AGE_SEC: int = 300
    _ALERT_COOLDOWN_SEC: float = 900.0
    _SUFFIX_SET = frozenset(
        ('.flv', '.mp4', '.ts', '.m4s', '.m3u8', '.xml', '.json', '.meta', '.jsonl', '.jpg', '.png')
    )

    def __init__(
        self,
        space_monitor: SpaceMonitor,
        path: str,
        *,
        rec_ttl: int = 60 * 60 * 24,
        recycle_records: bool = False,
        progressive_ttl: Optional[bool] = None,
        protected_paths_provider: Optional[Callable[[], Iterable[str]]] = None,
        overflow_dir: str = '',
        overflow_reserve: int = 20 * 1024**3,
        overflow_fallback_delete: bool = False,
        on_overflow_alert: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> None:
        super().__init__()
        self._space_monitor = space_monitor
        self.path = path
        if value := os.environ.get('BLREC_REC_TTL'):
            try:
                rec_ttl = int(value)
            except Exception as exc:
                logger.warning(repr(exc))
        self.rec_ttl = rec_ttl
        self.recycle_records = recycle_records
        if progressive_ttl is None:
            raw_prog = os.environ.get('BLREC_REC_PROGRESSIVE_TTL', '').strip().lower()
            progressive_ttl = raw_prog in ('1', 'true', 'yes', 'on')
        self.progressive_ttl = bool(progressive_ttl)
        self.protected_paths_provider = protected_paths_provider
        self.overflow_dir = (overflow_dir or '').strip()
        self.overflow_reserve = max(0, int(overflow_reserve))
        self.overflow_fallback_delete = bool(overflow_fallback_delete)
        self.on_overflow_alert = on_overflow_alert
        self._last_alert_monotonic: float = 0.0
        self._reclaim_lock = asyncio.Lock()

    @property
    def base_threshold(self) -> int:
        return max(0, int(getattr(self._space_monitor, 'space_threshold', 0)))

    def can_reclaim(self) -> bool:
        return bool((self.overflow_dir or '').strip()) or bool(self.recycle_records)

    async def on_space_no_enough(self, path: str, threshold: int, disk_usage: DiskUsage) -> None:
        target_path = (path or '').strip() or self.path
        await self._free_space(threshold, path=target_path)

    async def free_space_for(
        self,
        required_bytes: int,
        *,
        exclude_paths: Optional[Iterable[str]] = None,
        path: Optional[str] = None,
    ) -> bool:
        target_path = (path or '').strip() or self.path
        if required_bytes <= 0:
            return True
        if is_space_enough(target_path, required_bytes):
            return True
        if not self.can_reclaim():
            return False
        return await self._free_space(
            required_bytes, exclude_paths=exclude_paths, path=target_path
        )

    def _do_enable(self) -> None:
        self._space_monitor.add_listener(self)
        logger.debug('Enabled space reclaimer')

    def _do_disable(self) -> None:
        self._space_monitor.remove_listener(self)
        logger.debug('Disabled space reclaimer')

    async def _free_space(
        self,
        size: int,
        *,
        exclude_paths: Optional[Iterable[str]] = None,
        path: Optional[str] = None,
    ) -> bool:
        target_path = (path or '').strip() or self.path
        if is_space_enough(target_path, size):
            return True
        async with self._reclaim_lock:
            if is_space_enough(target_path, size):
                return True
            if not self.can_reclaim():
                return False
            return await self._free_space_from_records(
                size, exclude_paths=exclude_paths, path=target_path
            )

    async def _emit_overflow_alert(self, message: str) -> None:
        logger.error(f'[SpaceOverflow] {message}')
        if self.on_overflow_alert is None:
            return
        now = time.monotonic()
        if self._last_alert_monotonic > 0 and (now - self._last_alert_monotonic) < self._ALERT_COOLDOWN_SEC:
            return
        self._last_alert_monotonic = now
        try:
            await self.on_overflow_alert(message)
        except Exception as exc:
            logger.warning(f'Failed to dispatch overflow alert: {repr(exc)}')

    def _resolve_overflow_dst(
        self, src_path: str, overflow_root: str, *, base_path: Optional[str] = None
    ) -> str:
        root = (base_path or '').strip() or self.path
        try:
            rel = os.path.relpath(os.path.abspath(src_path), os.path.abspath(root))
        except ValueError:
            rel = os.path.basename(src_path)
        if not rel or rel.startswith('..') or os.path.isabs(rel):
            rel = os.path.basename(src_path)
        return os.path.join(overflow_root, rel)

    def _collect_eligible_batches(
        self,
        groups: Dict[Tuple[str, str], _RecordGroup],
        excluded_abs: Set[str],
        excluded_groups: Set[Tuple[str, str]],
        reclaimed_paths: Set[str],
        cutoff: float,
    ) -> Tuple[List[Tuple[float, float, List[str]]], List[_FileEntry]]:
        primary_batches: List[Tuple[float, float, List[str]]] = []
        orphan_files: List[_FileEntry] = []

        for (dirpath, stem), group in groups.items():
            if excluded_groups and (
                os.path.normcase(os.path.abspath(dirpath)),
                os.path.normcase(stem),
            ) in excluded_groups:
                continue
            live_videos = [
                v
                for v in group.videos
                if v.path not in reclaimed_paths
                and (
                    not excluded_abs
                    or os.path.normcase(os.path.abspath(v.path)) not in excluded_abs
                )
            ]
            live_aux = [
                a
                for a in group.auxiliaries
                if a.path not in reclaimed_paths
                and (
                    not excluded_abs
                    or os.path.normcase(os.path.abspath(a.path)) not in excluded_abs
                )
            ]

            if live_videos:
                if all(v.mtime < cutoff and v.atime < cutoff for v in live_videos):
                    min_mtime = min(v.mtime for v in live_videos)
                    min_atime = min(v.atime for v in live_videos)
                    batch_paths = [v.path for v in live_videos] + [a.path for a in live_aux]
                    primary_batches.append((min_mtime, min_atime, batch_paths))
            elif live_aux:
                for aux in live_aux:
                    if aux.mtime < cutoff and aux.atime < cutoff:
                        orphan_files.append(aux)

        primary_batches.sort(key=lambda item: (item[0], item[1]))
        orphan_files.sort(key=lambda item: (item.mtime, item.atime))
        return primary_batches, orphan_files

    async def _try_overflow_move(
        self,
        size: int,
        groups: Dict[Tuple[str, str], _RecordGroup],
        excluded_abs: Set[str],
        excluded_groups: Set[Tuple[str, str]],
        reclaimed_paths: Set[str],
        now: float,
        *,
        target_path: Optional[str] = None,
    ) -> Tuple[bool, bool]:
        """Move oldest completed recording groups to overflow_dir.

        Returns (space_enough, halted_by_error).
        """
        src_root = (target_path or '').strip() or self.path
        overflow_root = os.path.abspath(os.path.expanduser(self.overflow_dir.strip()))
        ok, reason = ensure_overflow_dir(overflow_root)
        if not ok:
            await self._emit_overflow_alert(f'備用搬移中止：{reason}')
            return is_space_enough(src_root, size), True

        if is_same_volume(src_root, overflow_root):
            await self._emit_overflow_alert(
                f'備用搬移中止：備用目錄 {overflow_root} 與錄播目錄 {src_root} 位於同一磁碟分區，無法騰出空間'
            )
            return is_space_enough(src_root, size), True

        logger.info(f'Moving oldest completed records from {src_root!r} to overflow dir {overflow_root!r} ...')
        ttl_passes = [self.rec_ttl]
        if self.rec_ttl > self._MIN_OVERFLOW_AGE_SEC:
            ttl_passes.append(self._MIN_OVERFLOW_AGE_SEC)

        for ttl in ttl_passes:
            cutoff = now - ttl
            primary_batches, orphan_files = self._collect_eligible_batches(
                groups, excluded_abs, excluded_groups, reclaimed_paths, cutoff
            )

            for _mtime, _atime, batch_paths in primary_batches:
                batch_size = 0
                for p in batch_paths:
                    with suppress(OSError):
                        batch_size += os.path.getsize(p)
                try:
                    target_free = shutil.disk_usage(overflow_root).free
                except OSError as exc:
                    await self._emit_overflow_alert(f'無法讀取備用磁碟空間：{exc}')
                    return is_space_enough(src_root, size), True

                min_needed = batch_size + max(0, self.overflow_reserve)
                if target_free < min_needed:
                    await self._emit_overflow_alert(
                        f'備用磁碟空間不足（剩餘 {target_free / (1024**3):.2f} GB，'
                        f'本組檔案加保留空間需 {min_needed / (1024**3):.2f} GB），已停止搬移並保留原檔'
                    )
                    return is_space_enough(src_root, size), True

                for file_path in batch_paths:
                    dst_path = self._resolve_overflow_dst(
                        file_path, overflow_root, base_path=src_root
                    )
                    moved_ok, move_reason, _final_dst = await move_file_to_overflow(
                        file_path,
                        dst_path,
                        min_target_free=self.overflow_reserve,
                    )
                    if not moved_ok:
                        await self._emit_overflow_alert(f'搬移檔案失敗並已停止：{move_reason}')
                        return is_space_enough(src_root, size), True
                    reclaimed_paths.add(file_path)

                if is_space_enough(src_root, size):
                    return True, False

            for aux in orphan_files:
                dst_path = self._resolve_overflow_dst(
                    aux.path, overflow_root, base_path=src_root
                )
                moved_ok, move_reason, _final_dst = await move_file_to_overflow(
                    aux.path,
                    dst_path,
                    min_target_free=self.overflow_reserve,
                )
                if not moved_ok:
                    await self._emit_overflow_alert(f'搬移附屬檔失敗並已停止：{move_reason}')
                    return is_space_enough(src_root, size), True
                reclaimed_paths.add(aux.path)
                if is_space_enough(src_root, size):
                    return True, False

        return is_space_enough(src_root, size), False

    async def _free_space_from_records(
        self,
        size: int,
        *,
        exclude_paths: Optional[Iterable[str]] = None,
        path: Optional[str] = None,
    ) -> bool:
        target_path = (path or '').strip() or self.path
        groups = await self._scan_groups(target_path)
        merged_excludes: List[str] = list(exclude_paths) if exclude_paths else []
        if self.protected_paths_provider is not None:
            try:
                merged_excludes.extend(self.protected_paths_provider())
            except Exception as exc:
                logger.warning(f'Failed to collect protected paths for space reclaimer: {repr(exc)}')
        excluded_abs, excluded_groups = _build_excluded_keys(merged_excludes)
        reclaimed_paths: Set[str] = set()
        now = time.time()

        try:
            has_overflow = bool((self.overflow_dir or '').strip())
            if has_overflow:
                enough, _halted = await self._try_overflow_move(
                    size,
                    groups,
                    excluded_abs,
                    excluded_groups,
                    reclaimed_paths,
                    now,
                    target_path=target_path,
                )
                if enough:
                    return True
                if not (self.overflow_fallback_delete and self.recycle_records):
                    logger.warning(
                        'Overflow move did not free enough space and fallback deletion is disabled; keeping remaining records'
                    )
                    return False
                logger.warning(
                    'Overflow move could not free enough space; falling back to record deletion as explicitly enabled'
                )

            if not self.recycle_records:
                return is_space_enough(target_path, size)

            logger.info(f'Free space from records under {target_path!r} (delete)...')
            ttl = self.rec_ttl
            while True:
                cutoff = now - ttl
                primary_batches, orphan_files = self._collect_eligible_batches(
                    groups, excluded_abs, excluded_groups, reclaimed_paths, cutoff
                )

                for _mtime, _atime, batch_paths in primary_batches:
                    for file_path in batch_paths:
                        await delete_file(file_path)
                        reclaimed_paths.add(file_path)
                    if is_space_enough(target_path, size):
                        return True

                for aux in orphan_files:
                    await delete_file(aux.path)
                    reclaimed_paths.add(aux.path)
                    if is_space_enough(target_path, size):
                        return True

                if not self.progressive_ttl or ttl <= self._MIN_REC_TTL:
                    break
                next_ttl = max(self._MIN_REC_TTL, ttl // 2)
                if next_ttl >= ttl:
                    break
                logger.info(
                    f'Space still not enough after reclaiming with rec_ttl={ttl}s; '
                    f'reducing protection TTL to {next_ttl}s and retrying...'
                )
                ttl = next_ttl

            return is_space_enough(target_path, size)
        finally:
            if reclaimed_paths:
                removed_dirs = await asyncio.get_running_loop().run_in_executor(
                    None, _cleanup_empty_subdirs, target_path
                )
                if removed_dirs > 0:
                    logger.debug(f'Removed {removed_dirs} empty subdirectories under {target_path!r}')

    @retry(retry=retry_if_exception_type(OSError), wait=wait_none(), stop=stop_after_attempt(3))
    async def _scan_groups(self, path: Optional[str] = None) -> Dict[Tuple[str, str], _RecordGroup]:
        target_path = (path or '').strip() or self.path
        return await asyncio.get_running_loop().run_in_executor(
            None, _scan_record_groups, target_path
        )
