from __future__ import annotations

import ctypes
import os
import re
from contextlib import suppress
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .probe import AnomalyEvent, FileInspectionReport, inspect_media_file

_VIDEO_EXTS = frozenset(('.mp4', '.flv', '.ts', '.m4s'))
_RECYCLABLE_EXTS = frozenset(
    ('.mp4', '.flv', '.ts', '.m4s', '.xml', '.jpg', '.png', '.json', '.meta', '.jsonl', '.m3u8')
)
_SIDECAR_EXTS = ('.xml', '.jpg', '.png', '.jsonl', '.meta.json', '.flv.meta.json', '.mp4.meta.json')

# BililiveRecorder: 录制-60989-20261217-165812-123-标题.flv
_RE_BILILIVE = re.compile(r'录制-(\d+)-(\d{8})-(\d{6})')
# Generic YYYY-MM-DD_HH-MM-SS or YYYYMMDD-HHMMSS
_RE_DATE_DASH = re.compile(r'(\d{4})-(\d{2})-(\d{2})[_ -](\d{2})-(\d{2})-(\d{2})')
_RE_DATE_COMPACT = re.compile(r'(\d{4})(\d{2})(\d{2})[_ -](\d{2})(\d{2})(\d{2})')
_RE_ROOM_DIR = re.compile(r'^(\d{3,10})(?:\s*[-_]\s*(.+))?$')
_RE_ROOM_IN_NAME = re.compile(r'(?:blrec[_-]|录制-|room[_-])(\d{3,10})')


@dataclass
class SideSummary:
    label: str
    paths: List[str]
    files: List[FileInspectionReport] = field(default_factory=list)
    segment_count: int = 0
    all_readable: bool = False
    total_size: int = 0
    total_duration_sec: float = 0.0
    gap_count: int = 0
    total_gap_sec: float = 0.0
    backward_jump_count: int = 0
    dropout_sec_count: int = 0
    max_av_diff_sec: float = 0.0
    decode_error_count: int = 0
    health: str = 'damaged'  # 'clean' | 'minor' | 'damaged'
    anomalies: List[AnomalyEvent] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            'label': self.label,
            'paths': self.paths,
            'files': [f.to_dict() for f in self.files],
            'segment_count': self.segment_count,
            'all_readable': self.all_readable,
            'total_size': self.total_size,
            'total_duration_sec': self.total_duration_sec,
            'gap_count': self.gap_count,
            'total_gap_sec': self.total_gap_sec,
            'backward_jump_count': self.backward_jump_count,
            'dropout_sec_count': self.dropout_sec_count,
            'max_av_diff_sec': self.max_av_diff_sec,
            'decode_error_count': self.decode_error_count,
            'health': self.health,
            'anomalies': [a.to_dict() for a in self.anomalies],
        }


@dataclass
class ComparisonResult:
    winner: str  # 'left' | 'right' | 'tie'
    winner_label: str
    reason: str
    duration_diff_sec: float  # right - left
    left: SideSummary
    right: SideSummary

    def to_dict(self) -> Dict[str, Any]:
        return {
            'winner': self.winner,
            'winner_label': self.winner_label,
            'reason': self.reason,
            'duration_diff_sec': self.duration_diff_sec,
            'left': self.left.to_dict(),
            'right': self.right.to_dict(),
        }


def _aggregate_side(label: str, paths: Sequence[str], *, deep_verify: bool = False) -> SideSummary:
    norm_paths = [os.path.abspath(os.path.expanduser(p)) for p in paths if p and p.strip()]
    reports = [inspect_media_file(p, deep_verify=deep_verify) for p in norm_paths]
    summary = SideSummary(label=label, paths=norm_paths, files=reports, segment_count=len(reports))
    if not reports:
        summary.all_readable = False
        summary.health = 'damaged'
        return summary

    summary.all_readable = all(r.readable for r in reports)
    summary.total_size = sum(r.file_size for r in reports)
    summary.total_duration_sec = round(sum(r.duration_sec for r in reports), 3)
    summary.gap_count = sum(r.gap_count for r in reports)
    summary.total_gap_sec = round(sum(r.total_gap_sec for r in reports), 3)
    summary.backward_jump_count = sum(r.backward_jump_count for r in reports)
    summary.dropout_sec_count = sum(r.dropout_sec_count for r in reports)
    summary.max_av_diff_sec = round(max((r.av_diff_sec for r in reports), default=0.0), 3)
    summary.decode_error_count = sum(r.decode_error_count for r in reports)

    combined_anomalies: List[AnomalyEvent] = []
    for r in reports:
        combined_anomalies.extend(r.anomalies)
    summary.anomalies = combined_anomalies[:60]

    is_clean = (
        summary.all_readable
        and summary.segment_count == 1
        and summary.gap_count == 0
        and summary.backward_jump_count == 0
        and summary.dropout_sec_count == 0
        and summary.decode_error_count == 0
        and summary.max_av_diff_sec <= 0.35
    )
    if is_clean:
        summary.health = 'clean'
    elif (
        not summary.all_readable
        or summary.total_gap_sec >= 1.0
        or summary.decode_error_count > 0
        or summary.max_av_diff_sec > 1.0
    ):
        summary.health = 'damaged'
    else:
        summary.health = 'minor'
    return summary


