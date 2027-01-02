from __future__ import annotations

import json
import math
import os
import sqlite3
from typing import Any, Dict, Final, List, Optional, Sequence, Tuple

from loguru import logger

__all__ = (
    '_COMPACTION_INTERVAL_SEC',
    '_DEFAULT_FLUSH_WINDOW_SEC',
    '_DEFAULT_MAX_BATCH_OPS',
    '_DEFAULT_MINUTE_RETENTION_DAYS',
    '_DEFAULT_RAW_RETENTION_HOURS',
    '_DEFAULT_RETENTION_DAYS',
    '_MAX_ERROR_CHARS',
    '_SCHEMA_SQL',
    '_downsample_metric_rows',
    '_file_row_to_dict',
    '_parse_float_env',
    '_parse_title_history',
    '_session_row_to_dict',
    '_summarize_postprocess_files',
    '_truncate_text',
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
    peak_rec_rate REAL NOT NULL DEFAULT 0,
    reconnect_count INTEGER NOT NULL DEFAULT 0,
    stall_restart_count INTEGER NOT NULL DEFAULT 0,
    lost_segments INTEGER NOT NULL DEFAULT 0,
    lost_duration_sec REAL NOT NULL DEFAULT 0,
    title_history TEXT NOT NULL DEFAULT '[]',
    quality_number INTEGER NOT NULL DEFAULT 0,
    is_transcoded INTEGER NOT NULL DEFAULT 0,
    stream_format TEXT NOT NULL DEFAULT '',
    interacting_users INTEGER,
    danmu_count INTEGER NOT NULL DEFAULT 0,
    sc_count INTEGER NOT NULL DEFAULT 0,
    guard_count INTEGER NOT NULL DEFAULT 0,
    guard_governor_count INTEGER NOT NULL DEFAULT 0,
    guard_admiral_count INTEGER NOT NULL DEFAULT 0,
    guard_captain_count INTEGER NOT NULL DEFAULT 0,
    guard_months INTEGER NOT NULL DEFAULT 0,
    guard_has_annual INTEGER NOT NULL DEFAULT 0,
    guard_governor_months INTEGER NOT NULL DEFAULT 0,
    guard_admiral_months INTEGER NOT NULL DEFAULT 0,
    guard_captain_months INTEGER NOT NULL DEFAULT 0,
    guard_governor_has_annual INTEGER NOT NULL DEFAULT 0,
    guard_admiral_has_annual INTEGER NOT NULL DEFAULT 0,
    guard_captain_has_annual INTEGER NOT NULL DEFAULT 0,
    guard_governor_annual_count INTEGER NOT NULL DEFAULT 0,
    guard_admiral_annual_count INTEGER NOT NULL DEFAULT 0,
    guard_captain_annual_count INTEGER NOT NULL DEFAULT 0,
    gift_count INTEGER NOT NULL DEFAULT 0,
    total_revenue_yuan REAL,
    gift_revenue_yuan REAL,
    sc_revenue_yuan REAL,
    guard_revenue_yuan REAL,
    guard_governor_revenue_yuan REAL,
    guard_admiral_revenue_yuan REAL,
    guard_captain_revenue_yuan REAL,
    live_start_time REAL NOT NULL DEFAULT 0,
    was_resumed_from_skip INTEGER NOT NULL DEFAULT 0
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

CREATE TABLE IF NOT EXISTS offline_revenue_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    room_id INTEGER NOT NULL,
    user_name TEXT NOT NULL DEFAULT '',
    event_ts REAL NOT NULL,
    kind TEXT NOT NULL,
    uid INTEGER NOT NULL DEFAULT 0,
    sender_name TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    guard_level INTEGER NOT NULL DEFAULT 0,
    guard_months INTEGER NOT NULL DEFAULT 0,
    count INTEGER NOT NULL DEFAULT 1,
    revenue_yuan REAL NOT NULL DEFAULT 0,
    source_cmd TEXT NOT NULL DEFAULT '',
    dedup_key TEXT NOT NULL UNIQUE
);
CREATE INDEX IF NOT EXISTS idx_offline_rev_room_ts
    ON offline_revenue_events (room_id, event_ts DESC);

CREATE TABLE IF NOT EXISTS room_skip_states (
    room_id INTEGER PRIMARY KEY,
    live_start_time REAL NOT NULL,
    auto_resume_on_title_change INTEGER NOT NULL DEFAULT 1,
    skipped_title TEXT NOT NULL DEFAULT '',
    delete_files INTEGER NOT NULL DEFAULT 1,
    updated_at REAL NOT NULL
);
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


