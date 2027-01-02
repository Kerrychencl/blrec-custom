from __future__ import annotations

import gzip
import hashlib
import html
import math
import os
import re
import shutil
import struct
import threading
import zlib
from collections import OrderedDict
from contextlib import suppress
from dataclasses import dataclass
from typing import Any, Dict, Final, FrozenSet, List, Mapping, Optional, Sequence, Set, Tuple

from lxml import etree

__all__ = (
    'DanmakuFileSummary',
    'DanmakuMatchItem',
    'archive_session_danmaku_xmls',
    'clear_danmaku_cache',
    'dedup_xml_paths_by_content',
    'discover_live_temp_danmaku_xmls',
    'discover_session_danmaku_xmls',
    'is_red_pocket_gift_name',
    'normalize_guard_level',
    'search_danmaku_xml_audience',
    'summarize_danmaku_xml',
    'summarize_danmaku_xmls',
)

_MAX_CACHE_ENTRIES: Final[int] = 512

_XML_INVALID_CHARS: Final = re.compile(
    r'[^\x09\x0A\x0D\x20-\uD7FF\uE000-\uFFFD\U00010000-\U0010FFFF]'
)
_LIVE_TEMP_XML_RE: Final = re.compile(
    r'^tmp_live_(\d+)_([0-9a-fA-F]+)_seg(\d+)\.xml$', re.IGNORECASE
)

_GUARD_LEVEL_NAMES: Final[Dict[str, str]] = {
    '1': '總督',
    '2': '提督',
    '3': '艦長',
}

_VALID_ROOT_TAGS: Final[FrozenSet[str]] = frozenset({'i'})
_SUPPORTED_EVENT_TAGS: Final[FrozenSet[str]] = frozenset({'d', 'sc', 'guard', 'gift'})


_RED_POCKET_KEYWORDS: Final[Tuple[str, ...]] = (
    '人气红包',
    '人氣紅包',
    '电池红包',
    '電池紅包',
    '舰长红包',
    '艦長紅包',
    '大航海红包',
    '大航海紅包',
    '航海红包',
    '航海紅包',
)


@dataclass(frozen=True)
class DanmakuFileSummary:
    danmu_count: int
    unique_user_keys: FrozenSet[str]
    user_names_map: Dict[str, str]
    all_user_names: FrozenSet[str] = frozenset()
    sc_count: int = 0
    guard_count: int = 0
    guard_governor_count: int = 0
    guard_admiral_count: int = 0
    guard_captain_count: int = 0
    gift_count: int = 0
    total_revenue_yuan: float = 0.0
    gift_revenue_yuan: float = 0.0
    sc_revenue_yuan: float = 0.0
    guard_revenue_yuan: float = 0.0
    guard_governor_revenue_yuan: float = 0.0
    guard_admiral_revenue_yuan: float = 0.0
    guard_captain_revenue_yuan: float = 0.0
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


@dataclass(frozen=True)
class DanmakuMatchItem:
    kind: str
    time_sec: float
    uid: str
    user: str
    text: str
    extra: str
    user_key: str


_CacheKey = Tuple[str, int, int]
_cache_lock = threading.Lock()
_summary_cache: 'OrderedDict[_CacheKey, Optional[DanmakuFileSummary]]' = OrderedDict()
_hash_cache: 'OrderedDict[_CacheKey, Optional[str]]' = OrderedDict()


def clear_danmaku_cache() -> None:
    with _cache_lock:
        _summary_cache.clear()
        _hash_cache.clear()


def _cache_get(key: _CacheKey) -> Tuple[bool, Optional[DanmakuFileSummary]]:
    with _cache_lock:
        if key in _summary_cache:
            _summary_cache.move_to_end(key)
            return True, _summary_cache[key]
    return False, None


def _cache_set(key: _CacheKey, value: Optional[DanmakuFileSummary]) -> None:
    with _cache_lock:
        _summary_cache[key] = value
        _summary_cache.move_to_end(key)
        while len(_summary_cache) > _MAX_CACHE_ENTRIES:
            _summary_cache.popitem(last=False)


def _stat_cache_key(path: str) -> Optional[_CacheKey]:
    try:
        st = os.stat(path)
    except OSError:
        return None
    if not os.path.isfile(path):
        return None
    return (os.path.normcase(os.path.abspath(path)), int(st.st_mtime_ns), int(st.st_size))


def _row_field(row: Any, key: str, default: str = '') -> str:
    if isinstance(row, Mapping):
        val = row.get(key, default)
        return str(val) if val is not None else default
    try:
        val = row[key]
        return str(val) if val is not None else default
    except (IndexError, KeyError, TypeError):
        return default


def _archive_sort_key(filename: str, prefix: str, suffix: str) -> Tuple[int, int, str]:
    mid = filename[len(prefix) : len(filename) - len(suffix)]
    if mid.isdigit():
        return (0, int(mid), filename)
    return (1, 0, filename)


def _discover_archived_danmaku_xmls(
    archive_dir: str, room_id: int, session_id: int
) -> List[str]:
    room_dir = os.path.join(os.path.abspath(archive_dir), str(int(room_id)))
    prefix = f'session_{int(session_id)}_'
    suffix = '.xml.gz'
    try:
        entries = os.listdir(room_dir)
    except OSError:
        return []

    matched: List[Tuple[Tuple[int, int, str], str]] = []
    for name in entries:
        if not name.startswith(prefix) or not name.lower().endswith(suffix):
            continue
        full_path = os.path.join(room_dir, name)
        try:
            if os.path.isfile(full_path) and os.path.getsize(full_path) > 0:
                matched.append((_archive_sort_key(name, prefix, suffix), os.path.abspath(full_path)))
        except OSError:
            continue
    matched.sort(key=lambda item: item[0])
    return [path for _, path in matched]