def _describe_side_issues(side: SideSummary) -> str:
    parts: List[str] = []
    if not side.all_readable:
        parts.append('檔案損壞無法讀取')
    if side.segment_count > 1:
        parts.append(f'被切為 {side.segment_count} 段')
    if side.gap_count > 0:
        first_at = side.anomalies[0].at_hms if side.anomalies else ''
        at_note = f'（首處於 {first_at}）' if first_at else ''
        parts.append(f'出現 {side.gap_count} 處缺口共約 {side.total_gap_sec:.2f} 秒{at_note}')
    if side.backward_jump_count > 0:
        parts.append(f'時間軸倒退 {side.backward_jump_count} 次')
    if side.max_av_diff_sec > 0.35:
        parts.append(f'音畫總長相差 {side.max_av_diff_sec:.2f} 秒')
    if side.decode_error_count > 0:
        parts.append(f'局部解碼報錯 {side.decode_error_count} 處')
    if side.dropout_sec_count > 0:
        parts.append(f'嚴重掉幀 {side.dropout_sec_count} 秒')
    return '、'.join(parts) if parts else '有輕微異常'


def compare_recordings(
    left_paths: Sequence[str],
    right_paths: Sequence[str],
    *,
    left_label: str = '來源 A',
    right_label: str = 'blrec',
    deep_verify: bool = False,
) -> ComparisonResult:
    left = _aggregate_side(left_label, left_paths, deep_verify=deep_verify)
    right = _aggregate_side(right_label, right_paths, deep_verify=deep_verify)
    diff_sec = round(right.total_duration_sec - left.total_duration_sec, 3)

    # Gate 1: Readability
    if left.all_readable and not right.all_readable:
        return ComparisonResult(
            winner='left',
            winner_label=left_label,
            reason=f'{right_label} 檔案損壞或無法讀取，建議保留 {left_label}。',
            duration_diff_sec=diff_sec,
            left=left,
            right=right,
        )
    if right.all_readable and not left.all_readable:
        return ComparisonResult(
            winner='right',
            winner_label=right_label,
            reason=f'{left_label} 檔案損壞或無法讀取，建議保留 {right_label}。',
            duration_diff_sec=diff_sec,
            left=left,
            right=right,
        )
    if not left.all_readable and not right.all_readable:
        return ComparisonResult(
            winner='tie',
            winner_label='兩邊皆異常',
            reason='兩邊檔案都無法正常讀取，請檢查原始檔案狀態。',
            duration_diff_sec=diff_sec,
            left=left,
            right=right,
        )

    # Gate 2: Health (clean vs anomalies, or fewer/shorter anomalies)
    left_clean = left.health == 'clean'
    right_clean = right.health == 'clean'

    if left_clean and not right_clean:
        return ComparisonResult(
            winner='left',
            winner_label=left_label,
            reason=f'{right_label}{_describe_side_issues(right)}；{left_label} 全程 0 缺損，建議保留 {left_label}。',
            duration_diff_sec=diff_sec,
            left=left,
            right=right,
        )
    if right_clean and not left_clean:
        return ComparisonResult(
            winner='right',
            winner_label=right_label,
            reason=f'{left_label}{_describe_side_issues(left)}；{right_label} 全程 0 缺損，建議保留 {right_label}。',
            duration_diff_sec=diff_sec,
            left=left,
            right=right,
        )

    if not left_clean and not right_clean:
        # Both sides have issues: lower penalty tuple wins
        left_pen = (
            left.decode_error_count,
            round(left.total_gap_sec, 2),
            left.gap_count,
            max(0, left.segment_count - 1),
            left.backward_jump_count,
            round(left.max_av_diff_sec, 2),
            left.dropout_sec_count,
        )
        right_pen = (
            right.decode_error_count,
            round(right.total_gap_sec, 2),
            right.gap_count,
            max(0, right.segment_count - 1),
            right.backward_jump_count,
            round(right.max_av_diff_sec, 2),
            right.dropout_sec_count,
        )
        if left_pen < right_pen:
            return ComparisonResult(
                winner='left',
                winner_label=left_label,
                reason=f'兩邊皆有瑕疵，但 {left_label} 缺損較少（{left_label}：{_describe_side_issues(left)}；{right_label}：{_describe_side_issues(right)}），建議優先參考 {left_label}。',
                duration_diff_sec=diff_sec,
                left=left,
                right=right,
            )
        if right_pen < left_pen:
            return ComparisonResult(
                winner='right',
                winner_label=right_label,
                reason=f'兩邊皆有瑕疵，但 {right_label} 缺損較少（{right_label}：{_describe_side_issues(right)}；{left_label}：{_describe_side_issues(left)}），建議優先參考 {right_label}。',
                duration_diff_sec=diff_sec,
                left=left,
                right=right,
            )

    # Gate 3: Equally healthy -> longer total duration wins!
    if abs(diff_sec) >= 0.05:
        if diff_sec > 0:
            return ComparisonResult(
                winner='right',
                winner_label=right_label,
                reason=f'兩邊皆無中間缺損，{right_label} 總時長多 {abs(diff_sec):.2f} 秒（屬正常頭尾差異），建議保留 {right_label}。',
                duration_diff_sec=diff_sec,
                left=left,
                right=right,
            )
        return ComparisonResult(
            winner='left',
            winner_label=left_label,
            reason=f'兩邊皆無中間缺損，{left_label} 總時長多 {abs(diff_sec):.2f} 秒（屬正常頭尾差異），建議保留 {left_label}。',
            duration_diff_sec=diff_sec,
            left=left,
            right=right,
        )

    return ComparisonResult(
        winner='tie',
        winner_label='兩邊皆完整',
        reason='兩邊皆無中間缺損且總時長幾乎一致（差距小於 0.05 秒），擇一保留即可。',
        duration_diff_sec=diff_sec,
        left=left,
        right=right,
    )


