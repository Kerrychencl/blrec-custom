from __future__ import annotations

import math
import os
import queue
import sqlite3
import threading
import time
from contextlib import suppress
from typing import Any, Dict, Final, List, Optional, Sequence, Tuple

from loguru import logger

__all__ = (
    'HistoryStore',
    'normalize_source_key',
)

_DEFAULT_RAW_RETENTION_HOURS: Final[float] = 6.0
_DEFAULT_MINUTE_RETENTION_DAYS: Final[float] = 7.0
_DEFAULT_RETENTION_DAYS: Final[float] = 30.0
_DEFAULT_FLUSH_WINDOW_SEC: Final[float] = 1.0
_DEFAULT_MAX_BATCH_OPS: Final[int] = 128
_COMPACTION_INTERVAL_SEC: Final[float] = 900.0
_MAX_ERROR_CHARS: Final[int] = 200

_SCHEMA_SQL: Final[str] = """
CREATE TABLE IF NOT EXISTS recording_sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    room_id INTEGER NOT NULL,
    user_name TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    area_name TEXT NOT NULL DEFAULT '',
    started_at REAL NOT NULL,
    ended_at REAL,
    last_heartbeat_at REAL NOT NULL,
    duration_sec REAL NOT NULL DEFAULT 0,
    total_size INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'recording',
    is_interrupted INTEGER NOT NULL DEFAULT 0,
    interrupted_reason TEXT NOT NULL DEFAULT '',
    postprocess_status TEXT NOT NULL DEFAULT 'none',
    postprocess_summary TEXT NOT NULL DEFAULT '',
    file_count INTEGER NOT NULL DEFAULT 0,
    avg_dl_rate REAL NOT NULL DEFAULT 0,
    avg_rec_rate REAL NOT NULL DEFAULT 0,
    peak_dl_rate REAL NOT NULL DEFAULT 0,
    peak_rec_rate REAL NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_recording_sessions_started_at
    ON recording_sessions (started_at DESC);
CREATE INDEX IF NOT EXISTS idx_recording_sessions_room_started
    ON recording_sessions (room_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_recording_sessions_status
    ON recording_sessions (status);

CREATE TABLE IF NOT EXISTS recording_session_files (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id INTEGER NOT NULL REFERENCES recording_sessions(id) ON DELETE CASCADE,
    room_id INTEGER NOT NULL,
    source_key TEXT NOT NULL UNIQUE,
    source_path TEXT NOT NULL,
    result_path TEXT NOT NULL DEFAULT '',
    file_size INTEGER NOT NULL DEFAULT 0,
    postprocess_status TEXT NOT NULL DEFAULT 'none',
    postprocess_error TEXT NOT NULL DEFAULT '',
    updated_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_recording_session_files_session_id
    ON recording_session_files (session_id);

CREATE TABLE IF NOT EXISTS rate_metrics (
    ts REAL NOT NULL,
    room_id INTEGER NOT NULL,
    session_id INTEGER,
    resolution INTEGER NOT NULL DEFAULT 5,
    dl_rate REAL NOT NULL DEFAULT 0,
    rec_rate REAL NOT NULL DEFAULT 0,
    max_dl_rate REAL NOT NULL DEFAULT 0,
    max_rec_rate REAL NOT NULL DEFAULT 0,
    sample_count INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_rate_metrics_room_res_ts
    ON rate_metrics (room_id, resolution, ts);
CREATE INDEX IF NOT EXISTS idx_rate_metrics_session_ts
    ON rate_metrics (session_id, ts);
CREATE INDEX IF NOT EXISTS idx_rate_metrics_res_ts
    ON rate_metrics (resolution, ts);
"""


def normalize_source_key(source_path: str) -> str:
    return os.path.normcase(os.path.abspath(source_path))


def _parse_float_env(name: str, default: float, *, min_value: float = 0.0) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        val = float(raw.strip())
        if not math.isfinite(val):
            raise ValueError('non-finite')
    except ValueError:
        logger.warning(f'Invalid float env {name}={raw!r}; using default {default}')
        return default
    return max(min_value, val)


