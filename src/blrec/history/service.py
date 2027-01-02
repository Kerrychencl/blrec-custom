from __future__ import annotations

import asyncio
import math
import os
import threading
import time
from contextlib import suppress
from dataclasses import dataclass, field
from typing import Any, Dict, Final, List, Mapping, Optional, Tuple

from loguru import logger

from ..event import (
    DanmakuOnlySessionFinishedEvent,
    EventCenter,
    OfflineRevenueEvent,
    RecordingCancelledEvent,
    RecordingFinishedEvent,
    RecordingStartedEvent,
    RoomChangeEvent,
    VideoFileCompletedEvent,
    VideoFileCreatedEvent,
)
from ..event.typing import Event
from ..utils.url import is_transcoded_stream_url
from .danmaku_index import (
    _discover_archived_danmaku_xmls,
    archive_session_danmaku_xmls,
    dedup_xml_paths_by_content,
    discover_live_temp_danmaku_xmls,
    discover_session_danmaku_xmls,
    summarize_danmaku_xmls,
)
from .store import HistoryStore, normalize_source_key

__all__ = ('HistoryService',)

_DEFAULT_SAMPLE_INTERVAL_SEC: Final[float] = 5.0
_EMPTY_M4S_DISCARDED_MARKER: Final[str] = 'empty 0-second m4s'
_FALSE_VALUES: Final = frozenset({'0', 'false', 'off', 'no'})
_TRUE_VALUES: Final = frozenset({'1', 'true', 'yes', 'on'})


