from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
import time
from contextlib import suppress
from dataclasses import dataclass
from enum import Enum
from pathlib import PurePath
from functools import wraps
from typing import Any, Callable, Dict, Final, Iterable, List, Optional, Tuple

from loguru import logger

from ..path import playlist_path

__all__ = (
    'PostprocessTaskStatus',
    'PostprocessQueueItem',
    'PostprocessQueueStore',
    'part_mp4_path_for',
    'is_source_ready_for_postprocess',
)

_SCHEMA_VERSION: Final[int] = 1
_MAX_ERROR_CHARS: Final[int] = 500


class PostprocessTaskStatus(str, Enum):
    PENDING = 'pending'
    PROCESSING = 'processing'
    COMPLETED = 'completed'
    FAILED = 'failed'
    SKIPPED = 'skipped'


def _normalize_path_key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def _make_item_id(norm_key: str) -> str:
    return hashlib.sha1(norm_key.encode('utf-8', errors='surrogateescape')).hexdigest()[:16]


def _truncate_error(text: str, limit: int = _MAX_ERROR_CHARS) -> str:
    cleaned = ' '.join((text or '').strip().split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 3] + '...'


def part_mp4_path_for(source_path: str) -> Optional[str]:
    _, ext = os.path.splitext(source_path)
    ext_lower = ext.lower()
    if ext_lower == '.flv':
        return str(PurePath(source_path).with_suffix('.part.mp4'))
    if ext_lower == '.m4s':
        return str(PurePath(playlist_path(source_path)).with_suffix('.part.mp4'))
    return None


def is_source_ready_for_postprocess(source_path: str) -> Tuple[bool, str]:
    if not source_path or not os.path.isfile(source_path):
        return False, 'source file missing'
    try:
        if os.path.getsize(source_path) <= 0:
            return False, 'source file is empty'
    except OSError as exc:
        return False, f'cannot stat source file: {repr(exc)}'

    _, ext = os.path.splitext(source_path)
    if ext.lower() == '.m4s':
        m3u8_path = playlist_path(source_path)
        if not os.path.isfile(m3u8_path):
            return False, 'm3u8 playlist missing for m4s source'
        try:
            if os.path.getsize(m3u8_path) <= 0:
                return False, 'm3u8 playlist is empty'
        except OSError as exc:
            return False, f'cannot stat m3u8 playlist: {repr(exc)}'

    return True, 'ok'


def _cleanup_stale_part_file(source_path: str) -> bool:
    part_path = part_mp4_path_for(source_path)
    if not part_path or not os.path.exists(part_path):
        return False
    try:
        os.remove(part_path)
        logger.info(f"Cleaned up stale partial remux file '{part_path}'")
        return True
    except OSError as exc:
        logger.warning(f"Failed to remove stale partial remux file '{part_path}': {repr(exc)}")
        return False


@dataclass
class PostprocessQueueItem:
    id: str
    room_id: int
    source_path: str
    status: str
    result_path: Optional[str] = None
    error: str = ''
    attempts: int = 0
    created_at: float = 0.0
    updated_at: float = 0.0
    started_at: Optional[float] = None
    finished_at: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            'id': self.id,
            'room_id': self.room_id,
            'source_path': self.source_path,
            'status': self.status,
            'result_path': self.result_path,
            'error': self.error,
            'attempts': self.attempts,
            'created_at': self.created_at,
            'updated_at': self.updated_at,
            'started_at': self.started_at,
            'finished_at': self.finished_at,
        }

    def copy(self) -> PostprocessQueueItem:
        return PostprocessQueueItem(
            id=self.id,
            room_id=self.room_id,
            source_path=self.source_path,
            status=self.status,
            result_path=self.result_path,
            error=self.error,
            attempts=self.attempts,
            created_at=self.created_at,
            updated_at=self.updated_at,
            started_at=self.started_at,
            finished_at=self.finished_at,
        )

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> Optional[PostprocessQueueItem]:
        source_path = data.get('source_path')
        if not isinstance(source_path, str) or not source_path:
            return None
        try:
            room_id = int(data.get('room_id', 0))
        except (TypeError, ValueError):
            room_id = 0
        raw_status = str(data.get('status', PostprocessTaskStatus.PENDING.value))
        valid_statuses = {s.value for s in PostprocessTaskStatus}
        if raw_status not in valid_statuses:
            raw_status = PostprocessTaskStatus.PENDING.value
        norm_key = _normalize_path_key(source_path)
        item_id = str(data.get('id') or _make_item_id(norm_key))
        now = time.time()
        return cls(
            id=item_id,
            room_id=room_id,
            source_path=source_path,
            status=raw_status,
            result_path=data.get('result_path') if isinstance(data.get('result_path'), str) else None,
            error=str(data.get('error') or ''),
            attempts=max(0, int(data.get('attempts') or 0)),
            created_at=float(data.get('created_at') or now),
            updated_at=float(data.get('updated_at') or now),
            started_at=float(data['started_at']) if data.get('started_at') is not None else None,
            finished_at=float(data['finished_at']) if data.get('finished_at') is not None else None,
        )