def _truncate_text(text: str, limit: int = _MAX_ERROR_CHARS) -> str:
    cleaned = ' '.join((text or '').strip().split())
    if len(cleaned) <= limit:
        return cleaned
    return cleaned[: limit - 3] + '...'


def _summarize_postprocess_files(rows: Sequence[sqlite3.Row]) -> Tuple[str, str]:
    total = len(rows)
    if total == 0:
        return 'none', ''

    counts = {
        'none': 0,
        'pending': 0,
        'processing': 0,
        'completed': 0,
        'failed': 0,
        'skipped': 0,
    }
    first_error = ''
    for row in rows:
        st = str(row['postprocess_status'] or 'none')
        if st not in counts:
            st = 'none'
        counts[st] += 1
        if st == 'failed' and not first_error:
            err = str(row['postprocess_error'] or '').strip()
            if err:
                first_error = _truncate_text(err, 80)

    if counts['processing'] > 0:
        return 'processing', f"後處理中（{counts['processing']} 處理中 / 共 {total} 個檔案）"
    if counts['pending'] > 0:
        return 'pending', f"等待後處理（{counts['pending']} 待處理 / 共 {total} 個檔案）"
    if counts['failed'] > 0 and counts['completed'] > 0:
        detail = f'（{first_error}）' if first_error else ''
        return (
            'partial_failed',
            f"部分失敗：{counts['completed']} 成功 / {counts['failed']} 失敗{detail}",
        )
    if counts['failed'] > 0:
        if first_error:
            return 'failed', f'轉檔失敗（{first_error}）'
        return 'failed', f"轉檔失敗（{counts['failed']} 個檔案）"
    if counts['completed'] > 0:
        if counts['skipped'] > 0:
            return (
                'completed',
                f"已完成 {counts['completed']} 個檔案（略過 {counts['skipped']} 個）",
            )
        return 'completed', f"已完成 {counts['completed']} 個檔案"
    if counts['skipped'] > 0:
        return 'skipped', f"已略過 {counts['skipped']} 個檔案"
    return 'none', ''


def _downsample_metric_rows(
    rows: Sequence[sqlite3.Row], max_points: int
) -> List[Dict[str, Any]]:
    n = len(rows)
    if n == 0:
        return []
    if n <= max_points:
        return [
            {
                'ts': float(r['ts']),
                'resolution': int(r['resolution']),
                'dl_rate': float(r['dl_rate']),
                'rec_rate': float(r['rec_rate']),
                'max_dl_rate': float(r['max_dl_rate']),
                'max_rec_rate': float(r['max_rec_rate']),
                'sample_count': int(r['sample_count']),
            }
            for r in rows
        ]

    points: List[Dict[str, Any]] = []
    step = n / float(max_points)
    for i in range(max_points):
        start = int(i * step)
        end = int((i + 1) * step) if i + 1 < max_points else n
        if end <= start:
            end = min(n, start + 1)
        chunk = rows[start:end]
        if not chunk:
            continue
        weight_sum = 0
        dl_weighted = 0.0
        rec_weighted = 0.0
        ts_weighted = 0.0
        max_dl = 0.0
        max_rec = 0.0
        max_res = 5
        for r in chunk:
            w = max(1, int(r['sample_count']))
            weight_sum += w
            dl_weighted += float(r['dl_rate']) * w
            rec_weighted += float(r['rec_rate']) * w
            ts_weighted += float(r['ts']) * w
            max_dl = max(max_dl, float(r['max_dl_rate']))
            max_rec = max(max_rec, float(r['max_rec_rate']))
            max_res = max(max_res, int(r['resolution']))
        points.append(
            {
                'ts': ts_weighted / weight_sum,
                'resolution': max_res,
                'dl_rate': dl_weighted / weight_sum,
                'rec_rate': rec_weighted / weight_sum,
                'max_dl_rate': max_dl,
                'max_rec_rate': max_rec,
                'sample_count': weight_sum,
            }
        )
    return points