def discover_live_temp_danmaku_xmls(
    archive_dir: str,
    room_id: int,
    *,
    live_start_time: Optional[float] = None,
    started_at: Optional[float] = None,
) -> List[str]:
    """Discover in-progress `tmp_live_<ts>_<token>_seg<N>.xml` files for an ongoing session."""
    room_dir = os.path.join(os.path.abspath(archive_dir), str(int(room_id)))
    try:
        entries = os.listdir(room_dir)
    except OSError:
        return []

    parsed: List[Tuple[int, str, int, float, str]] = []
    for name in entries:
        m = _LIVE_TEMP_XML_RE.match(name)
        if not m:
            continue
        full_path = os.path.join(room_dir, name)
        try:
            st = os.stat(full_path)
            if not os.path.isfile(full_path) or st.st_size <= 0:
                continue
        except OSError:
            continue
        parsed.append(
            (int(m.group(1)), m.group(2).lower(), int(m.group(3)), float(st.st_mtime), os.path.abspath(full_path))
        )

    if not parsed:
        return []

    live_ts = int(live_start_time) if live_start_time and float(live_start_time) > 0 else 0
    if live_ts > 0:
        exact = [item for item in parsed if abs(item[0] - live_ts) <= 5]
        if not exact:
            return []
        exact.sort(key=lambda item: (item[0], item[1], item[2]))
        return [item[4] for item in exact]

    start_ts = float(started_at) if started_at and float(started_at) > 0 else 0.0
    if start_ts <= 0.0:
        return []

    recent = [
        item
        for item in parsed
        if item[0] >= int(start_ts) - 120 and item[3] >= start_ts - 5.0
    ]
    if not recent:
        return []

    groups: Dict[Tuple[int, str], List[Tuple[int, str, int, float, str]]] = {}
    for item in recent:
        groups.setdefault((item[0], item[1]), []).append(item)
    best_group = max(
        groups.values(),
        key=lambda grp: (grp[0][0], max(x[3] for x in grp)),
    )
    best_group.sort(key=lambda item: item[2])
    return [item[4] for item in best_group]


_discover_live_temp_danmaku_xmls = discover_live_temp_danmaku_xmls


def _gzip_isize(path: str) -> Optional[int]:
    try:
        with open(path, 'rb') as fp:
            fp.seek(-4, os.SEEK_END)
            tail = fp.read(4)
        if len(tail) != 4:
            return None
        return int(struct.unpack('<I', tail)[0])
    except OSError:
        return None


def _archive_is_up_to_date(src_path: str, target_path: str) -> bool:
    try:
        src_stat = os.stat(src_path)
        target_stat = os.stat(target_path)
    except OSError:
        return False
    if target_stat.st_size < 18:
        return False
    if src_stat.st_mtime_ns > target_stat.st_mtime_ns:
        return False
    archived_isize = _gzip_isize(target_path)
    if archived_isize is None:
        return False
    return archived_isize == (src_stat.st_size & 0xFFFFFFFF)


def _xml_content_sha256(path: str) -> Optional[str]:
    """Compute stat-cached SHA-256 of uncompressed XML bytes (supports .xml and .xml.gz)."""
    cache_key = _stat_cache_key(path)
    if cache_key is not None:
        with _cache_lock:
            if cache_key in _hash_cache:
                _hash_cache.move_to_end(cache_key)
                return _hash_cache[cache_key]

    h = hashlib.sha256()
    digest: Optional[str] = None
    try:
        opener = gzip.open if path.lower().endswith('.gz') else open
        with opener(path, 'rb') as fp:
            while True:
                chunk = fp.read(65536)
                if not chunk:
                    break
                h.update(chunk)
        digest = h.hexdigest()
    except OSError:
        digest = None

    if cache_key is not None:
        with _cache_lock:
            _hash_cache[cache_key] = digest
            _hash_cache.move_to_end(cache_key)
            while len(_hash_cache) > _MAX_CACHE_ENTRIES:
                _hash_cache.popitem(last=False)
    return digest


def dedup_xml_paths_by_content(xml_paths: Sequence[str]) -> List[str]:
    """Deduplicate XML / XML.GZ paths by normalized path and uncompressed SHA-256 content."""
    if len(xml_paths) <= 1:
        return list(xml_paths)
    seen_paths: Set[str] = set()
    seen_hashes: Set[str] = set()
    unique_paths: List[str] = []
    for path in xml_paths:
        if not path or not isinstance(path, str):
            continue
        try:
            norm_key = os.path.normcase(os.path.abspath(path))
        except (OSError, ValueError):
            norm_key = path
        if norm_key in seen_paths:
            continue
        seen_paths.add(norm_key)
        digest = _xml_content_sha256(path)
        if digest is not None:
            if digest in seen_hashes:
                continue
            seen_hashes.add(digest)
        unique_paths.append(path)
    return unique_paths