def _summarize_session_health(
    *,
    status: str,
    is_interrupted: bool,
    file_count: int,
    reconnect_count: int,
    stall_restart_count: int,
    lost_segments: int,
    lost_duration_sec: float,
    postprocess_status: str,
) -> Tuple[str, str]:
    anomalies: List[str] = []
    severity = 'healthy'

    if is_interrupted or status == 'interrupted':
        anomalies.append('異常中斷')
        severity = 'error'
    if postprocess_status in ('failed', 'partial_failed'):
        anomalies.append('轉檔失敗')
        severity = 'error'
    if stall_restart_count > 0:
        anomalies.append(f'假死重啟 {stall_restart_count} 次')
        if severity != 'error':
            severity = 'warning'
    if reconnect_count > 0:
        anomalies.append(f'斷線重連 {reconnect_count} 次')
        if severity != 'error':
            severity = 'warning'
    if lost_segments > 0 or lost_duration_sec >= 0.1:
        if lost_segments > 0 and lost_duration_sec >= 0.1:
            anomalies.append(f'漏片 {lost_segments} 個（約 {lost_duration_sec:.1f} 秒）')
        elif lost_segments > 0:
            anomalies.append(f'漏片 {lost_segments} 個')
        else:
            anomalies.append(f'遺失約 {lost_duration_sec:.1f} 秒')
        if severity != 'error':
            severity = 'warning'
    if file_count > 1:
        anomalies.append(f'分段 {file_count} 支')
        if severity != 'error':
            severity = 'warning'

    return severity, '｜'.join(anomalies)


def _row_col(row: sqlite3.Row, name: str, default: Any = 0) -> Any:
    try:
        val = row[name]
        return default if val is None else val
    except (IndexError, KeyError):
        return default


def _parse_title_history(raw: Any) -> List[Dict[str, Any]]:
    if not raw:
        return []
    try:
        parsed = json.loads(str(raw))
    except Exception:
        return []
    if not isinstance(parsed, list):
        return []
    out: List[Dict[str, Any]] = []
    for item in parsed:
        if not isinstance(item, dict):
            continue
        title = str(item.get('title') or '').strip()
        if not title:
            continue
        try:
            ts = float(item.get('ts') or 0.0)
        except (TypeError, ValueError):
            ts = 0.0
        out.append({'ts': ts, 'title': title})
    return out