def _session_row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        'id': int(row['id']),
        'room_id': int(row['room_id']),
        'user_name': str(row['user_name'] or ''),
        'title': str(row['title'] or ''),
        'area_name': str(row['area_name'] or ''),
        'started_at': float(row['started_at']),
        'ended_at': float(row['ended_at']) if row['ended_at'] is not None else None,
        'last_heartbeat_at': float(row['last_heartbeat_at']),
        'duration_sec': float(row['duration_sec'] or 0.0),
        'total_size': int(row['total_size'] or 0),
        'status': str(row['status'] or 'recording'),
        'is_interrupted': bool(row['is_interrupted']),
        'interrupted_reason': str(row['interrupted_reason'] or ''),
        'postprocess_status': str(row['postprocess_status'] or 'none'),
        'postprocess_summary': str(row['postprocess_summary'] or ''),
        'file_count': int(row['file_count'] or 0),
        'avg_dl_rate': float(row['avg_dl_rate'] or 0.0),
        'avg_rec_rate': float(row['avg_rec_rate'] or 0.0),
        'peak_dl_rate': float(row['peak_dl_rate'] or 0.0),
        'peak_rec_rate': float(row['peak_rec_rate'] or 0.0),
    }


def _file_row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
    return {
        'id': int(row['id']),
        'session_id': int(row['session_id']),
        'room_id': int(row['room_id']),
        'source_key': str(row['source_key']),
        'source_path': str(row['source_path']),
        'result_path': str(row['result_path'] or ''),
        'file_size': int(row['file_size'] or 0),
        'postprocess_status': str(row['postprocess_status'] or 'none'),
        'postprocess_error': str(row['postprocess_error'] or ''),
        'updated_at': float(row['updated_at']),
    }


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
        stamp = int(time.time())
        backup_path = f'{self._db_path}.corrupt.{stamp}'
        with suppress(OSError):
            if os.path.exists(self._db_path):
                os.replace(self._db_path, backup_path)
        for suffix in ('-wal', '-shm'):
            sidecar = self._db_path + suffix
            with suppress(OSError):
                if os.path.exists(sidecar):
                    os.remove(sidecar)

    def _init_database(self) -> None:
        for attempt in range(2):
            conn: Optional[sqlite3.Connection] = None
            try:
                conn = self._open_connection(readonly=False)
                check_row = conn.execute('PRAGMA quick_check(1);').fetchone()
                if check_row is not None and str(check_row[0]).lower() != 'ok':
                    raise sqlite3.DatabaseError(f'SQLite quick_check failed: {check_row[0]}')
                conn.executescript(_SCHEMA_SQL)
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
        source_path: str,
        *,
        postprocess_status: str,
        result_path: str = '',
        postprocess_error: str = '',
        file_size: int = 0,
        updated_at: Optional[float] = None,
    ) -> None:
        if self._closed or not source_path:
            return
        self._queue.put(
            (
                'update_file_postprocess',
                {
                    'source_key': normalize_source_key(source_path),
                    'postprocess_status': str(postprocess_status or 'none'),
                    'result_path': str(result_path or ''),
                    'postprocess_error': _truncate_text(postprocess_error or ''),
                    'file_size': max(0, int(file_size)),
                    'updated_at': float(updated_at) if updated_at is not None else time.time(),
                },
            )
        )

    def record_metrics(
        self,
        rows: Sequence[Tuple[float, int, Optional[int], int, float, float, float, float, int]],
    ) -> None:
        if self._closed or not rows:
            return
        self._queue.put(('insert_metrics', list(rows)))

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
                immediate = first_item[0] in ('_flush', '_stop', '_recover', '_compact')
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
                        if nxt[0] in ('_flush', '_stop', '_recover', '_compact'):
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
                            elif op in ('_recover', '_compact'):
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
                    started_at, last_heartbeat_at, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'recording')
                """,
                (
                    payload['id'],
                    payload['room_id'],
                    payload['user_name'],
                    payload['title'],
                    payload['area_name'],
                    payload['started_at'],
                    payload['last_heartbeat_at'],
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
                    peak_rec_rate = MAX(peak_rec_rate, ?)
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
                    peak_rec_rate = MAX(peak_rec_rate, ?)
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
        if refresh_postprocess:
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
        cur = conn.execute(
            """
            UPDATE recording_sessions
            SET
                status = 'interrupted',
                is_interrupted = 1,
                ended_at = COALESCE(last_heartbeat_at, started_at),
                duration_sec = MAX(0, COALESCE(last_heartbeat_at, started_at) - started_at),
                interrupted_reason = ?
            WHERE status = 'recording'
            """,
            (reason,),
        )
        return int(cur.rowcount or 0)

    def _compact_and_prune_on_conn(
        self, conn: sqlite3.Connection, now: float
    ) -> Dict[str, int]:
        # Align downsampling cutoffs down to whole bucket boundaries so a single
        # 60s or 300s bucket is never split across two consecutive compaction runs.
        raw_cutoff = float((int(now - self._raw_retention_hours * 3600.0) // 60) * 60)
        minute_cutoff = float((int(now - self._minute_retention_days * 86400.0) // 300) * 300)
        retention_cutoff = now - self._retention_days * 86400.0

        # 1. Downsample resolution=5 -> resolution=60 (1-minute buckets)
        raw_agg = conn.execute(
            """
            SELECT
                (CAST(ts / 60 AS INTEGER) * 60.0) AS bucket_ts,
                room_id,
                session_id,
                SUM(dl_rate * sample_count) / SUM(sample_count) AS dl_rate,
                SUM(rec_rate * sample_count) / SUM(sample_count) AS rec_rate,
                MAX(max_dl_rate) AS max_dl_rate,
                MAX(max_rec_rate) AS max_rec_rate,
                SUM(sample_count) AS sample_count
            FROM rate_metrics
            WHERE resolution = 5 AND ts < ?
            GROUP BY room_id, session_id, CAST(ts / 60 AS INTEGER)
            """,
            (raw_cutoff,),
        ).fetchall()
        minute_created = len(raw_agg)
        if raw_agg:
            conn.executemany(
                """
                INSERT INTO rate_metrics (
                    ts, room_id, session_id, resolution,
                    dl_rate, rec_rate, max_dl_rate, max_rec_rate, sample_count
                ) VALUES (?, ?, ?, 60, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        float(r['bucket_ts']),
                        int(r['room_id']),
                        int(r['session_id']) if r['session_id'] is not None else None,
                        float(r['dl_rate'] or 0.0),
                        float(r['rec_rate'] or 0.0),
                        float(r['max_dl_rate'] or 0.0),
                        float(r['max_rec_rate'] or 0.0),
                        int(r['sample_count'] or 1),
                    )
                    for r in raw_agg
                ],
            )
        raw_compacted = int(
            conn.execute(
                'DELETE FROM rate_metrics WHERE resolution = 5 AND ts < ?',
                (raw_cutoff,),
            ).rowcount
            or 0
        )

        # 2. Downsample resolution=60 -> resolution=300 (5-minute buckets)
        min_agg = conn.execute(
            """
            SELECT
                (CAST(ts / 300 AS INTEGER) * 300.0) AS bucket_ts,
                room_id,
                session_id,
                SUM(dl_rate * sample_count) / SUM(sample_count) AS dl_rate,
                SUM(rec_rate * sample_count) / SUM(sample_count) AS rec_rate,
                MAX(max_dl_rate) AS max_dl_rate,
                MAX(max_rec_rate) AS max_rec_rate,
                SUM(sample_count) AS sample_count
            FROM rate_metrics
            WHERE resolution = 60 AND ts < ?
            GROUP BY room_id, session_id, CAST(ts / 300 AS INTEGER)
            """,
            (minute_cutoff,),
        ).fetchall()
        five_min_created = len(min_agg)
        if min_agg:
            conn.executemany(
                """
                INSERT INTO rate_metrics (
                    ts, room_id, session_id, resolution,
                    dl_rate, rec_rate, max_dl_rate, max_rec_rate, sample_count
                ) VALUES (?, ?, ?, 300, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        float(r['bucket_ts']),
                        int(r['room_id']),
                        int(r['session_id']) if r['session_id'] is not None else None,
                        float(r['dl_rate'] or 0.0),
                        float(r['rec_rate'] or 0.0),
                        float(r['max_dl_rate'] or 0.0),
                        float(r['max_rec_rate'] or 0.0),
                        int(r['sample_count'] or 1),
                    )
                    for r in min_agg
                ],
            )
        minute_compacted = int(
            conn.execute(
                'DELETE FROM rate_metrics WHERE resolution = 60 AND ts < ?',
                (minute_cutoff,),
            ).rowcount
            or 0
        )

        # 3. Prune expired metrics and finished/cancelled/interrupted sessions
        pruned_metrics = int(
            conn.execute(
                'DELETE FROM rate_metrics WHERE ts < ?',
                (retention_cutoff,),
            ).rowcount
            or 0
        )
        pruned_sessions = int(
            conn.execute(
                """
                DELETE FROM recording_sessions
                WHERE status != 'recording'
                  AND COALESCE(ended_at, last_heartbeat_at, started_at) < ?
                """,
                (retention_cutoff,),
            ).rowcount
            or 0
        )

        return {
            'raw_compacted': raw_compacted,
            'minute_created': minute_created,
            'minute_compacted': minute_compacted,
            'five_min_created': five_min_created,
            'pruned_metrics': pruned_metrics,
            'pruned_sessions': pruned_sessions,
        }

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
        safe_limit = max(1, min(500, int(limit)))
        safe_offset = max(0, int(offset))

        base_clauses: List[str] = []
        base_params: List[Any] = []
        if room_id is not None:
            base_clauses.append('room_id = ?')
            base_params.append(int(room_id))
        if days is not None and days > 0:
            cutoff = time.time() - float(days) * 86400.0
            base_clauses.append('started_at >= ?')
            base_params.append(cutoff)

        item_clauses = list(base_clauses)
        item_params = list(base_params)
        if status and status != 'all':
            item_clauses.append('status = ?')
            item_params.append(str(status))

        base_where = f"WHERE {' AND '.join(base_clauses)}" if base_clauses else ''
        item_where = f"WHERE {' AND '.join(item_clauses)}" if item_clauses else ''

        conn = self._open_connection(readonly=True)
        try:
            total_row = conn.execute(
                f'SELECT COUNT(*) AS cnt FROM recording_sessions {item_where}',
                item_params,
            ).fetchone()
            total = int(total_row['cnt']) if total_row else 0

            rows = conn.execute(
                f"""
                SELECT * FROM recording_sessions
                {item_where}
                ORDER BY started_at DESC, id DESC
                LIMIT ? OFFSET ?
                """,
                [*item_params, safe_limit, safe_offset],
            ).fetchall()
            items = [_session_row_to_dict(r) for r in rows]

            summary_row = conn.execute(
                f"""
                SELECT
                    COUNT(*) AS total_sessions,
                    SUM(CASE WHEN status = 'interrupted' OR is_interrupted = 1 THEN 1 ELSE 0 END) AS interrupted_count,
                    SUM(CASE WHEN status = 'finished' THEN 1 ELSE 0 END) AS finished_count,
                    SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) AS cancelled_count,
                    SUM(CASE WHEN status = 'recording' THEN 1 ELSE 0 END) AS recording_count,
                    COALESCE(SUM(total_size), 0) AS total_bytes
                FROM recording_sessions
                {base_where}
                """,
                base_params,
            ).fetchone()

            summary = {
                'total_sessions': int(summary_row['total_sessions'] or 0) if summary_row else 0,
                'interrupted_count': int(summary_row['interrupted_count'] or 0) if summary_row else 0,
                'finished_count': int(summary_row['finished_count'] or 0) if summary_row else 0,
                'cancelled_count': int(summary_row['cancelled_count'] or 0) if summary_row else 0,
                'recording_count': int(summary_row['recording_count'] or 0) if summary_row else 0,
                'total_bytes': int(summary_row['total_bytes'] or 0) if summary_row else 0,
            }

            room_rows = conn.execute(
                """
                SELECT
                    s1.room_id,
                    COALESCE(
                        (
                            SELECT s2.user_name
                            FROM recording_sessions s2
                            WHERE s2.room_id = s1.room_id AND s2.user_name != ''
                            ORDER BY s2.started_at DESC, s2.id DESC
                            LIMIT 1
                        ),
                        ''
                    ) AS user_name
                FROM recording_sessions s1
                GROUP BY s1.room_id
                ORDER BY MAX(s1.started_at) DESC
                """
            ).fetchall()
            rooms = [
                {'room_id': int(r['room_id']), 'user_name': str(r['user_name'] or '')}
                for r in room_rows
            ]

            return {
                'items': items,
                'total': total,
                'limit': safe_limit,
                'offset': safe_offset,
                'summary': summary,
                'rooms': rooms,
            }
        finally:
            conn.close()

    def get_session_detail(
        self, session_id: int, *, max_points: int = 240
    ) -> Optional[Dict[str, Any]]:
        safe_max_points = max(10, min(2000, int(max_points)))
        conn = self._open_connection(readonly=True)
        try:
            row = conn.execute(
                'SELECT * FROM recording_sessions WHERE id = ?',
                (int(session_id),),
            ).fetchone()
            if row is None:
                return None

            session = _session_row_to_dict(row)
            file_rows = conn.execute(
                """
                SELECT * FROM recording_session_files
                WHERE session_id = ?
                ORDER BY id ASC
                """,
                (int(session_id),),
            ).fetchall()
            files = [_file_row_to_dict(r) for r in file_rows]

            metric_rows = conn.execute(
                """
                SELECT ts, resolution, dl_rate, rec_rate, max_dl_rate, max_rec_rate, sample_count
                FROM rate_metrics
                WHERE session_id = ?
                ORDER BY ts ASC
                """,
                (int(session_id),),
            ).fetchall()
            points = _downsample_metric_rows(metric_rows, safe_max_points)

            session['files'] = files
            session['metrics'] = points
            return session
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
        safe_max_points = max(10, min(2000, int(max_points)))
        now = time.time()

        clauses: List[str] = []
        params: List[Any] = []
        effective_start: Optional[float] = start_ts
        effective_end: Optional[float] = end_ts

        if session_id is not None:
            clauses.append('session_id = ?')
            params.append(int(session_id))
            if effective_start is not None:
                clauses.append('ts >= ?')
                params.append(float(effective_start))
            if effective_end is not None:
                clauses.append('ts <= ?')
                params.append(float(effective_end))
        else:
            effective_end = float(end_ts) if end_ts is not None else now
            effective_start = (
                float(start_ts)
                if start_ts is not None
                else effective_end - max(0.05, float(hours)) * 3600.0
            )
            clauses.append('room_id = ?')
            params.append(int(room_id))
            clauses.append('ts >= ?')
            params.append(effective_start)
            clauses.append('ts <= ?')
            params.append(effective_end)

        where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ''

        conn = self._open_connection(readonly=True)
        try:
            rows = conn.execute(
                f"""
                SELECT ts, resolution, dl_rate, rec_rate, max_dl_rate, max_rec_rate, sample_count
                FROM rate_metrics
                {where_sql}
                ORDER BY ts ASC
                """,
                params,
            ).fetchall()

            total_samples = 0
            dl_weighted = 0.0
            rec_weighted = 0.0
            peak_dl = 0.0
            peak_rec = 0.0
            for r in rows:
                w = max(1, int(r['sample_count']))
                total_samples += w
                dl_weighted += float(r['dl_rate'] or 0.0) * w
                rec_weighted += float(r['rec_rate'] or 0.0) * w
                peak_dl = max(peak_dl, float(r['max_dl_rate'] or 0.0))
                peak_rec = max(peak_rec, float(r['max_rec_rate'] or 0.0))

            points = _downsample_metric_rows(rows, safe_max_points)

            if effective_start is None and points:
                effective_start = points[0]['ts']
            if effective_end is None and points:
                effective_end = points[-1]['ts']

            return {
                'room_id': int(room_id),
                'session_id': int(session_id) if session_id is not None else None,
                'start_ts': effective_start,
                'end_ts': effective_end,
                'points': points,
                'stats': {
                    'avg_dl_rate': (dl_weighted / total_samples) if total_samples > 0 else 0.0,
                    'peak_dl_rate': peak_dl,
                    'avg_rec_rate': (rec_weighted / total_samples) if total_samples > 0 else 0.0,
                    'peak_rec_rate': peak_rec,
                    'sample_count': total_samples,
                },
            }
        finally:
            conn.close()