def archive_session_danmaku_xmls(
    xml_paths: Sequence[str],
    *,
    archive_dir: str,
    room_id: int,
    session_id: int,
    force: bool = False,
    preserve_existing: bool = False,
) -> List[str]:
    """Store gzip-compressed copies of session danmaku XMLs in `<archive_dir>/<room_id>/`.

    Files are written atomically via a temporary file + `os.replace`. Duplicate source
    files with identical content are deduplicated before archiving. When `preserve_existing=True`,
    existing archived segments are kept intact and only distinct new sources are appended with
    incrementing indices. Otherwise, when `force=True`, any stale higher-indexed
    `session_<id>_<idx>.xml.gz` files whose content duplicates an archived segment are removed
    without deleting distinct historical segments.
    """
    if not archive_dir or not xml_paths:
        return []

    raw_candidates: List[str] = []
    for raw_path in xml_paths:
        if not raw_path or not isinstance(raw_path, str):
            continue
        lower_path = raw_path.lower()
        if lower_path.endswith('.gz') or not lower_path.endswith('.xml'):
            continue
        try:
            abs_path = os.path.abspath(raw_path)
            if os.path.isfile(abs_path) and os.path.getsize(abs_path) > 0:
                raw_candidates.append(abs_path)
        except (OSError, ValueError):
            continue

    valid_sources = dedup_xml_paths_by_content(raw_candidates)
    if not valid_sources:
        return []

    sid = int(session_id)
    room_dir = os.path.join(os.path.abspath(archive_dir), str(int(room_id)))

    if preserve_existing:
        existing_archived = _discover_archived_danmaku_xmls(archive_dir, int(room_id), sid)
        existing_hashes: Set[str] = set()
        prefix = f'session_{sid}_'
        suffix = '.xml.gz'
        max_idx = -1
        for arch_path in existing_archived:
            arch_hash = _xml_content_sha256(arch_path)
            if arch_hash is not None:
                existing_hashes.add(arch_hash)
            name = os.path.basename(arch_path)
            if name.startswith(prefix) and name.lower().endswith(suffix):
                mid = name[len(prefix) : len(name) - len(suffix)]
                if mid.isdigit():
                    max_idx = max(max_idx, int(mid))
        next_idx = max_idx + 1

        try:
            os.makedirs(room_dir, exist_ok=True)
        except OSError:
            return existing_archived

        newly_written: List[str] = []
        for src_path in valid_sources:
            src_hash = _xml_content_sha256(src_path)
            if src_hash is not None and src_hash in existing_hashes:
                continue
            target_path = os.path.join(room_dir, f'session_{sid}_{next_idx}.xml.gz')
            tmp_path = f'{target_path}.{os.getpid()}.{threading.get_ident()}.tmp'
            try:
                with open(src_path, 'rb') as src_fp, gzip.open(
                    tmp_path, 'wb', compresslevel=6
                ) as dst_fp:
                    shutil.copyfileobj(src_fp, dst_fp, length=65536)
                os.replace(tmp_path, target_path)
                newly_written.append(os.path.abspath(target_path))
                next_idx += 1
                if src_hash is not None:
                    existing_hashes.add(src_hash)
            except OSError:
                with suppress(OSError):
                    os.remove(tmp_path)
                continue
        return existing_archived + newly_written

    if not force:
        existing_archived = _discover_archived_danmaku_xmls(archive_dir, int(room_id), sid)
        if len(existing_archived) > len(valid_sources):
            return existing_archived

    try:
        os.makedirs(room_dir, exist_ok=True)
    except OSError:
        return []

    archived: List[str] = []
    written_indices: Set[int] = set()
    written_hashes: Set[str] = set()
    for idx, src_path in enumerate(valid_sources):
        target_path = os.path.join(room_dir, f'session_{sid}_{idx}.xml.gz')
        src_hash = _xml_content_sha256(src_path)
        if not force and _archive_is_up_to_date(src_path, target_path):
            archived.append(os.path.abspath(target_path))
            written_indices.add(idx)
            if src_hash is not None:
                written_hashes.add(src_hash)
            continue

        tmp_path = f'{target_path}.{os.getpid()}.{threading.get_ident()}.tmp'
        try:
            with open(src_path, 'rb') as src_fp, gzip.open(
                tmp_path, 'wb', compresslevel=6
            ) as dst_fp:
                shutil.copyfileobj(src_fp, dst_fp, length=65536)
            os.replace(tmp_path, target_path)
            archived.append(os.path.abspath(target_path))
            written_indices.add(idx)
            if src_hash is not None:
                written_hashes.add(src_hash)
        except OSError:
            with suppress(OSError):
                os.remove(tmp_path)
            continue

    if force and archived and written_hashes:
        prefix = f'session_{sid}_'
        suffix = '.xml.gz'
        with suppress(OSError):
            for name in os.listdir(room_dir):
                if not (name.startswith(prefix) and name.endswith(suffix)):
                    continue
                idx_str = name[len(prefix):-len(suffix)]
                if idx_str.isdigit() and int(idx_str) not in written_indices:
                    stale_path = os.path.join(room_dir, name)
                    stale_hash = _xml_content_sha256(stale_path)
                    if stale_hash is not None and stale_hash in written_hashes:
                        with suppress(OSError):
                            os.remove(stale_path)
    return archived


