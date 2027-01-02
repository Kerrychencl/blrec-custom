from __future__ import annotations

import sqlite3
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .schema import (
    _downsample_metric_rows,
    _file_row_to_dict,
    _session_row_to_dict,
)
from .streamer_queries import (
    get_streamer_history,
    search_streamer_audience,
)

__all__ = (
    'find_unbackfilled_revenue_sessions',
    'get_session_detail',
    'get_streamer_history',
    'list_sessions',
    'query_metrics',
    'search_streamer_audience',
)


def _build_session_filter_clauses(
    *,
    room_id: Optional[int] = None,
    status: Optional[str] = None,
    days: Optional[float] = None,
    start_ts: Optional[float] = None,
    end_ts: Optional[float] = None,
    q: Optional[str] = None,
    now_ts: Optional[float] = None,
) -> Tuple[List[str], List[Any], List[str], List[Any]]:
    base_clauses: List[str] = []
    base_params: List[Any] = []
    if room_id is not None:
        base_clauses.append('room_id = ?')
        base_params.append(int(room_id))
    if days is not None and days > 0:
        ref_ts = float(now_ts) if now_ts is not None else time.time()
        cutoff = ref_ts - float(days) * 86400.0
        base_clauses.append('started_at >= ?')
        base_params.append(cutoff)
    if start_ts is not None:
        base_clauses.append('started_at >= ?')
        base_params.append(float(start_ts))
    if end_ts is not None:
        base_clauses.append('started_at <= ?')
        base_params.append(float(end_ts))
    cleaned_q = str(q or '').strip()
    if cleaned_q:
        like_pat = f'%{cleaned_q}%'
        base_clauses.append(
            '(title LIKE ? OR user_name LIKE ? OR area_name LIKE ? OR CAST(room_id AS TEXT) LIKE ?)'
        )
        base_params.extend([like_pat, like_pat, like_pat, like_pat])

    item_clauses = list(base_clauses)
    item_params = list(base_params)
    if status and status != 'all':
        item_clauses.append('status = ?')
        item_params.append(str(status))

    return base_clauses, base_params, item_clauses, item_params


