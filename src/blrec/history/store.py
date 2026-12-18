from __future__ import annotations

import os
import queue
import sqlite3
import threading
import time
from contextlib import suppress
from typing import Any, Dict, List, Optional, Sequence, Tuple

from loguru import logger

from . import maintenance as _maintenance
from . import queries as _queries
from .schema import (
    _COMPACTION_INTERVAL_SEC,
    _DEFAULT_FLUSH_WINDOW_SEC,
    _DEFAULT_MAX_BATCH_OPS,
    _DEFAULT_MINUTE_RETENTION_DAYS,
    _DEFAULT_RAW_RETENTION_HOURS,
    _DEFAULT_RETENTION_DAYS,
    _SCHEMA_SQL,
    _parse_float_env,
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
            ('quality_number', 'INTEGER NOT NULL DEFAULT 0'),
            ('is_transcoded', 'INTEGER NOT NULL DEFAULT 0'),
            ('stream_format', "TEXT NOT NULL DEFAULT ''"),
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

    def start_session(
        self,
        *,
        room_id: int,
        user_name: str = '',
        title: str = '',
        area_name: str = '',
        started_at: Optional[float] = None,
        quality_number: Optional[int] = None,
        is_transcoded: bool = False,
        stream_format: str = '',
    ) -> int:
        ts = float(started_at) if started_at is not None else time.time()
        with self._id_lock:
            session_id = self._next_session_id
            self._next_session_id += 1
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
                        'quality_number': max(0, int(quality_number or 0)),
                        'is_transcoded': 1 if is_transcoded else 0,
                        'stream_format': str(stream_format or ''),
                    },
                )
            )
        return session_id

    def record_heartbeats(self, updates: Sequence[Dict[str, Any]]) -> None:
        if self._closed or not updates:
            return
        self._queue.put(('heartbeat_batch', [dict(u) for u in updates]))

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
                    'quality_number': max(0, int(quality_number or 0)),
                    'is_transcoded': 1 if is_transcoded else 0,
                    'stream_format': str(stream_format or ''),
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
                        ):
                            break

                flush_events: List[threading.Event] = []
                sync_callbacks: List[Tuple[str, Any, Dict[str, Any], threading.Event]] = []

                try:
                    with conn:
                        for op, payload in batch:
                            if op == '_stop':
                                stop_requested = True
                            elif op == '_flush':
                                flush_events.append(payload)
                            elif op in ('_recover', '_compact', '_cleanup_ghost_files'):
                                p_arg, box, done = payload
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
                                except Exception as exc:
                                    box['error'] = exc
                            else:
                                self._apply_op_on_conn(conn, op, payload)
                except Exception as exc:
                    logger.warning(f'HistoryStore batch commit failed: {repr(exc)}')
                    for _, _, box, _ in sync_callbacks:
                        if 'error' not in box and 'result' not in box:
                            box['error'] = exc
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
                    started_at, last_heartbeat_at, status,
                    quality_number, is_transcoded, stream_format
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'recording', ?, ?, ?)
                """,
                (
                    payload['id'],
                    payload['room_id'],
                    payload['user_name'],
                    payload['title'],
                    payload['area_name'],
                    payload['started_at'],
                    payload['last_heartbeat_at'],
                    int(payload.get('quality_number', 0) or 0),
                    1 if payload.get('is_transcoded') else 0,
                    str(payload.get('stream_format') or ''),
                ),
            )
            return

        if op == 'heartbeat_batch':
            conn.executemany(
                """
                UPDATE recording_sessions
                SET
                    last_heartbeat_at = ?,
                    duration_sec = MAX(duration_sec, ?),
                    total_size = MAX(total_size, ?),
                    user_name = CASE WHEN ? != '' THEN ? ELSE user_name END,
                    title = CASE WHEN ? != '' THEN ? ELSE title END,
                    area_name = CASE WHEN ? != '' THEN ? ELSE area_name END,
                    avg_dl_rate = ?,
                    avg_rec_rate = ?,
                    peak_dl_rate = MAX(peak_dl_rate, ?),
                    peak_rec_rate = MAX(peak_rec_rate, ?),
                    reconnect_count = MAX(reconnect_count, ?),
                    stall_restart_count = MAX(stall_restart_count, ?),
                    lost_segments = MAX(lost_segments, ?),
                    lost_duration_sec = MAX(lost_duration_sec, ?),
                    quality_number = CASE WHEN ? > 0 THEN ? ELSE quality_number END,
                    is_transcoded = CASE WHEN ? > 0 THEN 1 ELSE is_transcoded END,
                    stream_format = CASE WHEN ? != '' THEN ? ELSE stream_format END
                WHERE id = ? AND status = 'recording'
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
                        u['avg_rec_rate'],
                        u['peak_dl_rate'],
                        u['peak_rec_rate'],
                        int(u.get('reconnect_count', 0)),
                        int(u.get('stall_restart_count', 0)),
                        int(u.get('lost_segments', 0)),
                        float(u.get('lost_duration_sec', 0.0)),
                        max(0, int(u.get('quality_number', 0) or 0)),
                        max(0, int(u.get('quality_number', 0) or 0)),
                        1 if u.get('is_transcoded') else 0,
                        str(u.get('stream_format') or ''),
                        str(u.get('stream_format') or ''),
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
                    total_size = MAX(total_size, ?),
                    user_name = CASE WHEN ? != '' THEN ? ELSE user_name END,
                    title = CASE WHEN ? != '' THEN ? ELSE title END,
                    area_name = CASE WHEN ? != '' THEN ? ELSE area_name END,
                    avg_dl_rate = ?,
                    avg_rec_rate = ?,
                    peak_dl_rate = MAX(peak_dl_rate, ?),
                    peak_rec_rate = MAX(peak_rec_rate, ?),
                    reconnect_count = MAX(reconnect_count, ?),
                    stall_restart_count = MAX(stall_restart_count, ?),
                    lost_segments = MAX(lost_segments, ?),
                    lost_duration_sec = MAX(lost_duration_sec, ?),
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
                    payload['total_size'],
                    payload['user_name'],
                    payload['user_name'],
                    payload['title'],
                    payload['title'],
                    payload['area_name'],
                    payload['area_name'],
                    payload['avg_dl_rate'],
                    payload['avg_rec_rate'],
                    payload['peak_dl_rate'],
                    payload['peak_rec_rate'],
                    int(payload.get('reconnect_count', 0)),
                    int(payload.get('stall_restart_count', 0)),
                    int(payload.get('lost_segments', 0)),
                    float(payload.get('lost_duration_sec', 0.0)),
                    max(0, int(payload.get('quality_number', 0) or 0)),
                    max(0, int(payload.get('quality_number', 0) or 0)),
                    1 if payload.get('is_transcoded') else 0,
                    str(payload.get('stream_format') or ''),
                    str(payload.get('stream_format') or ''),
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

    def list_sessions(
        self,
        *,
        room_id: Optional[int] = None,
        status: Optional[str] = None,
        days: Optional[float] = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Dict[str, Any]:
        conn = self._open_connection(readonly=True)
        try:
            return _queries.list_sessions(
                conn,
                room_id=room_id,
                status=status,
                days=days,
                limit=limit,
                offset=offset,
            )
        finally:
            conn.close()

    def get_session_detail(
        self, session_id: int, *, max_points: int = 240
    ) -> Optional[Dict[str, Any]]:
        conn = self._open_connection(readonly=True)
        try:
            return _queries.get_session_detail(
                conn, session_id, max_points=max_points
            )
        finally:
            conn.close()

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