def discover_session_danmaku_xmls(
    file_rows: Sequence[Any],
    *,
    archive_dir: Optional[str] = None,
    room_id: Optional[int] = None,
    session_id: Optional[int] = None,
    include_live_temp: bool = False,
    live_start_time: Optional[float] = None,
    started_at: Optional[float] = None,
) -> List[str]:
    """Discover existing .xml danmaku files for a session from its file rows.

    Collects explicit danmaku/xml paths and sibling `<stem>.xml` paths for video files,
    deduplicated by normalized absolute path, silently skipping missing/deleted files.
    When no original `.xml` files exist on disk and archive coordinates are supplied,
    falls back to archived `.xml.gz` copies in `<archive_dir>/<room_id>/`.
    """
    candidates: List[str] = []
    for row in file_rows:
        file_kind = _row_field(row, 'file_kind', '').strip().lower()
        source_path = _row_field(row, 'source_path', '').strip()
        result_path = _row_field(row, 'result_path', '').strip()

        if file_kind == 'danmaku':
            if source_path:
                candidates.append(source_path)
            if result_path:
                candidates.append(result_path)
            continue

        for path in (source_path, result_path):
            if not path:
                continue
            if path.lower().endswith('.xml'):
                candidates.append(path)
            else:
                stem, _ = os.path.splitext(path)
                if stem:
                    candidates.append(stem + '.xml')

    seen: Set[str] = set()
    existing: List[str] = []
    for candidate in candidates:
        if not candidate.lower().endswith('.xml'):
            continue
        try:
            abs_path = os.path.abspath(candidate)
            norm_key = os.path.normcase(abs_path)
        except (OSError, ValueError):
            continue
        if norm_key in seen:
            continue
        seen.add(norm_key)
        try:
            if os.path.isfile(abs_path):
                existing.append(abs_path)
        except OSError:
            continue
    if include_live_temp and archive_dir and room_id is not None:
        live_temp = _discover_live_temp_danmaku_xmls(
            archive_dir,
            int(room_id),
            live_start_time=live_start_time,
            started_at=started_at,
        )
        for path in live_temp:
            try:
                norm_key = os.path.normcase(os.path.abspath(path))
            except (OSError, ValueError):
                continue
            if norm_key not in seen:
                seen.add(norm_key)
                existing.append(path)
    archived: List[str] = []
    if archive_dir and room_id is not None and session_id is not None:
        archived = _discover_archived_danmaku_xmls(archive_dir, int(room_id), int(session_id))
    if existing:
        if archived and (include_live_temp or len(archived) > len(existing)):
            return dedup_xml_paths_by_content([*archived, *existing])
        return existing
    return archived


def _safe_float(raw: Any, default: float = 0.0) -> float:
    try:
        val = float(raw)
        if not math.isfinite(val) or val < 0.0:
            return default
        return val
    except (TypeError, ValueError):
        return default


def _normalize_uid(raw: str) -> str:
    cleaned = raw.strip()
    if not cleaned or cleaned == '0':
        return ''
    return cleaned


def _make_user_key(uid: str, user: str) -> str:
    if uid:
        return f'uid:{uid}'
    if user:
        return f'user:{user.lower()}'
    return ''


def _parse_xml_root(path: str) -> Optional[etree._Element]:
    try:
        if path.lower().endswith('.gz'):
            with gzip.open(path, 'rb') as fp:
                raw_bytes = fp.read()
        else:
            with open(path, 'rb') as fp:
                raw_bytes = fp.read()
    except (OSError, EOFError, zlib.error):
        return None
    if not raw_bytes or not raw_bytes.strip():
        return None

    text = raw_bytes.decode('utf-8', errors='replace')
    cleaned = _XML_INVALID_CHARS.sub('', text)
    if '<i' not in cleaned and '<I' not in cleaned:
        return None

    parser = etree.XMLParser(
        recover=True,
        huge_tree=True,
        resolve_entities=False,
        no_network=True,
    )
    try:
        root = etree.fromstring(cleaned.encode('utf-8'), parser=parser)
    except Exception:
        return None
    if root is None:
        return None

    tag = root.tag if isinstance(root.tag, str) else ''
    if tag.lower() not in _VALID_ROOT_TAGS:
        return None
    return root


def _is_silver_coin(cointype: str) -> bool:
    ct = cointype.strip().lower()
    return bool(ct) and ('silver' in ct or 'sliver' in ct or '银' in ct or '銀' in ct)


def is_red_pocket_gift_name(gift_name: str, user: str = '') -> bool:
    name = str(gift_name or '').strip()
    if name in ('红包', '紅包'):
        return True
    if any(kw in name for kw in _RED_POCKET_KEYWORDS):
        return True
    if str(user or '').strip() == '哔哩哔哩直播' and ('红包' in name or '紅包' in name):
        return True
    return False


def _is_red_pocket_gift(elem: etree._Element) -> bool:
    rp_attr = (elem.get('red_pocket') or '').strip().lower()
    if rp_attr in ('1', 'true', 'yes'):
        return True
    return is_red_pocket_gift_name(
        elem.get('giftname') or '',
        elem.get('user') or '',
    )


def normalize_guard_level(level: Any, role_or_name: str = '') -> str:
    lvl = str(level if level is not None else '').strip()
    if lvl in ('1', '2', '3'):
        return lvl
    text = str(role_or_name or '').strip()
    if '总督' in text or '總督' in text:
        return '1'
    if '提督' in text:
        return '2'
    if '舰长' in text or '艦長' in text:
        return '3'
    return ''


_normalize_guard_level = normalize_guard_level


