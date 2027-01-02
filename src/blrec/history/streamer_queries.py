from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from .danmaku_index import (
    archive_session_danmaku_xmls,
    dedup_xml_paths_by_content,
    discover_session_danmaku_xmls,
    search_danmaku_xml_audience,
    summarize_danmaku_xmls,
)
from .schema import _session_row_to_dict

__all__ = (
    'get_streamer_history',
    'search_streamer_audience',
)

_SQL_IN_CHUNK_SIZE = 500


def _calendar_level(duration_sec: float, session_count: int = 1) -> int:
    if session_count <= 0:
        return 0
    if duration_sec < 3600.0:
        return 1
    if duration_sec < 7200.0:
        return 2
    if duration_sec < 14400.0:
        return 3
    return 4


def _session_live_duration_sec(row: sqlite3.Row) -> float:
    """Return full live broadcast duration (started_at -> ended_at/heartbeat),
    always at least the recorded duration_sec. Captures unrecorded tails after
    manual stop / skip-keep-files as well as danmaku_only skipped streams."""
    rec_dur = max(0.0, float(row['duration_sec'] or 0.0))
    started = float(row['started_at'] or 0.0)
    ended_raw = row['ended_at']
    hb_raw = row['last_heartbeat_at']
    end_ts = (
        float(ended_raw)
        if ended_raw is not None
        else (float(hb_raw) if hb_raw is not None else 0.0)
    )
    if started > 0.0 and end_ts > started:
        return max(rec_dur, end_ts - started)
    return rec_dur


def _fetch_files_by_session(
    conn: sqlite3.Connection, session_ids: Sequence[int]
) -> Dict[int, List[sqlite3.Row]]:
    result: Dict[int, List[sqlite3.Row]] = {}
    if not session_ids:
        return result
    unique_ids = list(dict.fromkeys(int(sid) for sid in session_ids))
    for i in range(0, len(unique_ids), _SQL_IN_CHUNK_SIZE):
        chunk = unique_ids[i : i + _SQL_IN_CHUNK_SIZE]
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
            sid = int(row['session_id'])
            result.setdefault(sid, []).append(row)
    return result


@dataclass
class _SessionDanmakuStats:
    interacting_users: Optional[int] = None
    xml_count: int = 0
    danmu_count: int = 0
    sc_count: int = 0
    guard_count: int = 0
    guard_governor_count: int = 0
    guard_admiral_count: int = 0
    guard_captain_count: int = 0
    guard_months: int = 0
    guard_has_annual: bool = False
    guard_governor_months: int = 0
    guard_admiral_months: int = 0
    guard_captain_months: int = 0
    guard_governor_has_annual: bool = False
    guard_admiral_has_annual: bool = False
    guard_captain_has_annual: bool = False
    guard_governor_annual_count: int = 0
    guard_admiral_annual_count: int = 0
    guard_captain_annual_count: int = 0
    gift_count: int = 0
    unique_user_keys: Set[str] = field(default_factory=set)
    total_revenue_yuan: Optional[float] = None
    gift_revenue_yuan: Optional[float] = None
    sc_revenue_yuan: Optional[float] = None
    guard_revenue_yuan: Optional[float] = None
    guard_governor_revenue_yuan: Optional[float] = None
    guard_admiral_revenue_yuan: Optional[float] = None
    guard_captain_revenue_yuan: Optional[float] = None


def _is_ongoing_session_row(row: sqlite3.Row) -> bool:
    status_val = str(row['status'] or '')
    if status_val == 'recording':
        return True
    if status_val == 'danmaku_only':
        try:
            return row['ended_at'] is None
        except (IndexError, KeyError):
            return False
    return False


def _summarize_session_xmls(
    file_rows: Sequence[sqlite3.Row],
    *,
    archive_dir: Optional[str] = None,
    room_id: Optional[int] = None,
    session_id: Optional[int] = None,
    allow_archive: bool = True,
    include_live_temp: bool = False,
    live_start_time: Optional[float] = None,
    started_at: Optional[float] = None,
) -> _SessionDanmakuStats:
    xml_paths = discover_session_danmaku_xmls(
        file_rows,
        archive_dir=archive_dir,
        room_id=room_id,
        session_id=session_id,
        include_live_temp=include_live_temp,
        live_start_time=live_start_time,
        started_at=started_at,
    )
    xml_count = len(xml_paths)
    if xml_count == 0:
        return _SessionDanmakuStats()

    if allow_archive and archive_dir and room_id is not None and session_id is not None:
        raw_xmls = [p for p in xml_paths if p.lower().endswith('.xml')]
        if raw_xmls:
            archive_session_danmaku_xmls(
                raw_xmls,
                archive_dir=archive_dir,
                room_id=room_id,
                session_id=session_id,
            )

    agg, readable_count = summarize_danmaku_xmls(xml_paths)
    if agg is None or readable_count == 0:
        return _SessionDanmakuStats(xml_count=xml_count)
    return _SessionDanmakuStats(
        interacting_users=len(agg.unique_user_keys),
        xml_count=xml_count,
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
        unique_user_keys=set(agg.unique_user_keys),
        total_revenue_yuan=agg.total_revenue_yuan,
        gift_revenue_yuan=agg.gift_revenue_yuan,
        sc_revenue_yuan=agg.sc_revenue_yuan,
        guard_revenue_yuan=agg.guard_revenue_yuan,
        guard_governor_revenue_yuan=agg.guard_governor_revenue_yuan,
        guard_admiral_revenue_yuan=agg.guard_admiral_revenue_yuan,
        guard_captain_revenue_yuan=agg.guard_captain_revenue_yuan,
    )


def _stored_int_or_none(row: sqlite3.Row, col: str) -> Optional[int]:
    try:
        val = row[col]
        return int(val) if val is not None else None
    except (IndexError, KeyError, TypeError, ValueError):
        return None


