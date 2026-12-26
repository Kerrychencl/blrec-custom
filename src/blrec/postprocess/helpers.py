import asyncio
import json
import os
import shutil
from typing import Any, Callable, Dict, Iterable, List, Literal, Optional

import aiofiles
from loguru import logger

from blrec.path.helpers import (
    cover_path,
    danmaku_path,
    playlist_path,
    raw_danmaku_path,
    record_metadata_path,
)

from ..flv.helpers import get_extra_metadata as _get_extra_metadata
from ..flv.helpers import get_metadata as _get_metadata


async def discard_files(
    paths: Iterable[str], log_level: Literal['INFO', 'DEBUG'] = 'INFO'
) -> None:
    for path in paths:
        await discard_file(path, log_level)


async def discard_file(path: str, log_level: Literal['INFO', 'DEBUG'] = 'INFO') -> None:
    from ..disk_space import delete_file

    await delete_file(path, log_level)


async def discard_dir(path: str, log_level: Literal['INFO', 'DEBUG'] = 'INFO') -> None:
    loop = asyncio.get_running_loop()
    try:
        await loop.run_in_executor(None, shutil.rmtree, path)
    except Exception as e:
        logger.error(f'Failed to delete {path!r}, due to: {repr(e)}')
    else:
        logger.log(log_level, f'Deleted {path!r}')


def files_related(video_path: str) -> Iterable[str]:
    file_paths = [
        danmaku_path(video_path),
        raw_danmaku_path(video_path),
        cover_path(video_path, ext='jpg'),
        cover_path(video_path, ext='png'),
    ]

    if video_path.endswith('.m4s'):
        file_paths.append(playlist_path(video_path))

    for path in file_paths:
        if os.path.isfile(path):
            yield path


async def get_metadata(flv_path: str) -> Dict[str, Any]:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, _get_metadata, flv_path)


async def get_record_metadata(video_path: str) -> Dict[str, Any]:
    if video_path.endswith('.m3u8'):
        path = record_metadata_path(video_path)
    else:
        raise NotImplementedError(video_path)
    async with aiofiles.open(path, 'rb') as file:
        data = await file.read()
        return json.loads(data)


async def get_extra_metadata(flv_path: str) -> Dict[str, Any]:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(None, _get_extra_metadata, flv_path)


_SKIPPED_SCAN_DIRS = frozenset(
    ('$recycle.bin', 'system volume information', '.git', 'node_modules', '__pycache__')
)


def clean_path(raw: str) -> str:
    return (raw or '').strip().strip('"').strip("'")


def norm_path_key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def scan_media_files(
    directory: str,
    *,
    allowed_exts: Iterable[str],
    exclude_predicate: Optional[Callable[[str], bool]] = None,
    item_builder: Optional[
        Callable[[str, str, str, os.stat_result, str], Dict[str, Any]]
    ] = None,
    recursive: bool = False,
    limit: int = 200,
) -> Dict[str, Any]:
    cleaned = clean_path(directory)
    if not cleaned:
        raise ValueError('請提供要掃描的資料夾路徑')
    root = os.path.abspath(os.path.expanduser(cleaned))
    if not os.path.isdir(root):
        raise ValueError(f"目錄不存在或不是有效資料夾：'{cleaned}'")

    ext_set = frozenset(e.lower() for e in allowed_exts)
    capped_limit = max(1, min(500, int(limit)))
    candidate_cap = max(capped_limit * 4, 2000)
    found: List[Dict[str, Any]] = []
    truncated = False

    def _collect_file(
        full_path: str,
        name: str,
        parent_dir: str,
        stat_res: Optional[os.stat_result] = None,
    ) -> bool:
        nonlocal truncated
        ext = os.path.splitext(name)[1].lower()
        if ext not in ext_set:
            return True
        if exclude_predicate is not None and exclude_predicate(name):
            return True
        if len(found) >= candidate_cap:
            truncated = True
            return False
        try:
            st = stat_res if stat_res is not None else os.stat(full_path)
        except OSError:
            return True
        if item_builder is not None:
            item = item_builder(full_path, name, parent_dir, st, ext)
        else:
            item = {
                'path': full_path,
                'name': name,
                'dir': parent_dir,
                'size': int(st.st_size),
                'mtime': float(st.st_mtime),
                'ext': ext,
            }
        found.append(item)
        return True

    if recursive:
        stop = False
        for cur_dir, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d.lower() not in _SKIPPED_SCAN_DIRS]
            for fname in filenames:
                if not _collect_file(os.path.join(cur_dir, fname), fname, cur_dir):
                    stop = True
                    break
            if stop:
                break
    else:
        subdirs: List[str] = []
        try:
            with os.scandir(root) as it:
                for entry in it:
                    try:
                        if entry.is_file(follow_symlinks=False):
                            if not _collect_file(
                                entry.path,
                                entry.name,
                                root,
                                entry.stat(follow_symlinks=False),
                            ):
                                break
                        elif entry.is_dir(follow_symlinks=False):
                            if entry.name.lower() not in _SKIPPED_SCAN_DIRS:
                                subdirs.append(entry.path)
                    except OSError:
                        continue
        except OSError as exc:
            raise ValueError(f"無法讀取資料夾 '{cleaned}': {exc}") from exc

        if not truncated:
            for sub in subdirs:
                try:
                    with os.scandir(sub) as it:
                        for entry in it:
                            try:
                                if entry.is_file(follow_symlinks=False):
                                    if not _collect_file(
                                        entry.path,
                                        entry.name,
                                        sub,
                                        entry.stat(follow_symlinks=False),
                                    ):
                                        break
                            except OSError:
                                continue
                except OSError:
                    continue
                if truncated:
                    break

    found.sort(key=lambda item: (-item['mtime'], item['name'].lower()))
    if len(found) > capped_limit:
        truncated = True
        items = found[:capped_limit]
    else:
        items = found

    return {
        'dir': root,
        'recursive': bool(recursive),
        'total': len(items),
        'truncated': truncated,
        'items': items,
    }