def _guard_event_months(count: int, unit: str = '') -> int:
    base = max(1, int(count or 1))
    if '年' in str(unit or ''):
        return base * 12
    return base


def _format_yuan(yuan: float) -> str:
    rounded = round(float(yuan), 2)
    if rounded == 0:
        rounded = 0.0
    text = f'{rounded:.2f}'.rstrip('0').rstrip('.')
    return f'¥{text}'


def _format_guard_extra(level: str, yuan: float) -> str:
    extra_parts: List[str] = []
    if level:
        extra_parts.append(f'Lv.{level}')
    if yuan > 0:
        extra_parts.append(_format_yuan(yuan))
    return ' · '.join(extra_parts)


def _normalize_sc_yuan(raw_price: float, duration_sec: float = 0.0) -> float:
    # Legacy XML tools occasionally wrote SC price in gold seeds (e.g. 30000 = ¥30, 2000 for 5s = ¥2).
    # Bilibili SC cap is ¥2000:
    # - >= 10000 multiples of 1000 are unambiguously gold seeds.
    # - Short small-SCs (<= 30s, typically 5s for ¥2) with price >= 1000 (multiple of 100) are also gold seeds,
    #   whereas >= 3600s SCs with price 1000/2000 are genuine ¥1000/¥2000 SCs.
    if raw_price >= 10000.0 and raw_price % 1000.0 == 0.0:
        return raw_price / 1000.0
    if 0.0 < duration_sec <= 30.0 and raw_price >= 1000.0 and raw_price % 100.0 == 0.0:
        return raw_price / 1000.0
    return raw_price


def _extract_event(elem: etree._Element) -> Optional[Tuple[str, float, str, str, str, str, str]]:
    tag = elem.tag
    if not isinstance(tag, str) or tag not in _SUPPORTED_EVENT_TAGS:
        return None

    if tag == 'd':
        p_raw = elem.get('p') or ''
        p_parts = p_raw.split(',') if p_raw else []
        time_sec = _safe_float(p_parts[0], 0.0) if p_parts else 0.0
        uid = _normalize_uid(elem.get('uid') or '')
        if not uid and len(p_parts) > 6:
            uid = _normalize_uid(p_parts[6])
        user = (elem.get('user') or '').strip()
        user_key = _make_user_key(uid, user)
        raw_text = (elem.text or '').strip()
        text = html.unescape(raw_text) if raw_text else ''
        return ('d', time_sec, uid, user, text, '', user_key)

    time_sec = _safe_float(elem.get('ts'), 0.0)
    uid = _normalize_uid(elem.get('uid') or '')
    user = (elem.get('user') or '').strip()
    user_key = _make_user_key(uid, user)

    if tag == 'sc':
        raw_text = (elem.text or '').strip()
        text = html.unescape(raw_text) if raw_text else ''
        price = (elem.get('price') or '').strip()
        sc_time = (elem.get('time') or '').strip()
        extra_parts: List[str] = []
        if price:
            price_val = _safe_float(price, -1.0)
            sc_dur = _safe_float(sc_time, 0.0)
            if price_val >= 0:
                extra_parts.append(_format_yuan(_normalize_sc_yuan(price_val, sc_dur)))
            else:
                extra_parts.append(f'¥{price}')
        if sc_time:
            extra_parts.append(f'{sc_time}s')
        return ('sc', time_sec, uid, user, text, ' · '.join(extra_parts), user_key)

    if tag == 'guard':
        level = (elem.get('level') or '').strip()
        giftname = (elem.get('giftname') or '').strip() or _GUARD_LEVEL_NAMES.get(level, '') or '上艦'
        count = (elem.get('count') or '').strip()
        count_num = max(1, int(_safe_float(count, 1.0))) if count else 1
        text = f'{giftname} x{count}' if count and count != '1' else giftname
        price_val = _safe_float(elem.get('price'), 0.0)
        yuan = (price_val * count_num) / 1000.0 if price_val > 0 else 0.0
        return ('guard', time_sec, uid, user, text, _format_guard_extra(level, yuan), user_key)

    # gift
    giftname = (elem.get('giftname') or '').strip() or '禮物'
    giftcount = (elem.get('giftcount') or '').strip()
    count_num = max(1, int(_safe_float(giftcount, 1.0))) if giftcount else 1
    text = f'{giftname} x{giftcount}' if giftcount else giftname
    cointype = (elem.get('cointype') or '').strip()
    price_val = _safe_float(elem.get('price'), 0.0)
    if _is_red_pocket_gift(elem):
        total_yuan = (
            (price_val * count_num) / 1000.0
            if (not _is_silver_coin(cointype) and price_val > 0)
            else 0.0
        )
        if total_yuan > 0:
            extra = f'紅包 {_format_yuan(total_yuan)}（不計入流水）'
        else:
            extra = '紅包（不計入流水）'
    elif _is_silver_coin(cointype) or price_val <= 0:
        extra = '免費'
    else:
        unit_yuan = price_val / 1000.0
        total_yuan = (price_val * count_num) / 1000.0
        if count_num > 1:
            extra = f'{_format_yuan(total_yuan)} (單價 {_format_yuan(unit_yuan)})'
        else:
            extra = _format_yuan(total_yuan)
    return ('gift', time_sec, uid, user, text, extra, user_key)


