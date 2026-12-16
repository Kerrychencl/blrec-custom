from __future__ import annotations

import asyncio
import os
import time
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Optional, Set, Tuple

from loguru import logger
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_none

from ..utils.mixins import SwitchableMixin
from .helpers import delete_file, is_space_enough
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
        self._reclaim_lock = asyncio.Lock()

    async def on_space_no_enough(self, path: str, threshold: int, disk_usage: DiskUsage) -> None:
        await self._free_space(threshold)

    async def free_space_for(
        self, required_bytes: int, *, exclude_paths: Optional[Iterable[str]] = None
    ) -> bool:
        if required_bytes <= 0:
            return True
        if is_space_enough(self.path, required_bytes):
            return True
        if not self.recycle_records:
            return False
        return await self._free_space(required_bytes, exclude_paths=exclude_paths)

    def _do_enable(self) -> None:
        self._space_monitor.add_listener(self)
        logger.debug('Enabled space reclaimer')

    def _do_disable(self) -> None:
        self._space_monitor.remove_listener(self)
        logger.debug('Disabled space reclaimer')

    async def _free_space(
        self, size: int, *, exclude_paths: Optional[Iterable[str]] = None
    ) -> bool:
        if is_space_enough(self.path, size):
            return True
        async with self._reclaim_lock:
            if is_space_enough(self.path, size):
                return True
            return bool(
                self.recycle_records
                and await self._free_space_from_records(size, exclude_paths=exclude_paths)
            )

    async def _free_space_from_records(
        self, size: int, *, exclude_paths: Optional[Iterable[str]] = None
    ) -> bool:
        logger.info('Free space from records ...')
        groups = await self._scan_groups()
        merged_excludes: List[str] = list(exclude_paths) if exclude_paths else []
        if self.protected_paths_provider is not None:
            try:
                merged_excludes.extend(self.protected_paths_provider())
            except Exception as exc:
                logger.warning(f'Failed to collect protected paths for space reclaimer: {repr(exc)}')
        excluded_abs, excluded_groups = _build_excluded_keys(merged_excludes)
        deleted_paths: Set[str] = set()
        now = time.time()
        ttl = self.rec_ttl

        try:
            while True:
                cutoff = now - ttl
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
                        if v.path not in deleted_paths
                        and (
                            not excluded_abs
                            or os.path.normcase(os.path.abspath(v.path)) not in excluded_abs
                        )
                    ]
                    live_aux = [
                        a
                        for a in group.auxiliaries
                        if a.path not in deleted_paths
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

                for _mtime, _atime, batch_paths in primary_batches:
                    for file_path in batch_paths:
                        await delete_file(file_path)
                        deleted_paths.add(file_path)
                    if is_space_enough(self.path, size):
                        return True

                for aux in orphan_files:
                    await delete_file(aux.path)
                    deleted_paths.add(aux.path)
                    if is_space_enough(self.path, size):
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

            return is_space_enough(self.path, size)
        finally:
            if deleted_paths:
                removed_dirs = await asyncio.get_running_loop().run_in_executor(
                    None, _cleanup_empty_subdirs, self.path
                )
                if removed_dirs > 0:
                    logger.debug(f'Removed {removed_dirs} empty subdirectories under {self.path!r}')

    @retry(retry=retry_if_exception_type(OSError), wait=wait_none(), stop=stop_after_attempt(3))
    async def _scan_groups(self) -> Dict[Tuple[str, str], _RecordGroup]:
        return await asyncio.get_running_loop().run_in_executor(None, _scan_record_groups, self.path)