def _parse_bool_env(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    val = raw.strip().lower()
    if val in _TRUE_VALUES:
        return True
    if val in _FALSE_VALUES:
        return False
    logger.warning(f'Invalid boolean env {name}={raw!r}; using default {default}')
    return default


def _parse_float_env(
    name: str,
    default: float,
    *,
    min_value: Optional[float] = None,
    max_value: Optional[float] = None,
) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        val = default
    else:
        try:
            val = float(raw.strip())
            if not math.isfinite(val):
                raise ValueError('non-finite')
        except ValueError:
            logger.warning(f'Invalid float env {name}={raw!r}; using default {default}')
            val = default
    if min_value is not None and val < min_value:
        val = min_value
    if max_value is not None and val > max_value:
        val = max_value
    return val


@dataclass
class _ActiveSessionState:
    session_id: int
    room_id: int
    user_name: str
    title: str
    area_name: str
    started_at: float
    last_heartbeat_at: float
    total_size: int = 0
    dl_rate_sum: float = 0.0
    rec_rate_sum: float = 0.0
    rate_samples: int = 0
    peak_dl_rate: float = 0.0
    peak_rec_rate: float = 0.0
    reconnect_count: int = 0
    stall_restart_count: int = 0
    lost_segments: int = 0
    lost_duration_sec: float = 0.0
    files: Dict[str, int] = field(default_factory=dict)
    title_history: List[Dict[str, Any]] = field(default_factory=list)
    quality_number: int = 0
    is_transcoded: bool = False
    stream_format: str = ''
    live_start_time: float = 0.0
    danmaku_only: bool = False
    skip_kept_files: bool = False
    resumed_from_skip: bool = False
    video_paused_at: Optional[float] = None
    video_paused_total_sec: float = 0.0
    internal_danmaku_files: List[str] = field(default_factory=list)

    @property
    def avg_dl_rate(self) -> float:
        return (self.dl_rate_sum / self.rate_samples) if self.rate_samples > 0 else 0.0

    @property
    def avg_rec_rate(self) -> float:
        return (self.rec_rate_sum / self.rate_samples) if self.rate_samples > 0 else 0.0


class HistoryService:
    """Subscribes to recording/postprocess events and samples heartbeats & rates."""

    def __init__(
        self,
        store: HistoryStore,
        task_manager: Any,
        *,
        enabled: Optional[bool] = None,
        sample_interval_sec: Optional[float] = None,
    ) -> None:
        self._store = store
        self._task_manager = task_manager
        self._enabled = (
            _parse_bool_env('BLREC_HISTORY_ENABLED', True)
            if enabled is None
            else bool(enabled)
        )
        self._sample_interval_sec = (
            _parse_float_env(
                'BLREC_HISTORY_SAMPLE_INTERVAL',
                _DEFAULT_SAMPLE_INTERVAL_SEC,
                min_value=1.0,
                max_value=60.0,
            )
            if sample_interval_sec is None
            else max(1.0, min(60.0, float(sample_interval_sec)))
        )

        self._state_lock = threading.RLock()
        self._active_sessions: Dict[int, _ActiveSessionState] = {}
        self._danmaku_threads: List[threading.Thread] = []
        self._last_total_nonzero = False
        self._subscription: Any = None
        self._sampler_task: Optional[asyncio.Task[None]] = None
        self._running = False

    @property
    def enabled(self) -> bool:
        return self._enabled

    @property
    def store(self) -> HistoryStore:
        return self._store

    def start(self) -> None:
        if not self._enabled:
            logger.info('HistoryService is disabled via BLREC_HISTORY_ENABLED=0')
            return
        if self._running:
            return
        recovered = self._store.recover_interrupted_sessions()
        if recovered > 0:
            logger.warning(
                f'Recovered {recovered} unfinished recording session(s) '
                'as interrupted from previous run'
            )
        cleaned_ghosts = self._store.cleanup_empty_ghost_files()
        if cleaned_ghosts > 0:
            logger.info(
                f'Cleaned up {cleaned_ghosts} empty .m4s ghost file record(s) from history'
            )
        self._subscription = EventCenter.get_instance().events.subscribe(self._on_event)
        self._running = True
        self._sampler_task = asyncio.create_task(self._sample_loop())
        logger.info(
            f"HistoryService started (db='{self._store.db_path}', "
            f'sample_interval={self._sample_interval_sec:.1f}s)'
        )

    async def stop(self) -> None:
        self._running = False
        if self._subscription is not None:
            with suppress(Exception):
                self._subscription.dispose()
            self._subscription = None
        if self._sampler_task is not None:
            self._sampler_task.cancel()
            with suppress(asyncio.CancelledError):
                await self._sampler_task
            self._sampler_task = None
        try:
            await asyncio.to_thread(self.wait_danmaku_stats, 10.0)
        except Exception as exc:
            logger.warning(f'Waiting for background danmaku stats failed during stop: {repr(exc)}')
        self._store.flush(timeout=5.0)
        self._store.close(timeout=5.0)

    # ------------------------------------------------------------------
    # Event & postprocess callbacks
    # ------------------------------------------------------------------

    def _get_room_health(self, room_id: int) -> Dict[str, Any]:
        default = {
            'reconnect_count': 0,
            'stall_restart_count': 0,
            'lost_segments': 0,
            'lost_duration_sec': 0.0,
        }
        if self._task_manager is None:
            return default
        tasks_map = getattr(self._task_manager, '_tasks', None)
        if not isinstance(tasks_map, dict):
            return default
        task = tasks_map.get(room_id)
        if task is None:
            return default
        getter = getattr(task, 'get_health_snapshot', None)
        if not callable(getter):
            return default
        try:
            snap = getter()
            if isinstance(snap, dict):
                return {
                    'reconnect_count': max(0, int(snap.get('reconnect_count', 0) or 0)),
                    'stall_restart_count': max(0, int(snap.get('stall_restart_count', 0) or 0)),
                    'lost_segments': max(0, int(snap.get('lost_segments', 0) or 0)),
                    'lost_duration_sec': max(0.0, float(snap.get('lost_duration_sec', 0.0) or 0.0)),
                }
        except Exception:
            pass
        return default

    def _get_room_meta(
        self, room_id: int, fallback_room_info: Any = None
    ) -> Tuple[str, str, str]:
        user_name = ''
        title = ''
        area_name = ''
        if self._task_manager is not None:
            with suppress(Exception):
                task_data = self._task_manager.get_task_data(room_id)
                user_name = str(getattr(task_data.user_info, 'name', '') or '')
                title = str(getattr(task_data.room_info, 'title', '') or '')
                area_name = str(getattr(task_data.room_info, 'area_name', '') or '')
        if fallback_room_info is not None:
            if not title:
                title = str(getattr(fallback_room_info, 'title', '') or '')
            if not area_name:
                area_name = str(getattr(fallback_room_info, 'area_name', '') or '')
        return user_name, title, area_name

    def _get_room_live_start_time(
        self, room_id: int, fallback_room_info: Any = None
    ) -> float:
        if fallback_room_info is not None:
            raw = getattr(fallback_room_info, 'live_start_time', 0) or 0
            if raw and float(raw) > 0:
                return float(raw)
        if self._task_manager is not None:
            with suppress(Exception):
                task_data = self._task_manager.get_task_data(room_id)
                raw = getattr(task_data.room_info, 'live_start_time', 0) or 0
                if raw and float(raw) > 0:
                    return float(raw)
        return 0.0

    @staticmethod
    def _resolve_task_is_transcoded(task_status: Any) -> bool:
        if hasattr(task_status, 'is_transcoded'):
            return bool(getattr(task_status, 'is_transcoded', False))
        stream_url = str(getattr(task_status, 'stream_url', '') or '')
        rec_total = max(0, int(getattr(task_status, 'rec_total', 0) or 0))
        rec_rate = max(0.0, float(getattr(task_status, 'rec_rate', 0.0) or 0.0))
        if rec_total <= 0 and rec_rate <= 0.0:
            return False
        return is_transcoded_stream_url(stream_url)

    def _get_room_stream_meta(self, room_id: int) -> Tuple[int, bool, str]:
        quality_number = 0
        is_transcoded = False
        stream_format = ''
        if self._task_manager is not None:
            with suppress(Exception):
                task_data = self._task_manager.get_task_data(room_id)
                task_status = getattr(task_data, 'task_status', None)
                if task_status is not None:
                    quality_number = max(
                        0, int(getattr(task_status, 'real_quality_number', 0) or 0)
                    )
                    is_transcoded = self._resolve_task_is_transcoded(task_status)
                    raw_fmt = getattr(task_status, 'real_stream_format', '')
                    stream_format = str(getattr(raw_fmt, 'value', raw_fmt) or '')
        return quality_number, is_transcoded, stream_format

    @staticmethod
    def _record_title_entry(state: _ActiveSessionState, title: str, ts: float) -> bool:
        cleaned = str(title or '').strip()
        if not cleaned:
            return False
        if state.title_history and state.title_history[-1].get('title') == cleaned:
            return False
        if len(state.title_history) < 50:
            state.title_history.append({'ts': float(ts), 'title': cleaned})
        return True

    def _start_active_session_locked(
        self,
        room_id: int,
        *,
        user_name: str = '',
        title: str = '',
        area_name: str = '',
        now: Optional[float] = None,
        quality_number: int = 0,
        is_transcoded: bool = False,
        stream_format: str = '',
        live_start_time: float = 0.0,
        status: str = 'recording',
    ) -> _ActiveSessionState:
        ts = float(now) if now is not None else time.time()
        existing = self._active_sessions.pop(room_id, None)
        if existing is not None:
            paused_sec = existing.video_paused_total_sec
            if existing.video_paused_at is not None:
                paused_sec += max(0.0, ts - existing.video_paused_at)
            self._store.finish_session(
                existing.session_id,
                status='finished',
                ended_at=ts,
                duration_sec=max(0.0, ts - existing.started_at - paused_sec),
                total_size=existing.total_size,
                user_name=existing.user_name,
                title=existing.title,
                area_name=existing.area_name,
                avg_dl_rate=existing.avg_dl_rate,
                avg_rec_rate=existing.avg_rec_rate,
                peak_dl_rate=existing.peak_dl_rate,
                peak_rec_rate=existing.peak_rec_rate,
                reconnect_count=existing.reconnect_count,
                stall_restart_count=existing.stall_restart_count,
                lost_segments=existing.lost_segments,
                lost_duration_sec=existing.lost_duration_sec,
                title_history=existing.title_history,
                quality_number=existing.quality_number,
                is_transcoded=existing.is_transcoded,
                stream_format=existing.stream_format,
            )
        elif live_start_time > 0:
            prev: Optional[Dict[str, Any]] = None
            with suppress(Exception):
                prev = self._store.find_reusable_session(
                    room_id, live_start_time, now=ts
                )
            if prev is not None:
                prev_files: Dict[str, int] = {}
                for f in prev.get('files') or ():
                    src_path = str(f.get('source_path') or '')
                    if src_path:
                        prev_files[normalize_source_key(src_path)] = max(
                            0, int(f.get('file_size') or 0)
                        )
                prev_started_at = float(prev['started_at'])
                prev_title_history = list(prev.get('title_history') or ())
                eff_user_name = user_name or str(prev.get('user_name') or '')
                eff_title = title or str(prev.get('title') or '')
                eff_area_name = area_name or str(prev.get('area_name') or '')
                eff_qn = max(0, int(quality_number or 0)) or max(
                    0, int(prev.get('quality_number') or 0)
                )
                eff_transcoded = bool(is_transcoded) or bool(prev.get('is_transcoded'))
                eff_fmt = str(stream_format or '') or str(prev.get('stream_format') or '')
                eff_total_size = max(
                    int(prev.get('total_size') or 0), sum(prev_files.values())
                )
                eff_live_start = float(prev.get('live_start_time') or live_start_time)

                is_dm_only = False
                skip_kept = False
                if status == 'danmaku_only' and not prev_files:
                    is_dm_only = True
                    video_paused_total_sec = 0.0
                    video_paused_at: Optional[float] = prev_started_at
                elif status == 'danmaku_only' and prev_files:
                    skip_kept = True
                    prev_dur = max(0.0, float(prev.get('duration_sec') or 0.0))
                    video_paused_total_sec = max(
                        0.0, (ts - prev_started_at) - prev_dur
                    )
                    video_paused_at = ts
                else:
                    if prev.get('status') == 'danmaku_only' and not prev_files:
                        video_paused_total_sec = max(0.0, ts - prev_started_at)
                        video_paused_at = None
                    else:
                        prev_dur = max(0.0, float(prev.get('duration_sec') or 0.0))
                        video_paused_total_sec = max(
                            0.0, (ts - prev_started_at) - prev_dur
                        )
                        video_paused_at = None

                state = _ActiveSessionState(
                    session_id=int(prev['id']),
                    room_id=room_id,
                    user_name=eff_user_name,
                    title=eff_title,
                    area_name=eff_area_name,
                    started_at=prev_started_at,
                    last_heartbeat_at=ts,
                    total_size=eff_total_size,
                    reconnect_count=max(0, int(prev.get('reconnect_count') or 0)),
                    stall_restart_count=max(0, int(prev.get('stall_restart_count') or 0)),
                    lost_segments=max(0, int(prev.get('lost_segments') or 0)),
                    lost_duration_sec=max(0.0, float(prev.get('lost_duration_sec') or 0.0)),
                    files=prev_files,
                    title_history=prev_title_history,
                    quality_number=eff_qn,
                    is_transcoded=eff_transcoded,
                    stream_format=eff_fmt,
                    live_start_time=eff_live_start,
                    danmaku_only=is_dm_only,
                    skip_kept_files=skip_kept,
                    video_paused_at=video_paused_at,
                    video_paused_total_sec=video_paused_total_sec,
                )
                if title:
                    self._record_title_entry(state, title, ts)
                reopen_status = 'danmaku_only' if is_dm_only else 'recording'
                self._store.reopen_session(
                    state.session_id,
                    status=reopen_status,
                    last_heartbeat_at=ts,
                    user_name=state.user_name,
                    title=state.title,
                    area_name=state.area_name,
                    title_history=list(state.title_history),
                    quality_number=state.quality_number,
                    is_transcoded=state.is_transcoded,
                    stream_format=state.stream_format,
                    mark_resumed_from_skip=(
                        reopen_status == 'recording'
                        and prev.get('status') == 'danmaku_only'
                    ),
                )
                self._active_sessions[room_id] = state
                return state

        init_history = [{'ts': ts, 'title': title.strip()}] if str(title or '').strip() else []
        qn = max(0, int(quality_number or 0))
        transcoded = bool(is_transcoded)
        fmt = str(stream_format or '')
        session_id = self._store.start_session(
            room_id=room_id,
            user_name=user_name,
            title=title,
            area_name=area_name,
            started_at=ts,
            title_history=init_history,
            quality_number=qn,
            is_transcoded=transcoded,
            stream_format=fmt,
            live_start_time=live_start_time,
        )
        is_dm_only = status == 'danmaku_only'
        state = _ActiveSessionState(
            session_id=session_id,
            room_id=room_id,
            user_name=user_name,
            title=title,
            area_name=area_name,
            started_at=ts,
            last_heartbeat_at=ts,
            title_history=init_history,
            quality_number=qn,
            is_transcoded=transcoded,
            stream_format=fmt,
            live_start_time=live_start_time,
            danmaku_only=is_dm_only,
            video_paused_at=ts if is_dm_only else None,
        )
        if is_dm_only:
            self._store.update_session_status(session_id, 'danmaku_only', reset_size=True)
        self._active_sessions[room_id] = state
        return state

    def _ensure_active_session_locked(
        self,
        room_id: int,
        *,
        user_name: str = '',
        title: str = '',
        area_name: str = '',
        now: Optional[float] = None,
        quality_number: int = 0,
        is_transcoded: bool = False,
        stream_format: str = '',
        status: str = 'recording',
    ) -> _ActiveSessionState:
        state = self._active_sessions.get(room_id)
        if state is not None:
            return state
        if not user_name and not title and not area_name:
            user_name, title, area_name = self._get_room_meta(room_id)
        if not quality_number and not is_transcoded and not stream_format:
            quality_number, is_transcoded, stream_format = self._get_room_stream_meta(room_id)
        live_start = self._get_room_live_start_time(room_id)
        return self._start_active_session_locked(
            room_id,
            user_name=user_name,
            title=title,
            area_name=area_name,
            now=now,
            quality_number=quality_number,
            is_transcoded=is_transcoded,
            stream_format=stream_format,
            live_start_time=live_start,
            status=status,
        )

    @staticmethod
    def _merge_unique_paths(*groups: Optional[List[str]]) -> List[str]:
        merged: List[str] = []
        seen: set[str] = set()
        for group in groups:
            if not group:
                continue
            for raw in group:
                if not raw:
                    continue
                try:
                    norm = os.path.normcase(os.path.abspath(raw))
                except (OSError, ValueError):
                    continue
                if norm in seen:
                    continue
                seen.add(norm)
                merged.append(raw)
        return merged

    def _spawn_danmaku_stats_thread(
        self,
        session_id: int,
        file_paths: List[str],
        fallback_danmu_total: int,
        room_id: int,
        *,
        internal_xml_paths: Optional[List[str]] = None,
        cleanup_internal_xmls: bool = False,
        live_start_time: float = 0.0,
    ) -> threading.Thread:
        thread = threading.Thread(
            target=self._persist_session_danmaku_stats,
            args=(session_id, file_paths, fallback_danmu_total, room_id),
            kwargs={
                'internal_xml_paths': list(internal_xml_paths or ()),
                'cleanup_internal_xmls': cleanup_internal_xmls,
                'live_start_time': float(live_start_time or 0.0),
            },
            daemon=True,
            name=f'HistoryDanmakuStats-{session_id}',
        )
        with self._state_lock:
            self._danmaku_threads = [t for t in self._danmaku_threads if t.is_alive()]
            self._danmaku_threads.append(thread)
        thread.start()
        return thread

    def wait_danmaku_stats(self, timeout: float = 10.0) -> None:
        with self._state_lock:
            threads = list(self._danmaku_threads)
        deadline = time.monotonic() + max(0.1, float(timeout))
        for t in threads:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            if t.is_alive():
                t.join(timeout=remaining)
        with self._state_lock:
            self._danmaku_threads = [t for t in self._danmaku_threads if t.is_alive()]

    def _consume_recorder_internal_files(self, room_id: int) -> List[str]:
        if self._task_manager is None:
            return []
        tasks_map = getattr(self._task_manager, '_tasks', None)
        if not isinstance(tasks_map, dict):
            return []
        task = tasks_map.get(room_id)
        if task is None:
            return []
        recorder = getattr(task, '_recorder', None)
        consumer = getattr(recorder, 'consume_internal_danmaku_files', None)
        if callable(consumer):
            with suppress(Exception):
                files = consumer()
                if isinstance(files, list):
                    return list(files)
        return []

    def _persist_session_danmaku_stats(
        self,
        session_id: int,
        file_paths: List[str],
        fallback_danmu_total: int = 0,
        room_id: Optional[int] = None,
        *,
        internal_xml_paths: Optional[List[str]] = None,
        cleanup_internal_xmls: bool = False,
        live_start_time: float = 0.0,
    ) -> None:
        try:
            discovered_live_temps: List[str] = []
            if room_id is not None and float(live_start_time or 0.0) > 0.0:
                discovered_live_temps = discover_live_temp_danmaku_xmls(
                    self._store.danmaku_archive_dir,
                    int(room_id),
                    live_start_time=float(live_start_time),
                )
            dedup_internal = self._merge_unique_paths(
                internal_xml_paths, discovered_live_temps
            )
            internal_existing: List[str] = []
            internal_non_empty: List[str] = []
            for p in dedup_internal:
                if not p.lower().endswith('.xml'):
                    continue
                abs_p = os.path.abspath(p)
                if os.path.isfile(abs_p):
                    internal_existing.append(abs_p)
                    with suppress(OSError):
                        if os.path.getsize(abs_p) > 0:
                            internal_non_empty.append(abs_p)
            if len(internal_existing) > 1:
                def _internal_mtime_key(pair: Any) -> Any:
                    idx, xml_p = pair
                    try:
                        return (os.path.getmtime(xml_p), idx)
                    except OSError:
                        return (float('inf'), idx)

                internal_existing = [
                    xml_p
                    for _, xml_p in sorted(
                        enumerate(internal_existing), key=_internal_mtime_key
                    )
                ]

            file_rows = [{'source_path': p, 'result_path': ''} for p in file_paths if p]
            if internal_existing:
                external_xmls = discover_session_danmaku_xmls(file_rows)
                merged_xmls = self._merge_unique_paths(external_xmls, internal_existing)
                if external_xmls and internal_existing:
                    def _mtime_sort_key(pair: Any) -> Any:
                        idx, xml_p = pair
                        try:
                            return (os.path.getmtime(xml_p), idx)
                        except OSError:
                            return (float('inf'), idx)

                    xml_paths = [
                        xml_p
                        for _, xml_p in sorted(enumerate(merged_xmls), key=_mtime_sort_key)
                    ]
                else:
                    xml_paths = merged_xmls
            else:
                xml_paths = discover_session_danmaku_xmls(
                    file_rows,
                    archive_dir=self._store.danmaku_archive_dir,
                    room_id=room_id,
                    session_id=session_id,
                )

            existing_archived: List[str] = []
            if room_id is not None:
                existing_archived = _discover_archived_danmaku_xmls(
                    self._store.danmaku_archive_dir, int(room_id), session_id
                )

            archived_paths: List[str] = []
            raw_non_empty: List[str] = []
            if xml_paths and room_id is not None:
                raw_xmls = [p for p in xml_paths if p.lower().endswith('.xml')]
                for p in raw_xmls:
                    with suppress(OSError):
                        if os.path.isfile(p) and os.path.getsize(p) > 0:
                            raw_non_empty.append(p)
                if raw_xmls:
                    archived_paths = archive_session_danmaku_xmls(
                        raw_xmls,
                        archive_dir=self._store.danmaku_archive_dir,
                        room_id=room_id,
                        session_id=session_id,
                        force=True,
                        preserve_existing=True,
                    )
            summary_paths = dedup_xml_paths_by_content([*existing_archived, *xml_paths])
            agg, readable = summarize_danmaku_xmls(summary_paths)
            if agg is not None and readable > 0:
                interacting: Optional[int] = len(agg.unique_user_keys)
                danmu_count = agg.danmu_count
                sc_count = agg.sc_count
                guard_count = agg.guard_count
                guard_governor_count = agg.guard_governor_count
                guard_admiral_count = agg.guard_admiral_count
                guard_captain_count = agg.guard_captain_count
                guard_months = agg.guard_months
                guard_has_annual = agg.guard_has_annual
                guard_governor_months = agg.guard_governor_months
                guard_admiral_months = agg.guard_admiral_months
                guard_captain_months = agg.guard_captain_months
                guard_governor_has_annual = agg.guard_governor_has_annual
                guard_admiral_has_annual = agg.guard_admiral_has_annual
                guard_captain_has_annual = agg.guard_captain_has_annual
                guard_governor_annual_count = agg.guard_governor_annual_count
                guard_admiral_annual_count = agg.guard_admiral_annual_count
                guard_captain_annual_count = agg.guard_captain_annual_count
                gift_count = agg.gift_count
                gift_rev_val: Optional[float] = agg.gift_revenue_yuan
                sc_rev_val: Optional[float] = agg.sc_revenue_yuan
                guard_rev_val: Optional[float] = agg.guard_revenue_yuan
                guard_gov_rev_val: Optional[float] = agg.guard_governor_revenue_yuan
                guard_adm_rev_val: Optional[float] = agg.guard_admiral_revenue_yuan
                guard_cap_rev_val: Optional[float] = agg.guard_captain_revenue_yuan
                total_rev_val: Optional[float] = agg.total_revenue_yuan
            else:
                interacting = None
                danmu_count = 0
                sc_count = 0
                guard_count = 0
                guard_governor_count = 0
                guard_admiral_count = 0
                guard_captain_count = 0
                guard_months = 0
                guard_has_annual = False
                guard_governor_months = 0
                guard_admiral_months = 0
                guard_captain_months = 0
                guard_governor_has_annual = False
                guard_admiral_has_annual = False
                guard_captain_has_annual = False
                guard_governor_annual_count = 0
                guard_admiral_annual_count = 0
                guard_captain_annual_count = 0
                gift_count = 0
                gift_rev_val = None
                sc_rev_val = None
                guard_rev_val = None
                guard_gov_rev_val = None
                guard_adm_rev_val = None
                guard_cap_rev_val = None
                total_rev_val = None
            eff_danmu = max(danmu_count, max(0, int(fallback_danmu_total or 0)))
            if interacting is not None or eff_danmu > 0 or sc_count > 0 or guard_count > 0 or gift_count > 0:
                self._store.update_session_danmaku_stats(
                    session_id,
                    interacting_users=interacting,
                    danmu_count=eff_danmu,
                    sc_count=sc_count,
                    guard_count=guard_count,
                    guard_governor_count=guard_governor_count,
                    guard_admiral_count=guard_admiral_count,
                    guard_captain_count=guard_captain_count,
                    guard_months=guard_months,
                    guard_has_annual=guard_has_annual,
                    guard_governor_months=guard_governor_months,
                    guard_admiral_months=guard_admiral_months,
                    guard_captain_months=guard_captain_months,
                    guard_governor_has_annual=guard_governor_has_annual,
                    guard_admiral_has_annual=guard_admiral_has_annual,
                    guard_captain_has_annual=guard_captain_has_annual,
                    guard_governor_annual_count=guard_governor_annual_count,
                    guard_admiral_annual_count=guard_admiral_annual_count,
                    guard_captain_annual_count=guard_captain_annual_count,
                    gift_count=gift_count,
                    total_revenue_yuan=total_rev_val,
                    gift_revenue_yuan=gift_rev_val,
                    sc_revenue_yuan=sc_rev_val,
                    guard_revenue_yuan=guard_rev_val,
                    guard_governor_revenue_yuan=guard_gov_rev_val,
                    guard_admiral_revenue_yuan=guard_adm_rev_val,
                    guard_captain_revenue_yuan=guard_cap_rev_val,
                )
            if cleanup_internal_xmls and internal_existing:
                if raw_non_empty:
                    expected_count = len(
                        dedup_xml_paths_by_content([*existing_archived, *raw_non_empty])
                    )
                    archive_ok = len(archived_paths) >= expected_count
                else:
                    archive_ok = True
                if archive_ok:
                    for tmp_xml in internal_existing:
                        with suppress(OSError):
                            if os.path.isfile(tmp_xml):
                                os.remove(tmp_xml)
        except Exception as exc:
            logger.debug(f'Failed to persist danmaku stats for session {session_id}: {repr(exc)}')

    def _on_event(self, event: Event) -> None:
        if not self._enabled:
            return
        try:
            if isinstance(event, RecordingStartedEvent):
                room_info = event.data.room_info
                room_id = int(room_info.room_id)
                user_name, title, area_name = self._get_room_meta(room_id, room_info)
                qn, transcoded, fmt = self._get_room_stream_meta(room_id)
                live_start = self._get_room_live_start_time(room_id, room_info)
                now = time.time()
                with self._state_lock:
                    existing = self._active_sessions.get(room_id)
                    was_actually_skipped = existing is not None and (
                        existing.resumed_from_skip
                        or existing.danmaku_only
                        or existing.skip_kept_files
                    )
                    same_resumed_session = existing is not None and (
                        was_actually_skipped
                        or (
                            live_start > 0
                            and existing.live_start_time > 0
                            and abs(existing.live_start_time - live_start) < 1.0
                            and not existing.files
                        )
                    )
                    if same_resumed_session and existing is not None:
                        if existing.video_paused_at is not None:
                            existing.video_paused_total_sec += max(
                                0.0, now - existing.video_paused_at
                            )
                            existing.video_paused_at = None
                        existing.danmaku_only = False
                        existing.skip_kept_files = False
                        existing.resumed_from_skip = False
                        existing.last_heartbeat_at = now
                        if user_name:
                            existing.user_name = user_name
                        if title:
                            self._record_title_entry(existing, title, now)
                            existing.title = title
                        if area_name:
                            existing.area_name = area_name
                        if qn > 0:
                            existing.quality_number = qn
                        if transcoded:
                            existing.is_transcoded = True
                        if fmt:
                            existing.stream_format = fmt
                        if live_start > 0 and existing.live_start_time <= 0:
                            existing.live_start_time = live_start
                        self._store.update_session_status(
                            existing.session_id,
                            'recording',
                            mark_resumed_from_skip=was_actually_skipped,
                        )
                    else:
                        self._start_active_session_locked(
                            room_id,
                            user_name=user_name,
                            title=title,
                            area_name=area_name,
                            now=now,
                            quality_number=qn,
                            is_transcoded=transcoded,
                            stream_format=fmt,
                            live_start_time=live_start,
                        )
            elif isinstance(event, VideoFileCreatedEvent):
                room_id = int(event.data.room_id)
                path = str(event.data.path or '')
                if not path:
                    return
                with self._state_lock:
                    state = self._ensure_active_session_locked(room_id)
                    state.files[normalize_source_key(path)] = 0
                    session_id = state.session_id
                self._store.record_file(session_id, room_id, path, file_size=0)
            elif isinstance(event, VideoFileCompletedEvent):
                room_id = int(event.data.room_id)
                path = str(event.data.path or '')
                if not path:
                    return
                file_size = 0
                with suppress(OSError):
                    if os.path.isfile(path):
                        file_size = int(os.path.getsize(path))
                with self._state_lock:
                    state = self._active_sessions.get(room_id)
                    session_id: Optional[int] = None
                    if state is not None:
                        session_id = state.session_id
                        state.files[normalize_source_key(path)] = file_size
                        state.total_size = max(state.total_size, sum(state.files.values()))
                self._store.update_file_size(
                    path,
                    file_size,
                    session_id=session_id,
                    room_id=room_id,
                )
            elif isinstance(event, RoomChangeEvent):
                room_info = event.data.room_info
                room_id = int(room_info.room_id)
                new_title = str(getattr(room_info, 'title', '') or '').strip()
                if not new_title:
                    return
                now = time.time()
                with self._state_lock:
                    state = self._active_sessions.get(room_id)
                    if state is None:
                        return
                    changed = self._record_title_entry(state, new_title, now)
                    state.title = new_title
                    if changed:
                        self._store.record_title_history(
                            state.session_id,
                            title=state.title,
                            title_history=list(state.title_history),
                        )
            elif isinstance(event, DanmakuOnlySessionFinishedEvent):
                room_info = event.data.room_info
                room_id = int(room_info.room_id)
                event_internal = list(getattr(event.data, 'internal_files', ()) or ())
                danmu_total = max(0, int(getattr(event.data, 'danmu_total', 0) or 0))
                now = time.time()
                user_name, title, area_name = self._get_room_meta(room_id, room_info)
                health = self._get_room_health(room_id)
                qn, transcoded, fmt = self._get_room_stream_meta(room_id)
                with self._state_lock:
                    state = self._active_sessions.pop(room_id, None)
                    if state is None:
                        return
                    if title:
                        self._record_title_entry(state, title, now)
                    merged_internal = self._merge_unique_paths(
                        state.internal_danmaku_files, event_internal
                    )
                    recorded_paths = list(state.files.keys())
                    if recorded_paths:
                        paused_extra = (
                            max(0.0, now - state.video_paused_at)
                            if state.video_paused_at is not None
                            else 0.0
                        )
                        duration_sec = max(
                            0.0,
                            (now - state.started_at)
                            - (state.video_paused_total_sec + paused_extra),
                        )
                        total_size = max(state.total_size, sum(state.files.values()))
                        self._store.finish_session(
                            state.session_id,
                            status='cancelled',
                            ended_at=now,
                            duration_sec=duration_sec,
                            total_size=total_size,
                            user_name=user_name or state.user_name,
                            title=title or state.title,
                            area_name=area_name or state.area_name,
                            avg_dl_rate=state.avg_dl_rate,
                            avg_rec_rate=state.avg_rec_rate,
                            peak_dl_rate=state.peak_dl_rate,
                            peak_rec_rate=state.peak_rec_rate,
                            reconnect_count=max(state.reconnect_count, health['reconnect_count']),
                            stall_restart_count=max(
                                state.stall_restart_count, health['stall_restart_count']
                            ),
                            lost_segments=max(state.lost_segments, health['lost_segments']),
                            lost_duration_sec=max(
                                state.lost_duration_sec, health['lost_duration_sec']
                            ),
                            title_history=list(state.title_history),
                            quality_number=qn or state.quality_number,
                            is_transcoded=state.is_transcoded or transcoded,
                            stream_format=fmt or state.stream_format,
                        )
                    else:
                        duration_sec = max(0.0, now - state.started_at)
                        self._store.finish_session(
                            state.session_id,
                            status='danmaku_only',
                            ended_at=now,
                            duration_sec=duration_sec,
                            total_size=0,
                            user_name=user_name or state.user_name,
                            title=title or state.title,
                            area_name=area_name or state.area_name,
                            title_history=list(state.title_history),
                        )
                self._spawn_danmaku_stats_thread(
                    state.session_id,
                    recorded_paths,
                    danmu_total,
                    room_id,
                    internal_xml_paths=merged_internal,
                    cleanup_internal_xmls=True,
                    live_start_time=state.live_start_time,
                )
            elif isinstance(event, (RecordingFinishedEvent, RecordingCancelledEvent)):
                room_info = event.data.room_info
                room_id = int(room_info.room_id)
                final_status = (
                    'finished'
                    if isinstance(event, RecordingFinishedEvent)
                    else 'cancelled'
                )
                now = time.time()
                rec_total = 0
                danmu_total = 0
                user_name, title, area_name = self._get_room_meta(room_id, room_info)
                if self._task_manager is not None:
                    with suppress(Exception):
                        td = self._task_manager.get_task_data(room_id)
                        rec_total = max(0, int(getattr(td.task_status, 'rec_total', 0) or 0))
                        danmu_total = max(0, int(getattr(td.task_status, 'danmu_total', 0) or 0))
                health = self._get_room_health(room_id)
                qn, transcoded, fmt = self._get_room_stream_meta(room_id)
                recorder_internal = self._consume_recorder_internal_files(room_id)
                with self._state_lock:
                    state = self._active_sessions.pop(room_id, None)
                    if state is None:
                        return
                    if title:
                        self._record_title_entry(state, title, now)
                    total_size = max(state.total_size, rec_total, sum(state.files.values()))
                    paused_extra = (
                        max(0.0, now - state.video_paused_at)
                        if state.video_paused_at is not None
                        else 0.0
                    )
                    duration_sec = max(
                        0.0,
                        (now - state.started_at)
                        - (state.video_paused_total_sec + paused_extra),
                    )
                    recorded_paths = list(state.files.keys())
                    merged_internal = self._merge_unique_paths(
                        state.internal_danmaku_files, recorder_internal
                    )
                    self._store.finish_session(
                        state.session_id,
                        status=final_status,
                        ended_at=now,
                        duration_sec=duration_sec,
                        total_size=total_size,
                        user_name=user_name or state.user_name,
                        title=title or state.title,
                        area_name=area_name or state.area_name,
                        avg_dl_rate=state.avg_dl_rate,
                        avg_rec_rate=state.avg_rec_rate,
                        peak_dl_rate=state.peak_dl_rate,
                        peak_rec_rate=state.peak_rec_rate,
                        reconnect_count=max(state.reconnect_count, health['reconnect_count']),
                        stall_restart_count=max(state.stall_restart_count, health['stall_restart_count']),
                        lost_segments=max(state.lost_segments, health['lost_segments']),
                        lost_duration_sec=max(state.lost_duration_sec, health['lost_duration_sec']),
                        title_history=list(state.title_history),
                        quality_number=qn or state.quality_number,
                        is_transcoded=state.is_transcoded or transcoded,
                        stream_format=fmt or state.stream_format,
                    )
                self._spawn_danmaku_stats_thread(
                    state.session_id,
                    recorded_paths,
                    danmu_total,
                    room_id,
                    internal_xml_paths=merged_internal,
                    cleanup_internal_xmls=bool(merged_internal)
                    or (final_status == 'finished' and state.live_start_time > 0),
                    live_start_time=state.live_start_time,
                )
            elif isinstance(event, OfflineRevenueEvent):
                data = event.data
                self._store.record_offline_revenue(
                    room_id=int(data.room_id),
                    user_name=str(data.user_name or ''),
                    event_ts=float(data.event_ts),
                    kind=str(data.kind or ''),
                    uid=int(data.uid or 0),
                    sender_name=str(data.sender_name or ''),
                    title=str(data.title or ''),
                    guard_level=int(data.guard_level or 0),
                    guard_months=int(data.guard_months or 0),
                    count=int(data.count or 1),
                    revenue_yuan=float(data.revenue_yuan or 0.0),
                    source_cmd=str(data.source_cmd or ''),
                    dedup_key=str(data.dedup_key or ''),
                )
        except Exception as exc:
            logger.debug(f'HistoryService failed to handle event {type(event).__name__}: {repr(exc)}')

    def remove_session_file(self, room_id: int, source_path: str) -> None:
        if not self._enabled or not source_path:
            return
        source_key = normalize_source_key(source_path)
        with self._state_lock:
            state = self._active_sessions.get(int(room_id))
            if state is not None and source_key in state.files:
                removed_size = max(0, int(state.files.pop(source_key, 0) or 0))
                if state.files:
                    state.total_size = max(
                        sum(state.files.values()),
                        max(0, state.total_size - removed_size),
                    )
                else:
                    state.total_size = max(0, state.total_size - removed_size)
        self._store.remove_session_file(room_id, source_path)

    def mark_session_skipped_keep_files(
        self,
        room_id: int,
        internal_danmaku_files: Optional[List[str]] = None,
    ) -> None:
        if not self._enabled:
            return
        rid = int(room_id)
        now = time.time()
        with self._state_lock:
            state = self._ensure_active_session_locked(rid)
            state.skip_kept_files = True
            state.danmaku_only = False
            state.resumed_from_skip = False
            if state.video_paused_at is None:
                state.video_paused_at = now
            state.internal_danmaku_files = self._merge_unique_paths(
                state.internal_danmaku_files, internal_danmaku_files
            )

    def mark_session_danmaku_only(
        self,
        room_id: int,
        deleted_video_paths: Optional[List[str]] = None,
        internal_danmaku_files: Optional[List[str]] = None,
    ) -> Optional[int]:
        if not self._enabled:
            return None
        rid = int(room_id)
        now = time.time()
        with self._state_lock:
            state = self._ensure_active_session_locked(rid, status='danmaku_only')
            for path in deleted_video_paths or ():
                if path:
                    state.files.pop(normalize_source_key(path), None)
            state.internal_danmaku_files = self._merge_unique_paths(
                state.internal_danmaku_files, internal_danmaku_files
            )
            if not state.files:
                state.danmaku_only = True
                state.skip_kept_files = False
                state.resumed_from_skip = False
                state.total_size = 0
                state.video_paused_total_sec = 0.0
                state.video_paused_at = state.started_at
                became_danmaku_only = True
            else:
                state.skip_kept_files = True
                state.danmaku_only = False
                state.resumed_from_skip = False
                state.total_size = sum(state.files.values())
                if state.video_paused_at is None:
                    state.video_paused_at = now
                became_danmaku_only = False
            session_id = state.session_id
        for path in deleted_video_paths or ():
            if path:
                self._store.remove_session_file(rid, path)
        if became_danmaku_only:
            self._store.update_session_status(session_id, 'danmaku_only', reset_size=True)
        return session_id

    def attach_restored_danmaku_only_session(
        self,
        room_id: int,
        internal_danmaku_files: Optional[List[str]] = None,
    ) -> Optional[int]:
        return self.mark_session_danmaku_only(
            room_id,
            deleted_video_paths=None,
            internal_danmaku_files=internal_danmaku_files,
        )

    def resume_skipped_session(self, room_id: int) -> Optional[int]:
        if not self._enabled:
            return None
        rid = int(room_id)
        now = time.time()
        with self._state_lock:
            state = self._active_sessions.get(rid)
            if state is None:
                return None
            if state.video_paused_at is not None:
                state.video_paused_total_sec += max(0.0, now - state.video_paused_at)
                state.video_paused_at = None
            state.danmaku_only = False
            state.skip_kept_files = False
            state.resumed_from_skip = True
            session_id = state.session_id
        self._store.update_session_status(
            session_id,
            'recording',
            reset_size=False,
            mark_resumed_from_skip=True,
        )
        return session_id

    def on_postprocess_item_updated(self, item: Any) -> None:
        if not self._enabled or item is None:
            return
        try:
            source_path = str(getattr(item, 'source_path', '') or '')
            if not source_path:
                return
            pp_status = str(getattr(item, 'status', 'none') or 'none')
            result_path = str(getattr(item, 'result_path', '') or '')
            error = str(getattr(item, 'error', '') or '')
            if pp_status == 'skipped' and _EMPTY_M4S_DISCARDED_MARKER in error.lower():
                room_id = int(getattr(item, 'room_id', 0) or 0)
                self.remove_session_file(room_id, source_path)
                return
            updated_at = float(getattr(item, 'updated_at', 0.0) or time.time())
            file_size = 0
            if pp_status == 'completed' and result_path:
                with suppress(OSError):
                    if os.path.isfile(result_path):
                        file_size = int(os.path.getsize(result_path))
            self._store.update_file_postprocess(
                source_path,
                postprocess_status=pp_status,
                result_path=result_path,
                postprocess_error=error,
                file_size=file_size,
                updated_at=updated_at,
            )
        except Exception as exc:
            logger.debug(f'HistoryService failed to sync postprocess update: {repr(exc)}')

    # ------------------------------------------------------------------
    # Heartbeat & rate sampling loop
    # ------------------------------------------------------------------

    async def _sample_loop(self) -> None:
        while self._running:
            try:
                await asyncio.sleep(self._sample_interval_sec)
                if not self._running:
                    break
                self._sample_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.debug(f'HistoryService sampler iteration failed: {repr(exc)}')

    def _sample_once(self, now: Optional[float] = None) -> None:
        if not self._enabled or self._task_manager is None:
            return
        ts = float(now) if now is not None else time.time()
        try:
            all_tasks = list(self._task_manager.get_all_task_data())
        except Exception as exc:
            logger.debug(f'HistoryService failed to read task data: {repr(exc)}')
            return

        heartbeats: List[Dict[str, Any]] = []
        metric_rows: List[Tuple[float, int, Optional[int], int, float, float, float, float, int]] = []
        total_dl_rate = 0.0
        total_rec_rate = 0.0
        recording_count = 0

        with self._state_lock:
            for task_data in all_tasks:
                task_status = getattr(task_data, 'task_status', None)
                if task_status is None:
                    continue
                running_status = getattr(task_status, 'running_status', None)
                status_val = getattr(running_status, 'value', running_status)
                if status_val != 'recording':
                    room_info = getattr(task_data, 'room_info', None)
                    if room_info is None:
                        continue
                    room_id = int(room_info.room_id)
                    state = self._active_sessions.get(room_id)
                    if state is None or not (state.danmaku_only or state.skip_kept_files):
                        continue
                    user_info = getattr(task_data, 'user_info', None)
                    user_name = str(getattr(user_info, 'name', '') or '')
                    title = str(getattr(room_info, 'title', '') or '')
                    area_name = str(getattr(room_info, 'area_name', '') or '')
                    state.last_heartbeat_at = ts
                    if user_name:
                        state.user_name = user_name
                    if title:
                        self._record_title_entry(state, title, ts)
                        state.title = title
                    if area_name:
                        state.area_name = area_name
                    live_danmu = max(0, int(getattr(task_status, 'danmu_total', 0) or 0))
                    if state.danmaku_only:
                        skip_duration_sec = max(0.0, ts - state.started_at)
                    else:
                        paused_extra = (
                            max(0.0, ts - state.video_paused_at)
                            if state.video_paused_at is not None
                            else 0.0
                        )
                        skip_duration_sec = max(
                            0.0,
                            (ts - state.started_at)
                            - (state.video_paused_total_sec + paused_extra),
                        )
                    heartbeats.append(
                        {
                            'session_id': state.session_id,
                            'last_heartbeat_at': ts,
                            'duration_sec': skip_duration_sec,
                            'total_size': state.total_size,
                            'user_name': state.user_name,
                            'title': state.title,
                            'area_name': state.area_name,
                            'avg_dl_rate': state.avg_dl_rate,
                            'avg_rec_rate': state.avg_rec_rate,
                            'peak_dl_rate': state.peak_dl_rate,
                            'peak_rec_rate': state.peak_rec_rate,
                            'reconnect_count': state.reconnect_count,
                            'stall_restart_count': state.stall_restart_count,
                            'lost_segments': state.lost_segments,
                            'lost_duration_sec': state.lost_duration_sec,
                            'title_history': list(state.title_history),
                            'quality_number': state.quality_number,
                            'is_transcoded': state.is_transcoded,
                            'stream_format': state.stream_format,
                            'danmu_count': live_danmu,
                        }
                    )
                    continue

                recording_count += 1
                room_info = task_data.room_info
                user_info = task_data.user_info
                room_id = int(room_info.room_id)
                user_name = str(getattr(user_info, 'name', '') or '')
                title = str(getattr(room_info, 'title', '') or '')
                area_name = str(getattr(room_info, 'area_name', '') or '')

                qn = max(0, int(getattr(task_status, 'real_quality_number', 0) or 0))
                transcoded = self._resolve_task_is_transcoded(task_status)
                raw_fmt = getattr(task_status, 'real_stream_format', '')
                stream_format = str(getattr(raw_fmt, 'value', raw_fmt) or '')

                state = self._ensure_active_session_locked(
                    room_id,
                    user_name=user_name,
                    title=title,
                    area_name=area_name,
                    now=ts,
                    quality_number=qn,
                    is_transcoded=transcoded,
                    stream_format=stream_format,
                )

                dl_rate = max(0.0, float(getattr(task_status, 'dl_rate', 0.0) or 0.0))
                rec_rate = max(0.0, float(getattr(task_status, 'rec_rate', 0.0) or 0.0))
                rec_total = max(0, int(getattr(task_status, 'rec_total', 0) or 0))

                state.last_heartbeat_at = ts
                if user_name:
                    state.user_name = user_name
                if title:
                    self._record_title_entry(state, title, ts)
                    state.title = title
                if area_name:
                    state.area_name = area_name
                if qn > 0:
                    state.quality_number = qn
                if transcoded:
                    state.is_transcoded = True
                if stream_format:
                    state.stream_format = stream_format
                state.total_size = max(state.total_size, rec_total, sum(state.files.values()))
                state.dl_rate_sum += dl_rate
                state.rec_rate_sum += rec_rate
                state.rate_samples += 1
                state.peak_dl_rate = max(state.peak_dl_rate, dl_rate)
                state.peak_rec_rate = max(state.peak_rec_rate, rec_rate)

                health = self._get_room_health(room_id)
                state.reconnect_count = max(state.reconnect_count, health['reconnect_count'])
                state.stall_restart_count = max(state.stall_restart_count, health['stall_restart_count'])
                state.lost_segments = max(state.lost_segments, health['lost_segments'])
                state.lost_duration_sec = max(state.lost_duration_sec, health['lost_duration_sec'])

                heartbeats.append(
                    {
                        'session_id': state.session_id,
                        'last_heartbeat_at': ts,
                        'duration_sec': max(
                            0.0, (ts - state.started_at) - state.video_paused_total_sec
                        ),
                        'total_size': state.total_size,
                        'user_name': state.user_name,
                        'title': state.title,
                        'area_name': state.area_name,
                        'avg_dl_rate': state.avg_dl_rate,
                        'avg_rec_rate': state.avg_rec_rate,
                        'peak_dl_rate': state.peak_dl_rate,
                        'peak_rec_rate': state.peak_rec_rate,
                        'reconnect_count': state.reconnect_count,
                        'stall_restart_count': state.stall_restart_count,
                        'lost_segments': state.lost_segments,
                        'lost_duration_sec': state.lost_duration_sec,
                        'title_history': list(state.title_history),
                        'quality_number': state.quality_number,
                        'is_transcoded': state.is_transcoded,
                        'stream_format': state.stream_format,
                    }
                )
                metric_rows.append(
                    (ts, room_id, state.session_id, 5, dl_rate, rec_rate, dl_rate, rec_rate, 1)
                )
                total_dl_rate += dl_rate
                total_rec_rate += rec_rate

            if recording_count > 0:
                metric_rows.append(
                    (ts, 0, None, 5, total_dl_rate, total_rec_rate, total_dl_rate, total_rec_rate, 1)
                )
                self._last_total_nonzero = True
            elif self._last_total_nonzero:
                # Write one clean zero boundary point when transitioning to idle
                metric_rows.append((ts, 0, None, 5, 0.0, 0.0, 0.0, 0.0, 1))
                self._last_total_nonzero = False

        if heartbeats:
            self._store.record_heartbeats(heartbeats)
        if metric_rows:
            self._store.record_metrics(metric_rows)

    # ------------------------------------------------------------------
    # Query pass-throughs
    # ------------------------------------------------------------------

    def list_sessions(
        self,
        *,
        room_id: Optional[int] = None,
        status: Optional[str] = None,
        days: Optional[float] = None,
        start_ts: Optional[float] = None,
        end_ts: Optional[float] = None,
        q: Optional[str] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Dict[str, Any]:
        return self._store.list_sessions(
            room_id=room_id,
            status=status,
            days=days,
            start_ts=start_ts,
            end_ts=end_ts,
            q=q,
            limit=limit,
            offset=offset,
        )

    def get_session_detail(
        self, session_id: int, *, max_points: int = 240
    ) -> Optional[Dict[str, Any]]:
        return self._store.get_session_detail(session_id, max_points=max_points)

    def query_metrics(
        self,
        *,
        room_id: int = 0,
        session_id: Optional[int] = None,
        hours: float = 24.0,
        start_ts: Optional[float] = None,
        end_ts: Optional[float] = None,
        max_points: int = 240,
    ) -> Dict[str, Any]:
        return self._store.query_metrics(
            room_id=room_id,
            session_id=session_id,
            hours=hours,
            start_ts=start_ts,
            end_ts=end_ts,
            max_points=max_points,
        )

    def get_streamer_history(
        self,
        room_id: int,
        *,
        days: Optional[int] = None,
        limit: int = 100,
        offset: int = 0,
        include_danmaku_stats: bool = True,
        live_meta: Optional[Mapping[str, Any]] = None,
        status: Optional[str] = None,
        q: Optional[str] = None,
    ) -> Dict[str, Any]:
        return self._store.get_streamer_history(
            room_id,
            days=days,
            limit=limit,
            offset=offset,
            include_danmaku_stats=include_danmaku_stats,
            live_meta=live_meta,
            status=status,
            q=q,
        )

    def search_streamer_audience(
        self,
        room_id: int,
        *,
        query: str,
        limit_per_session: int = 20,
        max_sessions: int = 100,
    ) -> Dict[str, Any]:
        return self._store.search_streamer_audience(
            room_id,
            query=query,
            limit_per_session=limit_per_session,
            max_sessions=max_sessions,
        )