def _session_row_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
    status = str(row['status'] or 'recording')
    is_interrupted = bool(row['is_interrupted'])
    postprocess_status = str(row['postprocess_status'] or 'none')
    file_count = int(row['file_count'] or 0)
    reconnect_count = max(0, int(_row_col(row, 'reconnect_count', 0)))
    stall_restart_count = max(0, int(_row_col(row, 'stall_restart_count', 0)))
    lost_segments = max(0, int(_row_col(row, 'lost_segments', 0)))
    lost_duration_sec = round(max(0.0, float(_row_col(row, 'lost_duration_sec', 0.0))), 3)
    quality_number_raw = max(0, int(_row_col(row, 'quality_number', 0) or 0))
    is_transcoded = bool(_row_col(row, 'is_transcoded', 0))
    stream_format = str(_row_col(row, 'stream_format', '') or '')
    interacting_raw = _row_col(row, 'interacting_users', None)
    interacting_users = int(interacting_raw) if interacting_raw is not None else None
    danmu_count = max(0, int(_row_col(row, 'danmu_count', 0) or 0))
    sc_count = max(0, int(_row_col(row, 'sc_count', 0) or 0))
    guard_count = max(0, int(_row_col(row, 'guard_count', 0) or 0))
    guard_governor_count = max(0, int(_row_col(row, 'guard_governor_count', 0) or 0))
    guard_admiral_count = max(0, int(_row_col(row, 'guard_admiral_count', 0) or 0))
    guard_captain_count = max(0, int(_row_col(row, 'guard_captain_count', 0) or 0))
    guard_months = max(0, int(_row_col(row, 'guard_months', 0) or 0))
    guard_has_annual = bool(int(_row_col(row, 'guard_has_annual', 0) or 0))
    guard_governor_months = max(0, int(_row_col(row, 'guard_governor_months', 0) or 0))
    guard_admiral_months = max(0, int(_row_col(row, 'guard_admiral_months', 0) or 0))
    guard_captain_months = max(0, int(_row_col(row, 'guard_captain_months', 0) or 0))
    guard_governor_annual_count = max(0, int(_row_col(row, 'guard_governor_annual_count', 0) or 0))
    guard_admiral_annual_count = max(0, int(_row_col(row, 'guard_admiral_annual_count', 0) or 0))
    guard_captain_annual_count = max(0, int(_row_col(row, 'guard_captain_annual_count', 0) or 0))
    guard_governor_has_annual = (
        bool(int(_row_col(row, 'guard_governor_has_annual', 0) or 0))
        or guard_governor_annual_count > 0
    )
    guard_admiral_has_annual = (
        bool(int(_row_col(row, 'guard_admiral_has_annual', 0) or 0))
        or guard_admiral_annual_count > 0
    )
    guard_captain_has_annual = (
        bool(int(_row_col(row, 'guard_captain_has_annual', 0) or 0))
        or guard_captain_annual_count > 0
    )
    guard_has_annual = (
        guard_has_annual
        or guard_governor_has_annual
        or guard_admiral_has_annual
        or guard_captain_has_annual
    )
    gift_count = max(0, int(_row_col(row, 'gift_count', 0) or 0))

    def _opt_rev(col: str) -> Optional[float]:
        raw = _row_col(row, col, None)
        if raw is None:
            return None
        try:
            return round(float(raw), 2)
        except (TypeError, ValueError):
            return None

    total_revenue_yuan = _opt_rev('total_revenue_yuan')
    gift_revenue_yuan = _opt_rev('gift_revenue_yuan')
    sc_revenue_yuan = _opt_rev('sc_revenue_yuan')
    guard_revenue_yuan = _opt_rev('guard_revenue_yuan')
    guard_governor_revenue_yuan = _opt_rev('guard_governor_revenue_yuan')
    guard_admiral_revenue_yuan = _opt_rev('guard_admiral_revenue_yuan')
    guard_captain_revenue_yuan = _opt_rev('guard_captain_revenue_yuan')
    live_start_raw = float(_row_col(row, 'live_start_time', 0.0) or 0.0)
    was_resumed_from_skip = bool(int(_row_col(row, 'was_resumed_from_skip', 0) or 0))
    health_status, health_summary = _summarize_session_health(
        status=status,
        is_interrupted=is_interrupted,
        file_count=file_count,
        reconnect_count=reconnect_count,
        stall_restart_count=stall_restart_count,
        lost_segments=lost_segments,
        lost_duration_sec=lost_duration_sec,
        postprocess_status=postprocess_status,
    )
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
        'status': status,
        'is_interrupted': is_interrupted,
        'interrupted_reason': str(row['interrupted_reason'] or ''),
        'postprocess_status': postprocess_status,
        'postprocess_summary': str(row['postprocess_summary'] or ''),
        'file_count': file_count,
        'avg_dl_rate': float(row['avg_dl_rate'] or 0.0),
        'avg_rec_rate': float(row['avg_rec_rate'] or 0.0),
        'peak_dl_rate': float(row['peak_dl_rate'] or 0.0),
        'peak_rec_rate': float(row['peak_rec_rate'] or 0.0),
        'reconnect_count': reconnect_count,
        'stall_restart_count': stall_restart_count,
        'lost_segments': lost_segments,
        'lost_duration_sec': lost_duration_sec,
        'health_status': health_status,
        'health_summary': health_summary,
        'title_history': _parse_title_history(_row_col(row, 'title_history', '[]')),
        'quality_number': (quality_number_raw if quality_number_raw else None),
        'is_transcoded': is_transcoded,
        'stream_format': stream_format,
        'interacting_users': interacting_users,
        'danmu_count': danmu_count,
        'sc_count': sc_count,
        'guard_count': guard_count,
        'guard_governor_count': guard_governor_count,
        'guard_admiral_count': guard_admiral_count,
        'guard_captain_count': guard_captain_count,
        'guard_months': guard_months,
        'guard_has_annual': guard_has_annual,
        'guard_governor_months': guard_governor_months,
        'guard_admiral_months': guard_admiral_months,
        'guard_captain_months': guard_captain_months,
        'guard_governor_has_annual': guard_governor_has_annual,
        'guard_admiral_has_annual': guard_admiral_has_annual,
        'guard_captain_has_annual': guard_captain_has_annual,
        'guard_governor_annual_count': guard_governor_annual_count,
        'guard_admiral_annual_count': guard_admiral_annual_count,
        'guard_captain_annual_count': guard_captain_annual_count,
        'gift_count': gift_count,
        'total_revenue_yuan': total_revenue_yuan,
        'gift_revenue_yuan': gift_revenue_yuan,
        'sc_revenue_yuan': sc_revenue_yuan,
        'guard_revenue_yuan': guard_revenue_yuan,
        'guard_governor_revenue_yuan': guard_governor_revenue_yuan,
        'guard_admiral_revenue_yuan': guard_admiral_revenue_yuan,
        'guard_captain_revenue_yuan': guard_captain_revenue_yuan,
        'live_start_time': (live_start_raw if live_start_raw > 0.0 else None),
        'was_resumed_from_skip': was_resumed_from_skip,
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
