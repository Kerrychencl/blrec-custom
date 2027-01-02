from __future__ import annotations

import os
import sqlite3
import time
from contextlib import suppress
from typing import Dict, List, Tuple

__all__ = (
    'backup_corrupt_db',
    'cleanup_empty_ghost_files_on_conn',
    'compact_and_prune_on_conn',
    'recover_on_conn',
)


def backup_corrupt_db(db_path: str) -> None:
    stamp = int(time.time())
    backup_path = f'{db_path}.corrupt.{stamp}'
    with suppress(OSError):
        if os.path.exists(db_path):
            os.replace(db_path, backup_path)
    for suffix in ('-wal', '-shm'):
        sidecar = db_path + suffix
        with suppress(OSError):
            if os.path.exists(sidecar):
                os.remove(sidecar)


def recover_on_conn(conn: sqlite3.Connection, reason: str) -> int:
    cur = conn.execute(
        """
        UPDATE recording_sessions
        SET
            status = 'interrupted',
            is_interrupted = 1,
            ended_at = COALESCE(last_heartbeat_at, started_at),
            duration_sec = CASE WHEN was_resumed_from_skip = 1 OR duration_sec > 0 THEN duration_sec ELSE MAX(0, COALESCE(last_heartbeat_at, started_at) - started_at) END,
            interrupted_reason = ?
        WHERE status = 'recording'
        """,
        (reason,),
    )
    conn.execute(
        """
        UPDATE recording_sessions
        SET
            ended_at = COALESCE(last_heartbeat_at, started_at),
            duration_sec = MAX(0, COALESCE(last_heartbeat_at, started_at) - started_at)
        WHERE status = 'danmaku_only' AND ended_at IS NULL
        """
    )
    return int(cur.rowcount or 0)


def cleanup_empty_ghost_files_on_conn(
    conn: sqlite3.Connection, *, max_ghost_size: int = 8192
) -> Tuple[int, Dict[int, int]]:
    rows = conn.execute(
        """
        SELECT id, session_id, source_path, result_path, file_size
        FROM recording_session_files
        WHERE LOWER(source_path) LIKE '%.m4s' AND file_size <= ?
        """,
        (int(max_ghost_size),),
    ).fetchall()

    delete_ids: List[Tuple[int]] = []
    affected_sessions: Dict[int, int] = {}
    for row in rows:
        src = str(row['source_path'] or '').strip()
        res = str(row['result_path'] or '').strip()
        src_exists = bool(src) and os.path.exists(src)
        res_exists = bool(res) and os.path.exists(res)
        if not src_exists and not res_exists:
            delete_ids.append((int(row['id']),))
            sid = int(row['session_id'])
            affected_sessions[sid] = affected_sessions.get(sid, 0) + max(
                0, int(row['file_size'] or 0)
            )

    if delete_ids:
        conn.executemany(
            'DELETE FROM recording_session_files WHERE id = ?',
            delete_ids,
        )
    return len(delete_ids), affected_sessions


def compact_and_prune_on_conn(
    conn: sqlite3.Connection,
    now: float,
    *,
    raw_retention_hours: float,
    minute_retention_days: float,
    retention_days: float,
) -> Dict[str, int]:
    # Align downsampling cutoffs down to whole bucket boundaries so a single
    # 60s or 300s bucket is never split across two consecutive compaction runs.
    raw_cutoff = float((int(now - raw_retention_hours * 3600.0) // 60) * 60)
    minute_cutoff = float((int(now - minute_retention_days * 86400.0) // 300) * 300)
    retention_cutoff = now - retention_days * 86400.0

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