def _parse_file_for_summary_and_matches(
    path: str, query_lower: Optional[str] = None
) -> Tuple[Optional[DanmakuFileSummary], List[DanmakuMatchItem]]:
    root = _parse_xml_root(path)
    if root is None:
        return None, []

    danmu_count = 0
    sc_count = 0
    guard_count = 0
    guard_governor_count = 0
    guard_admiral_count = 0
    guard_captain_count = 0
    gift_count = 0
    sc_revenue_yuan = 0.0
    gift_revenue_yuan = 0.0
    guard_revenue_yuan = 0.0
    guard_governor_revenue_yuan = 0.0
    guard_admiral_revenue_yuan = 0.0
    guard_captain_revenue_yuan = 0.0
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
    guard_events: List[Tuple[float, str, str, float, int, Optional[int], str]] = []
    toast_events: List[Tuple[float, str, str, float, str, str, str, str, str, int]] = []
    unique_user_keys: Set[str] = set()
    user_names_map: Dict[str, str] = {}
    all_user_names: Set[str] = set()
    matches: List[DanmakuMatchItem] = []

    def _add_guard_tier(tier: str, paid_yuan: float, months: int) -> None:
        nonlocal guard_governor_count, guard_admiral_count, guard_captain_count
        nonlocal guard_governor_revenue_yuan, guard_admiral_revenue_yuan, guard_captain_revenue_yuan
        nonlocal guard_governor_months, guard_admiral_months, guard_captain_months
        nonlocal guard_governor_has_annual, guard_admiral_has_annual, guard_captain_has_annual
        nonlocal guard_governor_annual_count, guard_admiral_annual_count, guard_captain_annual_count
        if tier == '1':
            guard_governor_count += 1
            guard_governor_months += months
            if months >= 12:
                guard_governor_has_annual = True
                guard_governor_annual_count += 1
            if paid_yuan > 0:
                guard_governor_revenue_yuan += paid_yuan
        elif tier == '2':
            guard_admiral_count += 1
            guard_admiral_months += months
            if months >= 12:
                guard_admiral_has_annual = True
                guard_admiral_annual_count += 1
            if paid_yuan > 0:
                guard_admiral_revenue_yuan += paid_yuan
        elif tier == '3':
            guard_captain_count += 1
            guard_captain_months += months
            if months >= 12:
                guard_captain_has_annual = True
                guard_captain_annual_count += 1
            if paid_yuan > 0:
                guard_captain_revenue_yuan += paid_yuan

    for child in root:
        if child.tag == 'toast':
            t_ts = _safe_float(child.get('ts'), 0.0)
            t_uid = _normalize_uid(child.get('uid') or '')
            t_user = (child.get('user') or '').strip()
            t_level = (child.get('level') or '').strip()
            t_price = _safe_float(child.get('price'), 0.0)
            t_ukey = _make_user_key(t_uid, t_user)
            t_role = (child.get('role') or '').strip()
            t_count = (child.get('count') or '').strip()
            t_unit = (child.get('unit') or '').strip()
            t_count_num = max(1, int(_safe_float(t_count, 1.0)))
            toast_events.append(
                (
                    t_ts,
                    t_uid,
                    t_level,
                    t_price,
                    t_user,
                    t_ukey,
                    t_role,
                    t_count,
                    t_unit,
                    t_count_num,
                )
            )
            continue

        extracted = _extract_event(child)
        if extracted is None:
            continue
        kind, time_sec, uid, user, text, extra, user_key = extracted
        g_level = ''
        g_price = 0.0
        g_count = 1
        g_giftname = ''
        if kind == 'd':
            danmu_count += 1
        elif kind == 'sc':
            sc_count += 1
            sc_price = _normalize_sc_yuan(
                _safe_float(child.get('price'), 0.0),
                _safe_float(child.get('time'), 0.0),
            )
            if sc_price > 0:
                sc_revenue_yuan += sc_price
        elif kind == 'guard':
            guard_count += 1
            g_level = (child.get('level') or '').strip()
            g_price = _safe_float(child.get('price'), 0.0)
            g_count = max(1, int(_safe_float(child.get('count'), 1.0)))
            g_giftname = (child.get('giftname') or '').strip()
        elif kind == 'gift':
            gift_count += 1
            if not _is_red_pocket_gift(child):
                g_coin = (child.get('cointype') or '').strip()
                g_price = _safe_float(child.get('price'), 0.0)
                g_count = max(1, int(_safe_float(child.get('giftcount'), 1.0)))
                if not _is_silver_coin(g_coin) and g_price > 0:
                    gift_revenue_yuan += (g_price * g_count) / 1000.0
        if user_key:
            unique_user_keys.add(user_key)
            if user:
                user_names_map[user_key] = user
                all_user_names.add(user.lower())
        match_idx: Optional[int] = None
        if query_lower is not None:
            uid_hit = bool(uid) and query_lower in uid.lower()
            user_hit = bool(user) and query_lower in user.lower()
            if uid_hit or user_hit:
                match_idx = len(matches)
                matches.append(
                    DanmakuMatchItem(
                        kind=kind,
                        time_sec=time_sec,
                        uid=uid,
                        user=user,
                        text=text,
                        extra=extra,
                        user_key=user_key or f'anon:{user.lower()}',
                    )
                )
        if kind == 'guard':
            guard_events.append((time_sec, uid, g_level, g_price, g_count, match_idx, g_giftname))

    matched_toast_indices: Set[int] = set()
    for g_ts, g_uid, g_level, g_price, g_count, g_match_idx, g_giftname in guard_events:
        best_idx: Optional[int] = None
        best_diff = 5.000001
        for idx, (
            t_ts,
            t_uid,
            t_level,
            _t_price,
            _t_user,
            _t_ukey,
            _t_role,
            _t_count,
            _t_unit,
            _t_count_num,
        ) in enumerate(toast_events):
            if idx in matched_toast_indices:
                continue
            if g_uid != t_uid:
                continue
            if g_level and t_level and g_level != t_level:
                continue
            diff = abs(g_ts - t_ts)
            if diff <= 5.0 and diff < best_diff:
                best_diff = diff
                best_idx = idx
        paid_yuan = 0.0
        eff_level_str = g_level
        eff_role_str = g_giftname
        if best_idx is not None:
            matched_toast_indices.add(best_idx)
            t_level_matched = toast_events[best_idx][2]
            t_price = toast_events[best_idx][3]
            t_role_matched = toast_events[best_idx][6]
            t_unit_matched = toast_events[best_idx][8]
            t_count_num_matched = toast_events[best_idx][9]
            months = max(g_count, _guard_event_months(t_count_num_matched, t_unit_matched))
            eff_level_str = g_level or t_level_matched
            eff_role_str = g_giftname or t_role_matched
            if t_price > 0:
                paid_yuan = t_price / 1000.0
                guard_revenue_yuan += paid_yuan
                if g_match_idx is not None:
                    prev = matches[g_match_idx]
                    matches[g_match_idx] = DanmakuMatchItem(
                        kind=prev.kind,
                        time_sec=prev.time_sec,
                        uid=prev.uid,
                        user=prev.user,
                        text=prev.text,
                        extra=_format_guard_extra(eff_level_str, paid_yuan),
                        user_key=prev.user_key,
                    )
            elif g_price > 0:
                paid_yuan = (g_price * g_count) / 1000.0
                guard_revenue_yuan += paid_yuan
        else:
            months = max(1, g_count)
            if g_price > 0:
                paid_yuan = (g_price * g_count) / 1000.0
                guard_revenue_yuan += paid_yuan
        guard_months += months
        if months >= 12:
            guard_has_annual = True
        tier = _normalize_guard_level(eff_level_str, eff_role_str)
        _add_guard_tier(tier, paid_yuan, months)

    added_toast_match = False
    for idx, (
        t_ts,
        t_uid,
        t_level,
        t_price,
        t_user,
        t_ukey,
        t_role,
        t_count,
        t_unit,
        t_count_num,
    ) in enumerate(toast_events):
        if idx in matched_toast_indices:
            continue
        guard_count += 1
        months = _guard_event_months(t_count_num, t_unit)
        guard_months += months
        if months >= 12:
            guard_has_annual = True
        paid_yuan = t_price / 1000.0 if t_price > 0 else 0.0
        if paid_yuan > 0:
            guard_revenue_yuan += paid_yuan
        tier = _normalize_guard_level(t_level, t_role)
        _add_guard_tier(tier, paid_yuan, months)
        if t_ukey:
            unique_user_keys.add(t_ukey)
            if t_user:
                user_names_map[t_ukey] = t_user
                all_user_names.add(t_user.lower())
        if query_lower is not None:
            uid_hit = bool(t_uid) and query_lower in t_uid.lower()
            user_hit = bool(t_user) and query_lower in t_user.lower()
            if uid_hit or user_hit:
                role_name = t_role or _GUARD_LEVEL_NAMES.get(t_level, '') or '上艦'
                t_text = (
                    f'{role_name} x{t_count}' if t_count and t_count != '1' else role_name
                )
                matches.append(
                    DanmakuMatchItem(
                        kind='guard',
                        time_sec=t_ts,
                        uid=t_uid,
                        user=t_user,
                        text=t_text,
                        extra=_format_guard_extra(t_level, paid_yuan),
                        user_key=t_ukey or f'anon:{t_user.lower()}',
                    )
                )
                added_toast_match = True

    if added_toast_match:
        matches.sort(key=lambda m: m.time_sec)

    gift_rev = round(gift_revenue_yuan, 2)
    sc_rev = round(sc_revenue_yuan, 2)
    guard_rev = round(guard_revenue_yuan, 2)
    guard_gov_rev = round(guard_governor_revenue_yuan, 2)
    guard_adm_rev = round(guard_admiral_revenue_yuan, 2)
    guard_cap_rev = round(guard_captain_revenue_yuan, 2)
    total_rev = round(gift_rev + sc_rev + guard_rev, 2)

    summary = DanmakuFileSummary(
        danmu_count=danmu_count,
        unique_user_keys=frozenset(unique_user_keys),
        user_names_map=user_names_map,
        all_user_names=frozenset(all_user_names),
        sc_count=sc_count,
        guard_count=guard_count,
        guard_governor_count=guard_governor_count,
        guard_admiral_count=guard_admiral_count,
        guard_captain_count=guard_captain_count,
        gift_count=gift_count,
        total_revenue_yuan=total_rev,
        gift_revenue_yuan=gift_rev,
        sc_revenue_yuan=sc_rev,
        guard_revenue_yuan=guard_rev,
        guard_governor_revenue_yuan=guard_gov_rev,
        guard_admiral_revenue_yuan=guard_adm_rev,
        guard_captain_revenue_yuan=guard_cap_rev,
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
    )
    return summary, matches