@dataclass
class _ScannedFile:
    path: str
    room_id: Optional[int]
    streamer_hint: str
    start_ts: float
    size: int


@dataclass
class PairedSession:
    pair_id: str
    room_id: Optional[int]
    streamer_hint: str
    start_ts: float
    start_diff_sec: float
    left_paths: List[str]
    right_paths: List[str]
    left_size: int
    right_size: int

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _extract_file_meta(path: str) -> _ScannedFile:
    name = os.path.basename(path)
    parent = os.path.basename(os.path.dirname(path))
    room_id: Optional[int] = None
    streamer_hint = ''
    start_ts: Optional[float] = None

    m_bili = _RE_BILILIVE.search(name)
    if m_bili:
        room_id = int(m_bili.group(1))
        try:
            dt = datetime.strptime(m_bili.group(2) + m_bili.group(3), '%Y%m%d%H%M%S')
            start_ts = dt.timestamp()
        except ValueError:
            pass

    if start_ts is None:
        m_dash = _RE_DATE_DASH.search(name)
        if m_dash:
            with suppress(ValueError):
                dt = datetime(
                    int(m_dash.group(1)),
                    int(m_dash.group(2)),
                    int(m_dash.group(3)),
                    int(m_dash.group(4)),
                    int(m_dash.group(5)),
                    int(m_dash.group(6)),
                )
                start_ts = dt.timestamp()

    if start_ts is None:
        m_cmp = _RE_DATE_COMPACT.search(name)
        if m_cmp:
            with suppress(ValueError):
                dt = datetime(
                    int(m_cmp.group(1)),
                    int(m_cmp.group(2)),
                    int(m_cmp.group(3)),
                    int(m_cmp.group(4)),
                    int(m_cmp.group(5)),
                    int(m_cmp.group(6)),
                )
                start_ts = dt.timestamp()

    m_dir = _RE_ROOM_DIR.match(parent)
    if m_dir:
        if room_id is None:
            room_id = int(m_dir.group(1))
        if m_dir.group(2):
            streamer_hint = m_dir.group(2).strip()

    if room_id is None:
        m_name = _RE_ROOM_IN_NAME.search(name)
        if m_name:
            room_id = int(m_name.group(1))

    st = os.stat(path)
    if start_ts is None:
        start_ts = float(st.st_mtime)

    return _ScannedFile(
        path=os.path.abspath(path),
        room_id=room_id,
        streamer_hint=streamer_hint,
        start_ts=start_ts,
        size=int(st.st_size),
    )


