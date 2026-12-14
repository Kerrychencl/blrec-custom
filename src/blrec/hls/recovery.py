from __future__ import annotations

import json
import os
import time
from contextlib import suppress
from pathlib import PurePath
from typing import List, Tuple

from loguru import logger

from ..path import record_metadata_path, video_path

__all__ = ('recover_incomplete_hls_recordings',)


def _matches_room_id(m4s_path: str, room_id: int) -> bool:
    meta_path = record_metadata_path(m4s_path)
    if not os.path.isfile(meta_path):
        return False
    try:
        with open(meta_path, 'rt', encoding='utf8') as file:
            data = json.load(file)
    except Exception:
        return False
    if not isinstance(data, dict):
        return False
    desc = data.get('description')
    if not isinstance(desc, dict):
        return False
    meta_room_id = desc.get('RoomId')
    return meta_room_id is not None and str(meta_room_id) == str(room_id)


def recover_incomplete_hls_recordings(
    out_dir: str, room_id: int, *, max_age_days: int = 7
) -> List[str]:
    if not out_dir or not os.path.isdir(out_dir):
        return []

    log = logger.bind(room_id=room_id)
    cutoff_ts = time.time() - max_age_days * 86400 if max_age_days > 0 else 0.0
    recovered: List[Tuple[float, str]] = []

    for dirpath, _dirnames, filenames in os.walk(out_dir):
        for filename in filenames:
            if not filename.lower().endswith('.m3u8'):
                continue

            m3u8_path = os.path.join(dirpath, filename)
            try:
                m3u8_stat = os.stat(m3u8_path)
            except OSError:
                continue

            if m3u8_stat.st_mtime < cutoff_ts:
                continue

            m4s_path = video_path(m3u8_path)
            try:
                if not os.path.isfile(m4s_path) or os.path.getsize(m4s_path) <= 0:
                    continue
            except OSError:
                continue

            mp4_path = str(PurePath(m3u8_path).with_suffix('.mp4'))
            if os.path.exists(mp4_path):
                continue

            if not _matches_room_id(m4s_path, room_id):
                continue

            try:
                with open(m3u8_path, 'rt', encoding='utf8', errors='replace') as file:
                    content = file.read()
            except OSError:
                continue

            if '#EXT-X-ENDLIST' in content:
                continue

            part_mp4_path = str(PurePath(m3u8_path).with_suffix('.part.mp4'))
            if os.path.exists(part_mp4_path):
                with suppress(OSError):
                    os.remove(part_mp4_path)
                    log.info(f"Removed orphan partial mp4 during HLS recovery: '{part_mp4_path}'")

            suffix = '#EXT-X-ENDLIST\n' if (not content or content.endswith('\n')) else '\n#EXT-X-ENDLIST\n'
            try:
                with open(m3u8_path, 'at', encoding='utf8') as file:
                    file.write(suffix)
            except OSError as exc:
                log.warning(f"Failed to seal incomplete HLS playlist '{m3u8_path}': {repr(exc)}")
                continue

            log.info(f"Sealed incomplete HLS recording for remux recovery: '{m4s_path}'")
            recovered.append((m3u8_stat.st_mtime, m4s_path))

    recovered.sort(key=lambda item: item[0])
    return [path for _, path in recovered]
