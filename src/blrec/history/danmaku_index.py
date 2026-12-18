from __future__ import annotations

import html
import math
import os
import re
import threading
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Dict, Final, FrozenSet, List, Mapping, Optional, Sequence, Set, Tuple

from lxml import etree

__all__ = (
    'DanmakuFileSummary',
    'DanmakuMatchItem',
    'clear_danmaku_cache',
    'discover_session_danmaku_xmls',
    'search_danmaku_xml_audience',
    'summarize_danmaku_xml',
)

_MAX_CACHE_ENTRIES: Final[int] = 512

_XML_INVALID_CHARS: Final = re.compile(
    r'[^\x09\x0A\x0D\x20-\uD7FF\uE000-\uFFFD\U00010000-\U0010FFFF]'
)

_GUARD_LEVEL_NAMES: Final[Dict[str, str]] = {
    '1': '總督',
    '2': '提督',
    '3': '艦長',
}

_VALID_ROOT_TAGS: Final[FrozenSet[str]] = frozenset({'i'})
_SUPPORTED_EVENT_TAGS: Final[FrozenSet[str]] = frozenset({'d', 'sc', 'guard', 'gift'})


@dataclass(frozen=True)
class DanmakuFileSummary:
    danmu_count: int
    unique_user_keys: FrozenSet[str]
    user_names_map: Dict[str, str]
    all_user_names: FrozenSet[str] = frozenset()
    sc_count: int = 0
    guard_count: int = 0
    gift_count: int = 0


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


def clear_danmaku_cache() -> None:
    with _cache_lock:
        _summary_cache.clear()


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


def discover_session_danmaku_xmls(file_rows: Sequence[Any]) -> List[str]:
    """Discover existing .xml danmaku files for a session from its file rows.

    Collects explicit danmaku/xml paths and sibling `<stem>.xml` paths for video files,
    deduplicated by normalized absolute path, silently skipping missing/deleted files.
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
    return existing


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
        with open(path, 'rb') as fp:
            raw_bytes = fp.read()
    except OSError:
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
            extra_parts.append(f'¥{price}')
        if sc_time:
            extra_parts.append(f'{sc_time}s')
        return ('sc', time_sec, uid, user, text, ' · '.join(extra_parts), user_key)

    if tag == 'guard':
        level = (elem.get('level') or '').strip()
        giftname = (elem.get('giftname') or '').strip() or _GUARD_LEVEL_NAMES.get(level, '') or '上艦'
        count = (elem.get('count') or '').strip()
        text = f'{giftname} x{count}' if count and count != '1' else giftname
        extra_parts = []
        if level:
            extra_parts.append(f'Lv.{level}')
        price = (elem.get('price') or '').strip()
        if price and price != '0':
            extra_parts.append(price)
        return ('guard', time_sec, uid, user, text, ' · '.join(extra_parts), user_key)

    # gift
    giftname = (elem.get('giftname') or '').strip() or '禮物'
    giftcount = (elem.get('giftcount') or '').strip()
    text = f'{giftname} x{giftcount}' if giftcount else giftname
    cointype = (elem.get('cointype') or '').strip()
    price = (elem.get('price') or '').strip()
    extra_parts = []
    if cointype:
        extra_parts.append(cointype)
    if price and price != '0':
        extra_parts.append(price)
    return ('gift', time_sec, uid, user, text, ' '.join(extra_parts), user_key)


def _parse_file_for_summary_and_matches(
    path: str, query_lower: Optional[str] = None
) -> Tuple[Optional[DanmakuFileSummary], List[DanmakuMatchItem]]:
    root = _parse_xml_root(path)
    if root is None:
        return None, []

    danmu_count = 0
    sc_count = 0
    guard_count = 0
    gift_count = 0
    unique_user_keys: Set[str] = set()
    user_names_map: Dict[str, str] = {}
    all_user_names: Set[str] = set()
    matches: List[DanmakuMatchItem] = []

    for child in root:
        extracted = _extract_event(child)
        if extracted is None:
            continue
        kind, time_sec, uid, user, text, extra, user_key = extracted
        if kind == 'd':
            danmu_count += 1
        elif kind == 'sc':
            sc_count += 1
        elif kind == 'guard':
            guard_count += 1
        elif kind == 'gift':
            gift_count += 1
        if user_key:
            unique_user_keys.add(user_key)
            if user:
                user_names_map[user_key] = user
                all_user_names.add(user.lower())
        if query_lower is not None:
            uid_hit = bool(uid) and query_lower in uid.lower()
            user_hit = bool(user) and query_lower in user.lower()
            if uid_hit or user_hit:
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

    summary = DanmakuFileSummary(
        danmu_count=danmu_count,
        unique_user_keys=frozenset(unique_user_keys),
        user_names_map=user_names_map,
        all_user_names=frozenset(all_user_names),
        sc_count=sc_count,
        guard_count=guard_count,
        gift_count=gift_count,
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