def _scan_video_files(root_dir: str) -> List[_ScannedFile]:
    results: List[_ScannedFile] = []
    if not root_dir or not os.path.isdir(root_dir):
        return results
    for dirpath, _dirnames, filenames in os.walk(root_dir):
        for fname in filenames:
            lower = fname.lower()
            if lower.endswith(('.part.mp4', '.moving', '.tmp')):
                continue
            _, ext = os.path.splitext(lower)
            if ext not in _VIDEO_EXTS:
                continue
            fpath = os.path.join(dirpath, fname)
            with suppress(OSError):
                results.append(_extract_file_meta(fpath))
    return results


def _group_side_sessions(files: Sequence[_ScannedFile], gap_sec: int = 1800) -> List[List[_ScannedFile]]:
    """Group multi-segment recordings from the same room within gap_sec into one session."""
    by_room: Dict[Optional[int], List[_ScannedFile]] = {}
    for f in files:
        by_room.setdefault(f.room_id, []).append(f)

    sessions: List[List[_ScannedFile]] = []
    for room_id, room_files in by_room.items():
        room_files.sort(key=lambda x: x.start_ts)
        if room_id is None:
            for rf in room_files:
                sessions.append([rf])
            continue
        cur: List[_ScannedFile] = []
        for rf in room_files:
            if not cur or (rf.start_ts - cur[-1].start_ts) <= gap_sec:
                cur.append(rf)
            else:
                sessions.append(cur)
                cur = [rf]
        if cur:
            sessions.append(cur)
    return sessions


def pair_recording_folders(
    left_dir: str,
    right_dir: str,
    *,
    max_start_diff_sec: int = 600,
    limit: int = 50,
) -> Dict[str, Any]:
    left_root = os.path.abspath(os.path.expanduser(left_dir.strip())) if left_dir.strip() else ''
    right_root = os.path.abspath(os.path.expanduser(right_dir.strip())) if right_dir.strip() else ''

    if not left_root or not os.path.isdir(left_root):
        raise ValueError(f'對照資料夾（來源 A）不存在：{left_dir}')
    if not right_root or not os.path.isdir(right_root):
        raise ValueError(f'本機錄播資料夾（來源 B）不存在：{right_dir}')

    left_sessions = _group_side_sessions(_scan_video_files(left_root))
    right_sessions = _group_side_sessions(_scan_video_files(right_root))

    used_right: set = set()
    pairs: List[PairedSession] = []

    for l_sess in left_sessions:
        l_room = l_sess[0].room_id
        l_start = l_sess[0].start_ts
        best_idx: Optional[int] = None
        best_diff: float = float(max_start_diff_sec) + 1.0

        for idx, r_sess in enumerate(right_sessions):
            if idx in used_right:
                continue
            r_room = r_sess[0].room_id
            if l_room is not None and r_room is not None and l_room != r_room:
                continue
            diff = abs(l_start - r_sess[0].start_ts)
            if diff <= max_start_diff_sec and diff < best_diff:
                best_diff = diff
                best_idx = idx

        if best_idx is not None:
            used_right.add(best_idx)
            r_sess = right_sessions[best_idx]
            streamer = next(
                (x.streamer_hint for x in (*r_sess, *l_sess) if x.streamer_hint),
                '',
            )
            room_val = l_room if l_room is not None else r_sess[0].room_id
            pair_id = f"{room_val or 'unknown'}_{int(min(l_start, r_sess[0].start_ts))}"
            pairs.append(
                PairedSession(
                    pair_id=pair_id,
                    room_id=room_val,
                    streamer_hint=streamer,
                    start_ts=min(l_start, r_sess[0].start_ts),
                    start_diff_sec=round(best_diff, 1),
                    left_paths=[f.path for f in l_sess],
                    right_paths=[f.path for f in r_sess],
                    left_size=sum(f.size for f in l_sess),
                    right_size=sum(f.size for f in r_sess),
                )
            )

    pairs.sort(key=lambda p: p.start_ts, reverse=True)
    total_pairs = len(pairs)
    return {
        'left_dir': left_root,
        'right_dir': right_root,
        'pairs': [p.to_dict() for p in pairs[: max(1, int(limit))]],
        'total_pairs': total_pairs,
        'unpaired_left': max(0, len(left_sessions) - total_pairs),
        'unpaired_right': max(0, len(right_sessions) - total_pairs),
    }