def _summary_might_match(summary: DanmakuFileSummary, query_lower: str) -> bool:
    for key in summary.unique_user_keys:
        if key.startswith('uid:') and query_lower in key[4:].lower():
            return True
        if key.startswith('user:') and query_lower in key[5:]:
            return True
    for name_lower in summary.all_user_names:
        if query_lower in name_lower:
            return True
    for name in summary.user_names_map.values():
        if query_lower in name.lower():
            return True
    return False


def summarize_danmaku_xml(path: str) -> Optional[DanmakuFileSummary]:
    """Return cached per-file danmaku summary, or None if missing/unreadable."""
    cache_key = _stat_cache_key(path)
    if cache_key is None:
        return None
    hit, cached = _cache_get(cache_key)
    if hit:
        return cached
    summary, _ = _parse_file_for_summary_and_matches(path, query_lower=None)
    _cache_set(cache_key, summary)
    return summary


def summarize_danmaku_xmls(
    xml_paths: Sequence[str],
) -> Tuple[Optional[DanmakuFileSummary], int]:
    """Aggregate danmaku summaries across multiple XML files.

    Returns ``(aggregated_summary, readable_file_count)``, or ``(None, 0)`` if
    no file could be parsed.
    """
    readable = 0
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
    gift_rev = 0.0
    sc_rev = 0.0
    guard_rev = 0.0
    guard_gov_rev = 0.0
    guard_adm_rev = 0.0
    guard_cap_rev = 0.0
    unique_user_keys: Set[str] = set()
    user_names_map: Dict[str, str] = {}
    all_user_names: Set[str] = set()

    for path in dedup_xml_paths_by_content(xml_paths):
        summary = summarize_danmaku_xml(path)
        if summary is None:
            continue
        readable += 1
        danmu_count += summary.danmu_count
        sc_count += summary.sc_count
        guard_count += summary.guard_count
        guard_governor_count += summary.guard_governor_count
        guard_admiral_count += summary.guard_admiral_count
        guard_captain_count += summary.guard_captain_count
        guard_months += summary.guard_months
        guard_has_annual = guard_has_annual or summary.guard_has_annual
        guard_governor_months += summary.guard_governor_months
        guard_admiral_months += summary.guard_admiral_months
        guard_captain_months += summary.guard_captain_months
        guard_governor_has_annual = guard_governor_has_annual or summary.guard_governor_has_annual
        guard_admiral_has_annual = guard_admiral_has_annual or summary.guard_admiral_has_annual
        guard_captain_has_annual = guard_captain_has_annual or summary.guard_captain_has_annual
        guard_governor_annual_count += summary.guard_governor_annual_count
        guard_admiral_annual_count += summary.guard_admiral_annual_count
        guard_captain_annual_count += summary.guard_captain_annual_count
        gift_count += summary.gift_count
        gift_rev += summary.gift_revenue_yuan
        sc_rev += summary.sc_revenue_yuan
        guard_rev += summary.guard_revenue_yuan
        guard_gov_rev += summary.guard_governor_revenue_yuan
        guard_adm_rev += summary.guard_admiral_revenue_yuan
        guard_cap_rev += summary.guard_captain_revenue_yuan
        unique_user_keys.update(summary.unique_user_keys)
        user_names_map.update(summary.user_names_map)
        all_user_names.update(summary.all_user_names)

    if readable == 0:
        return None, 0

    gift_rev_r = round(gift_rev, 2)
    sc_rev_r = round(sc_rev, 2)
    guard_rev_r = round(guard_rev, 2)
    guard_gov_rev_r = round(guard_gov_rev, 2)
    guard_adm_rev_r = round(guard_adm_rev, 2)
    guard_cap_rev_r = round(guard_cap_rev, 2)
    total_rev_r = round(gift_rev_r + sc_rev_r + guard_rev_r, 2)

    return (
        DanmakuFileSummary(
            danmu_count=danmu_count,
            unique_user_keys=frozenset(unique_user_keys),
            user_names_map=user_names_map,
            all_user_names=frozenset(all_user_names),
            sc_count=sc_count,
            guard_count=guard_count,
            guard_governor_count=guard_governor_count,
            guard_admiral_count=guard_admiral_count,
            guard_captain_count=guard_captain_count,
            gift_count=gift_count,
            total_revenue_yuan=total_rev_r,
            gift_revenue_yuan=gift_rev_r,
            sc_revenue_yuan=sc_rev_r,
            guard_revenue_yuan=guard_rev_r,
            guard_governor_revenue_yuan=guard_gov_rev_r,
            guard_admiral_revenue_yuan=guard_adm_rev_r,
            guard_captain_revenue_yuan=guard_cap_rev_r,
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
        ),
        readable,
    )


def search_danmaku_xml_audience(path: str, query: str) -> List[DanmakuMatchItem]:
    """Search a single danmaku XML file for messages matching UID or username substring."""
    query_lower = (query or '').strip().lower()
    if not query_lower:
        return []
    cache_key = _stat_cache_key(path)
    if cache_key is None:
        return []

    hit, cached = _cache_get(cache_key)
    if hit:
        if cached is None or not _summary_might_match(cached, query_lower):
            return []

    summary, matches = _parse_file_for_summary_and_matches(path, query_lower=query_lower)
    if not hit:
        _cache_set(cache_key, summary)
    return matches