def _stored_float_or_none(row: sqlite3.Row, col: str) -> Optional[float]:
    try:
        val = row[col]
        return round(float(val), 2) if val is not None else None
    except (IndexError, KeyError, TypeError, ValueError):
        return None


def _stored_int(row: sqlite3.Row, col: str) -> int:
    val = _stored_int_or_none(row, col)
    return max(0, val) if val is not None else 0


def _row_matches_query(row: sqlite3.Row, query_lower: str) -> bool:
    title = str(row['title'] or '')
    if query_lower in title.lower():
        return True
    raw_hist = row['title_history'] if 'title_history' in row.keys() else None
    if raw_hist:
        try:
            items = json.loads(raw_hist) if isinstance(raw_hist, str) else raw_hist
        except (TypeError, ValueError):
            items = None
        if isinstance(items, list):
            for entry in items:
                if isinstance(entry, dict):
                    hist_title = str(entry.get('title') or '')
                elif isinstance(entry, str):
                    hist_title = entry
                else:
                    continue
                if hist_title and query_lower in hist_title.lower():
                    return True
    return False


def get_streamer_history(
    conn: sqlite3.Connection,
    room_id: int,
    *,
    days: Optional[int] = None,
    limit: int = 100,
    offset: int = 0,
    include_danmaku_stats: bool = True,
    live_meta: Optional[Mapping[str, Any]] = None,
    backfill_out: Optional[List[Dict[str, Any]]] = None,
    archive_dir: Optional[str] = None,
    status: Optional[str] = None,
    q: Optional[str] = None,
) -> Dict[str, Any]:
    safe_room_id = int(room_id)
    safe_limit = max(1, min(500, int(limit)))
    safe_offset = max(0, int(offset))
    now_ts = time.time()

    all_rows = conn.execute(
        """
        SELECT * FROM recording_sessions
        WHERE room_id = ?
        ORDER BY started_at DESC, id DESC
        """,
        (safe_room_id,),
    ).fetchall()

    # Resolve streamer profile metadata: live task takes precedence, else latest session in DB.
    meta = live_meta or {}
    user_name = str(meta.get('user_name') or '')
    uid = int(meta.get('uid') or 0)
    face = str(meta.get('face') or '')
    area_name = str(meta.get('area_name') or '')
    parent_area_name = str(meta.get('parent_area_name') or '')
    live_status = int(meta.get('live_status') or 0)

    if not user_name:
        for r in all_rows:
            candidate = str(r['user_name'] or '')
            if candidate:
                user_name = candidate
                break
    if not area_name:
        for r in all_rows:
            candidate = str(r['area_name'] or '')
            if candidate:
                area_name = candidate
                break

    cutoff: Optional[float] = None
    if days is not None and days > 0:
        cutoff = now_ts - float(days) * 86400.0
        filtered_rows = [r for r in all_rows if float(r['started_at']) >= cutoff]
    else:
        filtered_rows = list(all_rows)

    try:
        if cutoff is not None:
            offline_rows = conn.execute(
                """
                SELECT id, event_ts, kind, uid, sender_name, title,
                       guard_level, guard_months, count, revenue_yuan, user_name
                FROM offline_revenue_events
                WHERE room_id = ? AND event_ts >= ?
                ORDER BY event_ts DESC, id DESC
                """,
                (safe_room_id, cutoff),
            ).fetchall()
        else:
            offline_rows = conn.execute(
                """
                SELECT id, event_ts, kind, uid, sender_name, title,
                       guard_level, guard_months, count, revenue_yuan, user_name
                FROM offline_revenue_events
                WHERE room_id = ?
                ORDER BY event_ts DESC, id DESC
                """,
                (safe_room_id,),
            ).fetchall()
    except sqlite3.OperationalError:
        offline_rows = []

    if not user_name:
        for r in offline_rows:
            candidate = str(r['user_name'] or '')
            if candidate:
                user_name = candidate
                break

    # Local timezone past-365-days calendar window: [today - 364 days, today]
    today_local = datetime.fromtimestamp(now_ts).date()
    cal_start_day = today_local - timedelta(days=364)

    calendar_rows: List[Tuple[sqlite3.Row, str]] = []
    for r in all_rows:
        session_day = datetime.fromtimestamp(float(r['started_at'])).date()
        if cal_start_day <= session_day <= today_local:
            calendar_rows.append((r, session_day.isoformat()))

    # Collect session IDs whose XML files we need to inspect
    session_xml_stats: Dict[int, _SessionDanmakuStats] = {}
    if include_danmaku_stats:
        needed_ids = [int(r['id']) for r in filtered_rows]
        needed_ids.extend(int(r['id']) for r, _ in calendar_rows)
        files_by_session = _fetch_files_by_session(conn, needed_ids)
        row_by_sid = {int(r['id']): r for r in all_rows}
        for sid in dict.fromkeys(needed_ids):
            row = row_by_sid.get(sid)
            is_ongoing = _is_ongoing_session_row(row) if row is not None else False
            live_start_val = (
                row['live_start_time']
                if row is not None and 'live_start_time' in row.keys()
                else None
            )
            started_val = (
                row['started_at']
                if row is not None and 'started_at' in row.keys()
                else None
            )
            session_xml_stats[sid] = _summarize_session_xmls(
                files_by_session.get(sid, ()),
                archive_dir=archive_dir,
                room_id=safe_room_id,
                session_id=sid,
                allow_archive=(not is_ongoing),
                include_live_temp=is_ongoing,
                live_start_time=live_start_val,
                started_at=started_val,
            )

    backfilled_sids: Set[int] = set()

    def _resolve_session_danmaku(row: sqlite3.Row) -> _SessionDanmakuStats:
        stored_interacting = _stored_int_or_none(row, 'interacting_users')
        stored_dm = _stored_int(row, 'danmu_count')
        stored_sc = _stored_int(row, 'sc_count')
        stored_guard = _stored_int(row, 'guard_count')
        stored_guard_gov = _stored_int(row, 'guard_governor_count')
        stored_guard_adm = _stored_int(row, 'guard_admiral_count')
        stored_guard_cap = _stored_int(row, 'guard_captain_count')
        stored_guard_months = _stored_int(row, 'guard_months')
        stored_guard_has_annual = bool(_stored_int(row, 'guard_has_annual'))
        stored_guard_gov_months = _stored_int(row, 'guard_governor_months')
        stored_guard_adm_months = _stored_int(row, 'guard_admiral_months')
        stored_guard_cap_months = _stored_int(row, 'guard_captain_months')
        stored_guard_gov_annual = bool(_stored_int(row, 'guard_governor_has_annual'))
        stored_guard_adm_annual = bool(_stored_int(row, 'guard_admiral_has_annual'))
        stored_guard_cap_annual = bool(_stored_int(row, 'guard_captain_has_annual'))
        stored_guard_gov_annual_cnt = _stored_int(row, 'guard_governor_annual_count')
        stored_guard_adm_annual_cnt = _stored_int(row, 'guard_admiral_annual_count')
        stored_guard_cap_annual_cnt = _stored_int(row, 'guard_captain_annual_count')
        stored_gift = _stored_int(row, 'gift_count')
        stored_total_rev = _stored_float_or_none(row, 'total_revenue_yuan')
        stored_gift_rev = _stored_float_or_none(row, 'gift_revenue_yuan')
        stored_sc_rev = _stored_float_or_none(row, 'sc_revenue_yuan')
        stored_guard_rev = _stored_float_or_none(row, 'guard_revenue_yuan')
        stored_guard_gov_rev = _stored_float_or_none(row, 'guard_governor_revenue_yuan')
        stored_guard_adm_rev = _stored_float_or_none(row, 'guard_admiral_revenue_yuan')
        stored_guard_cap_rev = _stored_float_or_none(row, 'guard_captain_revenue_yuan')
        if not include_danmaku_stats:
            return _SessionDanmakuStats(
                interacting_users=stored_interacting,
                xml_count=0,
                danmu_count=stored_dm,
                sc_count=stored_sc,
                guard_count=stored_guard,
                guard_governor_count=stored_guard_gov,
                guard_admiral_count=stored_guard_adm,
                guard_captain_count=stored_guard_cap,
                guard_months=stored_guard_months,
                guard_has_annual=stored_guard_has_annual,
                guard_governor_months=stored_guard_gov_months,
                guard_admiral_months=stored_guard_adm_months,
                guard_captain_months=stored_guard_cap_months,
                guard_governor_has_annual=stored_guard_gov_annual,
                guard_admiral_has_annual=stored_guard_adm_annual,
                guard_captain_has_annual=stored_guard_cap_annual,
                guard_governor_annual_count=stored_guard_gov_annual_cnt,
                guard_admiral_annual_count=stored_guard_adm_annual_cnt,
                guard_captain_annual_count=stored_guard_cap_annual_cnt,
                gift_count=stored_gift,
                unique_user_keys=set(),
                total_revenue_yuan=stored_total_rev,
                gift_revenue_yuan=stored_gift_rev,
                sc_revenue_yuan=stored_sc_rev,
                guard_revenue_yuan=stored_guard_rev,
                guard_governor_revenue_yuan=stored_guard_gov_rev,
                guard_admiral_revenue_yuan=stored_guard_adm_rev,
                guard_captain_revenue_yuan=stored_guard_cap_rev,
            )
        sid = int(row['id'])
        xml_stats = session_xml_stats.get(sid) or _SessionDanmakuStats()
        if xml_stats.interacting_users is not None:
            is_recording = _is_ongoing_session_row(row)
            eff_dm = max(xml_stats.danmu_count, stored_dm)
            eff_sc = max(xml_stats.sc_count, stored_sc)
            eff_guard = max(xml_stats.guard_count, stored_guard)
            eff_guard_gov = max(xml_stats.guard_governor_count, stored_guard_gov)
            eff_guard_adm = max(xml_stats.guard_admiral_count, stored_guard_adm)
            eff_guard_cap = max(xml_stats.guard_captain_count, stored_guard_cap)
            eff_guard_months = max(xml_stats.guard_months, stored_guard_months)
            eff_guard_has_annual = bool(
                xml_stats.guard_has_annual or stored_guard_has_annual
            )
            eff_guard_gov_months = max(xml_stats.guard_governor_months, stored_guard_gov_months)
            eff_guard_adm_months = max(xml_stats.guard_admiral_months, stored_guard_adm_months)
            eff_guard_cap_months = max(xml_stats.guard_captain_months, stored_guard_cap_months)
            eff_guard_gov_annual = bool(
                xml_stats.guard_governor_has_annual or stored_guard_gov_annual
            )
            eff_guard_adm_annual = bool(
                xml_stats.guard_admiral_has_annual or stored_guard_adm_annual
            )
            eff_guard_cap_annual = bool(
                xml_stats.guard_captain_has_annual or stored_guard_cap_annual
            )
            eff_guard_gov_annual_cnt = max(
                xml_stats.guard_governor_annual_count, stored_guard_gov_annual_cnt
            )
            eff_guard_adm_annual_cnt = max(
                xml_stats.guard_admiral_annual_count, stored_guard_adm_annual_cnt
            )
            eff_guard_cap_annual_cnt = max(
                xml_stats.guard_captain_annual_count, stored_guard_cap_annual_cnt
            )
            eff_gift = max(xml_stats.gift_count, stored_gift)
            xml_looks_truncated = (
                xml_stats.danmu_count < stored_dm
                or xml_stats.sc_count < stored_sc
                or xml_stats.guard_count < stored_guard
                or xml_stats.gift_count < stored_gift
            )
            if (
                xml_looks_truncated
                and stored_total_rev is not None
                and xml_stats.total_revenue_yuan is not None
                and xml_stats.total_revenue_yuan < stored_total_rev
            ):
                eff_total_rev = stored_total_rev
                eff_gift_rev = stored_gift_rev
                eff_sc_rev = stored_sc_rev
                eff_guard_rev = stored_guard_rev
                eff_guard_gov_rev = stored_guard_gov_rev
                eff_guard_adm_rev = stored_guard_adm_rev
                eff_guard_cap_rev = stored_guard_cap_rev
            else:
                eff_total_rev = xml_stats.total_revenue_yuan
                eff_gift_rev = xml_stats.gift_revenue_yuan
                eff_sc_rev = xml_stats.sc_revenue_yuan
                eff_guard_rev = xml_stats.guard_revenue_yuan
                eff_guard_gov_rev = xml_stats.guard_governor_revenue_yuan
                eff_guard_adm_rev = xml_stats.guard_admiral_revenue_yuan
                eff_guard_cap_rev = xml_stats.guard_captain_revenue_yuan
            if (
                not is_recording
                and backfill_out is not None
                and sid not in backfilled_sids
                and (
                    stored_interacting is None
                    or stored_total_rev is None
                    or stored_interacting != xml_stats.interacting_users
                    or eff_dm > stored_dm
                    or eff_sc > stored_sc
                    or eff_guard > stored_guard
                    or eff_guard_gov > stored_guard_gov
                    or eff_guard_adm > stored_guard_adm
                    or eff_guard_cap > stored_guard_cap
                    or eff_guard_months > stored_guard_months
                    or eff_guard_has_annual != stored_guard_has_annual
                    or eff_guard_gov_months > stored_guard_gov_months
                    or eff_guard_adm_months > stored_guard_adm_months
                    or eff_guard_cap_months > stored_guard_cap_months
                    or eff_guard_gov_annual != stored_guard_gov_annual
                    or eff_guard_adm_annual != stored_guard_adm_annual
                    or eff_guard_cap_annual != stored_guard_cap_annual
                    or eff_guard_gov_annual_cnt > stored_guard_gov_annual_cnt
                    or eff_guard_adm_annual_cnt > stored_guard_adm_annual_cnt
                    or eff_guard_cap_annual_cnt > stored_guard_cap_annual_cnt
                    or eff_gift > stored_gift
                    or (eff_total_rev is not None and stored_total_rev != eff_total_rev)
                    or (
                        eff_guard_gov_rev is not None
                        and stored_guard_gov_rev != eff_guard_gov_rev
                    )
                    or (
                        eff_guard_adm_rev is not None
                        and stored_guard_adm_rev != eff_guard_adm_rev
                    )
                    or (
                        eff_guard_cap_rev is not None
                        and stored_guard_cap_rev != eff_guard_cap_rev
                    )
                )
            ):
                backfilled_sids.add(sid)
                backfill_out.append(
                    {
                        'session_id': sid,
                        'interacting_users': xml_stats.interacting_users,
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
                        'total_revenue_yuan': eff_total_rev,
                        'gift_revenue_yuan': eff_gift_rev,
                        'sc_revenue_yuan': eff_sc_rev,
                        'guard_revenue_yuan': eff_guard_rev,
                        'guard_governor_revenue_yuan': eff_guard_gov_rev,
                        'guard_admiral_revenue_yuan': eff_guard_adm_rev,
                        'guard_captain_revenue_yuan': eff_guard_cap_rev,
                    }
                )
            return _SessionDanmakuStats(
                interacting_users=xml_stats.interacting_users,
                xml_count=xml_stats.xml_count,
                danmu_count=eff_dm,
                sc_count=eff_sc,
                guard_count=eff_guard,
                guard_governor_count=eff_guard_gov,
                guard_admiral_count=eff_guard_adm,
                guard_captain_count=eff_guard_cap,
                guard_months=eff_guard_months,
                guard_has_annual=eff_guard_has_annual,
                guard_governor_months=eff_guard_gov_months,
                guard_admiral_months=eff_guard_adm_months,
                guard_captain_months=eff_guard_cap_months,
                guard_governor_has_annual=eff_guard_gov_annual,
                guard_admiral_has_annual=eff_guard_adm_annual,
                guard_captain_has_annual=eff_guard_cap_annual,
                guard_governor_annual_count=eff_guard_gov_annual_cnt,
                guard_admiral_annual_count=eff_guard_adm_annual_cnt,
                guard_captain_annual_count=eff_guard_cap_annual_cnt,
                gift_count=eff_gift,
                unique_user_keys=xml_stats.unique_user_keys,
                total_revenue_yuan=eff_total_rev,
                gift_revenue_yuan=eff_gift_rev,
                sc_revenue_yuan=eff_sc_rev,
                guard_revenue_yuan=eff_guard_rev,
                guard_governor_revenue_yuan=eff_guard_gov_rev,
                guard_admiral_revenue_yuan=eff_guard_adm_rev,
                guard_captain_revenue_yuan=eff_guard_cap_rev,
            )
        return _SessionDanmakuStats(
            interacting_users=stored_interacting,
            xml_count=xml_stats.xml_count,
            danmu_count=stored_dm,
            sc_count=stored_sc,
            guard_count=stored_guard,
            guard_governor_count=stored_guard_gov,
            guard_admiral_count=stored_guard_adm,
            guard_captain_count=stored_guard_cap,
            guard_months=stored_guard_months,
            guard_has_annual=stored_guard_has_annual,
            guard_governor_months=stored_guard_gov_months,
            guard_admiral_months=stored_guard_adm_months,
            guard_captain_months=stored_guard_cap_months,
            guard_governor_has_annual=stored_guard_gov_annual,
            guard_admiral_has_annual=stored_guard_adm_annual,
            guard_captain_has_annual=stored_guard_cap_annual,
            guard_governor_annual_count=stored_guard_gov_annual_cnt,
            guard_admiral_annual_count=stored_guard_adm_annual_cnt,
            guard_captain_annual_count=stored_guard_cap_annual_cnt,
            gift_count=stored_gift,
            unique_user_keys=set(),
            total_revenue_yuan=stored_total_rev,
            gift_revenue_yuan=stored_gift_rev,
            sc_revenue_yuan=stored_sc_rev,
            guard_revenue_yuan=stored_guard_rev,
            guard_governor_revenue_yuan=stored_guard_gov_rev,
            guard_admiral_revenue_yuan=stored_guard_adm_rev,
            guard_captain_revenue_yuan=stored_guard_cap_rev,
        )

    # Build filtered summary
    total_filtered = len(filtered_rows)
    total_sessions = 0
    finished_count = 0
    interrupted_count = 0
    cancelled_count = 0
    recording_count = 0
    danmaku_only_count = 0
    total_duration_sec = 0.0
    total_live_duration_sec = 0.0
    total_bytes = 0
    total_danmu = 0
    sessions_with_danmaku_xml = 0
    sessions_with_interacting = 0
    interacting_users_sum = 0
    sessions_with_revenue = 0
    total_revenue_sum = 0.0
    gift_revenue_sum = 0.0
    sc_revenue_sum = 0.0
    guard_revenue_sum = 0.0
    guard_count_sum = 0
    guard_governor_count_sum = 0
    guard_admiral_count_sum = 0
    guard_captain_count_sum = 0
    guard_months_sum = 0
    guard_has_annual_any = False
    guard_governor_months_sum = 0
    guard_admiral_months_sum = 0
    guard_captain_months_sum = 0
    guard_governor_has_annual_any = False
    guard_admiral_has_annual_any = False
    guard_captain_has_annual_any = False
    guard_governor_annual_count_sum = 0
    guard_admiral_annual_count_sum = 0
    guard_captain_annual_count_sum = 0
    guard_governor_revenue_sum = 0.0
    guard_admiral_revenue_sum = 0.0
    guard_captain_revenue_sum = 0.0
    all_unique_users: Set[str] = set()

    for r in filtered_rows:
        st = str(r['status'] or 'recording')
        is_interrupted = bool(r['is_interrupted'])
        total_live_duration_sec += _session_live_duration_sec(r)
        if st == 'danmaku_only':
            danmaku_only_count += 1
        else:
            total_sessions += 1
            if st == 'interrupted' or is_interrupted:
                interrupted_count += 1
            if st == 'finished':
                finished_count += 1
            elif st == 'cancelled':
                cancelled_count += 1
            elif st == 'recording':
                recording_count += 1
            total_duration_sec += max(0.0, float(r['duration_sec'] or 0.0))
            total_bytes += max(0, int(r['total_size'] or 0))

        dm_stats = _resolve_session_danmaku(r)
        total_danmu += dm_stats.danmu_count
        guard_count_sum += dm_stats.guard_count
        guard_governor_count_sum += dm_stats.guard_governor_count
        guard_admiral_count_sum += dm_stats.guard_admiral_count
        guard_captain_count_sum += dm_stats.guard_captain_count
        guard_months_sum += dm_stats.guard_months
        if dm_stats.guard_has_annual:
            guard_has_annual_any = True
        guard_governor_months_sum += dm_stats.guard_governor_months
        guard_admiral_months_sum += dm_stats.guard_admiral_months
        guard_captain_months_sum += dm_stats.guard_captain_months
        if dm_stats.guard_governor_has_annual:
            guard_governor_has_annual_any = True
        if dm_stats.guard_admiral_has_annual:
            guard_admiral_has_annual_any = True
        if dm_stats.guard_captain_has_annual:
            guard_captain_has_annual_any = True
        guard_governor_annual_count_sum += dm_stats.guard_governor_annual_count
        guard_admiral_annual_count_sum += dm_stats.guard_admiral_annual_count
        guard_captain_annual_count_sum += dm_stats.guard_captain_annual_count
        if dm_stats.xml_count > 0 and dm_stats.interacting_users is not None:
            sessions_with_danmaku_xml += 1
        if dm_stats.interacting_users is not None:
            sessions_with_interacting += 1
            interacting_users_sum += dm_stats.interacting_users
            all_unique_users.update(dm_stats.unique_user_keys)
        if dm_stats.total_revenue_yuan is not None:
            sessions_with_revenue += 1
            total_revenue_sum += dm_stats.total_revenue_yuan
            gift_revenue_sum += float(dm_stats.gift_revenue_yuan or 0.0)
            sc_revenue_sum += float(dm_stats.sc_revenue_yuan or 0.0)
            guard_revenue_sum += float(dm_stats.guard_revenue_yuan or 0.0)
            guard_governor_revenue_sum += float(dm_stats.guard_governor_revenue_yuan or 0.0)
            guard_admiral_revenue_sum += float(dm_stats.guard_admiral_revenue_yuan or 0.0)
            guard_captain_revenue_sum += float(dm_stats.guard_captain_revenue_yuan or 0.0)

    offline_event_count = len(offline_rows)
    offline_revenue_sum = 0.0
    offline_guard_count = 0
    offline_guard_revenue_sum = 0.0
    offline_sc_revenue_sum = 0.0
    offline_gift_revenue_sum = 0.0

    for r in offline_rows:
        rev = max(0.0, float(r['revenue_yuan'] or 0.0))
        kind = str(r['kind'] or '')
        offline_revenue_sum += rev
        total_revenue_sum += rev
        if kind == 'guard':
            offline_guard_count += 1
            offline_guard_revenue_sum += rev
            guard_revenue_sum += rev
            glvl = int(r['guard_level'] or 0)
            gmonths = max(1, int(r['guard_months'] or 1))
            guard_count_sum += 1
            guard_months_sum += gmonths
            if gmonths >= 12:
                guard_has_annual_any = True
            if glvl == 1:
                guard_governor_count_sum += 1
                guard_governor_months_sum += gmonths
                guard_governor_revenue_sum += rev
                if gmonths >= 12:
                    guard_governor_has_annual_any = True
                    guard_governor_annual_count_sum += 1
            elif glvl == 2:
                guard_admiral_count_sum += 1
                guard_admiral_months_sum += gmonths
                guard_admiral_revenue_sum += rev
                if gmonths >= 12:
                    guard_admiral_has_annual_any = True
                    guard_admiral_annual_count_sum += 1
            elif glvl == 3:
                guard_captain_count_sum += 1
                guard_captain_months_sum += gmonths
                guard_captain_revenue_sum += rev
                if gmonths >= 12:
                    guard_captain_has_annual_any = True
                    guard_captain_annual_count_sum += 1
        elif kind == 'sc':
            offline_sc_revenue_sum += rev
            sc_revenue_sum += rev
        elif kind == 'gift':
            offline_gift_revenue_sum += rev
            gift_revenue_sum += rev

    offline_revenue_events = [
        {
            'id': int(r['id']),
            'event_ts': float(r['event_ts']),
            'kind': str(r['kind'] or ''),
            'uid': int(r['uid'] or 0),
            'sender_name': str(r['sender_name'] or ''),
            'title': str(r['title'] or ''),
            'guard_level': int(r['guard_level'] or 0),
            'guard_months': int(r['guard_months'] or 0),
            'count': int(r['count'] or 1),
            'revenue_yuan': round(float(r['revenue_yuan'] or 0.0), 2),
        }
        for r in offline_rows[:200]
    ]

    if sessions_with_interacting > 0:
        avg_interacting_users: Optional[int] = int(
            round(interacting_users_sum / sessions_with_interacting)
        )
        total_unique_interacting_users: Optional[int] = (
            len(all_unique_users) if all_unique_users else None
        )
    else:
        avg_interacting_users = None
        total_unique_interacting_users = None
    total_revenue_yuan_summary = round(total_revenue_sum, 2)
    gift_revenue_yuan_summary = round(gift_revenue_sum, 2)
    sc_revenue_yuan_summary = round(sc_revenue_sum, 2)
    guard_revenue_yuan_summary = round(guard_revenue_sum, 2)
    guard_governor_revenue_yuan_summary = round(guard_governor_revenue_sum, 2)
    guard_admiral_revenue_yuan_summary = round(guard_admiral_revenue_sum, 2)
    guard_captain_revenue_yuan_summary = round(guard_captain_revenue_sum, 2)

    # Build 365-day calendar
    cal_buckets: Dict[str, Dict[str, Any]] = {}
    for r, date_str in calendar_rows:
        is_danmaku_only = str(r['status'] or '') == 'danmaku_only'
        bucket = cal_buckets.get(date_str)
        if bucket is None:
            bucket = {
                'date': date_str,
                'session_count': 0,
                'duration_sec': 0.0,
                'live_duration_sec': 0.0,
                'danmu_count': 0,
                'danmaku_only_count': 0,
                'danmaku_only_duration_sec': 0.0,
            }
            cal_buckets[date_str] = bucket
        row_dur = max(0.0, float(r['duration_sec'] or 0.0))
        row_live_dur = _session_live_duration_sec(r)
        bucket['live_duration_sec'] += row_live_dur
        if is_danmaku_only:
            bucket['danmaku_only_count'] += 1
            bucket['danmaku_only_duration_sec'] += row_dur
        else:
            bucket['session_count'] += 1
            bucket['duration_sec'] += row_dur
        dm_stats = _resolve_session_danmaku(r)
        bucket['danmu_count'] += dm_stats.danmu_count

    calendar: List[Dict[str, Any]] = []
    for date_str in sorted(cal_buckets.keys()):
        b = cal_buckets[date_str]
        dur = round(float(b['duration_sec']), 3)
        live_dur = round(float(b['live_duration_sec']), 3)
        cnt = int(b['session_count'])
        skip_dur = round(float(b['danmaku_only_duration_sec']), 3)
        calendar.append(
            {
                'date': date_str,
                'session_count': cnt,
                'duration_sec': dur,
                'live_duration_sec': live_dur,
                'danmu_count': int(b['danmu_count']),
                'danmaku_only_count': int(b['danmaku_only_count']),
                'danmaku_only_duration_sec': skip_dur,
                'level': _calendar_level(dur, cnt),
            }
        )

    # Filter session list by optional status and query (does not affect summary or calendar)
    list_rows = list(filtered_rows)
    status_filter = (status or '').strip()
    if status_filter and status_filter != 'all':
        if status_filter == 'interrupted':
            list_rows = [
                r
                for r in list_rows
                if str(r['status'] or '') == 'interrupted' or bool(r['is_interrupted'])
            ]
        else:
            list_rows = [r for r in list_rows if str(r['status'] or '') == status_filter]
    query_filter = (q or '').strip().lower()
    if query_filter:
        list_rows = [r for r in list_rows if _row_matches_query(r, query_filter)]

    # Paginated sessions payload
    page_rows = list_rows[safe_offset : safe_offset + safe_limit]
    sessions: List[Dict[str, Any]] = []
    for r in page_rows:
        item = _session_row_to_dict(r)
        dm_stats = _resolve_session_danmaku(r)
        item['interacting_users'] = dm_stats.interacting_users
        item['danmaku_xml_count'] = dm_stats.xml_count
        item['danmu_count'] = dm_stats.danmu_count
        item['sc_count'] = dm_stats.sc_count
        item['guard_count'] = dm_stats.guard_count
        item['guard_governor_count'] = dm_stats.guard_governor_count
        item['guard_admiral_count'] = dm_stats.guard_admiral_count
        item['guard_captain_count'] = dm_stats.guard_captain_count
        item['guard_months'] = dm_stats.guard_months
        item['guard_has_annual'] = dm_stats.guard_has_annual
        item['guard_governor_months'] = dm_stats.guard_governor_months
        item['guard_admiral_months'] = dm_stats.guard_admiral_months
        item['guard_captain_months'] = dm_stats.guard_captain_months
        item['guard_governor_has_annual'] = dm_stats.guard_governor_has_annual
        item['guard_admiral_has_annual'] = dm_stats.guard_admiral_has_annual
        item['guard_captain_has_annual'] = dm_stats.guard_captain_has_annual
        item['guard_governor_annual_count'] = dm_stats.guard_governor_annual_count
        item['guard_admiral_annual_count'] = dm_stats.guard_admiral_annual_count
        item['guard_captain_annual_count'] = dm_stats.guard_captain_annual_count
        item['gift_count'] = dm_stats.gift_count
        item['total_revenue_yuan'] = dm_stats.total_revenue_yuan
        item['gift_revenue_yuan'] = dm_stats.gift_revenue_yuan
        item['sc_revenue_yuan'] = dm_stats.sc_revenue_yuan
        item['guard_revenue_yuan'] = dm_stats.guard_revenue_yuan
        item['guard_governor_revenue_yuan'] = dm_stats.guard_governor_revenue_yuan
        item['guard_admiral_revenue_yuan'] = dm_stats.guard_admiral_revenue_yuan
        item['guard_captain_revenue_yuan'] = dm_stats.guard_captain_revenue_yuan
        sessions.append(item)

    return {
        'room_id': safe_room_id,
        'user_name': user_name,
        'uid': uid,
        'face': face,
        'area_name': area_name,
        'parent_area_name': parent_area_name,
        'live_status': live_status,
        'summary': {
            'total_sessions': total_sessions,
            'finished_count': finished_count,
            'interrupted_count': interrupted_count,
            'cancelled_count': cancelled_count,
            'recording_count': recording_count,
            'danmaku_only_count': danmaku_only_count,
            'total_duration_sec': round(total_duration_sec, 3),
            'total_live_duration_sec': round(total_live_duration_sec, 3),
            'total_bytes': total_bytes,
            'total_danmu': total_danmu,
            'total_revenue_yuan': total_revenue_yuan_summary,
            'gift_revenue_yuan': gift_revenue_yuan_summary,
            'sc_revenue_yuan': sc_revenue_yuan_summary,
            'guard_revenue_yuan': guard_revenue_yuan_summary,
            'guard_count': guard_count_sum,
            'guard_governor_count': guard_governor_count_sum,
            'guard_admiral_count': guard_admiral_count_sum,
            'guard_captain_count': guard_captain_count_sum,
            'guard_months': guard_months_sum,
            'guard_has_annual': guard_has_annual_any,
            'guard_governor_months': guard_governor_months_sum,
            'guard_admiral_months': guard_admiral_months_sum,
            'guard_captain_months': guard_captain_months_sum,
            'guard_governor_has_annual': guard_governor_has_annual_any,
            'guard_admiral_has_annual': guard_admiral_has_annual_any,
            'guard_captain_has_annual': guard_captain_has_annual_any,
            'guard_governor_annual_count': guard_governor_annual_count_sum,
            'guard_admiral_annual_count': guard_admiral_annual_count_sum,
            'guard_captain_annual_count': guard_captain_annual_count_sum,
            'guard_governor_revenue_yuan': guard_governor_revenue_yuan_summary,
            'guard_admiral_revenue_yuan': guard_admiral_revenue_yuan_summary,
            'guard_captain_revenue_yuan': guard_captain_revenue_yuan_summary,
            'offline_revenue_yuan': round(offline_revenue_sum, 2),
            'offline_event_count': offline_event_count,
            'offline_guard_count': offline_guard_count,
            'offline_guard_revenue_yuan': round(offline_guard_revenue_sum, 2),
            'offline_sc_revenue_yuan': round(offline_sc_revenue_sum, 2),
            'offline_gift_revenue_yuan': round(offline_gift_revenue_sum, 2),
            'revenue_session_count': sessions_with_revenue,
            'avg_interacting_users': avg_interacting_users,
            'total_unique_interacting_users': total_unique_interacting_users,
            'sessions_with_danmaku_xml': sessions_with_danmaku_xml,
            'active_days_365': sum(1 for c in calendar if c['session_count'] > 0),
            'live_days_365': sum(
                1 for c in calendar if c['session_count'] > 0 or c['danmaku_only_count'] > 0
            ),
        },
        'offline_revenue_events': offline_revenue_events,
        'calendar': calendar,
        'sessions': sessions,
        'total': len(list_rows),
        'limit': safe_limit,
        'offset': safe_offset,
    }


