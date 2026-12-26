from __future__ import annotations

import asyncio
import os
import re
import subprocess
import sys
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional, Tuple

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel

from ...application import Application
from ...logging import get_recent_alerts

app: Application = None  # type: ignore  # bypass flake8 F821

router = APIRouter(
    prefix='/api/v1/logs',
    tags=['logs'],
)

_LOG_LINE_RE = re.compile(
    r'^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d{3}) \| (\w+)\s+\| ([^|]+) \| (\d*)\s*- (.*)$'
)
_LEVEL_RANK = {
    'TRACE': 5,
    'DEBUG': 10,
    'INFO': 20,
    'SUCCESS': 25,
    'WARNING': 30,
    'ERROR': 40,
    'CRITICAL': 50,
}
_TAIL_READ_LIMIT = 2 * 1024 * 1024  # 2 MiB max tail window
_MULTI_FILE_SCAN_LIMIT = 60


def _resolve_log_dir() -> str:
    settings = getattr(app, '_settings', None)
    if settings is None:
        mgr = getattr(app, '_settings_manager', None)
        settings = getattr(mgr, '_settings', None) or getattr(mgr, 'settings', None)
    raw_dir = getattr(getattr(settings, 'logging', None), 'log_dir', '') or ''
    if not raw_dir:
        return ''
    expanded = os.path.expanduser(raw_dir)
    if os.path.isabs(expanded):
        return os.path.abspath(expanded)
    # Resolve relative to settings file directory if available, else cwd
    settings_path = getattr(settings, '_path', None)
    if settings_path:
        base = os.path.dirname(os.path.abspath(settings_path))
        cand = os.path.abspath(os.path.join(base, expanded))
        if os.path.isdir(cand):
            return cand
    return os.path.abspath(expanded)


def _list_log_files(log_dir: str) -> List[Dict[str, Any]]:
    if not log_dir or not os.path.isdir(log_dir):
        return []
    items: List[Dict[str, Any]] = []
    for name in os.listdir(log_dir):
        if not name.endswith('.log'):
            continue
        full = os.path.join(log_dir, name)
        if not os.path.isfile(full):
            continue
        try:
            st = os.stat(full)
        except OSError:
            continue
        items.append({
            'name': name,
            'size': st.st_size,
            'mtime': datetime.fromtimestamp(st.st_mtime).strftime('%Y-%m-%d %H:%M:%S'),
            '_mtime_ts': st.st_mtime,
        })
    items.sort(key=lambda x: x['_mtime_ts'], reverse=True)
    for it in items:
        it.pop('_mtime_ts', None)
    return items


def _safe_log_path(log_dir: str, filename: str) -> str:
    if (
        not filename
        or not filename.endswith('.log')
        or '/' in filename
        or '\\' in filename
        or '..' in filename
    ):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail='Invalid log filename')
    real_dir = os.path.realpath(log_dir)
    candidate = os.path.realpath(os.path.join(real_dir, filename))
    if not candidate.startswith(real_dir + os.sep) or not os.path.isfile(candidate):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail='Log file not found')
    return candidate


def _read_tail_text(path: str, max_bytes: int = _TAIL_READ_LIMIT) -> str:
    size = os.path.getsize(path)
    with open(path, 'rb') as f:
        if size > max_bytes:
            f.seek(size - max_bytes)
            f.readline()  # discard partial first line
        data = f.read()
    return data.decode('utf-8', errors='replace')


def _parse_entries(text: str) -> List[Dict[str, Any]]:
    entries: List[Dict[str, Any]] = []
    for raw in text.splitlines():
        m = _LOG_LINE_RE.match(raw)
        if m:
            ts, lvl, src, rid, msg = m.groups()
            entries.append({
                'ts': ts,
                'level': lvl.upper(),
                'source': src.strip(),
                'room_id': rid.strip(),
                'text': msg,
                'raw': raw,
            })
        elif entries:
            entries[-1]['text'] += '\n' + raw
            entries[-1]['raw'] += '\n' + raw
        elif raw.strip():
            entries.append({
                'ts': '',
                'level': 'INFO',
                'source': '',
                'room_id': '',
                'text': raw,
                'raw': raw,
            })
    return entries


def _read_and_parse_tail(path: str) -> Tuple[os.stat_result, List[Dict[str, Any]]]:
    st = os.stat(path)
    text = _read_tail_text(path)
    entries = _parse_entries(text)
    return st, entries


def _filter_entries(
    entries: List[Dict[str, Any]],
    min_rank: Optional[int],
    kw: str,
) -> List[Dict[str, Any]]:
    if min_rank is not None:
        entries = [e for e in entries if _LEVEL_RANK.get(e['level'], 20) >= min_rank]
    if kw:
        entries = [e for e in entries if kw in e['raw'].lower()]
    return entries


