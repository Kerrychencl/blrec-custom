from __future__ import annotations

import json
import os
import queue
import sqlite3
import threading
import time
from contextlib import suppress
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from loguru import logger

from . import maintenance as _maintenance
from . import queries as _queries
from .danmaku_index import (
    archive_session_danmaku_xmls,
    clear_danmaku_cache,
    discover_session_danmaku_xmls,
    summarize_danmaku_xmls,
)
from .schema import (
    _COMPACTION_INTERVAL_SEC,
    _DEFAULT_FLUSH_WINDOW_SEC,
    _DEFAULT_MAX_BATCH_OPS,
    _DEFAULT_MINUTE_RETENTION_DAYS,
    _DEFAULT_RAW_RETENTION_HOURS,
    _DEFAULT_RETENTION_DAYS,
    _SCHEMA_SQL,
    _file_row_to_dict,
    _parse_float_env,
    _parse_title_history,
    _summarize_postprocess_files,
    _truncate_text,
    normalize_source_key,
)

__all__ = (
    'HistoryStore',
    'normalize_source_key',
)


class HistoryStore:
    """Lightweight SQLite store with a non-blocking background batch writer."""

    def __init__(
        self,
        db_path: str,
        *,
        flush_window_sec: float = _DEFAULT_FLUSH_WINDOW_SEC,
        max_batch_ops: int = _DEFAULT_MAX_BATCH_OPS,
        compaction_interval_sec: float = _COMPACTION_INTERVAL_SEC,
    ) -> None:
        self._db_path = os.path.abspath(db_path)
        self._flush_window_sec = max(0.05, float(flush_window_sec))
        self._max_batch_ops = max(1, int(max_batch_ops))
        self._compaction_interval_sec = max(60.0, float(compaction_interval_sec))

        self._raw_retention_hours = _parse_float_env(
            'BLREC_HISTORY_RAW_RETENTION_HOURS',
            _DEFAULT_RAW_RETENTION_HOURS,
            min_value=0.1,
        )
        self._minute_retention_days = _parse_float_env(
            'BLREC_HISTORY_MINUTE_RETENTION_DAYS',
            _DEFAULT_MINUTE_RETENTION_DAYS,
            min_value=0.1,
        )
        self._retention_days = _parse_float_env(
            'BLREC_HISTORY_RETENTION_DAYS',
            _DEFAULT_RETENTION_DAYS,
            min_value=1.0,
        )

        self._id_lock = threading.Lock()
        self._no_xml_lock = threading.Lock()
        self._no_xml_checked_at: Dict[int, float] = {}
        self._no_xml_ttl_sec: float = 300.0
        self._next_session_id = 1
        self._closed = False
        self._queue: queue.Queue[Tuple[str, Any]] = queue.Queue()

        self._init_database()

        self._writer_thread = threading.Thread(
            target=self._writer_loop,
            name='blrec-history-writer',
            daemon=True,
        )
        self._writer_thread.start()

    @property
    def db_path(self) -> str:
        return self._db_path

    @property
    def danmaku_archive_dir(self) -> str:
        return os.path.join(
            os.path.dirname(os.path.abspath(self._db_path)), 'danmaku_archive'
        )

    def _open_connection(self, *, readonly: bool = False) -> sqlite3.Connection:
        parent = os.path.dirname(self._db_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        conn = sqlite3.connect(self._db_path, timeout=5.0, check_same_thread=False)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute('PRAGMA busy_timeout=5000;')
            conn.execute('PRAGMA foreign_keys=ON;')
            if readonly:
                conn.execute('PRAGMA query_only=ON;')
            else:
                conn.execute('PRAGMA journal_mode=WAL;')
                conn.execute('PRAGMA synchronous=NORMAL;')
            return conn
        except Exception:
            with suppress(Exception):
                conn.close()
            raise

    def _backup_corrupt_db(self) -> None:
        _maintenance.backup_corrupt_db(self._db_path)

    @staticmethod
    def _migrate_schema_on_conn(conn: sqlite3.Connection) -> None:
        existing_cols = {
            str(r['name']) for r in conn.execute('PRAGMA table_info(recording_sessions)').fetchall()
        }
        migrations = (
            ('reconnect_count', 'INTEGER NOT NULL DEFAULT 0'),
            ('stall_restart_count', 'INTEGER NOT NULL DEFAULT 0'),
            ('lost_segments', 'INTEGER NOT NULL DEFAULT 0'),
            ('lost_duration_sec', 'REAL NOT NULL DEFAULT 0'),
            ('title_history', "TEXT NOT NULL DEFAULT '[]'"),
            ('quality_number', 'INTEGER NOT NULL DEFAULT 0'),
            ('is_transcoded', 'INTEGER NOT NULL DEFAULT 0'),
            ('stream_format', "TEXT NOT NULL DEFAULT ''"),
            ('interacting_users', 'INTEGER'),
            ('danmu_count', 'INTEGER NOT NULL DEFAULT 0'),
            ('sc_count', 'INTEGER NOT NULL DEFAULT 0'),
            ('guard_count', 'INTEGER NOT NULL DEFAULT 0'),
            ('guard_governor_count', 'INTEGER NOT NULL DEFAULT 0'),
            ('guard_admiral_count', 'INTEGER NOT NULL DEFAULT 0'),
            ('guard_captain_count', 'INTEGER NOT NULL DEFAULT 0'),
            ('guard_months', 'INTEGER NOT NULL DEFAULT 0'),
            ('guard_has_annual', 'INTEGER NOT NULL DEFAULT 0'),
            ('guard_governor_months', 'INTEGER NOT NULL DEFAULT 0'),
            ('guard_admiral_months', 'INTEGER NOT NULL DEFAULT 0'),
            ('guard_captain_months', 'INTEGER NOT NULL DEFAULT 0'),
            ('guard_governor_has_annual', 'INTEGER NOT NULL DEFAULT 0'),
            ('guard_admiral_has_annual', 'INTEGER NOT NULL DEFAULT 0'),
            ('guard_captain_has_annual', 'INTEGER NOT NULL DEFAULT 0'),
            ('guard_governor_annual_count', 'INTEGER NOT NULL DEFAULT 0'),
            ('guard_admiral_annual_count', 'INTEGER NOT NULL DEFAULT 0'),
            ('guard_captain_annual_count', 'INTEGER NOT NULL DEFAULT 0'),
            ('gift_count', 'INTEGER NOT NULL DEFAULT 0'),
            ('total_revenue_yuan', 'REAL'),
            ('gift_revenue_yuan', 'REAL'),
            ('sc_revenue_yuan', 'REAL'),
            ('guard_revenue_yuan', 'REAL'),
            ('guard_governor_revenue_yuan', 'REAL'),
            ('guard_admiral_revenue_yuan', 'REAL'),
            ('guard_captain_revenue_yuan', 'REAL'),
            ('live_start_time', 'REAL NOT NULL DEFAULT 0'),
            ('was_resumed_from_skip', 'INTEGER NOT NULL DEFAULT 0'),
        )
        for col_name, col_ddl in migrations:
            if col_name not in existing_cols:
                conn.execute(f'ALTER TABLE recording_sessions ADD COLUMN {col_name} {col_ddl}')

    def _init_database(self) -> None:
        for attempt in range(2):
            conn: Optional[sqlite3.Connection] = None
            try:
                conn = self._open_connection(readonly=False)
                check_row = conn.execute('PRAGMA quick_check(1);').fetchone()
                if check_row is not None and str(check_row[0]).lower() != 'ok':
                    raise sqlite3.DatabaseError(f'SQLite quick_check failed: {check_row[0]}')
                conn.executescript(_SCHEMA_SQL)
                self._migrate_schema_on_conn(conn)
                max_id_row = conn.execute(
                    'SELECT COALESCE(MAX(id), 0) FROM recording_sessions'
                ).fetchone()
                max_id = int(max_id_row[0]) if max_id_row else 0
                seq_val = 0
                with suppress(sqlite3.Error):
                    seq_row = conn.execute(
                        "SELECT COALESCE(seq, 0) FROM sqlite_sequence WHERE name = 'recording_sessions'"
                    ).fetchone()
                    if seq_row:
                        seq_val = int(seq_row[0])
                self._next_session_id = max(max_id, seq_val) + 1
                conn.close()
                return
            except sqlite3.DatabaseError as exc:
                if conn is not None:
                    with suppress(Exception):
                        conn.close()
                if attempt == 0:
                    logger.warning(
                        f"History SQLite database '{self._db_path}' is corrupted: {repr(exc)}; "
                        'backing up corrupt file and recreating an empty database'
                    )
                    self._backup_corrupt_db()
                    continue
                raise

    # ------------------------------------------------------------------
    # Async write API (enqueues into background writer thread)
    # ------------------------------------------------------------------

    @staticmethod
    def _serialize_title_history(history: Optional[Sequence[Dict[str, Any]]]) -> str:
        if not history:
            return '[]'
        cleaned: List[Dict[str, Any]] = []
        for item in history:
            if not isinstance(item, dict):
                continue
            t = str(item.get('title') or '').strip()
            if not t:
                continue
            cleaned.append({'ts': float(item.get('ts') or 0.0), 'title': t})
        return json.dumps(cleaned[-50:], ensure_ascii=False)

    def start_session(
        self,
        *,
        room_id: int,
        user_name: str = '',
        title: str = '',
        area_name: str = '',
        started_at: Optional[float] = None,
        title_history: Optional[Sequence[Dict[str, Any]]] = None,
        quality_number: Optional[int] = None,
        is_transcoded: bool = False,
        stream_format: str = '',
        live_start_time: Optional[float] = None,
    ) -> int:
        ts = float(started_at) if started_at is not None else time.time()
        live_start_val = max(0.0, float(live_start_time or 0.0))
        with self._id_lock:
            session_id = self._next_session_id
            self._next_session_id += 1
        init_history = list(title_history) if title_history is not None else (
            [{'ts': ts, 'title': str(title)}] if str(title or '').strip() else []
        )
        if not self._closed:
            self._queue.put(
                (
                    'start_session',
                    {
                        'id': session_id,
                        'room_id': int(room_id),
                        'user_name': str(user_name or ''),
                        'title': str(title or ''),
                        'area_name': str(area_name or ''),
                        'started_at': ts,
                        'last_heartbeat_at': ts,
                        'title_history_json': self._serialize_title_history(init_history),
                        'quality_number': max(0, int(quality_number or 0)),
                        'is_transcoded': 1 if is_transcoded else 0,
                        'stream_format': str(stream_format or ''),
                        'live_start_time': live_start_val,
                    },
                )
            )
        return session_id

    def record_title_history(
        self,
        session_id: int,
        *,
        title: str,
        title_history: Sequence[Dict[str, Any]],
    ) -> None:
        if self._closed:
            return
        self._queue.put(
            (
                'update_title_history',
                {
                    'id': int(session_id),
                    'title': str(title or ''),
                    'title_history_json': self._serialize_title_history(title_history),
                },
            )
        )

    def record_heartbeats(self, updates: Sequence[Dict[str, Any]]) -> None:
        if self._closed or not updates:
            return
        prepared: List[Dict[str, Any]] = []
        for u in updates:
            d = dict(u)
            if 'title_history' in d:
                d['title_history_json'] = self._serialize_title_history(d.pop('title_history'))
            prepared.append(d)
        self._queue.put(('heartbeat_batch', prepared))

    def finish_session(
        self,
        session_id: int,
        *,
        status: str = 'finished',
        ended_at: Optional[float] = None,
        duration_sec: float = 0.0,
        total_size: int = 0,
        user_name: str = '',
        title: str = '',
        area_name: str = '',
        avg_dl_rate: float = 0.0,
        avg_rec_rate: float = 0.0,
        peak_dl_rate: float = 0.0,
        peak_rec_rate: float = 0.0,
        reconnect_count: int = 0,
        stall_restart_count: int = 0,
        lost_segments: int = 0,
        lost_duration_sec: float = 0.0,
        title_history: Optional[Sequence[Dict[str, Any]]] = None,
        quality_number: Optional[int] = None,
        is_transcoded: bool = False,
        stream_format: str = '',
    ) -> None:
        if self._closed:
            return
        ts = float(ended_at) if ended_at is not None else time.time()
        self._queue.put(
            (
                'finish_session',
                {
                    'id': int(session_id),
                    'status': str(status),
                    'ended_at': ts,
                    'last_heartbeat_at': ts,
                    'duration_sec': max(0.0, float(duration_sec)),
                    'total_size': max(0, int(total_size)),
                    'user_name': str(user_name or ''),
                    'title': str(title or ''),
                    'area_name': str(area_name or ''),
                    'avg_dl_rate': max(0.0, float(avg_dl_rate)),
                    'avg_rec_rate': max(0.0, float(avg_rec_rate)),
                    'peak_dl_rate': max(0.0, float(peak_dl_rate)),
                    'peak_rec_rate': max(0.0, float(peak_rec_rate)),
                    'reconnect_count': max(0, int(reconnect_count)),
                    'stall_restart_count': max(0, int(stall_restart_count)),
                    'lost_segments': max(0, int(lost_segments)),
                    'lost_duration_sec': max(0.0, float(lost_duration_sec)),
                    'title_history_json': (
                        self._serialize_title_history(title_history)
                        if title_history is not None
                        else ''
                    ),
                    'quality_number': max(0, int(quality_number or 0)),
                    'is_transcoded': 1 if is_transcoded else 0,
                    'stream_format': str(stream_format or ''),
                },
            )
        )

    def update_session_danmaku_stats(
        self,
        session_id: int,
        *,
        interacting_users: Optional[int] = None,
        danmu_count: int = 0,
        sc_count: int = 0,
        guard_count: int = 0,
        guard_governor_count: int = 0,
        guard_admiral_count: int = 0,
        guard_captain_count: int = 0,
        guard_months: int = 0,
        guard_has_annual: bool = False,
        guard_governor_months: int = 0,
        guard_admiral_months: int = 0,
        guard_captain_months: int = 0,
        guard_governor_has_annual: bool = False,
        guard_admiral_has_annual: bool = False,
        guard_captain_has_annual: bool = False,
        guard_governor_annual_count: int = 0,
        guard_admiral_annual_count: int = 0,
        guard_captain_annual_count: int = 0,
        gift_count: int = 0,
        total_revenue_yuan: Optional[float] = None,
        gift_revenue_yuan: Optional[float] = None,
        sc_revenue_yuan: Optional[float] = None,
        guard_revenue_yuan: Optional[float] = None,
        guard_governor_revenue_yuan: Optional[float] = None,
        guard_admiral_revenue_yuan: Optional[float] = None,
        guard_captain_revenue_yuan: Optional[float] = None,
        force_overwrite: bool = False,
    ) -> None:
        if self._closed:
            return
        with self._no_xml_lock:
            self._no_xml_checked_at.pop(int(session_id), None)
        self._queue.put(
            (
                'update_danmaku_stats',
                {
                    'id': int(session_id),
                    'interacting_users': (
                        max(0, int(interacting_users))
                        if interacting_users is not None
                        else None
                    ),
                    'danmu_count': max(0, int(danmu_count or 0)),
                    'sc_count': max(0, int(sc_count or 0)),
                    'guard_count': max(0, int(guard_count or 0)),
                    'guard_governor_count': max(0, int(guard_governor_count or 0)),
                    'guard_admiral_count': max(0, int(guard_admiral_count or 0)),
                    'guard_captain_count': max(0, int(guard_captain_count or 0)),
                    'guard_months': max(0, int(guard_months or 0)),
                    'guard_has_annual': 1 if guard_has_annual else 0,
                    'guard_governor_months': max(0, int(guard_governor_months or 0)),
                    'guard_admiral_months': max(0, int(guard_admiral_months or 0)),
                    'guard_captain_months': max(0, int(guard_captain_months or 0)),
                    'guard_governor_has_annual': 1 if guard_governor_has_annual else 0,
                    'guard_admiral_has_annual': 1 if guard_admiral_has_annual else 0,
                    'guard_captain_has_annual': 1 if guard_captain_has_annual else 0,
                    'guard_governor_annual_count': max(0, int(guard_governor_annual_count or 0)),
                    'guard_admiral_annual_count': max(0, int(guard_admiral_annual_count or 0)),
                    'guard_captain_annual_count': max(0, int(guard_captain_annual_count or 0)),
                    'gift_count': max(0, int(gift_count or 0)),
                    'total_revenue_yuan': (
                        round(max(0.0, float(total_revenue_yuan)), 2)
                        if total_revenue_yuan is not None
                        else None
                    ),
                    'gift_revenue_yuan': (
                        round(max(0.0, float(gift_revenue_yuan)), 2)
                        if gift_revenue_yuan is not None
                        else None
                    ),
                    'sc_revenue_yuan': (
                        round(max(0.0, float(sc_revenue_yuan)), 2)
                        if sc_revenue_yuan is not None
                        else None
                    ),
                    'guard_revenue_yuan': (
                        round(max(0.0, float(guard_revenue_yuan)), 2)
                        if guard_revenue_yuan is not None
                        else None
                    ),
                    'guard_governor_revenue_yuan': (
                        round(max(0.0, float(guard_governor_revenue_yuan)), 2)
                        if guard_governor_revenue_yuan is not None
                        else None
                    ),
                    'guard_admiral_revenue_yuan': (
                        round(max(0.0, float(guard_admiral_revenue_yuan)), 2)
                        if guard_admiral_revenue_yuan is not None
                        else None
                    ),
                    'guard_captain_revenue_yuan': (
                        round(max(0.0, float(guard_captain_revenue_yuan)), 2)
                        if guard_captain_revenue_yuan is not None
                        else None
                    ),
                    'force_overwrite': bool(force_overwrite),
                },
            )
        )

    def record_file(
        self,
        session_id: int,
        room_id: int,
        source_path: str,
        *,
        file_size: int = 0,
        updated_at: Optional[float] = None,
    ) -> None:
        if self._closed or not source_path:
            return
        with self._no_xml_lock:
            self._no_xml_checked_at.pop(int(session_id), None)
        self._queue.put(
            (
                'upsert_file',
                {
                    'session_id': int(session_id),
                    'room_id': int(room_id),
                    'source_key': normalize_source_key(source_path),
                    'source_path': source_path,
                    'file_size': max(0, int(file_size)),
                    'updated_at': float(updated_at) if updated_at is not None else time.time(),
                },
            )
        )

    def update_file_size(
        self,
        source_path: str,
        file_size: int,
        *,
        session_id: Optional[int] = None,
        room_id: Optional[int] = None,
        updated_at: Optional[float] = None,
    ) -> None:
        if self._closed or not source_path:
            return
        self._queue.put(
            (
                'update_file_size',
                {
                    'session_id': int(session_id) if session_id is not None else None,
                    'room_id': int(room_id) if room_id is not None else None,
                    'source_key': normalize_source_key(source_path),
                    'source_path': source_path,
                    'file_size': max(0, int(file_size)),
                    'updated_at': float(updated_at) if updated_at is not None else time.time(),
                },
            )
        )

    def update_file_postprocess(
        self,
        source_path: Any,
        source_path_compat: Optional[str] = None,
        *,
        postprocess_status: str,
        result_path: str = '',
        postprocess_error: str = '',
        file_size: int = 0,
        updated_at: Optional[float] = None,
    ) -> None:
        actual_source_path = (
            str(source_path_compat)
            if source_path_compat is not None
            else str(source_path or '')
        )
        if self._closed or not actual_source_path:
            return
        self._queue.put(
            (
                'update_file_postprocess',
                {
                    'source_key': normalize_source_key(actual_source_path),
                    'postprocess_status': str(postprocess_status or 'none'),
                    'result_path': str(result_path or ''),
                    'postprocess_error': _truncate_text(postprocess_error or ''),
                    'file_size': max(0, int(file_size)),
                    'updated_at': float(updated_at) if updated_at is not None else time.time(),
                },
            )
        )

    def remove_session_file(self, room_id: int, source_path: str) -> None:
        if self._closed or not source_path:
            return
        self._queue.put(
            (
                'remove_file',
                {
                    'room_id': int(room_id),
                    'source_key': normalize_source_key(source_path),
                },
            )
        )

    def delete_session(self, session_id: int) -> None:
        if self._closed:
            return
        self._queue.put(('delete_session', {'id': int(session_id)}))

    def update_session_status(
        self,
        session_id: int,
        status: str,
        *,
        reset_size: bool = False,
        mark_resumed_from_skip: bool = False,
    ) -> None:
        if self._closed:
            return
        self._queue.put(
            (
                'update_session_status',
                {
                    'id': int(session_id),
                    'status': str(status),
                    'reset_size': bool(reset_size),
                    'mark_resumed_from_skip': bool(mark_resumed_from_skip),
                },
            )
        )

    def reopen_session(
        self,
        session_id: int,
        *,
        status: str,
        last_heartbeat_at: float,
        user_name: str = '',
        title: str = '',
        area_name: str = '',
        title_history: Optional[List[Dict[str, Any]]] = None,
        quality_number: int = 0,
        is_transcoded: bool = False,
        stream_format: str = '',
        mark_resumed_from_skip: bool = False,
    ) -> None:
        if self._closed:
            return
        self._queue.put(
            (
                'reopen_session',
                {
                    'id': int(session_id),
                    'status': str(status),
                    'last_heartbeat_at': float(last_heartbeat_at),
                    'user_name': str(user_name or ''),
                    'title': str(title or ''),
                    'area_name': str(area_name or ''),
                    'title_history_json': (
                        self._serialize_title_history(title_history)
                        if title_history is not None
                        else ''
                    ),
                    'quality_number': max(0, int(quality_number or 0)),
                    'is_transcoded': 1 if is_transcoded else 0,
                    'stream_format': str(stream_format or ''),
                    'mark_resumed_from_skip': bool(mark_resumed_from_skip),
                },
            )
        )

    def save_room_skip_state(
        self,
        room_id: int,
        *,
        live_start_time: float,
        auto_resume_on_title_change: bool,
        skipped_title: str = '',
        delete_files: bool = True,
    ) -> None:
        payload = {
            'room_id': int(room_id),
            'live_start_time': float(live_start_time or 0.0),
            'auto_resume_on_title_change': 1 if auto_resume_on_title_change else 0,
            'skipped_title': str(skipped_title or ''),
            'delete_files': 1 if delete_files else 0,
            'updated_at': time.time(),
        }
        if self._closed:
            conn = self._open_connection(readonly=False)
            try:
                with conn:
                    self._save_room_skip_state_on_conn(conn, payload)
            finally:
                conn.close()
            return
        self._submit_sync('_save_room_skip_state', payload)

    def clear_room_skip_state(self, room_id: int) -> None:
        payload = {'room_id': int(room_id)}
        if self._closed:
            conn = self._open_connection(readonly=False)
            try:
                with conn:
                    self._clear_room_skip_state_on_conn(conn, payload)
            finally:
                conn.close()
            return
        self._submit_sync('_clear_room_skip_state', payload)

    def load_all_room_skip_states(self) -> Dict[int, Dict[str, Any]]:
        conn = self._open_connection(readonly=True)
        try:
            rows = conn.execute(
                """
                SELECT
                    room_id,
                    live_start_time,
                    auto_resume_on_title_change,
                    skipped_title,
                    delete_files,
                    updated_at
                FROM room_skip_states
                """
            ).fetchall()
            out: Dict[int, Dict[str, Any]] = {}
            for row in rows:
                rid = int(row['room_id'])
                out[rid] = {
                    'room_id': rid,
                    'live_start_time': float(row['live_start_time'] or 0.0),
                    'auto_resume_on_title_change': bool(int(row['auto_resume_on_title_change'] or 0)),
                    'skipped_title': str(row['skipped_title'] or ''),
                    'delete_files': bool(
                        int(row['delete_files']) if row['delete_files'] is not None else 1
                    ),
                    'updated_at': float(row['updated_at'] or 0.0),
                }
            return out
        finally:
            conn.close()

    def find_reusable_session(
        self,
        room_id: int,
        live_start_time: float,
        *,
        max_age_sec: float = 86400.0,
        now: Optional[float] = None,
    ) -> Optional[Dict[str, Any]]:
        live_start = float(live_start_time or 0.0)
        if live_start <= 0.0:
            return None
        now_ts = float(now) if now is not None else time.time()
        if not self._closed:
            with suppress(Exception):
                self.flush(timeout=2.0)
        conn = self._open_connection(readonly=True)
        try:
            row = conn.execute(
                """
                SELECT
                    id, room_id, started_at, ended_at, duration_sec, total_size,
                    status, title, area_name, user_name, title_history,
                    quality_number, is_transcoded, stream_format,
                    reconnect_count, stall_restart_count, lost_segments,
                    lost_duration_sec, live_start_time, was_resumed_from_skip
                FROM recording_sessions
                WHERE room_id = ?
                ORDER BY started_at DESC, id DESC
                LIMIT 1
                """,
                (int(room_id),),
            ).fetchone()
            if row is None:
                return None
            row_live_start = float(row['live_start_time'] or 0.0)
            row_started_at = float(row['started_at'] or 0.0)
            if (
                row_live_start <= 0.0
                or abs(row_live_start - live_start) > 5.0
                or row_started_at < now_ts - float(max_age_sec)
            ):
                return None
            session_id = int(row['id'])
            file_rows = conn.execute(
                'SELECT * FROM recording_session_files WHERE session_id = ? ORDER BY id ASC',
                (session_id,),
            ).fetchall()
            return {
                'id': session_id,
                'room_id': int(row['room_id']),
                'started_at': row_started_at,
                'ended_at': float(row['ended_at']) if row['ended_at'] is not None else None,
                'duration_sec': max(0.0, float(row['duration_sec'] or 0.0)),
                'total_size': max(0, int(row['total_size'] or 0)),
                'status': str(row['status'] or 'recording'),
                'title': str(row['title'] or ''),
                'area_name': str(row['area_name'] or ''),
                'user_name': str(row['user_name'] or ''),
                'title_history': _parse_title_history(row['title_history']),
                'quality_number': max(0, int(row['quality_number'] or 0)),
                'is_transcoded': bool(int(row['is_transcoded'] or 0)),
                'stream_format': str(row['stream_format'] or ''),
                'reconnect_count': max(0, int(row['reconnect_count'] or 0)),
                'stall_restart_count': max(0, int(row['stall_restart_count'] or 0)),
                'lost_segments': max(0, int(row['lost_segments'] or 0)),
                'lost_duration_sec': max(0.0, float(row['lost_duration_sec'] or 0.0)),
                'live_start_time': row_live_start,
                'was_resumed_from_skip': bool(int(row['was_resumed_from_skip'] or 0)),
                'files': [_file_row_to_dict(fr) for fr in file_rows],
            }
        finally:
            conn.close()

    def record_offline_revenue(
        self,
        *,
        room_id: int,
        user_name: str = '',
        event_ts: float,
        kind: str,
        uid: int = 0,
        sender_name: str = '',
        title: str = '',
        guard_level: int = 0,
        guard_months: int = 0,
        count: int = 1,
        revenue_yuan: float = 0.0,
        source_cmd: str = '',
        dedup_key: str = '',
    ) -> None:
        if self._closed:
            return
        cleaned_kind = str(kind or '').strip()
        if not cleaned_kind:
            return
        rev = round(max(0.0, float(revenue_yuan or 0.0)), 2)
        if rev <= 0.0 and cleaned_kind != 'guard':
            return
        ts = float(event_ts) if event_ts else time.time()
        key = str(dedup_key or '').strip() or (
            f'{cleaned_kind}:{int(room_id)}:{int(uid)}:{int(ts)}:{int(round(rev * 100))}:{str(title or "")[:24]}'
        )
        self._queue.put(
            (
                'record_offline_revenue',
                {
                    'room_id': int(room_id),
                    'user_name': str(user_name or ''),
                    'event_ts': ts,
                    'kind': cleaned_kind,
                    'uid': int(uid or 0),
                    'sender_name': str(sender_name or ''),
                    'title': str(title or ''),
                    'guard_level': max(0, int(guard_level or 0)),
                    'guard_months': max(0, int(guard_months or 0)),
                    'count': max(1, int(count or 1)),
                    'revenue_yuan': rev,
                    'source_cmd': str(source_cmd or ''),
                    'dedup_key': key,
                },
            )
        )

    def record_metrics(
        self,
        rows: Sequence[Tuple[Any, ...]],
    ) -> None:
        if self._closed or not rows:
            return
        normalized: List[
            Tuple[float, int, Optional[int], int, float, float, float, float, int]
        ] = []
        for row in rows:
            if len(row) == 5:
                ts, room_id, session_id, dl_rate, rec_rate = row
                dl = float(dl_rate)
                rec = float(rec_rate)
                normalized.append(
                    (float(ts), int(room_id), session_id, 5, dl, rec, dl, rec, 1)
                )
            else:
                normalized.append(row)  # type: ignore[arg-type]
        self._queue.put(('insert_metrics', normalized))

    # ------------------------------------------------------------------
    # Synchronous maintenance & lifecycle API
    # ------------------------------------------------------------------

    def _submit_sync(self, op: str, payload: Any, timeout: float = 10.0) -> Any:
        if self._closed:
            return None
        done = threading.Event()
        box: Dict[str, Any] = {}
        self._queue.put((op, (payload, box, done)))
        if not done.wait(timeout=timeout):
            logger.warning(f'HistoryStore sync operation {op!r} timed out after {timeout}s')
            return None
        if 'error' in box:
            raise box['error']
        return box.get('result')

    def recover_interrupted_sessions(
        self, reason: str = '程式異常中止或未正常結束'
    ) -> int:
        res = self._submit_sync('_recover', {'reason': str(reason)})
        return int(res or 0)

    def cleanup_empty_ghost_files(self) -> int:
        res = self._submit_sync('_cleanup_ghost_files', {})
        return int(res or 0)

    def compact_and_prune(self, now: Optional[float] = None) -> Dict[str, int]:
        ts = float(now) if now is not None else time.time()
        res = self._submit_sync('_compact', {'now': ts}, timeout=30.0)
        if isinstance(res, dict):
            return res
        return {
            'raw_compacted': 0,
            'minute_created': 0,
            'minute_compacted': 0,
            'five_min_created': 0,
            'pruned_metrics': 0,
            'pruned_sessions': 0,
        }

    def flush(self, timeout: float = 5.0) -> bool:
        if self._closed:
            return True
        done = threading.Event()
        self._queue.put(('_flush', done))
        return done.wait(timeout=max(0.1, float(timeout)))

    def close(self, timeout: float = 5.0) -> None:
        if self._closed:
            return
        self._closed = True
        self._queue.put(('_stop', None))
        if self._writer_thread.is_alive():
            self._writer_thread.join(timeout=max(0.5, float(timeout)))

    # ------------------------------------------------------------------
    # Background batch writer implementation
    # ------------------------------------------------------------------

    def _writer_loop(self) -> None:
        conn: Optional[sqlite3.Connection] = None
        last_compaction = 0.0
        try:
            conn = self._open_connection(readonly=False)
            # Run initial compaction once on startup
            try:
                self._compact_and_prune_on_conn(conn, time.time())
                conn.commit()
                last_compaction = time.monotonic()
            except Exception as exc:
                logger.debug(f'Initial history compaction skipped: {repr(exc)}')

            stop_requested = False
            while not stop_requested:
                now_mono = time.monotonic()
                wait_for_compact = max(
                    0.5, self._compaction_interval_sec - (now_mono - last_compaction)
                )
                try:
                    first_item = self._queue.get(timeout=min(wait_for_compact, 5.0))
                except queue.Empty:
                    if time.monotonic() - last_compaction >= self._compaction_interval_sec:
                        try:
                            with conn:
                                self._compact_and_prune_on_conn(conn, time.time())
                            last_compaction = time.monotonic()
                        except Exception as exc:
                            logger.warning(f'Scheduled history compaction failed: {repr(exc)}')
                    continue

                batch: List[Tuple[str, Any]] = [first_item]
                immediate = first_item[0] in (
                    '_flush',
                    '_stop',
                    '_recover',
                    '_compact',
                    '_cleanup_ghost_files',
                    '_save_room_skip_state',
                    '_clear_room_skip_state',
                )
                if not immediate:
                    deadline = time.monotonic() + self._flush_window_sec
                    while len(batch) < self._max_batch_ops:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            break
                        try:
                            nxt = self._queue.get(timeout=min(remaining, 0.1))
                        except queue.Empty:
                            continue
                        batch.append(nxt)
                        if nxt[0] in (
                            '_flush',
                            '_stop',
                            '_recover',
                            '_compact',
                            '_cleanup_ghost_files',
                            '_save_room_skip_state',
                            '_clear_room_skip_state',
                        ):
                            break

                flush_events: List[threading.Event] = []
                sync_callbacks: List[Tuple[str, Any, Dict[str, Any], threading.Event]] = []
                retry_delays = (0.05, 0.15, 0.3)
                batch_exc: Optional[Exception] = None

                for attempt in range(len(retry_delays) + 1):
                    flush_events = []
                    sync_callbacks = []
                    try:
                        with conn:
                            for op, payload in batch:
                                if op == '_stop':
                                    stop_requested = True
                                elif op == '_flush':
                                    flush_events.append(payload)
                                elif op in (
                                    '_recover',
                                    '_compact',
                                    '_cleanup_ghost_files',
                                    '_save_room_skip_state',
                                    '_clear_room_skip_state',
                                ):
                                    p_arg, box, done = payload
                                    box.clear()
                                    sync_callbacks.append((op, p_arg, box, done))
                                    try:
                                        if op == '_recover':
                                            box['result'] = self._recover_on_conn(
                                                conn, p_arg['reason']
                                            )
                                        elif op == '_compact':
                                            box['result'] = self._compact_and_prune_on_conn(
                                                conn, p_arg['now']
                                            )
                                            last_compaction = time.monotonic()
                                        elif op == '_cleanup_ghost_files':
                                            box['result'] = self._cleanup_empty_ghost_files_on_conn(
                                                conn
                                            )
                                        elif op == '_save_room_skip_state':
                                            self._save_room_skip_state_on_conn(conn, p_arg)
                                            box['result'] = True
                                        elif op == '_clear_room_skip_state':
                                            self._clear_room_skip_state_on_conn(conn, p_arg)
                                            box['result'] = True
                                    except Exception as exc:
                                        box['error'] = exc
                                else:
                                    self._apply_op_on_conn(conn, op, payload)
                        batch_exc = None
                        break
                    except sqlite3.OperationalError as exc:
                        msg = str(exc).lower()
                        if ('locked' in msg or 'busy' in msg) and attempt < len(retry_delays):
                            logger.debug(
                                f'HistoryStore batch locked/busy (attempt {attempt + 1}/{len(retry_delays)}), '
                                f'retrying in {retry_delays[attempt]:.2f}s: {repr(exc)}'
                            )
                            time.sleep(retry_delays[attempt])
                            continue
                        batch_exc = exc
                        break
                    except Exception as exc:
                        batch_exc = exc
                        break

                try:
                    if batch_exc is not None:
                        logger.warning(
                            f'HistoryStore batch commit failed ({repr(batch_exc)}); '
                            f'replaying {len(batch)} op(s) individually'
                        )
                        flush_events = []
                        sync_callbacks = []
                        for op, payload in batch:
                            if op == '_stop':
                                stop_requested = True
                            elif op == '_flush':
                                flush_events.append(payload)
                            elif op in (
                                '_recover',
                                '_compact',
                                '_cleanup_ghost_files',
                                '_save_room_skip_state',
                                '_clear_room_skip_state',
                            ):
                                p_arg, box, done = payload
                                box.clear()
                                sync_callbacks.append((op, p_arg, box, done))
                                try:
                                    with conn:
                                        if op == '_recover':
                                            box['result'] = self._recover_on_conn(
                                                conn, p_arg['reason']
                                            )
                                        elif op == '_compact':
                                            box['result'] = self._compact_and_prune_on_conn(
                                                conn, p_arg['now']
                                            )
                                            last_compaction = time.monotonic()
                                        elif op == '_cleanup_ghost_files':
                                            box['result'] = self._cleanup_empty_ghost_files_on_conn(
                                                conn
                                            )
                                        elif op == '_save_room_skip_state':
                                            self._save_room_skip_state_on_conn(conn, p_arg)
                                            box['result'] = True
                                        elif op == '_clear_room_skip_state':
                                            self._clear_room_skip_state_on_conn(conn, p_arg)
                                            box['result'] = True
                                except Exception as exc:
                                    box['error'] = exc
                            else:
                                try:
                                    with conn:
                                        self._apply_op_on_conn(conn, op, payload)
                                except Exception as exc:
                                    logger.warning(
                                        f'HistoryStore isolated op {op!r} failed: {repr(exc)}'
                                    )
                finally:
                    for ev in flush_events:
                        ev.set()
                    for _, _, _, ev in sync_callbacks:
                        ev.set()
        except Exception as exc:
            logger.error(f'HistoryStore writer thread crashed: {repr(exc)}')
        finally:
            if conn is not None:
                with suppress(Exception):
                    conn.close()

    def _apply_op_on_conn(
        self, conn: sqlite3.Connection, op: str, payload: Any
    ) -> None:
        if op == 'start_session':
            conn.execute(
                """
                INSERT OR REPLACE INTO recording_sessions (
                    id, room_id, user_name, title, area_name,
                    started_at, last_heartbeat_at, status, title_history,
                    quality_number, is_transcoded, stream_format, live_start_time
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'recording', ?, ?, ?, ?, ?)
                """,
                (
                    payload['id'],
                    payload['room_id'],
                    payload['user_name'],
                    payload['title'],
                    payload['area_name'],
                    payload['started_at'],
                    payload['last_heartbeat_at'],
                    payload.get('title_history_json', '[]'),
                    int(payload.get('quality_number', 0) or 0),
                    1 if payload.get('is_transcoded') else 0,
                    str(payload.get('stream_format') or ''),
                    float(payload.get('live_start_time', 0.0) or 0.0),
                ),
            )
            return

        if op == 'update_title_history':
            conn.execute(
                """
                UPDATE recording_sessions
                SET
                    title = CASE WHEN ? != '' THEN ? ELSE title END,
                    title_history = CASE WHEN ? != '' THEN ? ELSE title_history END
                WHERE id = ?
                """,
                (
                    payload['title'],
                    payload['title'],
                    payload['title_history_json'],
                    payload['title_history_json'],
                    payload['id'],
                ),
            )
            return

        if op == 'heartbeat_batch':
            conn.executemany(
                """
                UPDATE recording_sessions
                SET
                    last_heartbeat_at = ?,
                    duration_sec = MAX(0, ?),
                    total_size = MAX(total_size, ?),
                    user_name = CASE WHEN ? != '' THEN ? ELSE user_name END,
                    title = CASE WHEN ? != '' THEN ? ELSE title END,
                    area_name = CASE WHEN ? != '' THEN ? ELSE area_name END,
                    avg_dl_rate = CASE WHEN ? > 0 THEN ? ELSE avg_dl_rate END,
                    avg_rec_rate = CASE WHEN ? > 0 THEN ? ELSE avg_rec_rate END,
                    peak_dl_rate = MAX(peak_dl_rate, ?),
                    peak_rec_rate = MAX(peak_rec_rate, ?),
                    reconnect_count = MAX(reconnect_count, ?),
                    stall_restart_count = MAX(stall_restart_count, ?),
                    lost_segments = MAX(lost_segments, ?),
                    lost_duration_sec = MAX(lost_duration_sec, ?),
                    title_history = CASE WHEN ? != '' THEN ? ELSE title_history END,
                    quality_number = CASE WHEN ? > 0 THEN ? ELSE quality_number END,
                    is_transcoded = CASE WHEN ? > 0 THEN 1 ELSE is_transcoded END,
                    stream_format = CASE WHEN ? != '' THEN ? ELSE stream_format END,
                    danmu_count = CASE WHEN ? > 0 THEN MAX(danmu_count, ?) ELSE danmu_count END
                WHERE id = ? AND (status = 'recording' OR (status = 'danmaku_only' AND ended_at IS NULL))
                """,
                [
                    (
                        u['last_heartbeat_at'],
                        u['duration_sec'],
                        u['total_size'],
                        u['user_name'],
                        u['user_name'],
                        u['title'],
                        u['title'],
                        u['area_name'],
                        u['area_name'],
                        u['avg_dl_rate'],
                        u['avg_dl_rate'],
                        u['avg_rec_rate'],
                        u['avg_rec_rate'],
                        u['peak_dl_rate'],
                        u['peak_rec_rate'],
                        int(u.get('reconnect_count', 0)),
                        int(u.get('stall_restart_count', 0)),
                        int(u.get('lost_segments', 0)),
                        float(u.get('lost_duration_sec', 0.0)),
                        str(u.get('title_history_json') or ''),
                        str(u.get('title_history_json') or ''),
                        max(0, int(u.get('quality_number', 0) or 0)),
                        max(0, int(u.get('quality_number', 0) or 0)),
                        1 if u.get('is_transcoded') else 0,
                        str(u.get('stream_format') or ''),
                        str(u.get('stream_format') or ''),
                        max(0, int(u.get('danmu_count', 0) or 0)),
                        max(0, int(u.get('danmu_count', 0) or 0)),
                        u['session_id'],
                    )
                    for u in payload
                ],
            )
            return

        if op == 'finish_session':
            conn.execute(
                """
                UPDATE recording_sessions
                SET
                    status = ?,
                    ended_at = ?,
                    last_heartbeat_at = ?,
                    duration_sec = MAX(0, ?),
                    total_size = CASE WHEN ? = 'danmaku_only' THEN 0 ELSE MAX(total_size, ?) END,
                    user_name = CASE WHEN ? != '' THEN ? ELSE user_name END,
                    title = CASE WHEN ? != '' THEN ? ELSE title END,
                    area_name = CASE WHEN ? != '' THEN ? ELSE area_name END,
                    avg_dl_rate = CASE WHEN ? > 0 THEN ? ELSE avg_dl_rate END,
                    avg_rec_rate = CASE WHEN ? > 0 THEN ? ELSE avg_rec_rate END,
                    peak_dl_rate = MAX(peak_dl_rate, ?),
                    peak_rec_rate = MAX(peak_rec_rate, ?),
                    reconnect_count = MAX(reconnect_count, ?),
                    stall_restart_count = MAX(stall_restart_count, ?),
                    lost_segments = MAX(lost_segments, ?),
                    lost_duration_sec = MAX(lost_duration_sec, ?),
                    title_history = CASE WHEN ? != '' THEN ? ELSE title_history END,
                    quality_number = CASE WHEN ? > 0 THEN ? ELSE quality_number END,
                    is_transcoded = CASE WHEN ? > 0 THEN 1 ELSE is_transcoded END,
                    stream_format = CASE WHEN ? != '' THEN ? ELSE stream_format END
                WHERE id = ?
                """,
                (
                    payload['status'],
                    payload['ended_at'],
                    payload['last_heartbeat_at'],
                    payload['duration_sec'],
                    payload['status'],
                    payload['total_size'],
                    payload['user_name'],
                    payload['user_name'],
                    payload['title'],
                    payload['title'],
                    payload['area_name'],
                    payload['area_name'],
                    payload['avg_dl_rate'],
                    payload['avg_dl_rate'],
                    payload['avg_rec_rate'],
                    payload['avg_rec_rate'],
                    payload['peak_dl_rate'],
                    payload['peak_rec_rate'],
                    int(payload.get('reconnect_count', 0)),
                    int(payload.get('stall_restart_count', 0)),
                    int(payload.get('lost_segments', 0)),
                    float(payload.get('lost_duration_sec', 0.0)),
                    str(payload.get('title_history_json') or ''),
                    str(payload.get('title_history_json') or ''),
                    max(0, int(payload.get('quality_number', 0) or 0)),
                    max(0, int(payload.get('quality_number', 0) or 0)),
                    1 if payload.get('is_transcoded') else 0,
                    str(payload.get('stream_format') or ''),
                    str(payload.get('stream_format') or ''),
                    payload['id'],
                ),
            )
            return

        if op == 'update_danmaku_stats':
            if payload.get('force_overwrite'):
                conn.execute(
                    """
                    UPDATE recording_sessions
                    SET
                        interacting_users = ?,
                        danmu_count = ?,
                        sc_count = ?,
                        guard_count = ?,
                        guard_governor_count = ?,
                        guard_admiral_count = ?,
                        guard_captain_count = ?,
                        guard_months = ?,
                        guard_has_annual = ?,
                        guard_governor_months = ?,
                        guard_admiral_months = ?,
                        guard_captain_months = ?,
                        guard_governor_has_annual = ?,
                        guard_admiral_has_annual = ?,
                        guard_captain_has_annual = ?,
                        guard_governor_annual_count = ?,
                        guard_admiral_annual_count = ?,
                        guard_captain_annual_count = ?,
                        gift_count = ?,
                        total_revenue_yuan = ?,
                        gift_revenue_yuan = ?,
                        sc_revenue_yuan = ?,
                        guard_revenue_yuan = ?,
                        guard_governor_revenue_yuan = ?,
                        guard_admiral_revenue_yuan = ?,
                        guard_captain_revenue_yuan = ?
                    WHERE id = ?
                    """,
                    (
                        payload['interacting_users'],
                        payload['danmu_count'],
                        payload['sc_count'],
                        payload['guard_count'],
                        payload.get('guard_governor_count', 0),
                        payload.get('guard_admiral_count', 0),
                        payload.get('guard_captain_count', 0),
                        payload.get('guard_months', 0),
                        payload.get('guard_has_annual', 0),
                        payload.get('guard_governor_months', 0),
                        payload.get('guard_admiral_months', 0),
                        payload.get('guard_captain_months', 0),
                        payload.get('guard_governor_has_annual', 0),
                        payload.get('guard_admiral_has_annual', 0),
                        payload.get('guard_captain_has_annual', 0),
                        payload.get('guard_governor_annual_count', 0),
                        payload.get('guard_admiral_annual_count', 0),
                        payload.get('guard_captain_annual_count', 0),
                        payload['gift_count'],
                        payload.get('total_revenue_yuan'),
                        payload.get('gift_revenue_yuan'),
                        payload.get('sc_revenue_yuan'),
                        payload.get('guard_revenue_yuan'),
                        payload.get('guard_governor_revenue_yuan'),
                        payload.get('guard_admiral_revenue_yuan'),
                        payload.get('guard_captain_revenue_yuan'),
                        payload['id'],
                    ),
                )
            else:
                conn.execute(
                    """
                    UPDATE recording_sessions
                    SET
                        interacting_users = CASE
                            WHEN ? IS NOT NULL THEN ?
                            ELSE interacting_users
                        END,
                        danmu_count = MAX(danmu_count, ?),
                        sc_count = MAX(sc_count, ?),
                        guard_count = MAX(guard_count, ?),
                        guard_governor_count = MAX(guard_governor_count, ?),
                        guard_admiral_count = MAX(guard_admiral_count, ?),
                        guard_captain_count = MAX(guard_captain_count, ?),
                        guard_months = MAX(guard_months, ?),
                        guard_has_annual = MAX(guard_has_annual, ?),
                        guard_governor_months = MAX(guard_governor_months, ?),
                        guard_admiral_months = MAX(guard_admiral_months, ?),
                        guard_captain_months = MAX(guard_captain_months, ?),
                        guard_governor_has_annual = MAX(guard_governor_has_annual, ?),
                        guard_admiral_has_annual = MAX(guard_admiral_has_annual, ?),
                        guard_captain_has_annual = MAX(guard_captain_has_annual, ?),
                        guard_governor_annual_count = MAX(guard_governor_annual_count, ?),
                        guard_admiral_annual_count = MAX(guard_admiral_annual_count, ?),
                        guard_captain_annual_count = MAX(guard_captain_annual_count, ?),
                        gift_count = MAX(gift_count, ?),
                        total_revenue_yuan = CASE
                            WHEN ? IS NOT NULL THEN ?
                            ELSE total_revenue_yuan
                        END,
                        gift_revenue_yuan = CASE
                            WHEN ? IS NOT NULL THEN ?
                            ELSE gift_revenue_yuan
                        END,
                        sc_revenue_yuan = CASE
                            WHEN ? IS NOT NULL THEN ?
                            ELSE sc_revenue_yuan
                        END,
                        guard_revenue_yuan = CASE
                            WHEN ? IS NOT NULL THEN ?
                            ELSE guard_revenue_yuan
                        END,
                        guard_governor_revenue_yuan = CASE
                            WHEN ? IS NOT NULL THEN ?
                            ELSE guard_governor_revenue_yuan
                        END,
                        guard_admiral_revenue_yuan = CASE
                            WHEN ? IS NOT NULL THEN ?
                            ELSE guard_admiral_revenue_yuan
                        END,
                        guard_captain_revenue_yuan = CASE
                            WHEN ? IS NOT NULL THEN ?
                            ELSE guard_captain_revenue_yuan
                        END
                    WHERE id = ?
                    """,
                    (
                        payload['interacting_users'],
                        payload['interacting_users'],
                        payload['danmu_count'],
                        payload['sc_count'],
                        payload['guard_count'],
                        payload.get('guard_governor_count', 0),
                        payload.get('guard_admiral_count', 0),
                        payload.get('guard_captain_count', 0),
                        payload.get('guard_months', 0),
                        payload.get('guard_has_annual', 0),
                        payload.get('guard_governor_months', 0),
                        payload.get('guard_admiral_months', 0),
                        payload.get('guard_captain_months', 0),
                        payload.get('guard_governor_has_annual', 0),
                        payload.get('guard_admiral_has_annual', 0),
                        payload.get('guard_captain_has_annual', 0),
                        payload.get('guard_governor_annual_count', 0),
                        payload.get('guard_admiral_annual_count', 0),
                        payload.get('guard_captain_annual_count', 0),
                        payload['gift_count'],
                        payload.get('total_revenue_yuan'),
                        payload.get('total_revenue_yuan'),
                        payload.get('gift_revenue_yuan'),
                        payload.get('gift_revenue_yuan'),
                        payload.get('sc_revenue_yuan'),
                        payload.get('sc_revenue_yuan'),
                        payload.get('guard_revenue_yuan'),
                        payload.get('guard_revenue_yuan'),
                        payload.get('guard_governor_revenue_yuan'),
                        payload.get('guard_governor_revenue_yuan'),
                        payload.get('guard_admiral_revenue_yuan'),
                        payload.get('guard_admiral_revenue_yuan'),
                        payload.get('guard_captain_revenue_yuan'),
                        payload.get('guard_captain_revenue_yuan'),
                        payload['id'],
                    ),
                )
            return

        if op == 'upsert_file':
            conn.execute(
                """
                INSERT INTO recording_session_files (
                    session_id, room_id, source_key, source_path, file_size, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(source_key) DO UPDATE SET
                    session_id = excluded.session_id,
                    room_id = excluded.room_id,
                    source_path = excluded.source_path,
                    file_size = CASE
                        WHEN excluded.file_size > 0 THEN excluded.file_size
                        ELSE recording_session_files.file_size
                    END,
                    updated_at = excluded.updated_at
                """,
                (
                    payload['session_id'],
                    payload['room_id'],
                    payload['source_key'],
                    payload['source_path'],
                    payload['file_size'],
                    payload['updated_at'],
                ),
            )
            self._refresh_session_file_aggregates_on_conn(conn, payload['session_id'])
            return

        if op == 'update_file_size':
            row = conn.execute(
                'SELECT session_id FROM recording_session_files WHERE source_key = ?',
                (payload['source_key'],),
            ).fetchone()
            session_id: Optional[int] = int(row['session_id']) if row else payload['session_id']
            if row:
                conn.execute(
                    """
                    UPDATE recording_session_files
                    SET file_size = CASE WHEN ? > 0 THEN ? ELSE file_size END,
                        updated_at = ?
                    WHERE source_key = ?
                    """,
                    (
                        payload['file_size'],
                        payload['file_size'],
                        payload['updated_at'],
                        payload['source_key'],
                    ),
                )
            elif session_id is not None and payload['room_id'] is not None:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO recording_session_files (
                        session_id, room_id, source_key, source_path, file_size, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        session_id,
                        payload['room_id'],
                        payload['source_key'],
                        payload['source_path'],
                        payload['file_size'],
                        payload['updated_at'],
                    ),
                )
            if session_id is not None:
                self._refresh_session_file_aggregates_on_conn(conn, session_id)
            return

        if op == 'update_file_postprocess':
            row = conn.execute(
                'SELECT session_id FROM recording_session_files WHERE source_key = ?',
                (payload['source_key'],),
            ).fetchone()
            if not row:
                return
            session_id = int(row['session_id'])
            conn.execute(
                """
                UPDATE recording_session_files
                SET
                    postprocess_status = ?,
                    result_path = CASE WHEN ? != '' THEN ? ELSE result_path END,
                    postprocess_error = ?,
                    file_size = CASE WHEN ? > 0 THEN ? ELSE file_size END,
                    updated_at = ?
                WHERE source_key = ?
                """,
                (
                    payload['postprocess_status'],
                    payload['result_path'],
                    payload['result_path'],
                    payload['postprocess_error'],
                    payload['file_size'],
                    payload['file_size'],
                    payload['updated_at'],
                    payload['source_key'],
                ),
            )
            self._refresh_session_file_aggregates_on_conn(
                conn, session_id, refresh_postprocess=True
            )
            return

        if op == 'remove_file':
            row = conn.execute(
                'SELECT session_id, file_size FROM recording_session_files WHERE source_key = ?',
                (payload['source_key'],),
            ).fetchone()
            if not row:
                return
            session_id = int(row['session_id'])
            removed_size = max(0, int(row['file_size'] or 0))
            conn.execute(
                'DELETE FROM recording_session_files WHERE source_key = ?',
                (payload['source_key'],),
            )
            self._refresh_session_file_aggregates_on_conn(
                conn,
                session_id,
                refresh_postprocess=True,
                recompute_total_size=True,
                removed_bytes=removed_size,
            )
            return

        if op == 'update_session_status':
            set_clauses = ['status = ?']
            params: List[Any] = [payload['status']]
            if payload.get('reset_size'):
                set_clauses.extend(['total_size = 0', 'file_count = 0'])
            if payload.get('mark_resumed_from_skip'):
                set_clauses.append('was_resumed_from_skip = 1')
            params.append(payload['id'])
            conn.execute(
                f"UPDATE recording_sessions SET {', '.join(set_clauses)} WHERE id = ?",
                params,
            )
            return

        if op == 'reopen_session':
            title_history_json = str(payload.get('title_history_json') or '')
            user_name = str(payload.get('user_name') or '')
            title = str(payload.get('title') or '')
            area_name = str(payload.get('area_name') or '')
            qn = max(0, int(payload.get('quality_number', 0) or 0))
            is_transcoded = 1 if payload.get('is_transcoded') else 0
            stream_format = str(payload.get('stream_format') or '')
            mark_resumed = 1 if payload.get('mark_resumed_from_skip') else 0
            conn.execute(
                """
                UPDATE recording_sessions
                SET
                    status = ?,
                    ended_at = NULL,
                    last_heartbeat_at = ?,
                    is_interrupted = 0,
                    interrupted_reason = '',
                    user_name = CASE WHEN ? != '' THEN ? ELSE user_name END,
                    title = CASE WHEN ? != '' THEN ? ELSE title END,
                    area_name = CASE WHEN ? != '' THEN ? ELSE area_name END,
                    title_history = CASE WHEN ? != '' THEN ? ELSE title_history END,
                    quality_number = CASE WHEN ? > 0 THEN ? ELSE quality_number END,
                    is_transcoded = CASE WHEN ? > 0 THEN 1 ELSE is_transcoded END,
                    stream_format = CASE WHEN ? != '' THEN ? ELSE stream_format END,
                    was_resumed_from_skip = CASE WHEN ? > 0 THEN 1 ELSE was_resumed_from_skip END
                WHERE id = ?
                """,
                (
                    payload['status'],
                    payload['last_heartbeat_at'],
                    user_name,
                    user_name,
                    title,
                    title,
                    area_name,
                    area_name,
                    title_history_json,
                    title_history_json,
                    qn,
                    qn,
                    is_transcoded,
                    stream_format,
                    stream_format,
                    mark_resumed,
                    payload['id'],
                ),
            )
            return

        if op == 'record_offline_revenue':
            room_id = int(payload['room_id'])
            user_name = str(payload.get('user_name') or '')
            event_ts = float(payload['event_ts'])
            kind = str(payload['kind'])
            uid = int(payload.get('uid') or 0)
            sender_name = str(payload.get('sender_name') or '')
            title = str(payload.get('title') or '')
            guard_level = max(0, int(payload.get('guard_level') or 0))
            guard_months = max(0, int(payload.get('guard_months') or 0))
            count = max(1, int(payload.get('count') or 1))
            revenue_yuan = round(max(0.0, float(payload.get('revenue_yuan') or 0.0)), 2)
            source_cmd = str(payload.get('source_cmd') or '')
            dedup_key = str(payload['dedup_key']).replace('|', '_')

            if (
                conn.execute(
                    'SELECT 1 FROM offline_revenue_events WHERE dedup_key = ? LIMIT 1',
                    (dedup_key,),
                ).fetchone()
                is not None
            ):
                return

            if kind == 'guard' and source_cmd in ('guard', 'toast', 'toast_v2'):
                if (
                    conn.execute(
                        """
                        SELECT 1 FROM offline_revenue_events
                        WHERE room_id = ? AND kind = 'guard'
                          AND INSTR('|' || dedup_key || '|', '|' || ? || '|') > 0
                        LIMIT 1
                        """,
                        (room_id, dedup_key),
                    ).fetchone()
                    is not None
                ):
                    return
                candidates = conn.execute(
                    """
                    SELECT id, source_cmd, dedup_key, guard_months, revenue_yuan, title, count
                    FROM offline_revenue_events
                    WHERE room_id = ? AND kind = 'guard' AND uid = ? AND guard_level = ?
                      AND ABS(event_ts - ?) <= 5.0
                    ORDER BY ABS(event_ts - ?) ASC, id ASC
                    """,
                    (room_id, uid, guard_level, event_ts, event_ts),
                ).fetchall()
                for existing in candidates:
                    tokens = {
                        t.strip()
                        for t in str(existing['source_cmd'] or '').split(',')
                        if t.strip()
                    }
                    if source_cmd in tokens:
                        continue
                    new_cmd = ','.join(sorted(tokens | {source_cmd}))
                    existing_key = str(existing['dedup_key'] or '')
                    new_dedup_key = f'{existing_key}|{dedup_key}' if existing_key else dedup_key
                    if (
                        source_cmd in ('toast', 'toast_v2')
                        and 'toast' not in tokens
                        and 'toast_v2' not in tokens
                    ):
                        new_rev = (
                            revenue_yuan
                            if revenue_yuan > 0.0
                            else round(float(existing['revenue_yuan'] or 0.0), 2)
                        )
                        new_months = max(int(existing['guard_months'] or 0), guard_months)
                        new_count = max(int(existing['count'] or 1), new_months, count)
                        new_title = title or str(existing['title'] or '')
                        conn.execute(
                            """
                            UPDATE offline_revenue_events
                            SET revenue_yuan = ?, guard_months = ?, count = ?,
                                title = ?, source_cmd = ?, dedup_key = ?
                            WHERE id = ?
                            """,
                            (
                                new_rev,
                                new_months,
                                new_count,
                                new_title,
                                new_cmd,
                                new_dedup_key,
                                int(existing['id']),
                            ),
                        )
                    else:
                        conn.execute(
                            'UPDATE offline_revenue_events SET source_cmd = ?, dedup_key = ? WHERE id = ?',
                            (new_cmd, new_dedup_key, int(existing['id'])),
                        )
                    return

            conn.execute(
                """
                INSERT OR IGNORE INTO offline_revenue_events (
                    room_id, user_name, event_ts, kind, uid, sender_name,
                    title, guard_level, guard_months, count, revenue_yuan,
                    source_cmd, dedup_key
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    room_id,
                    user_name,
                    event_ts,
                    kind,
                    uid,
                    sender_name,
                    title,
                    guard_level,
                    guard_months,
                    count,
                    revenue_yuan,
                    source_cmd,
                    dedup_key,
                ),
            )
            return

        if op == 'delete_session':
            sid = int(payload['id'])
            row = conn.execute(
                'SELECT room_id FROM recording_sessions WHERE id = ?',
                (sid,),
            ).fetchone()
            room_id = int(row['room_id']) if row is not None and row['room_id'] is not None else None
            conn.execute('DELETE FROM rate_metrics WHERE session_id = ?', (sid,))
            conn.execute('DELETE FROM recording_session_files WHERE session_id = ?', (sid,))
            conn.execute('DELETE FROM recording_sessions WHERE id = ?', (sid,))
            if room_id is not None:
                room_archive_dir = os.path.join(self.danmaku_archive_dir, str(room_id))
                if os.path.isdir(room_archive_dir):
                    prefix = f'session_{sid}_'
                    with suppress(OSError):
                        for fname in os.listdir(room_archive_dir):
                            if fname.startswith(prefix) and fname.endswith('.xml.gz'):
                                with suppress(OSError):
                                    os.remove(os.path.join(room_archive_dir, fname))
            return

        if op == 'insert_metrics':
            conn.executemany(
                """
                INSERT INTO rate_metrics (
                    ts, room_id, session_id, resolution,
                    dl_rate, rec_rate, max_dl_rate, max_rec_rate, sample_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                payload,
            )
            return

    def _refresh_session_file_aggregates_on_conn(
        self,
        conn: sqlite3.Connection,
        session_id: int,
        *,
        refresh_postprocess: bool = False,
        recompute_total_size: bool = False,
        removed_bytes: int = 0,
    ) -> None:
        rows = conn.execute(
            """
            SELECT file_size, postprocess_status, postprocess_error
            FROM recording_session_files
            WHERE session_id = ?
            ORDER BY id ASC
            """,
            (session_id,),
        ).fetchall()
        file_count = len(rows)
        files_total_size = sum(int(r['file_size'] or 0) for r in rows)
        if recompute_total_size:
            pp_status, pp_summary = _summarize_postprocess_files(rows)
            if file_count == 0:
                conn.execute(
                    """
                    UPDATE recording_sessions
                    SET
                        file_count = 0,
                        total_size = CASE
                            WHEN status = 'recording' THEN MAX(0, total_size - ?)
                            ELSE 0
                        END,
                        postprocess_status = ?,
                        postprocess_summary = ?
                    WHERE id = ?
                    """,
                    (max(0, int(removed_bytes)), pp_status, pp_summary, session_id),
                )
            else:
                conn.execute(
                    """
                    UPDATE recording_sessions
                    SET
                        file_count = ?,
                        total_size = CASE
                            WHEN ? > 0 THEN ?
                            ELSE MAX(0, total_size - ?)
                        END,
                        postprocess_status = ?,
                        postprocess_summary = ?
                    WHERE id = ?
                    """,
                    (
                        file_count,
                        files_total_size,
                        files_total_size,
                        max(0, int(removed_bytes)),
                        pp_status,
                        pp_summary,
                        session_id,
                    ),
                )
        elif refresh_postprocess:
            pp_status, pp_summary = _summarize_postprocess_files(rows)
            conn.execute(
                """
                UPDATE recording_sessions
                SET
                    file_count = ?,
                    total_size = MAX(total_size, ?),
                    postprocess_status = ?,
                    postprocess_summary = ?
                WHERE id = ?
                """,
                (file_count, files_total_size, pp_status, pp_summary, session_id),
            )
        else:
            conn.execute(
                """
                UPDATE recording_sessions
                SET
                    file_count = ?,
                    total_size = MAX(total_size, ?)
                WHERE id = ?
                """,
                (file_count, files_total_size, session_id),
            )

    @staticmethod
    def _save_room_skip_state_on_conn(
        conn: sqlite3.Connection, payload: Dict[str, Any]
    ) -> None:
        conn.execute(
            """
            INSERT OR REPLACE INTO room_skip_states (
                room_id,
                live_start_time,
                auto_resume_on_title_change,
                skipped_title,
                delete_files,
                updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                int(payload['room_id']),
                float(payload['live_start_time']),
                int(payload['auto_resume_on_title_change']),
                str(payload['skipped_title']),
                int(payload['delete_files']),
                float(payload['updated_at']),
            ),
        )

    @staticmethod
    def _clear_room_skip_state_on_conn(
        conn: sqlite3.Connection, payload: Dict[str, Any]
    ) -> None:
        conn.execute(
            'DELETE FROM room_skip_states WHERE room_id = ?',
            (int(payload['room_id']),),
        )

    def _recover_on_conn(self, conn: sqlite3.Connection, reason: str) -> int:
        return _maintenance.recover_on_conn(conn, reason)

    def _cleanup_empty_ghost_files_on_conn(self, conn: sqlite3.Connection) -> int:
        deleted_count, affected_sessions = _maintenance.cleanup_empty_ghost_files_on_conn(conn)
        for session_id, removed_bytes in affected_sessions.items():
            self._refresh_session_file_aggregates_on_conn(
                conn,
                session_id,
                refresh_postprocess=True,
                recompute_total_size=True,
                removed_bytes=removed_bytes,
            )
        return deleted_count

    def _compact_and_prune_on_conn(
        self, conn: sqlite3.Connection, now: float
    ) -> Dict[str, int]:
        return _maintenance.compact_and_prune_on_conn(
            conn,
            now,
            raw_retention_hours=self._raw_retention_hours,
            minute_retention_days=self._minute_retention_days,
            retention_days=self._retention_days,
        )

    # ------------------------------------------------------------------
    # Read-only query API (short-lived read-only SQLite connection)
    # ------------------------------------------------------------------

    def _backfill_sessions_on_conn(
        self, conn: sqlite3.Connection, sessions: Sequence[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        def _is_ongoing(item: Dict[str, Any]) -> bool:
            status_val = str(item.get('status') or '')
            return status_val == 'recording' or (
                status_val == 'danmaku_only'
                and 'ended_at' in item
                and item.get('ended_at') is None
            )

        now_mono = time.monotonic()

        def _needs_backfill(item: Dict[str, Any]) -> bool:
            if _is_ongoing(item):
                return True
            sid = int(item['id'])
            with self._no_xml_lock:
                checked_at = self._no_xml_checked_at.get(sid)
            if checked_at is not None and (now_mono - checked_at) < self._no_xml_ttl_sec:
                return False
            if item.get('interacting_users') is None or item.get('total_revenue_yuan') is None:
                return True
            stored_guard = int(item.get('guard_count') or 0)
            if stored_guard > 0:
                gov_cnt = int(item.get('guard_governor_count') or 0)
                adm_cnt = int(item.get('guard_admiral_count') or 0)
                cap_cnt = int(item.get('guard_captain_count') or 0)
                if (gov_cnt + adm_cnt + cap_cnt) == 0:
                    return True
                if int(item.get('guard_months') or 0) == 0:
                    return True
                if (
                    (gov_cnt > 0 and int(item.get('guard_governor_months') or 0) == 0)
                    or (adm_cnt > 0 and int(item.get('guard_admiral_months') or 0) == 0)
                    or (cap_cnt > 0 and int(item.get('guard_captain_months') or 0) == 0)
                    or (
                        bool(item.get('guard_governor_has_annual', False))
                        and int(item.get('guard_governor_annual_count') or 0) == 0
                    )
                    or (
                        bool(item.get('guard_admiral_has_annual', False))
                        and int(item.get('guard_admiral_annual_count') or 0) == 0
                    )
                    or (
                        bool(item.get('guard_captain_has_annual', False))
                        and int(item.get('guard_captain_annual_count') or 0) == 0
                    )
                ):
                    return True
            return False

        candidates = [item for item in sessions if _needs_backfill(item)]
        if not candidates:
            return []

        files_by_sid: Dict[int, List[Any]] = {}
        need_query_ids: List[int] = []
        for item in candidates:
            sid = int(item['id'])
            existing_files = item.get('files')
            if isinstance(existing_files, list):
                files_by_sid[sid] = existing_files
            else:
                need_query_ids.append(sid)

        if need_query_ids:
            unique_ids = list(dict.fromkeys(need_query_ids))
            for i in range(0, len(unique_ids), 500):
                chunk = unique_ids[i : i + 500]
                placeholders = ','.join('?' for _ in chunk)
                rows = conn.execute(
                    f"""
                    SELECT * FROM recording_session_files
                    WHERE session_id IN ({placeholders})
                    ORDER BY id ASC
                    """,
                    chunk,
                ).fetchall()
                for row in rows:
                    files_by_sid.setdefault(int(row['session_id']), []).append(row)

        backfill: List[Dict[str, Any]] = []
        archive_dir = self.danmaku_archive_dir
        for item in candidates:
            sid = int(item['id'])
            status_val = str(item.get('status') or '')
            is_recording = status_val == 'recording' or (
                status_val == 'danmaku_only'
                and 'ended_at' in item
                and item.get('ended_at') is None
            )
            raw_rid = item.get('room_id')
            rid: Optional[int] = int(raw_rid) if raw_rid is not None else None
            xml_paths = discover_session_danmaku_xmls(
                files_by_sid.get(sid, ()),
                archive_dir=archive_dir,
                room_id=rid,
                session_id=sid,
                include_live_temp=is_recording,
                live_start_time=item.get('live_start_time'),
                started_at=item.get('started_at'),
            )
            if not xml_paths:
                if not is_recording:
                    with self._no_xml_lock:
                        self._no_xml_checked_at[sid] = time.monotonic()
                continue
            if not is_recording:
                with self._no_xml_lock:
                    self._no_xml_checked_at.pop(sid, None)
            if not is_recording and rid is not None:
                raw_xmls = [p for p in xml_paths if p.lower().endswith('.xml')]
                if raw_xmls:
                    archive_session_danmaku_xmls(
                        raw_xmls,
                        archive_dir=archive_dir,
                        room_id=rid,
                        session_id=sid,
                    )
            agg, readable = summarize_danmaku_xmls(xml_paths)
            if agg is None or readable <= 0:
                continue
            interacting = len(agg.unique_user_keys)
            stored_dm = int(item.get('danmu_count') or 0)
            stored_sc = int(item.get('sc_count') or 0)
            stored_guard = int(item.get('guard_count') or 0)
            stored_guard_gov = int(item.get('guard_governor_count') or 0)
            stored_guard_adm = int(item.get('guard_admiral_count') or 0)
            stored_guard_cap = int(item.get('guard_captain_count') or 0)
            stored_guard_months = int(item.get('guard_months') or 0)
            stored_guard_has_annual = bool(item.get('guard_has_annual', False))
            stored_guard_gov_months = int(item.get('guard_governor_months') or 0)
            stored_guard_adm_months = int(item.get('guard_admiral_months') or 0)
            stored_guard_cap_months = int(item.get('guard_captain_months') or 0)
            stored_guard_gov_annual = bool(item.get('guard_governor_has_annual', False))
            stored_guard_adm_annual = bool(item.get('guard_admiral_has_annual', False))
            stored_guard_cap_annual = bool(item.get('guard_captain_has_annual', False))
            stored_guard_gov_annual_cnt = int(item.get('guard_governor_annual_count') or 0)
            stored_guard_adm_annual_cnt = int(item.get('guard_admiral_annual_count') or 0)
            stored_guard_cap_annual_cnt = int(item.get('guard_captain_annual_count') or 0)
            stored_gift = int(item.get('gift_count') or 0)
            eff_dm = max(agg.danmu_count, stored_dm)
            eff_sc = max(agg.sc_count, stored_sc)
            eff_guard = max(agg.guard_count, stored_guard)
            eff_guard_gov = max(agg.guard_governor_count, stored_guard_gov)
            eff_guard_adm = max(agg.guard_admiral_count, stored_guard_adm)
            eff_guard_cap = max(agg.guard_captain_count, stored_guard_cap)
            eff_guard_months = max(agg.guard_months, stored_guard_months)
            eff_guard_has_annual = bool(agg.guard_has_annual or stored_guard_has_annual)
            eff_guard_gov_months = max(agg.guard_governor_months, stored_guard_gov_months)
            eff_guard_adm_months = max(agg.guard_admiral_months, stored_guard_adm_months)
            eff_guard_cap_months = max(agg.guard_captain_months, stored_guard_cap_months)
            eff_guard_gov_annual = bool(agg.guard_governor_has_annual or stored_guard_gov_annual)
            eff_guard_adm_annual = bool(agg.guard_admiral_has_annual or stored_guard_adm_annual)
            eff_guard_cap_annual = bool(agg.guard_captain_has_annual or stored_guard_cap_annual)
            eff_guard_gov_annual_cnt = max(
                agg.guard_governor_annual_count, stored_guard_gov_annual_cnt
            )
            eff_guard_adm_annual_cnt = max(
                agg.guard_admiral_annual_count, stored_guard_adm_annual_cnt
            )
            eff_guard_cap_annual_cnt = max(
                agg.guard_captain_annual_count, stored_guard_cap_annual_cnt
            )
            eff_gift = max(agg.gift_count, stored_gift)
            gift_rev_r: Optional[float] = agg.gift_revenue_yuan
            sc_rev_r: Optional[float] = agg.sc_revenue_yuan
            guard_rev_r: Optional[float] = agg.guard_revenue_yuan
            guard_gov_rev_r: Optional[float] = agg.guard_governor_revenue_yuan
            guard_adm_rev_r: Optional[float] = agg.guard_admiral_revenue_yuan
            guard_cap_rev_r: Optional[float] = agg.guard_captain_revenue_yuan
            total_rev_r: Optional[float] = agg.total_revenue_yuan

            stored_total_raw = item.get('total_revenue_yuan')
            xml_looks_truncated = (
                agg.danmu_count < stored_dm
                or agg.sc_count < stored_sc
                or agg.guard_count < stored_guard
                or agg.gift_count < stored_gift
            )
            if (
                xml_looks_truncated
                and stored_total_raw is not None
                and total_rev_r is not None
                and total_rev_r < float(stored_total_raw)
            ):
                total_rev_r = round(float(stored_total_raw), 2)
                gift_rev_r = round(float(item.get('gift_revenue_yuan') or 0.0), 2)
                sc_rev_r = round(float(item.get('sc_revenue_yuan') or 0.0), 2)
                guard_rev_r = round(float(item.get('guard_revenue_yuan') or 0.0), 2)
                guard_gov_rev_r = (
                    round(float(item['guard_governor_revenue_yuan']), 2)
                    if item.get('guard_governor_revenue_yuan') is not None
                    else None
                )
                guard_adm_rev_r = (
                    round(float(item['guard_admiral_revenue_yuan']), 2)
                    if item.get('guard_admiral_revenue_yuan') is not None
                    else None
                )
                guard_cap_rev_r = (
                    round(float(item['guard_captain_revenue_yuan']), 2)
                    if item.get('guard_captain_revenue_yuan') is not None
                    else None
                )

            item['interacting_users'] = interacting
            item['danmu_count'] = eff_dm
            item['sc_count'] = eff_sc
            item['guard_count'] = eff_guard
            item['guard_governor_count'] = eff_guard_gov
            item['guard_admiral_count'] = eff_guard_adm
            item['guard_captain_count'] = eff_guard_cap
            item['guard_months'] = eff_guard_months
            item['guard_has_annual'] = eff_guard_has_annual
            item['guard_governor_months'] = eff_guard_gov_months
            item['guard_admiral_months'] = eff_guard_adm_months
            item['guard_captain_months'] = eff_guard_cap_months
            item['guard_governor_has_annual'] = eff_guard_gov_annual
            item['guard_admiral_has_annual'] = eff_guard_adm_annual
            item['guard_captain_has_annual'] = eff_guard_cap_annual
            item['guard_governor_annual_count'] = eff_guard_gov_annual_cnt
            item['guard_admiral_annual_count'] = eff_guard_adm_annual_cnt
            item['guard_captain_annual_count'] = eff_guard_cap_annual_cnt
            item['gift_count'] = eff_gift
            item['total_revenue_yuan'] = total_rev_r
            item['gift_revenue_yuan'] = gift_rev_r
            item['sc_revenue_yuan'] = sc_rev_r
            item['guard_revenue_yuan'] = guard_rev_r
            item['guard_governor_revenue_yuan'] = guard_gov_rev_r
            item['guard_admiral_revenue_yuan'] = guard_adm_rev_r
            item['guard_captain_revenue_yuan'] = guard_cap_rev_r
            if not is_recording:
                backfill.append(
                    {
                        'session_id': sid,
                        'interacting_users': interacting,
                        'danmu_count': eff_dm,
                        'sc_count': eff_sc,
                        'guard_count': eff_guard,
                        'guard_governor_count': eff_guard_gov,
                        'guard_admiral_count': eff_guard_adm,
                        'guard_captain_count': eff_guard_cap,
                        'guard_months': eff_guard_months,
                        'guard_has_annual': eff_guard_has_annual,
                        'guard_governor_months': eff_guard_gov_months,
                        'guard_admiral_months': eff_guard_adm_months,
                        'guard_captain_months': eff_guard_cap_months,
                        'guard_governor_has_annual': eff_guard_gov_annual,
                        'guard_admiral_has_annual': eff_guard_adm_annual,
                        'guard_captain_has_annual': eff_guard_cap_annual,
                        'guard_governor_annual_count': eff_guard_gov_annual_cnt,
                        'guard_admiral_annual_count': eff_guard_adm_annual_cnt,
                        'guard_captain_annual_count': eff_guard_cap_annual_cnt,
                        'gift_count': eff_gift,
                        'total_revenue_yuan': total_rev_r,
                        'gift_revenue_yuan': gift_rev_r,
                        'sc_revenue_yuan': sc_rev_r,
                        'guard_revenue_yuan': guard_rev_r,
                        'guard_governor_revenue_yuan': guard_gov_rev_r,
                        'guard_admiral_revenue_yuan': guard_adm_rev_r,
                        'guard_captain_revenue_yuan': guard_cap_rev_r,
                    }
                )
        return backfill

    def _enqueue_danmaku_backfill(self, backfill: Sequence[Dict[str, Any]]) -> None:
        for item in backfill:
            self.update_session_danmaku_stats(
                int(item['session_id']),
                interacting_users=item['interacting_users'],
                danmu_count=int(item['danmu_count']),
                sc_count=int(item['sc_count']),
                guard_count=int(item['guard_count']),
                guard_governor_count=int(item.get('guard_governor_count') or 0),
                guard_admiral_count=int(item.get('guard_admiral_count') or 0),
                guard_captain_count=int(item.get('guard_captain_count') or 0),
                guard_months=int(item.get('guard_months') or 0),
                guard_has_annual=bool(item.get('guard_has_annual', False)),
                guard_governor_months=int(item.get('guard_governor_months') or 0),
                guard_admiral_months=int(item.get('guard_admiral_months') or 0),
                guard_captain_months=int(item.get('guard_captain_months') or 0),
                guard_governor_has_annual=bool(item.get('guard_governor_has_annual', False)),
                guard_admiral_has_annual=bool(item.get('guard_admiral_has_annual', False)),
                guard_captain_has_annual=bool(item.get('guard_captain_has_annual', False)),
                guard_governor_annual_count=int(item.get('guard_governor_annual_count') or 0),
                guard_admiral_annual_count=int(item.get('guard_admiral_annual_count') or 0),
                guard_captain_annual_count=int(item.get('guard_captain_annual_count') or 0),
                gift_count=int(item['gift_count']),
                total_revenue_yuan=item.get('total_revenue_yuan'),
                gift_revenue_yuan=item.get('gift_revenue_yuan'),
                sc_revenue_yuan=item.get('sc_revenue_yuan'),
                guard_revenue_yuan=item.get('guard_revenue_yuan'),
                guard_governor_revenue_yuan=item.get('guard_governor_revenue_yuan'),
                guard_admiral_revenue_yuan=item.get('guard_admiral_revenue_yuan'),
                guard_captain_revenue_yuan=item.get('guard_captain_revenue_yuan'),
                force_overwrite=bool(item.get('force_overwrite', False)),
            )

    def recalculate_all_danmaku_stats(
        self, archive_dir: Optional[str] = None
    ) -> Dict[str, int]:
        """Re-parse danmaku XML/archive files for all finished sessions and force-overwrite stats."""
        self.flush(timeout=10.0)
        clear_danmaku_cache()
        with self._no_xml_lock:
            self._no_xml_checked_at.clear()
        effective_archive_dir = archive_dir if archive_dir is not None else self.danmaku_archive_dir
        total = 0
        updated = 0
        skipped_no_xml = 0
        skipped_truncated = 0

        conn = self._open_connection(readonly=True)
        try:
            session_rows = conn.execute(
                """
                SELECT id, room_id, danmu_count, sc_count, guard_count, gift_count
                FROM recording_sessions
                WHERE status != 'recording' AND ended_at IS NOT NULL
                ORDER BY id ASC
                """
            ).fetchall()
            total = len(session_rows)
            if total == 0:
                return {
                    'total': 0,
                    'updated': 0,
                    'skipped_no_xml': 0,
                    'skipped_truncated': 0,
                }

            all_sids = [int(r['id']) for r in session_rows]
            files_by_sid: Dict[int, List[sqlite3.Row]] = {}
            for i in range(0, len(all_sids), 500):
                chunk = all_sids[i : i + 500]
                placeholders = ','.join('?' for _ in chunk)
                frows = conn.execute(
                    f"""
                    SELECT * FROM recording_session_files
                    WHERE session_id IN ({placeholders})
                    ORDER BY id ASC
                    """,
                    chunk,
                ).fetchall()
                for frow in frows:
                    files_by_sid.setdefault(int(frow['session_id']), []).append(frow)

            for row in session_rows:
                sid = int(row['id'])
                rid = int(row['room_id'])
                xml_paths = discover_session_danmaku_xmls(
                    files_by_sid.get(sid, ()),
                    archive_dir=effective_archive_dir,
                    room_id=rid,
                    session_id=sid,
                )
                if not xml_paths:
                    skipped_no_xml += 1
                    continue

                agg, readable = summarize_danmaku_xmls(xml_paths)
                if agg is None or readable <= 0:
                    skipped_no_xml += 1
                    continue

                xml_looks_truncated = (
                    agg.danmu_count < int(row['danmu_count'] or 0)
                    or agg.sc_count < int(row['sc_count'] or 0)
                    or agg.guard_count < int(row['guard_count'] or 0)
                    or agg.gift_count < int(row['gift_count'] or 0)
                )
                if xml_looks_truncated:
                    skipped_truncated += 1
                    continue

                self.update_session_danmaku_stats(
                    sid,
                    interacting_users=len(agg.unique_user_keys),
                    danmu_count=agg.danmu_count,
                    sc_count=agg.sc_count,
                    guard_count=agg.guard_count,
                    guard_governor_count=agg.guard_governor_count,
                    guard_admiral_count=agg.guard_admiral_count,
                    guard_captain_count=agg.guard_captain_count,
                    guard_months=agg.guard_months,
                    guard_has_annual=agg.guard_has_annual,
                    guard_governor_months=agg.guard_governor_months,
                    guard_admiral_months=agg.guard_admiral_months,
                    guard_captain_months=agg.guard_captain_months,
                    guard_governor_has_annual=agg.guard_governor_has_annual,
                    guard_admiral_has_annual=agg.guard_admiral_has_annual,
                    guard_captain_has_annual=agg.guard_captain_has_annual,
                    guard_governor_annual_count=agg.guard_governor_annual_count,
                    guard_admiral_annual_count=agg.guard_admiral_annual_count,
                    guard_captain_annual_count=agg.guard_captain_annual_count,
                    gift_count=agg.gift_count,
                    total_revenue_yuan=agg.total_revenue_yuan,
                    gift_revenue_yuan=agg.gift_revenue_yuan,
                    sc_revenue_yuan=agg.sc_revenue_yuan,
                    guard_revenue_yuan=agg.guard_revenue_yuan,
                    guard_governor_revenue_yuan=agg.guard_governor_revenue_yuan,
                    guard_admiral_revenue_yuan=agg.guard_admiral_revenue_yuan,
                    guard_captain_revenue_yuan=agg.guard_captain_revenue_yuan,
                    force_overwrite=True,
                )
                updated += 1
        finally:
            conn.close()

        if updated > 0:
            self.flush(timeout=30.0)
        return {
            'total': total,
            'updated': updated,
            'skipped_no_xml': skipped_no_xml,
            'skipped_truncated': skipped_truncated,
        }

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
        backfill: List[Dict[str, Any]] = []
        now_ts = time.time()
        conn = self._open_connection(readonly=True)
        try:
            result = _queries.list_sessions(
                conn,
                room_id=room_id,
                status=status,
                days=days,
                start_ts=start_ts,
                end_ts=end_ts,
                q=q,
                limit=limit,
                offset=offset,
                now_ts=now_ts,
            )
            def _revenue_snapshot(row: Mapping[str, Any]) -> Dict[str, Any]:
                return {
                    'total_revenue_yuan': row.get('total_revenue_yuan'),
                    'gift_revenue_yuan': row.get('gift_revenue_yuan'),
                    'sc_revenue_yuan': row.get('sc_revenue_yuan'),
                    'guard_revenue_yuan': row.get('guard_revenue_yuan'),
                    'guard_governor_count': int(row.get('guard_governor_count') or 0),
                    'guard_admiral_count': int(row.get('guard_admiral_count') or 0),
                    'guard_captain_count': int(row.get('guard_captain_count') or 0),
                    'guard_months': int(row.get('guard_months') or 0),
                    'guard_has_annual': bool(row.get('guard_has_annual', False)),
                    'guard_governor_months': int(row.get('guard_governor_months') or 0),
                    'guard_admiral_months': int(row.get('guard_admiral_months') or 0),
                    'guard_captain_months': int(row.get('guard_captain_months') or 0),
                    'guard_governor_has_annual': bool(row.get('guard_governor_has_annual', False)),
                    'guard_admiral_has_annual': bool(row.get('guard_admiral_has_annual', False)),
                    'guard_captain_has_annual': bool(row.get('guard_captain_has_annual', False)),
                    'guard_governor_annual_count': int(row.get('guard_governor_annual_count') or 0),
                    'guard_admiral_annual_count': int(row.get('guard_admiral_annual_count') or 0),
                    'guard_captain_annual_count': int(row.get('guard_captain_annual_count') or 0),
                    'guard_governor_revenue_yuan': row.get('guard_governor_revenue_yuan'),
                    'guard_admiral_revenue_yuan': row.get('guard_admiral_revenue_yuan'),
                    'guard_captain_revenue_yuan': row.get('guard_captain_revenue_yuan'),
                }

            items = result.get('items')
            prev_by_sid: Dict[int, Dict[str, Any]] = {}
            page_ids: List[int] = []
            if isinstance(items, list) and items:
                for it in items:
                    sid = int(it['id'])
                    page_ids.append(sid)
                    prev_by_sid[sid] = _revenue_snapshot(it)
                backfill.extend(self._backfill_sessions_on_conn(conn, items))

            extra_unbackfilled = _queries.find_unbackfilled_revenue_sessions(
                conn,
                room_id=room_id,
                status=status,
                days=days,
                start_ts=start_ts,
                end_ts=end_ts,
                q=q,
                exclude_ids=page_ids,
                max_rows=200,
                now_ts=now_ts,
            )
            if extra_unbackfilled:
                for extra in extra_unbackfilled:
                    sid = int(extra['id'])
                    prev_by_sid[sid] = _revenue_snapshot(extra)
                backfill.extend(self._backfill_sessions_on_conn(conn, extra_unbackfilled))

            summary = result.get('summary')
            updated_entries: List[Dict[str, Any]] = []
            if isinstance(items, list):
                updated_entries.extend(items)
            if extra_unbackfilled:
                updated_entries.extend(extra_unbackfilled)
            if isinstance(summary, dict) and updated_entries and prev_by_sid:
                add_total = 0.0
                add_gift = 0.0
                add_sc = 0.0
                add_guard = 0.0
                add_guard_gov_cnt = 0
                add_guard_adm_cnt = 0
                add_guard_cap_cnt = 0
                add_guard_months = 0
                any_guard_annual = False
                add_guard_gov_months = 0
                add_guard_adm_months = 0
                add_guard_cap_months = 0
                any_guard_gov_annual = False
                any_guard_adm_annual = False
                any_guard_cap_annual = False
                add_guard_gov_annual_cnt = 0
                add_guard_adm_annual_cnt = 0
                add_guard_cap_annual_cnt = 0
                add_guard_gov_rev = 0.0
                add_guard_adm_rev = 0.0
                add_guard_cap_rev = 0.0
                add_cnt = 0
                counted_sids = set()
                for entry in updated_entries:
                    sid = int(entry['id'])
                    if sid not in prev_by_sid or sid in counted_sids:
                        continue
                    prev = prev_by_sid[sid]
                    cur = _revenue_snapshot(entry)
                    t_rev = cur['total_revenue_yuan']
                    if t_rev is None or cur == prev:
                        continue
                    counted_sids.add(sid)
                    old_t_rev = prev['total_revenue_yuan']
                    if old_t_rev is None:
                        add_cnt += 1
                        add_total += float(t_rev)
                        add_gift += float(cur['gift_revenue_yuan'] or 0.0)
                        add_sc += float(cur['sc_revenue_yuan'] or 0.0)
                        add_guard += float(cur['guard_revenue_yuan'] or 0.0)
                        add_guard_gov_rev += float(cur['guard_governor_revenue_yuan'] or 0.0)
                        add_guard_adm_rev += float(cur['guard_admiral_revenue_yuan'] or 0.0)
                        add_guard_cap_rev += float(cur['guard_captain_revenue_yuan'] or 0.0)
                    else:
                        add_total += float(t_rev) - float(old_t_rev)
                        add_gift += float(cur['gift_revenue_yuan'] or 0.0) - float(
                            prev['gift_revenue_yuan'] or 0.0
                        )
                        add_sc += float(cur['sc_revenue_yuan'] or 0.0) - float(
                            prev['sc_revenue_yuan'] or 0.0
                        )
                        add_guard += float(cur['guard_revenue_yuan'] or 0.0) - float(
                            prev['guard_revenue_yuan'] or 0.0
                        )
                        add_guard_gov_rev += float(cur['guard_governor_revenue_yuan'] or 0.0) - float(
                            prev['guard_governor_revenue_yuan'] or 0.0
                        )
                        add_guard_adm_rev += float(cur['guard_admiral_revenue_yuan'] or 0.0) - float(
                            prev['guard_admiral_revenue_yuan'] or 0.0
                        )
                        add_guard_cap_rev += float(cur['guard_captain_revenue_yuan'] or 0.0) - float(
                            prev['guard_captain_revenue_yuan'] or 0.0
                        )
                    add_guard_gov_cnt += cur['guard_governor_count'] - prev['guard_governor_count']
                    add_guard_adm_cnt += cur['guard_admiral_count'] - prev['guard_admiral_count']
                    add_guard_cap_cnt += cur['guard_captain_count'] - prev['guard_captain_count']
                    add_guard_months += cur['guard_months'] - prev['guard_months']
                    if cur['guard_has_annual']:
                        any_guard_annual = True
                    add_guard_gov_months += cur['guard_governor_months'] - prev['guard_governor_months']
                    add_guard_adm_months += cur['guard_admiral_months'] - prev['guard_admiral_months']
                    add_guard_cap_months += cur['guard_captain_months'] - prev['guard_captain_months']
                    if cur['guard_governor_has_annual']:
                        any_guard_gov_annual = True
                    if cur['guard_admiral_has_annual']:
                        any_guard_adm_annual = True
                    if cur['guard_captain_has_annual']:
                        any_guard_cap_annual = True
                    add_guard_gov_annual_cnt += (
                        cur['guard_governor_annual_count'] - prev['guard_governor_annual_count']
                    )
                    add_guard_adm_annual_cnt += (
                        cur['guard_admiral_annual_count'] - prev['guard_admiral_annual_count']
                    )
                    add_guard_cap_annual_cnt += (
                        cur['guard_captain_annual_count'] - prev['guard_captain_annual_count']
                    )
                if counted_sids:
                    summary['total_revenue_yuan'] = round(
                        float(summary.get('total_revenue_yuan') or 0.0) + add_total, 2
                    )
                    summary['gift_revenue_yuan'] = round(
                        float(summary.get('gift_revenue_yuan') or 0.0) + add_gift, 2
                    )
                    summary['sc_revenue_yuan'] = round(
                        float(summary.get('sc_revenue_yuan') or 0.0) + add_sc, 2
                    )
                    summary['guard_revenue_yuan'] = round(
                        float(summary.get('guard_revenue_yuan') or 0.0) + add_guard, 2
                    )
                    summary['guard_governor_count'] = max(
                        0, int(summary.get('guard_governor_count') or 0) + add_guard_gov_cnt
                    )
                    summary['guard_admiral_count'] = max(
                        0, int(summary.get('guard_admiral_count') or 0) + add_guard_adm_cnt
                    )
                    summary['guard_captain_count'] = max(
                        0, int(summary.get('guard_captain_count') or 0) + add_guard_cap_cnt
                    )
                    summary['guard_months'] = max(
                        0, int(summary.get('guard_months') or 0) + add_guard_months
                    )
                    summary['guard_has_annual'] = (
                        bool(summary.get('guard_has_annual', False)) or any_guard_annual
                    )
                    summary['guard_governor_months'] = max(
                        0, int(summary.get('guard_governor_months') or 0) + add_guard_gov_months
                    )
                    summary['guard_admiral_months'] = max(
                        0, int(summary.get('guard_admiral_months') or 0) + add_guard_adm_months
                    )
                    summary['guard_captain_months'] = max(
                        0, int(summary.get('guard_captain_months') or 0) + add_guard_cap_months
                    )
                    summary['guard_governor_has_annual'] = (
                        bool(summary.get('guard_governor_has_annual', False))
                        or any_guard_gov_annual
                    )
                    summary['guard_admiral_has_annual'] = (
                        bool(summary.get('guard_admiral_has_annual', False))
                        or any_guard_adm_annual
                    )
                    summary['guard_captain_has_annual'] = (
                        bool(summary.get('guard_captain_has_annual', False))
                        or any_guard_cap_annual
                    )
                    summary['guard_governor_annual_count'] = max(
                        0,
                        int(summary.get('guard_governor_annual_count') or 0)
                        + add_guard_gov_annual_cnt,
                    )
                    summary['guard_admiral_annual_count'] = max(
                        0,
                        int(summary.get('guard_admiral_annual_count') or 0)
                        + add_guard_adm_annual_cnt,
                    )
                    summary['guard_captain_annual_count'] = max(
                        0,
                        int(summary.get('guard_captain_annual_count') or 0)
                        + add_guard_cap_annual_cnt,
                    )
                    summary['guard_governor_revenue_yuan'] = round(
                        float(summary.get('guard_governor_revenue_yuan') or 0.0) + add_guard_gov_rev,
                        2,
                    )
                    summary['guard_admiral_revenue_yuan'] = round(
                        float(summary.get('guard_admiral_revenue_yuan') or 0.0) + add_guard_adm_rev,
                        2,
                    )
                    summary['guard_captain_revenue_yuan'] = round(
                        float(summary.get('guard_captain_revenue_yuan') or 0.0) + add_guard_cap_rev,
                        2,
                    )
                    summary['revenue_session_count'] = (
                        int(summary.get('revenue_session_count') or 0) + add_cnt
                    )
        finally:
            conn.close()
        if backfill:
            self._enqueue_danmaku_backfill(backfill)
        return result

    def get_session_detail(
        self, session_id: int, *, max_points: int = 240
    ) -> Optional[Dict[str, Any]]:
        backfill: List[Dict[str, Any]] = []
        conn = self._open_connection(readonly=True)
        try:
            result = _queries.get_session_detail(
                conn, session_id, max_points=max_points
            )
            if isinstance(result, dict):
                backfill = self._backfill_sessions_on_conn(conn, [result])
        finally:
            conn.close()
        if backfill:
            self._enqueue_danmaku_backfill(backfill)
        return result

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
        conn = self._open_connection(readonly=True)
        try:
            return _queries.query_metrics(
                conn,
                room_id=room_id,
                session_id=session_id,
                hours=hours,
                start_ts=start_ts,
                end_ts=end_ts,
                max_points=max_points,
            )
        finally:
            conn.close()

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
        backfill: List[Dict[str, Any]] = []
        conn = self._open_connection(readonly=True)
        try:
            result = _queries.get_streamer_history(
                conn,
                room_id,
                days=days,
                limit=limit,
                offset=offset,
                include_danmaku_stats=include_danmaku_stats,
                live_meta=live_meta,
                backfill_out=backfill,
                archive_dir=self.danmaku_archive_dir,
                status=status,
                q=q,
            )
        finally:
            conn.close()
        if backfill:
            self._enqueue_danmaku_backfill(backfill)
        return result

    def search_streamer_audience(
        self,
        room_id: int,
        *,
        query: str,
        limit_per_session: int = 20,
        max_sessions: int = 100,
    ) -> Dict[str, Any]:
        conn = self._open_connection(readonly=True)
        try:
            return _queries.search_streamer_audience(
                conn,
                room_id,
                query=query,
                limit_per_session=limit_per_session,
                max_sessions=max_sessions,
                archive_dir=self.danmaku_archive_dir,
            )
        finally:
            conn.close()