def find_unbackfilled_revenue_sessions(
    conn: sqlite3.Connection,
    *,
    room_id: Optional[int] = None,
    status: Optional[str] = None,
    days: Optional[float] = None,
    start_ts: Optional[float] = None,
    end_ts: Optional[float] = None,
    q: Optional[str] = None,
    exclude_ids: Sequence[int] = (),
    max_rows: int = 200,
    now_ts: Optional[float] = None,
) -> List[Dict[str, Any]]:
    safe_max = max(0, min(1000, int(max_rows)))
    if safe_max <= 0:
        return []
    _, _, item_clauses, item_params = _build_session_filter_clauses(
        room_id=room_id,
        status=status,
        days=days,
        start_ts=start_ts,
        end_ts=end_ts,
        q=q,
        now_ts=now_ts,
    )
    clauses = list(item_clauses)
    params = list(item_params)
    clauses.append(
        "(status = 'recording' OR (status = 'danmaku_only' AND ended_at IS NULL) OR ("
        "ended_at IS NOT NULL AND ("
        'total_revenue_yuan IS NULL OR '
        '(guard_count > 0 AND (guard_governor_count + guard_admiral_count + guard_captain_count) = 0) OR '
        '(guard_count > 0 AND guard_months = 0) OR '
        '(guard_governor_count > 0 AND guard_governor_months = 0) OR '
        '(guard_admiral_count > 0 AND guard_admiral_months = 0) OR '
        '(guard_captain_count > 0 AND guard_captain_months = 0) OR '
        '(guard_governor_has_annual = 1 AND guard_governor_annual_count = 0) OR '
        '(guard_admiral_has_annual = 1 AND guard_admiral_annual_count = 0) OR '
        '(guard_captain_has_annual = 1 AND guard_captain_annual_count = 0)'
        ')))'
    )
    unique_exclude = list(dict.fromkeys(int(sid) for sid in exclude_ids))[:500]
    if unique_exclude:
        placeholders = ','.join('?' for _ in unique_exclude)
        clauses.append(f'id NOT IN ({placeholders})')
        params.extend(unique_exclude)

    where_sql = f"WHERE {' AND '.join(clauses)}"
    rows = conn.execute(
        f"""
        SELECT
            id, room_id, status, started_at, ended_at, live_start_time,
            interacting_users, danmu_count,
            sc_count, guard_count,
            guard_governor_count, guard_admiral_count, guard_captain_count,
            guard_months, guard_has_annual,
            guard_governor_months, guard_admiral_months, guard_captain_months,
            guard_governor_has_annual, guard_admiral_has_annual, guard_captain_has_annual,
            guard_governor_annual_count, guard_admiral_annual_count, guard_captain_annual_count,
            gift_count,
            total_revenue_yuan, gift_revenue_yuan, sc_revenue_yuan, guard_revenue_yuan,
            guard_governor_revenue_yuan, guard_admiral_revenue_yuan, guard_captain_revenue_yuan
        FROM recording_sessions
        {where_sql}
        ORDER BY started_at DESC, id DESC
        LIMIT ?
        """,
        [*params, safe_max],
    ).fetchall()
    return [
        {
            'id': int(r['id']),
            'room_id': int(r['room_id']),
            'status': str(r['status'] or ''),
            'started_at': float(r['started_at']) if r['started_at'] is not None else 0.0,
            'ended_at': float(r['ended_at']) if r['ended_at'] is not None else None,
            'live_start_time': (
                float(r['live_start_time']) if r['live_start_time'] is not None else 0.0
            ),
            'interacting_users': (
                int(r['interacting_users']) if r['interacting_users'] is not None else None
            ),
            'danmu_count': int(r['danmu_count'] or 0),
            'sc_count': int(r['sc_count'] or 0),
            'guard_count': int(r['guard_count'] or 0),
            'guard_governor_count': int(r['guard_governor_count'] or 0),
            'guard_admiral_count': int(r['guard_admiral_count'] or 0),
            'guard_captain_count': int(r['guard_captain_count'] or 0),
            'guard_months': int(r['guard_months'] or 0),
            'guard_has_annual': bool(int(r['guard_has_annual'] or 0)),
            'guard_governor_months': int(r['guard_governor_months'] or 0),
            'guard_admiral_months': int(r['guard_admiral_months'] or 0),
            'guard_captain_months': int(r['guard_captain_months'] or 0),
            'guard_governor_has_annual': bool(int(r['guard_governor_has_annual'] or 0)),
            'guard_admiral_has_annual': bool(int(r['guard_admiral_has_annual'] or 0)),
            'guard_captain_has_annual': bool(int(r['guard_captain_has_annual'] or 0)),
            'guard_governor_annual_count': int(r['guard_governor_annual_count'] or 0),
            'guard_admiral_annual_count': int(r['guard_admiral_annual_count'] or 0),
            'guard_captain_annual_count': int(r['guard_captain_annual_count'] or 0),
            'gift_count': int(r['gift_count'] or 0),
            'total_revenue_yuan': (
                round(float(r['total_revenue_yuan']), 2)
                if r['total_revenue_yuan'] is not None
                else None
            ),
            'gift_revenue_yuan': (
                round(float(r['gift_revenue_yuan']), 2)
                if r['gift_revenue_yuan'] is not None
                else None
            ),
            'sc_revenue_yuan': (
                round(float(r['sc_revenue_yuan']), 2)
                if r['sc_revenue_yuan'] is not None
                else None
            ),
            'guard_revenue_yuan': (
                round(float(r['guard_revenue_yuan']), 2)
                if r['guard_revenue_yuan'] is not None
                else None
            ),
            'guard_governor_revenue_yuan': (
                round(float(r['guard_governor_revenue_yuan']), 2)
                if r['guard_governor_revenue_yuan'] is not None
                else None
            ),
            'guard_admiral_revenue_yuan': (
                round(float(r['guard_admiral_revenue_yuan']), 2)
                if r['guard_admiral_revenue_yuan'] is not None
                else None
            ),
            'guard_captain_revenue_yuan': (
                round(float(r['guard_captain_revenue_yuan']), 2)
                if r['guard_captain_revenue_yuan'] is not None
                else None
            ),
        }
        for r in rows
    ]


