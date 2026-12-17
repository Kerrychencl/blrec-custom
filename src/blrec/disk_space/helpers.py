from __future__ import annotations

import asyncio
import os
import shutil
from contextlib import suppress
from typing import Literal, Tuple

from loguru import logger


def is_space_enough(path: str, size: int) -> bool:
    return shutil.disk_usage(path).free > size


def check_drive_available(path: str) -> Tuple[bool, str]:
    abs_path = os.path.abspath(os.path.expanduser(path))
    if os.name == 'nt':
        drive, _ = os.path.splitdrive(abs_path)
        if drive and not os.path.exists(drive + os.sep):
            return False, f'目標磁碟機 {drive} 不存在或尚未就緒'
    if os.path.isfile(abs_path):
        return False, f'目標路徑為既有檔案而非資料夾：{abs_path}'
    return True, ''


def ensure_overflow_dir(overflow_dir: str) -> Tuple[bool, str]:
    ok, reason = check_drive_available(overflow_dir)
    if not ok:
        return False, reason
    abs_dir = os.path.abspath(os.path.expanduser(overflow_dir))
    try:
        os.makedirs(abs_dir, exist_ok=True)
    except OSError as exc:
        return False, f'無法建立備用資料夾 {abs_dir}：{exc}'
    if not os.path.isdir(abs_dir):
        return False, f'備用目標不是有效資料夾：{abs_dir}'
    return True, ''


def _nearest_existing_ancestor(path: str) -> str:
    cur = os.path.abspath(os.path.expanduser(path))
    while cur and not os.path.exists(cur):
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return cur


def is_same_volume(src_path: str, dst_path: str) -> bool:
    src_abs = os.path.abspath(os.path.expanduser(src_path))
    dst_abs = os.path.abspath(os.path.expanduser(dst_path))
    if os.name == 'nt':
        src_drive, _ = os.path.splitdrive(src_abs)
        dst_drive, _ = os.path.splitdrive(dst_abs)
        if src_drive and dst_drive:
            return src_drive.lower() == dst_drive.lower()
    src_existing = _nearest_existing_ancestor(src_abs)
    dst_existing = _nearest_existing_ancestor(dst_abs)
    try:
        return os.stat(src_existing).st_dev == os.stat(dst_existing).st_dev
    except OSError:
        return False


def _dedupe_target_path(dst_path: str) -> str:
    if not os.path.exists(dst_path):
        return dst_path
    stem, ext = os.path.splitext(dst_path)
    idx = 1
    while True:
        candidate = f'{stem}_{idx}{ext}'
        if not os.path.exists(candidate):
            return candidate
        idx += 1


def _move_file_safe_sync(
    src_path: str,
    dst_path: str,
    *,
    min_target_free: int = 0,
) -> Tuple[bool, str, str]:
    if not os.path.isfile(src_path):
        return False, f'來源檔案不存在：{src_path}', dst_path
    try:
        src_size = os.path.getsize(src_path)
    except OSError as exc:
        return False, f'無法讀取來源檔案大小：{exc}', dst_path

    dst_dir = os.path.dirname(os.path.abspath(dst_path))
    ok, reason = ensure_overflow_dir(dst_dir)
    if not ok:
        return False, reason, dst_path

    try:
        target_free = shutil.disk_usage(dst_dir).free
    except OSError as exc:
        return False, f'無法讀取備用磁碟剩餘空間：{exc}', dst_path

    required_target = src_size + max(0, min_target_free)
    if target_free < required_target:
        return (
            False,
            f'備用磁碟剩餘空間不足（剩餘 {target_free / (1024**3):.2f} GB，需要 {required_target / (1024**3):.2f} GB）',
            dst_path,
        )

    final_dst = _dedupe_target_path(os.path.abspath(dst_path))
    tmp_dst = final_dst + '.moving'
    try:
        with suppress(OSError):
            if os.path.exists(tmp_dst):
                os.remove(tmp_dst)
        shutil.copy2(src_path, tmp_dst)
        copied_size = os.path.getsize(tmp_dst)
        if copied_size != src_size:
            raise OSError(f'複製後大小不符（來源 {src_size} vs 目標 {copied_size}）')
        os.replace(tmp_dst, final_dst)
    except Exception as exc:
        with suppress(OSError):
            if os.path.exists(tmp_dst):
                os.remove(tmp_dst)
        return False, f'複製至備用硬碟失敗：{exc}', final_dst

    try:
        os.remove(src_path)
    except OSError as exc:
        logger.warning(f'Copied {src_path!r} to {final_dst!r}, but failed to remove source: {exc}')
        return False, f'已複製到備用硬碟，但刪除來源檔失敗：{exc}', final_dst

    return True, '', final_dst


async def move_file_to_overflow(
    src_path: str,
    dst_path: str,
    *,
    min_target_free: int = 0,
    log_level: Literal['INFO', 'DEBUG'] = 'INFO',
) -> Tuple[bool, str, str]:
    loop = asyncio.get_running_loop()
    ok, reason, final_dst = await loop.run_in_executor(
        None,
        lambda: _move_file_safe_sync(src_path, dst_path, min_target_free=min_target_free),
    )
    if ok:
        logger.log(log_level, f'Moved {src_path!r} -> {final_dst!r}')
    else:
        logger.error(f'Failed to move {src_path!r} -> {final_dst!r}: {reason}')
    return ok, reason, final_dst


async def delete_file(path: str, log_level: Literal['INFO', 'DEBUG'] = 'INFO') -> None:
    loop = asyncio.get_running_loop()

    try:
        await loop.run_in_executor(None, os.remove, path)
    except Exception as e:
        logger.error(f'Failed to delete {path!r}, due to: {repr(e)}')
    else:
        logger.log(log_level, f'Deleted {path!r}')