def _notify_after_save(fn: Callable[..., Any]) -> Callable[..., Any]:
    @wraps(fn)
    def wrapper(self: PostprocessQueueStore, *args: Any, **kwargs: Any) -> Any:
        result = fn(self, *args, **kwargs)
        if isinstance(result, PostprocessQueueItem):
            self._notify_listeners(result)
        return result

    return wrapper


class PostprocessQueueStore:
    """Atomic JSON-backed persistent store for postprocessing queue items."""

    def __init__(self, store_path: str, *, max_history: int = 200) -> None:
        self._store_path = os.path.abspath(store_path)
        self._max_history = max(20, int(max_history))
        self._lock = threading.Lock()
        self._items: Dict[str, PostprocessQueueItem] = {}
        self._listeners: List[Callable[[PostprocessQueueItem], None]] = []
        self._load()

    def add_listener(self, callback: Callable[[PostprocessQueueItem], None]) -> None:
        with self._lock:
            if callback not in self._listeners:
                self._listeners.append(callback)

    def remove_listener(self, callback: Callable[[PostprocessQueueItem], None]) -> None:
        with self._lock:
            with suppress(ValueError):
                self._listeners.remove(callback)

    def _notify_listeners(self, item: PostprocessQueueItem) -> None:
        with self._lock:
            listeners = list(self._listeners)
        for callback in listeners:
            try:
                callback(item.copy())
            except Exception as exc:
                logger.debug(f'PostprocessQueueStore listener failed: {repr(exc)}')

    @property
    def store_path(self) -> str:
        return self._store_path

    def _load(self) -> None:
        if not os.path.isfile(self._store_path):
            return
        try:
            with open(self._store_path, 'r', encoding='utf-8') as f:
                payload = json.load(f)
            raw_items = payload.get('items', []) if isinstance(payload, dict) else []
            if not isinstance(raw_items, list):
                raise ValueError('Invalid items field in postprocess queue store')
            for raw in raw_items:
                if not isinstance(raw, dict):
                    continue
                item = PostprocessQueueItem.from_dict(raw)
                if item is not None:
                    self._items[_normalize_path_key(item.source_path)] = item
        except Exception as exc:
            logger.warning(
                f"Failed to load postprocess queue store '{self._store_path}': {repr(exc)}; "
                'backing up corrupt file and starting with an empty queue'
            )
            backup_path = f'{self._store_path}.corrupt.{int(time.time())}'
            with suppress(OSError):
                os.replace(self._store_path, backup_path)
            self._items.clear()

    def _prune_history_locked(self) -> None:
        terminal_statuses = {
            PostprocessTaskStatus.COMPLETED.value,
            PostprocessTaskStatus.SKIPPED.value,
        }
        terminal_keys = [
            k for k, v in self._items.items() if v.status in terminal_statuses
        ]
        if len(terminal_keys) <= self._max_history:
            return
        terminal_keys.sort(key=lambda k: self._items[k].updated_at)
        excess = len(terminal_keys) - self._max_history
        for key in terminal_keys[:excess]:
            self._items.pop(key, None)

    def _save_locked(self) -> None:
        self._prune_history_locked()
        parent = os.path.dirname(self._store_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        payload = {
            'version': _SCHEMA_VERSION,
            'updated_at': time.time(),
            'items': [
                item.to_dict()
                for item in sorted(self._items.values(), key=lambda x: x.created_at)
            ],
        }
        fd, tmp_path = tempfile.mkstemp(
            prefix='.postprocess_queue_', suffix='.tmp', dir=parent or '.'
        )
        try:
            with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp_path, self._store_path)
        except Exception:
            with suppress(OSError):
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)
            raise

    @_notify_after_save
    def enqueue(self, room_id: int, source_path: str) -> PostprocessQueueItem:
        norm_key = _normalize_path_key(source_path)
        now = time.time()
        with self._lock:
            existing = self._items.get(norm_key)
            if existing is not None:
                existing.room_id = room_id
                existing.source_path = source_path
                existing.status = PostprocessTaskStatus.PENDING.value
                existing.error = ''
                existing.updated_at = now
                existing.finished_at = None
                item = existing
            else:
                item = PostprocessQueueItem(
                    id=_make_item_id(norm_key),
                    room_id=room_id,
                    source_path=source_path,
                    status=PostprocessTaskStatus.PENDING.value,
                    created_at=now,
                    updated_at=now,
                )
                self._items[norm_key] = item
            self._save_locked()
            return item.copy()

    @_notify_after_save
    def mark_processing(self, source_path: str, *, room_id: int = 0) -> PostprocessQueueItem:
        norm_key = _normalize_path_key(source_path)
        now = time.time()
        with self._lock:
            item = self._items.get(norm_key)
            if item is None:
                item = PostprocessQueueItem(
                    id=_make_item_id(norm_key),
                    room_id=room_id,
                    source_path=source_path,
                    status=PostprocessTaskStatus.PROCESSING.value,
                    attempts=1,
                    created_at=now,
                    updated_at=now,
                    started_at=now,
                )
                self._items[norm_key] = item
            else:
                if room_id:
                    item.room_id = room_id
                item.status = PostprocessTaskStatus.PROCESSING.value
                item.attempts += 1
                item.error = ''
                item.started_at = now
                item.updated_at = now
                item.finished_at = None
            self._save_locked()
            return item.copy()

    @_notify_after_save
    def mark_completed(
        self, source_path: str, result_path: Optional[str] = None
    ) -> Optional[PostprocessQueueItem]:
        norm_key = _normalize_path_key(source_path)
        now = time.time()
        with self._lock:
            item = self._items.get(norm_key)
            if item is None:
                return None
            item.status = PostprocessTaskStatus.COMPLETED.value
            item.result_path = result_path
            item.error = ''
            item.updated_at = now
            item.finished_at = now
            self._save_locked()
            return item.copy()

    @_notify_after_save
    def mark_failed(self, source_path: str, error: str) -> Optional[PostprocessQueueItem]:
        norm_key = _normalize_path_key(source_path)
        now = time.time()
        with self._lock:
            item = self._items.get(norm_key)
            if item is None:
                return None
            item.status = PostprocessTaskStatus.FAILED.value
            item.error = _truncate_error(error or 'Postprocessing failed')
            item.updated_at = now
            item.finished_at = now
            self._save_locked()
            return item.copy()

    @_notify_after_save
    def mark_skipped(self, source_path: str, reason: str) -> Optional[PostprocessQueueItem]:
        norm_key = _normalize_path_key(source_path)
        now = time.time()
        with self._lock:
            item = self._items.get(norm_key)
            if item is None:
                return None
            item.status = PostprocessTaskStatus.SKIPPED.value
            item.error = _truncate_error(reason or 'Skipped')
            item.updated_at = now
            item.finished_at = now
            self._save_locked()
            return item.copy()

    def remove_by_source_paths(self, source_paths: Iterable[str]) -> int:
        """Remove persisted queue items matching any of the given source paths."""
        keys = {
            _normalize_path_key(str(p).strip())
            for p in source_paths
            if p and str(p).strip()
        }
        if not keys:
            return 0
        removed = 0
        with self._lock:
            for key in keys:
                if key in self._items:
                    self._items.pop(key, None)
                    removed += 1
            if removed > 0:
                self._save_locked()
        return removed

    def recover_for_room(self, room_id: int) -> List[PostprocessQueueItem]:
        """Recover unfinished items (pending/processing) for a room after restart."""
        unfinished_statuses = {
            PostprocessTaskStatus.PENDING.value,
            PostprocessTaskStatus.PROCESSING.value,
        }
        to_requeue: List[PostprocessQueueItem] = []
        dirty = False
        now = time.time()

        with self._lock:
            candidates = [
                item
                for item in self._items.values()
                if item.room_id == room_id and item.status in unfinished_statuses
            ]
            candidates.sort(key=lambda x: x.created_at)

            for item in candidates:
                was_processing = item.status == PostprocessTaskStatus.PROCESSING.value
                _cleanup_stale_part_file(item.source_path)

                ready, reason = is_source_ready_for_postprocess(item.source_path)
                if not ready:
                    logger.warning(
                        f"Skipping persisted postprocess item '{item.source_path}' "
                        f'for room {room_id}: {reason}'
                    )
                    item.status = PostprocessTaskStatus.SKIPPED.value
                    item.error = _truncate_error(f'Skipped on recovery: {reason}')
                    item.updated_at = now
                    item.finished_at = now
                    dirty = True
                    continue

                if was_processing:
                    logger.info(
                        f"Re-queueing interrupted postprocess item '{item.source_path}' "
                        f'for room {room_id}'
                    )
                    item.status = PostprocessTaskStatus.PENDING.value
                    item.error = ''
                    item.updated_at = now
                    item.finished_at = None
                    dirty = True

                to_requeue.append(item.copy())

            if dirty:
                self._save_locked()

        return to_requeue

    def get_protected_paths(self) -> List[str]:
        """Return paths of unfinished (pending/processing) items for SpaceReclaimer protection."""
        protected_statuses = {
            PostprocessTaskStatus.PENDING.value,
            PostprocessTaskStatus.PROCESSING.value,
        }
        paths: List[str] = []
        with self._lock:
            for item in self._items.values():
                if item.status not in protected_statuses:
                    continue
                paths.append(item.source_path)
                if item.source_path.lower().endswith('.m4s'):
                    paths.append(playlist_path(item.source_path))
                part_path = part_mp4_path_for(item.source_path)
                if part_path:
                    paths.append(part_path)
        return paths

    def list_items(
        self,
        *,
        room_id: Optional[int] = None,
        status: Optional[str] = None,
    ) -> List[PostprocessQueueItem]:
        with self._lock:
            result = [
                item.copy()
                for item in self._items.values()
                if (room_id is None or item.room_id == room_id)
                and (status is None or item.status == status)
            ]
        result.sort(key=lambda x: x.updated_at, reverse=True)
        return result

    def get_item(self, item_id_or_path: str) -> Optional[PostprocessQueueItem]:
        if not item_id_or_path:
            return None
        with self._lock:
            norm_key = _normalize_path_key(item_id_or_path)
            if norm_key in self._items:
                return self._items[norm_key].copy()
            for item in self._items.values():
                if item.id == item_id_or_path:
                    return item.copy()
        return None

    def prepare_retry(
        self, item_id_or_path: str
    ) -> Tuple[Optional[PostprocessQueueItem], Optional[str]]:
        """Validate and transition a failed item back to pending for manual retry."""
        now = time.time()
        with self._lock:
            target: Optional[PostprocessQueueItem] = None
            norm_key = _normalize_path_key(item_id_or_path)
            if norm_key in self._items:
                target = self._items[norm_key]
            else:
                for item in self._items.values():
                    if item.id == item_id_or_path:
                        target = item
                        break
            if target is None:
                return None, 'Postprocess task item not found'
            if target.status == PostprocessTaskStatus.PROCESSING.value:
                return None, 'Postprocess task is currently processing'
            if target.status == PostprocessTaskStatus.PENDING.value:
                return target.copy(), None
            if target.status == PostprocessTaskStatus.COMPLETED.value:
                return None, 'Postprocess task is already completed'

            _cleanup_stale_part_file(target.source_path)
            ready, reason = is_source_ready_for_postprocess(target.source_path)
            if not ready:
                target.status = PostprocessTaskStatus.SKIPPED.value
                target.error = _truncate_error(f'Cannot retry: {reason}')
                target.updated_at = now
                target.finished_at = now
                self._save_locked()
                return None, f'Source file unavailable for retry ({reason})'

            target.status = PostprocessTaskStatus.PENDING.value
            target.error = ''
            target.updated_at = now
            target.finished_at = None
            self._save_locked()
            return target.copy(), None