def _collect_sidecars(video_path: str) -> List[str]:
    stem, _ext = os.path.splitext(video_path)
    found: List[str] = []
    for ext in _SIDECAR_EXTS:
        cand = stem + ext
        if os.path.isfile(cand):
            found.append(cand)
    return found


def _send_to_windows_recycle_bin(paths: Sequence[str]) -> Tuple[bool, str]:
    if os.name != 'nt':
        return False, '目前僅支援 Windows 資源回收桶安全刪除'

    from ctypes import wintypes

    class _SHFILEOPSTRUCTW(ctypes.Structure):
        _fields_ = [
            ('hwnd', wintypes.HWND),
            ('wFunc', wintypes.UINT),
            ('pFrom', wintypes.LPCWSTR),
            ('pTo', wintypes.LPCWSTR),
            ('fFlags', ctypes.c_uint16),
            ('fAnyOperationsAborted', wintypes.BOOL),
            ('hNameMappings', wintypes.LPVOID),
            ('lpszProgressTitle', wintypes.LPCWSTR),
        ]

    FO_DELETE = 3
    FOF_SILENT = 0x0004
    FOF_NOCONFIRMATION = 0x0010
    FOF_ALLOWUNDO = 0x0040
    FOF_NOERRORUI = 0x0400

    p_from = '\0'.join(paths) + '\0\0'
    op = _SHFILEOPSTRUCTW()
    op.hwnd = None
    op.wFunc = FO_DELETE
    op.pFrom = p_from
    op.pTo = None
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI
    op.fAnyOperationsAborted = False
    op.hNameMappings = None
    op.lpszProgressTitle = None

    shell32 = ctypes.windll.shell32
    res = shell32.SHFileOperationW(ctypes.byref(op))
    if res != 0:
        return False, f'Windows 移至資源回收桶失敗（錯誤碼 {res}）'
    if op.fAnyOperationsAborted:
        return False, '移至資源回收桶作業被中止'
    return True, ''


def move_files_to_recycle_bin(
    paths: Sequence[str],
    *,
    include_sidecars: bool = True,
) -> Dict[str, Any]:
    targets: List[str] = []
    seen: set = set()
    skipped: List[Dict[str, str]] = []

    for raw in paths:
        if not raw or not str(raw).strip():
            continue
        abs_p = os.path.abspath(os.path.expanduser(str(raw).strip()))
        if not os.path.isfile(abs_p):
            skipped.append({'path': abs_p, 'reason': '檔案不存在'})
            continue
        _, ext = os.path.splitext(abs_p.lower())
        if ext not in _RECYCLABLE_EXTS:
            skipped.append({'path': abs_p, 'reason': f'不允許移除非錄播檔案類型（{ext}）'})
            continue
        norm = os.path.normcase(abs_p)
        if norm not in seen:
            seen.add(norm)
            targets.append(abs_p)
        if include_sidecars and ext in _VIDEO_EXTS:
            for sc in _collect_sidecars(abs_p):
                sc_norm = os.path.normcase(sc)
                if sc_norm not in seen:
                    seen.add(sc_norm)
                    targets.append(sc)

    if not targets:
        return {'recycled': [], 'skipped': skipped, 'message': '沒有可移至資源回收桶的檔案'}

    ok, err = _send_to_windows_recycle_bin(targets)
    if not ok:
        raise RuntimeError(err)

    return {
        'recycled': targets,
        'skipped': skipped,
        'message': f'已將 {len(targets)} 個檔案移至資源回收桶（可隨時還原）',
    }