def _collect_cross_file_tail(
    log_dir: str,
    files: List[Dict[str, Any]],
    lines: int,
    min_rank: Optional[int],
    kw: str,
) -> Dict[str, Any]:
    blrec_files = [item for item in files if item['name'].startswith('blrec_')]
    scan_pool = blrec_files if blrec_files else files

    chunks: List[List[Dict[str, Any]]] = []
    matched_files: List[str] = []
    collected = 0
    scanned = 0

    for item in scan_pool[:_MULTI_FILE_SCAN_LIMIT]:
        name = item['name']
        path = os.path.join(log_dir, name)
        if not os.path.isfile(path):
            continue
        try:
            text = _read_tail_text(path)
        except OSError:
            continue
        scanned += 1
        if kw and kw not in text.lower():
            continue
        entries = _filter_entries(_parse_entries(text), min_rank, kw)
        if not entries:
            continue
        matched_files.append(name)
        chunks.append(entries)
        collected += len(entries)
        if collected >= lines:
            break

    chunks.reverse()
    merged: List[Dict[str, Any]] = []
    for chunk in chunks:
        merged.extend(chunk)
    if len(merged) > lines:
        merged = merged[-lines:]

    newest = scan_pool[0]
    return {
        'file': matched_files[0] if matched_files else newest['name'],
        'size': newest['size'],
        'mtime': newest['mtime'],
        'total_returned': len(merged),
        'entries': merged,
        'cross_file': True,
        'files_scanned': scanned,
        'matched_files': matched_files,
    }


@router.get('/files')
async def get_log_files(limit: int = Query(30, ge=1, le=200)) -> Dict[str, Any]:
    log_dir = _resolve_log_dir()
    files = _list_log_files(log_dir)[:limit]
    return {'log_dir': log_dir, 'files': files}


@router.get('/alerts')
async def get_log_alerts(limit: int = Query(15, ge=1, le=50)) -> Dict[str, Any]:
    entries = get_recent_alerts(limit)
    return {'total_returned': len(entries), 'entries': entries}


@router.get('/tail')
async def get_log_tail(
    file: Optional[str] = Query(None),
    lines: int = Query(300, ge=20, le=2000),
    level: str = Query('ALL'),
    q: str = Query(''),
) -> Dict[str, Any]:
    log_dir = _resolve_log_dir()
    files = _list_log_files(log_dir)
    if not files:
        return {
            'file': '',
            'size': 0,
            'mtime': '',
            'total_returned': 0,
            'entries': [],
            'cross_file': not bool(file and file.strip()),
            'files_scanned': 0,
            'matched_files': [],
        }

    lvl_upper = (level or 'ALL').strip().upper()
    min_rank = _LEVEL_RANK[lvl_upper] if lvl_upper != 'ALL' and lvl_upper in _LEVEL_RANK else None
    kw = (q or '').strip().lower()

    target_name = (file or '').strip()
    if not target_name:
        return await asyncio.to_thread(
            _collect_cross_file_tail, log_dir, files, lines, min_rank, kw
        )

    path = _safe_log_path(log_dir, target_name)
    st, entries = await asyncio.to_thread(_read_and_parse_tail, path)
    entries = _filter_entries(entries, min_rank, kw)

    if len(entries) > lines:
        entries = entries[-lines:]

    return {
        'file': target_name,
        'size': st.st_size,
        'mtime': datetime.fromtimestamp(st.st_mtime).strftime('%Y-%m-%d %H:%M:%S'),
        'total_returned': len(entries),
        'entries': entries,
        'cross_file': False,
        'files_scanned': 1,
        'matched_files': [target_name] if entries else [],
    }


class OpenLogRequest(BaseModel):
    mode: Literal['file', 'folder'] = 'file'
    file: Optional[str] = None


def _launch_local_path(target_path: str, mode: Literal['file', 'folder'], select_file: bool) -> None:
    if sys.platform == 'win32':
        if mode == 'folder':
            if select_file:
                subprocess.Popen(['explorer.exe', '/select,', target_path])
            else:
                os.startfile(target_path)  # type: ignore[attr-defined]
            return
        try:
            os.startfile(target_path)  # type: ignore[attr-defined]
        except OSError as exc:
            # Windows ERROR_NO_ASSOCIATION (1155): fall back to Notepad for .log files
            if getattr(exc, 'winerror', None) == 1155:
                subprocess.Popen(['notepad.exe', target_path])
            else:
                raise
    elif sys.platform == 'darwin':
        if mode == 'folder' and select_file:
            subprocess.Popen(['open', '-R', target_path])
        else:
            subprocess.Popen(['open', target_path])
    else:
        open_target = os.path.dirname(target_path) if (mode == 'folder' and select_file) else target_path
        subprocess.Popen(['xdg-open', open_target])


@router.post('/open')
async def open_local_log(payload: OpenLogRequest) -> Dict[str, Any]:
    log_dir = _resolve_log_dir()
    if not log_dir or not os.path.isdir(log_dir):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail='找不到本機日誌資料夾',
        )

    requested_file = (payload.file or '').strip()
    resolved_name = ''
    target_path = log_dir
    select_file = False

    if requested_file:
        target_path = _safe_log_path(log_dir, requested_file)
        resolved_name = requested_file
        select_file = payload.mode == 'folder'
    elif payload.mode == 'file':
        files = _list_log_files(log_dir)
        if not files:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail='日誌資料夾內目前沒有任何 .log 檔案',
            )
        blrec_files = [item for item in files if item['name'].startswith('blrec_')]
        picked = blrec_files[0] if blrec_files else files[0]
        resolved_name = picked['name']
        target_path = _safe_log_path(log_dir, resolved_name)

    try:
        await asyncio.to_thread(_launch_local_path, target_path, payload.mode, select_file)
    except OSError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f'無法開啟本機路徑：{exc}',
        )

    return {
        'ok': True,
        'mode': payload.mode,
        'path': target_path,
        'file': resolved_name,
    }