def list_sessions(
    conn: sqlite3.Connection,
    *,
    room_id: Optional[int] = None,
    status: Optional[str] = None,
    days: Optional[float] = None,
    start_ts: Optional[float] = None,
    end_ts: Optional[float] = None,
    q: Optional[str] = None,
    limit: int = 50,
    offset: int = 0,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    safe_limit = max(1, min(500, int(limit)))
    safe_offset = max(0, int(offset))

    base_clauses, base_params, item_clauses, item_params = _build_session_filter_clauses(
        room_id=room_id,
        status=status,
        days=days,
        start_ts=start_ts,
        end_ts=end_ts,
        q=q,
        now_ts=now_ts,
    )

    base_where = f"WHERE {' AND '.join(base_clauses)}" if base_clauses else ''
    item_where = f"WHERE {' AND '.join(item_clauses)}" if item_clauses else ''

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
            SUM(CASE WHEN status != 'danmaku_only' THEN 1 ELSE 0 END) AS total_sessions,
            SUM(CASE WHEN status = 'interrupted' OR is_interrupted = 1 THEN 1 ELSE 0 END) AS interrupted_count,
            SUM(CASE WHEN status = 'finished' THEN 1 ELSE 0 END) AS finished_count,
            SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) AS cancelled_count,
            SUM(CASE WHEN status = 'recording' THEN 1 ELSE 0 END) AS recording_count,
            SUM(CASE WHEN status = 'danmaku_only' THEN 1 ELSE 0 END) AS danmaku_only_count,
            COALESCE(SUM(CASE WHEN status != 'danmaku_only' THEN total_size ELSE 0 END), 0) AS total_bytes
        FROM recording_sessions
        {base_where}
        """,
        base_params,
    ).fetchone()

    revenue_row = conn.execute(
        f"""
        SELECT
            COALESCE(SUM(CASE WHEN total_revenue_yuan IS NOT NULL THEN total_revenue_yuan ELSE 0 END), 0) AS total_revenue_yuan,
            COALESCE(SUM(CASE WHEN total_revenue_yuan IS NOT NULL THEN COALESCE(gift_revenue_yuan, 0) ELSE 0 END), 0) AS gift_revenue_yuan,
            COALESCE(SUM(CASE WHEN total_revenue_yuan IS NOT NULL THEN COALESCE(sc_revenue_yuan, 0) ELSE 0 END), 0) AS sc_revenue_yuan,
            COALESCE(SUM(CASE WHEN total_revenue_yuan IS NOT NULL THEN COALESCE(guard_revenue_yuan, 0) ELSE 0 END), 0) AS guard_revenue_yuan,
            COALESCE(SUM(guard_governor_count), 0) AS guard_governor_count,
            COALESCE(SUM(guard_admiral_count), 0) AS guard_admiral_count,
            COALESCE(SUM(guard_captain_count), 0) AS guard_captain_count,
            COALESCE(SUM(guard_months), 0) AS guard_months,
            COALESCE(MAX(guard_has_annual), 0) AS guard_has_annual,
            COALESCE(SUM(guard_governor_months), 0) AS guard_governor_months,
            COALESCE(SUM(guard_admiral_months), 0) AS guard_admiral_months,
            COALESCE(SUM(guard_captain_months), 0) AS guard_captain_months,
            COALESCE(MAX(guard_governor_has_annual), 0) AS guard_governor_has_annual,
            COALESCE(MAX(guard_admiral_has_annual), 0) AS guard_admiral_has_annual,
            COALESCE(MAX(guard_captain_has_annual), 0) AS guard_captain_has_annual,
            COALESCE(SUM(guard_governor_annual_count), 0) AS guard_governor_annual_count,
            COALESCE(SUM(guard_admiral_annual_count), 0) AS guard_admiral_annual_count,
            COALESCE(SUM(guard_captain_annual_count), 0) AS guard_captain_annual_count,
            COALESCE(SUM(CASE WHEN total_revenue_yuan IS NOT NULL THEN COALESCE(guard_governor_revenue_yuan, 0) ELSE 0 END), 0) AS guard_governor_revenue_yuan,
            COALESCE(SUM(CASE WHEN total_revenue_yuan IS NOT NULL THEN COALESCE(guard_admiral_revenue_yuan, 0) ELSE 0 END), 0) AS guard_admiral_revenue_yuan,
            COALESCE(SUM(CASE WHEN total_revenue_yuan IS NOT NULL THEN COALESCE(guard_captain_revenue_yuan, 0) ELSE 0 END), 0) AS guard_captain_revenue_yuan,
            SUM(CASE WHEN total_revenue_yuan IS NOT NULL THEN 1 ELSE 0 END) AS revenue_session_count
        FROM recording_sessions
        {item_where}
        """,
        item_params,
    ).fetchone()

    summary = {
        'total_sessions': int(summary_row['total_sessions'] or 0) if summary_row else 0,
        'interrupted_count': int(summary_row['interrupted_count'] or 0) if summary_row else 0,
        'finished_count': int(summary_row['finished_count'] or 0) if summary_row else 0,
        'cancelled_count': int(summary_row['cancelled_count'] or 0) if summary_row else 0,
        'recording_count': int(summary_row['recording_count'] or 0) if summary_row else 0,
        'danmaku_only_count': int(summary_row['danmaku_only_count'] or 0) if summary_row else 0,
        'total_bytes': int(summary_row['total_bytes'] or 0) if summary_row else 0,
        'total_revenue_yuan': (
            round(float(revenue_row['total_revenue_yuan'] or 0.0), 2) if revenue_row else 0.0
        ),
        'gift_revenue_yuan': (
            round(float(revenue_row['gift_revenue_yuan'] or 0.0), 2) if revenue_row else 0.0
        ),
        'sc_revenue_yuan': (
            round(float(revenue_row['sc_revenue_yuan'] or 0.0), 2) if revenue_row else 0.0
        ),
        'guard_revenue_yuan': (
            round(float(revenue_row['guard_revenue_yuan'] or 0.0), 2) if revenue_row else 0.0
        ),
        'guard_governor_count': (
            int(revenue_row['guard_governor_count'] or 0) if revenue_row else 0
        ),
        'guard_admiral_count': (
            int(revenue_row['guard_admiral_count'] or 0) if revenue_row else 0
        ),
        'guard_captain_count': (
            int(revenue_row['guard_captain_count'] or 0) if revenue_row else 0
        ),
        'guard_months': (
            int(revenue_row['guard_months'] or 0) if revenue_row else 0
        ),
        'guard_has_annual': (
            bool(int(revenue_row['guard_has_annual'] or 0)) if revenue_row else False
        ),
        'guard_governor_months': (
            int(revenue_row['guard_governor_months'] or 0) if revenue_row else 0
        ),
        'guard_admiral_months': (
            int(revenue_row['guard_admiral_months'] or 0) if revenue_row else 0
        ),
        'guard_captain_months': (
            int(revenue_row['guard_captain_months'] or 0) if revenue_row else 0
        ),
        'guard_governor_has_annual': (
            bool(int(revenue_row['guard_governor_has_annual'] or 0)) if revenue_row else False
        ),
        'guard_admiral_has_annual': (
            bool(int(revenue_row['guard_admiral_has_annual'] or 0)) if revenue_row else False
        ),
        'guard_captain_has_annual': (
            bool(int(revenue_row['guard_captain_has_annual'] or 0)) if revenue_row else False
        ),
        'guard_governor_annual_count': (
            int(revenue_row['guard_governor_annual_count'] or 0) if revenue_row else 0
        ),
        'guard_admiral_annual_count': (
            int(revenue_row['guard_admiral_annual_count'] or 0) if revenue_row else 0
        ),
        'guard_captain_annual_count': (
            int(revenue_row['guard_captain_annual_count'] or 0) if revenue_row else 0
        ),
        'guard_governor_revenue_yuan': (
            round(float(revenue_row['guard_governor_revenue_yuan'] or 0.0), 2)
            if revenue_row
            else 0.0
        ),
        'guard_admiral_revenue_yuan': (
            round(float(revenue_row['guard_admiral_revenue_yuan'] or 0.0), 2)
            if revenue_row
            else 0.0
        ),
        'guard_captain_revenue_yuan': (
            round(float(revenue_row['guard_captain_revenue_yuan'] or 0.0), 2)
            if revenue_row
            else 0.0
        ),
        'revenue_session_count': (
            int(revenue_row['revenue_session_count'] or 0) if revenue_row else 0
        ),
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


def get_session_detail(
    conn: sqlite3.Connection, session_id: int, *, max_points: int = 240
) -> Optional[Dict[str, Any]]:
    safe_max_points = max(10, min(2000, int(max_points)))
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


def query_metrics(
    conn: sqlite3.Connection,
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
