from __future__ import annotations

import sqlite3
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Mapping, Optional, Sequence, Set, Tuple

from .danmaku_index import (
    archive_session_danmaku_xmls,
    discover_session_danmaku_xmls,
    search_danmaku_xml_audience,
    summarize_danmaku_xml,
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


def _summarize_session_xmls(
    file_rows: Sequence[sqlite3.Row],
    *,
    archive_dir: Optional[str] = None,
    room_id: Optional[int] = None,
    session_id: Optional[int] = None,
    allow_archive: bool = True,
) -> Tuple[
    Optional[int],
    int,
    int,
    int,
    int,
    int,
    Set[str],
    Optional[float],
    Optional[float],
    Optional[float],
    Optional[float],
]:
    """Return (interacting_users, xml_count, danmu_count, sc_count, guard_count, gift_count, unique_user_keys, total_rev, gift_rev, sc_rev, guard_rev)."""
    xml_paths = discover_session_danmaku_xmls(
        file_rows,
        archive_dir=archive_dir,
        room_id=room_id,
        session_id=session_id,
    )
    xml_count = len(xml_paths)
    if xml_count == 0:
        return None, 0, 0, 0, 0, 0, set(), None, None, None, None

    if allow_archive and archive_dir and room_id is not None and session_id is not None:
        raw_xmls = [p for p in xml_paths if p.lower().endswith('.xml')]
        if raw_xmls:
            archive_session_danmaku_xmls(
                raw_xmls,
                archive_dir=archive_dir,
                room_id=room_id,
                session_id=session_id,
            )

    readable_count = 0
    danmu_count = 0
    sc_count = 0
    guard_count = 0
    gift_count = 0
    gift_rev = 0.0
    sc_rev = 0.0
    guard_rev = 0.0
    user_keys: Set[str] = set()
    for xml_path in xml_paths:
        summary = summarize_danmaku_xml(xml_path)
        if summary is None:
            continue
        readable_count += 1
        danmu_count += summary.danmu_count
        sc_count += summary.sc_count
        guard_count += summary.guard_count
        gift_count += summary.gift_count
        gift_rev += summary.gift_revenue_yuan
        sc_rev += summary.sc_revenue_yuan
        guard_rev += summary.guard_revenue_yuan
        user_keys.update(summary.unique_user_keys)

    if readable_count == 0:
        return None, xml_count, 0, 0, 0, 0, set(), None, None, None, None
    gift_rev_r = round(gift_rev, 2)
    sc_rev_r = round(sc_rev, 2)
    guard_rev_r = round(guard_rev, 2)
    total_rev_r = round(gift_rev_r + sc_rev_r + guard_rev_r, 2)
    return (
        len(user_keys),
        xml_count,
        danmu_count,
        sc_count,
        guard_count,
        gift_count,
        user_keys,
        total_rev_r,
        gift_rev_r,
        sc_rev_r,
        guard_rev_r,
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

    if days is not None and days > 0:
        cutoff = now_ts - float(days) * 86400.0
        filtered_rows = [r for r in all_rows if float(r['started_at']) >= cutoff]
    else:
        filtered_rows = list(all_rows)

    # Local timezone past-365-days calendar window: [today - 364 days, today]
    today_local = datetime.fromtimestamp(now_ts).date()
    cal_start_day = today_local - timedelta(days=364)

    calendar_rows: List[Tuple[sqlite3.Row, str]] = []
    for r in all_rows:
        session_day = datetime.fromtimestamp(float(r['started_at'])).date()
        if cal_start_day <= session_day <= today_local:
            calendar_rows.append((r, session_day.isoformat()))

    # Collect session IDs whose XML files we need to inspect
    session_xml_stats: Dict[
        int,
        Tuple[
            Optional[int],
            int,
            int,
            int,
            int,
            int,
            Set[str],
            Optional[float],
            Optional[float],
            Optional[float],
            Optional[float],
        ],
    ] = {}
    if include_danmaku_stats:
        needed_ids = [int(r['id']) for r in filtered_rows]
        needed_ids.extend(int(r['id']) for r, _ in calendar_rows)
        files_by_session = _fetch_files_by_session(conn, needed_ids)
        status_by_sid = {int(r['id']): str(r['status'] or '') for r in all_rows}
        for sid in dict.fromkeys(needed_ids):
            session_xml_stats[sid] = _summarize_session_xmls(
                files_by_session.get(sid, ()),
                archive_dir=archive_dir,
                room_id=safe_room_id,
                session_id=sid,
                allow_archive=(status_by_sid.get(sid, '') != 'recording'),
            )

    backfilled_sids: Set[int] = set()

    def _resolve_session_danmaku(
        row: sqlite3.Row,
    ) -> Tuple[
        Optional[int],
        int,
        int,
        int,
        int,
        int,
        Set[str],
        Optional[float],
        Optional[float],
        Optional[float],
        Optional[float],
    ]:
        stored_interacting = _stored_int_or_none(row, 'interacting_users')
        stored_dm = _stored_int(row, 'danmu_count')
        stored_sc = _stored_int(row, 'sc_count')
        stored_guard = _stored_int(row, 'guard_count')
        stored_gift = _stored_int(row, 'gift_count')
        stored_total_rev = _stored_float_or_none(row, 'total_revenue_yuan')
        stored_gift_rev = _stored_float_or_none(row, 'gift_revenue_yuan')
        stored_sc_rev = _stored_float_or_none(row, 'sc_revenue_yuan')
        stored_guard_rev = _stored_float_or_none(row, 'guard_revenue_yuan')
        if not include_danmaku_stats:
            return (
                stored_interacting,
                0,
                stored_dm,
                stored_sc,
                stored_guard,
                stored_gift,
                set(),
                stored_total_rev,
                stored_gift_rev,
                stored_sc_rev,
                stored_guard_rev,
            )
        sid = int(row['id'])
        (
            xml_int,
            xml_cnt,
            xml_dm,
            xml_sc,
            xml_guard,
            xml_gift,
            ukeys,
            xml_total_rev,
            xml_gift_rev,
            xml_sc_rev,
            xml_guard_rev,
        ) = session_xml_stats.get(
            sid, (None, 0, 0, 0, 0, 0, set(), None, None, None, None)
        )
        if xml_int is not None:
            is_recording = str(row['status'] or '') == 'recording'
            eff_dm = max(xml_dm, stored_dm)
            eff_sc = max(xml_sc, stored_sc)
            eff_guard = max(xml_guard, stored_guard)
            eff_gift = max(xml_gift, stored_gift)
            xml_looks_truncated = (
                xml_dm < stored_dm
                or xml_sc < stored_sc
                or xml_guard < stored_guard
                or xml_gift < stored_gift
            )
            if (
                xml_looks_truncated
                and stored_total_rev is not None
                and xml_total_rev is not None
                and xml_total_rev < stored_total_rev
            ):
                eff_total_rev = stored_total_rev
                eff_gift_rev = stored_gift_rev
                eff_sc_rev = stored_sc_rev
                eff_guard_rev = stored_guard_rev
            else:
                eff_total_rev = xml_total_rev
                eff_gift_rev = xml_gift_rev
                eff_sc_rev = xml_sc_rev
                eff_guard_rev = xml_guard_rev
            if (
                not is_recording
                and backfill_out is not None
                and sid not in backfilled_sids
                and (
                    stored_interacting is None
                    or stored_total_rev is None
                    or stored_interacting != xml_int
                    or eff_dm > stored_dm
                    or eff_sc > stored_sc
                    or eff_guard > stored_guard
                    or eff_gift > stored_gift
                    or (eff_total_rev is not None and stored_total_rev != eff_total_rev)
                )
            ):
                backfilled_sids.add(sid)
                backfill_out.append(
                    {
                        'session_id': sid,
                        'interacting_users': xml_int,
                        'danmu_count': eff_dm,
                        'sc_count': eff_sc,
                        'guard_count': eff_guard,
                        'gift_count': eff_gift,
                        'total_revenue_yuan': eff_total_rev,
                        'gift_revenue_yuan': eff_gift_rev,
                        'sc_revenue_yuan': eff_sc_rev,
                        'guard_revenue_yuan': eff_guard_rev,
                    }
                )
            return (
                xml_int,
                xml_cnt,
                eff_dm,
                eff_sc,
                eff_guard,
                eff_gift,
                ukeys,
                eff_total_rev,
                eff_gift_rev,
                eff_sc_rev,
                eff_guard_rev,
            )
        return (
            stored_interacting,
            xml_cnt,
            stored_dm,
            stored_sc,
            stored_guard,
            stored_gift,
            set(),
            stored_total_rev,
            stored_gift_rev,
            stored_sc_rev,
            stored_guard_rev,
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
    all_unique_users: Set[str] = set()

    for r in filtered_rows:
        st = str(r['status'] or 'recording')
        is_interrupted = bool(r['is_interrupted'])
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

        (
            interacting,
            xml_cnt,
            dm_cnt,
            _sc,
            _guard,
            _gift,
            ukeys,
            total_rev,
            gift_rev,
            sc_rev,
            guard_rev,
        ) = _resolve_session_danmaku(r)
        total_danmu += dm_cnt
        if xml_cnt > 0 and interacting is not None:
            sessions_with_danmaku_xml += 1
        if interacting is not None:
            sessions_with_interacting += 1
            interacting_users_sum += interacting
            all_unique_users.update(ukeys)
        if total_rev is not None:
            sessions_with_revenue += 1
            total_revenue_sum += total_rev
            gift_revenue_sum += float(gift_rev or 0.0)
            sc_revenue_sum += float(sc_rev or 0.0)
            guard_revenue_sum += float(guard_rev or 0.0)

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
                'danmu_count': 0,
                'danmaku_only_count': 0,
                'danmaku_only_duration_sec': 0.0,
            }
            cal_buckets[date_str] = bucket
        row_dur = max(0.0, float(r['duration_sec'] or 0.0))
        if is_danmaku_only:
            bucket['danmaku_only_count'] += 1
            bucket['danmaku_only_duration_sec'] += row_dur
        else:
            bucket['session_count'] += 1
            bucket['duration_sec'] += row_dur
        (
            _int_u,
            _xml_cnt,
            dm_cnt,
            _sc,
            _guard,
            _gift,
            _ukeys,
            _t_rev,
            _g_rev,
            _s_rev,
            _gd_rev,
        ) = _resolve_session_danmaku(r)
        bucket['danmu_count'] += dm_cnt

    calendar: List[Dict[str, Any]] = []
    for date_str in sorted(cal_buckets.keys()):
        b = cal_buckets[date_str]
        dur = round(float(b['duration_sec']), 3)
        cnt = int(b['session_count'])
        skip_dur = round(float(b['danmaku_only_duration_sec']), 3)
        calendar.append(
            {
                'date': date_str,
                'session_count': cnt,
                'duration_sec': dur,
                'danmu_count': int(b['danmu_count']),
                'danmaku_only_count': int(b['danmaku_only_count']),
                'danmaku_only_duration_sec': skip_dur,
                'level': _calendar_level(dur, cnt),
            }
        )

    # Paginated sessions payload
    page_rows = filtered_rows[safe_offset : safe_offset + safe_limit]
    sessions: List[Dict[str, Any]] = []
    for r in page_rows:
        item = _session_row_to_dict(r)
        (
            interacting,
            xml_cnt,
            dm_cnt,
            sc_cnt,
            guard_cnt,
            gift_cnt,
            _ukeys,
            total_rev,
            gift_rev,
            sc_rev,
            guard_rev,
        ) = _resolve_session_danmaku(r)
        item['interacting_users'] = interacting
        item['danmaku_xml_count'] = xml_cnt
        item['danmu_count'] = dm_cnt
        item['sc_count'] = sc_cnt
        item['guard_count'] = guard_cnt
        item['gift_count'] = gift_cnt
        item['total_revenue_yuan'] = total_rev
        item['gift_revenue_yuan'] = gift_rev
        item['sc_revenue_yuan'] = sc_rev
        item['guard_revenue_yuan'] = guard_rev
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
            'total_bytes': total_bytes,
            'total_danmu': total_danmu,
            'total_revenue_yuan': total_revenue_yuan_summary,
            'gift_revenue_yuan': gift_revenue_yuan_summary,
            'sc_revenue_yuan': sc_revenue_yuan_summary,
            'guard_revenue_yuan': guard_revenue_yuan_summary,
            'revenue_session_count': sessions_with_revenue,
            'avg_interacting_users': avg_interacting_users,
            'total_unique_interacting_users': total_unique_interacting_users,
            'sessions_with_danmaku_xml': sessions_with_danmaku_xml,
            'active_days_365': sum(1 for c in calendar if c['session_count'] > 0),
        },
        'calendar': calendar,
        'sessions': sessions,
        'total': total_filtered,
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
        SELECT id, title, started_at, ended_at, duration_sec, status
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
        xml_paths = discover_session_danmaku_xmls(
            files_by_session.get(sid, ()),
            archive_dir=archive_dir,
            room_id=safe_room_id,
            session_id=sid,
        )
        if not xml_paths:
            continue
        if archive_dir and str(row['status'] or '') != 'recording':
            raw_xmls = [p for p in xml_paths if p.lower().endswith('.xml')]
            if raw_xmls:
                archive_session_danmaku_xmls(
                    raw_xmls,
                    archive_dir=archive_dir,
                    room_id=safe_room_id,
                    session_id=sid,
                )

        session_matches = []
        for xml_path in xml_paths:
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