def search_streamer_audience(
    conn: sqlite3.Connection,
    room_id: int,
    *,
    query: str,
    limit_per_session: int = 20,
    max_sessions: int = 100,
    archive_dir: Optional[str] = None,
) -> Dict[str, Any]:
    safe_room_id = int(room_id)
    cleaned_query = str(query or '').strip()
    safe_limit_per_session = max(1, min(100, int(limit_per_session)))
    safe_max_sessions = max(1, min(500, int(max_sessions)))

    if not cleaned_query:
        return {
            'room_id': safe_room_id,
            'query': cleaned_query,
            'matched_users': [],
            'total_messages': 0,
            'matched_session_count': 0,
            'scanned_session_count': 0,
            'sessions': [],
        }

    session_rows = conn.execute(
        """
        SELECT id, title, started_at, ended_at, duration_sec, status, live_start_time
        FROM recording_sessions
        WHERE room_id = ?
        ORDER BY started_at DESC, id DESC
        LIMIT ?
        """,
        (safe_room_id, safe_max_sessions),
    ).fetchall()

    scanned_session_count = len(session_rows)
    session_ids = [int(r['id']) for r in session_rows]
    files_by_session = _fetch_files_by_session(conn, session_ids)

    users_acc: Dict[str, Dict[str, Any]] = {}
    matched_sessions: List[Dict[str, Any]] = []
    total_messages = 0

    for row in session_rows:
        sid = int(row['id'])
        is_ongoing = _is_ongoing_session_row(row)
        xml_paths = discover_session_danmaku_xmls(
            files_by_session.get(sid, ()),
            archive_dir=archive_dir,
            room_id=safe_room_id,
            session_id=sid,
            include_live_temp=is_ongoing,
            live_start_time=row['live_start_time'] if 'live_start_time' in row.keys() else None,
            started_at=row['started_at'] if 'started_at' in row.keys() else None,
        )
        if not xml_paths:
            continue
        if archive_dir and not is_ongoing:
            raw_xmls = [p for p in xml_paths if p.lower().endswith('.xml')]
            if raw_xmls:
                archive_session_danmaku_xmls(
                    raw_xmls,
                    archive_dir=archive_dir,
                    room_id=safe_room_id,
                    session_id=sid,
                )

        session_matches = []
        for xml_path in dedup_xml_paths_by_content(xml_paths):
            session_matches.extend(search_danmaku_xml_audience(xml_path, cleaned_query))

        if not session_matches:
            continue

        seen_in_session: Set[str] = set()
        for m in session_matches:
            entry = users_acc.get(m.user_key)
            if entry is None:
                entry = {
                    'uid': m.uid,
                    'user': m.user,
                    'total_messages': 0,
                    'session_count': 0,
                }
                users_acc[m.user_key] = entry
            entry['total_messages'] += 1
            if m.uid and not entry['uid']:
                entry['uid'] = m.uid
            if m.user and not entry['user']:
                entry['user'] = m.user
            seen_in_session.add(m.user_key)

        for ukey in seen_in_session:
            users_acc[ukey]['session_count'] += 1

        session_matches.sort(key=lambda m: m.time_sec)
        msg_count = len(session_matches)
        total_messages += msg_count

        matched_sessions.append(
            {
                'session_id': sid,
                'title': str(row['title'] or ''),
                'started_at': float(row['started_at']),
                'ended_at': float(row['ended_at']) if row['ended_at'] is not None else None,
                'duration_sec': float(row['duration_sec'] or 0.0),
                'message_count': msg_count,
                'messages': [
                    {
                        'kind': m.kind,
                        'time_sec': round(m.time_sec, 3),
                        'uid': m.uid,
                        'user': m.user,
                        'text': m.text,
                        'extra': m.extra,
                    }
                    for m in session_matches[:safe_limit_per_session]
                ],
            }
        )

    try:
        offline_all = conn.execute(
            """
            SELECT id, event_ts, kind, uid, sender_name, title,
                   guard_level, guard_months, count, revenue_yuan
            FROM offline_revenue_events
            WHERE room_id = ?
            ORDER BY event_ts DESC, id DESC
            """,
            (safe_room_id,),
        ).fetchall()
    except sqlite3.OperationalError:
        offline_all = []

    q_lower = cleaned_query.lower()
    offline_matches = [
        r
        for r in offline_all
        if q_lower in str(r['uid'] or '').lower()
        or q_lower in str(r['sender_name'] or '').lower()
    ]
    if offline_matches:
        seen_offline: Set[str] = set()
        for r in offline_matches:
            uid_int = int(r['uid'] or 0)
            uid_str = str(uid_int) if uid_int > 0 else ''
            uname_str = str(r['sender_name'] or '').strip()
            ukey = f'uid:{uid_str}' if uid_str else f'name:{uname_str.lower()}'
            entry = users_acc.get(ukey)
            if entry is None:
                entry = {
                    'uid': uid_str,
                    'user': uname_str,
                    'total_messages': 0,
                    'session_count': 0,
                }
                users_acc[ukey] = entry
            entry['total_messages'] += 1
            if uid_str and not entry['uid']:
                entry['uid'] = uid_str
            if uname_str and not entry['user']:
                entry['user'] = uname_str
            seen_offline.add(ukey)
        for ukey in seen_offline:
            users_acc[ukey]['session_count'] += 1

        def _format_offline_extra(row: sqlite3.Row) -> str:
            rev = round(float(row['revenue_yuan'] or 0.0), 2)
            rev_text = f'¥{rev:.2f}'.rstrip('0').rstrip('.')
            kind_str = str(row['kind'] or '')
            if kind_str == 'guard':
                parts: List[str] = []
                lvl = int(row['guard_level'] or 0)
                if lvl > 0:
                    parts.append(f'Lv.{lvl}')
                if rev > 0:
                    parts.append(rev_text)
                return ' · '.join(parts)
            if kind_str == 'gift':
                cnt = max(1, int(row['count'] or 1))
                if cnt > 1:
                    return f'×{cnt} · {rev_text}'
            return rev_text if rev > 0 else ''

        total_messages += len(offline_matches)
        matched_sessions.append(
            {
                'session_id': 0,
                'title': '未開播離線流水',
                'status': 'offline_revenue',
                'started_at': max(float(r['event_ts']) for r in offline_matches),
                'ended_at': None,
                'duration_sec': 0.0,
                'message_count': len(offline_matches),
                'messages': [
                    {
                        'kind': str(r['kind'] or ''),
                        'time_sec': round(float(r['event_ts']), 3),
                        'uid': str(int(r['uid'] or 0)) if int(r['uid'] or 0) > 0 else '',
                        'user': str(r['sender_name'] or ''),
                        'text': str(r['title'] or ''),
                        'extra': _format_offline_extra(r),
                    }
                    for r in offline_matches[:safe_limit_per_session]
                ],
            }
        )

    matched_sessions.sort(key=lambda s: s['started_at'], reverse=True)
    matched_users = sorted(
        users_acc.values(),
        key=lambda u: (-u['total_messages'], -u['session_count'], u['user'].lower(), u['uid']),
    )[:50]

    return {
        'room_id': safe_room_id,
        'query': cleaned_query,
        'matched_users': matched_users,
        'total_messages': total_messages,
        'matched_session_count': len(matched_sessions),
        'scanned_session_count': scanned_session_count,
        'sessions': matched_sessions,
    }
