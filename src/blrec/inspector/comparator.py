from __future__ import annotations

import ctypes
import os
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from contextlib import suppress
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .probe import (
    AnomalyEvent,
    FileInspectionReport,
    format_hms,
    inspect_media_file,
    probe_media_duration_sec,
    probe_media_info,
)

_VIDEO_EXTS = frozenset(('.mp4', '.flv', '.ts', '.m4s'))
_VIDEO_EXT_PRIORITY = {'.mp4': 0, '.m4s': 1, '.ts': 2, '.flv': 3}
_MPV_PREVIEW_EXTS = frozenset(('.mp4', '.flv', '.m4s', '.mkv', '.ts', '.m3u8'))
_RECYCLABLE_EXTS = frozenset(
    (
        '.mp4',
        '.flv',
        '.m4s',
        '.mkv',
        '.ts',
        '.m3u8',
        '.xml',
        '.gz',
        '.json',
        '.jsonl',
        '.meta',
        '.jpg',
        '.jpeg',
        '.png',
        '.webp',
    )
)
_SIDECAR_EXTS = ('.xml', '.jpg', '.png', '.jsonl', '.meta.json', '.flv.meta.json', '.mp4.meta.json')

_WINDOWS_SYSTEM_ROOT_DIRS = (
    '/windows',
    '/program files',
    '/program files (x86)',
    '/programdata',
    '/system volume information',
    '/$recycle.bin',
    '/recovery',
)
_POSIX_SYSTEM_ROOT_DIRS = (
    '/etc',
    '/bin',
    '/sbin',
    '/usr',
    '/boot',
    '/sys',
    '/proc',
    '/dev',
    '/system',
)


def _is_drive_or_fs_root(path: str) -> bool:
    cleaned = os.path.normpath(path)
    drive, tail = os.path.splitdrive(cleaned)
    if drive and tail in ('', '\\', '/'):
        return True
    return os.path.dirname(cleaned) == cleaned


def _check_system_or_root_path(abs_path: str, *, action_label: str) -> None:
    candidates = [abs_path]
    with suppress(OSError):
        real_p = os.path.realpath(abs_path)
        if real_p and real_p != abs_path:
            candidates.append(real_p)

    env_prefixes: List[str] = []
    for env_key in ('SystemRoot', 'WINDIR', 'ProgramFiles', 'ProgramFiles(x86)', 'ProgramData'):
        val = (os.environ.get(env_key) or '').strip()
        if val:
            env_prefixes.append(os.path.normcase(os.path.normpath(os.path.abspath(val))))

    for cand in candidates:
        if _is_drive_or_fs_root(cand):
            raise ValueError(f'禁止對磁碟根目錄執行{action_label}：{abs_path}')
        norm = os.path.normcase(os.path.normpath(cand))
        for prefix in env_prefixes:
            if norm == prefix or norm.startswith(prefix + os.sep):
                raise ValueError(f'禁止對系統目錄內的路徑執行{action_label}：{abs_path}')
        drive, tail = os.path.splitdrive(cand)
        tail_unix = tail.replace('\\', '/').lower()
        for sys_dir in _WINDOWS_SYSTEM_ROOT_DIRS:
            if tail_unix == sys_dir or tail_unix.startswith(sys_dir + '/'):
                raise ValueError(f'禁止對系統目錄內的路徑執行{action_label}：{abs_path}')
        if not drive and os.name != 'nt':
            for sys_dir in _POSIX_SYSTEM_ROOT_DIRS:
                if tail_unix == sys_dir or tail_unix.startswith(sys_dir + '/'):
                    raise ValueError(f'禁止對系統目錄內的路徑執行{action_label}：{abs_path}')


def _validate_inspector_target_path(
    raw_path: str,
    allowed_exts: frozenset,
    *,
    action_label: str,
) -> str:
    cleaned = str(raw_path or '').strip().strip('"').strip("'")
    if not cleaned:
        raise ValueError(f'請提供有效的檔案路徑以執行{action_label}')
    abs_p = os.path.abspath(os.path.expanduser(cleaned))
    _check_system_or_root_path(abs_p, action_label=action_label)
    if os.path.isdir(abs_p):
        raise ValueError(f'不允許對資料夾本身執行{action_label}：{abs_p}')
    _, ext = os.path.splitext(abs_p.lower())
    if ext not in allowed_exts:
        raise ValueError(f'不允許對此檔案類型執行{action_label}（{ext or "無副檔名"}）')
    return abs_p

# Bitrate tie-break thresholds (avoid false triggers from ~1-2% FLV/MP4 container overhead)
_BITRATE_REL_THRESHOLD = 0.05
_BITRATE_ABS_THRESHOLD_BPS = 150_000
_BITRATE_MAJOR_REL_THRESHOLD = 0.15

# Duration discrepancy thresholds between two sides of the same broadcast
_NORMAL_HEAD_TAIL_DIFF_SEC = 20.0
_SEVERE_DURATION_DIFF_SEC = 300.0
_SEVERE_DURATION_REL_MIN_SEC = 60.0
_SEVERE_DURATION_REL_RATIO = 0.05

# Multi-segment session grouping bounds
_MAX_SEGMENT_DURATION_SEC = 18 * 3600.0
_REMUX_OVERLAP_TOLERANCE_SEC = 180.0
_RECONNECT_UNCONDITIONAL_GAP_SEC = 600.0

# BililiveRecorder: 录制-60989-20261217-165812-123-标题.flv / 錄製-...
_RE_BILILIVE = re.compile(r'[录錄][制製]-(\d+)-(\d{8})-(\d{6})(?:-\d+)?[-_\s]*(.*)')
# Chinese date: 2026年12月17日200218 or 2026年12月17日 20-02-18
_RE_DATE_ZH = re.compile(
    r'(\d{4})年(\d{1,2})月(\d{1,2})日[_ \t-]*(\d{2})[:：-]?(\d{2})[:：-]?(\d{2})'
)
# Generic YYYY-MM-DD_HH-MM-SS or YYYYMMDD-HHMMSS
_RE_DATE_DASH = re.compile(r'(\d{4})-(\d{2})-(\d{2})[_ -](\d{2})-(\d{2})-(\d{2})')
_RE_DATE_COMPACT = re.compile(r'(\d{4})(\d{2})(\d{2})[_ -](\d{2})(\d{2})(\d{2})')
_RE_ROOM_DIR = re.compile(r'^(\d{3,10})(?:\s*[-_]\s*(.+))?$')
_RE_ROOM_IN_NAME = re.compile(r'(?:blrec[_-]|[录錄][制製]-|room[_-])(\d{3,10})')
_RE_BRACKET_STREAMER = re.compile(r'^【([^】]{1,40})】')
_RE_COMPRESSED_SUFFIX = re.compile(r'(?:\s+cmp|_cmp|-cmp|\[compressed\]|【compressed】)$', re.IGNORECASE)
_RE_CLIP_SUFFIX = re.compile(
    r'-\d{2}\.\d{2}\.\d{2}(?:\.\d{1,3})?-\d{2}\.\d{2}\.\d{2}(?:\.\d{1,3})?(?:-seg\d+)?$',
    re.IGNORECASE,
)
_RE_XML_LIVE_START = re.compile(r'<live_start_time>\s*([^<\s][^<]*?)\s*</live_start_time>')

_LIVE_START_SAME_TOLERANCE_SEC = 30.0
_BOUNDARY_PRE_TOLERANCE_SEC = 20.0


def _format_bitrate(bps: int) -> str:
    if bps <= 0:
        return '-'
    if bps >= 1_000_000:
        return f'{bps / 1_000_000:.2f} Mbps'
    return f'{bps / 1_000:.0f} kbps'


def _format_duration_zh(seconds: float) -> str:
    sec = max(0.0, float(seconds))
    if sec < 60.0:
        return f'{sec:.2f} 秒'
    total_int = int(round(sec))
    h, rem = divmod(total_int, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f'{h} 小時 {m} 分 {s} 秒（{sec:.1f} 秒）'
    return f'{m} 分 {s} 秒（{sec:.1f} 秒）'


@dataclass
class SideSummary:
    label: str
    paths: List[str]
    files: List[FileInspectionReport] = field(default_factory=list)
    segment_count: int = 0
    all_readable: bool = False
    total_size: int = 0
    total_duration_sec: float = 0.0
    avg_bitrate_bps: int = 0
    avg_video_bitrate_bps: int = 0
    gap_count: int = 0
    total_gap_sec: float = 0.0
    discontinuity_count: int = 0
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
            'avg_bitrate_bps': self.avg_bitrate_bps,
            'avg_video_bitrate_bps': self.avg_video_bitrate_bps,
            'gap_count': self.gap_count,
            'total_gap_sec': self.total_gap_sec,
            'discontinuity_count': self.discontinuity_count,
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
    bitrate_diff_bps: int  # right - left
    bitrate_ratio: float
    left: SideSummary
    right: SideSummary

    def to_dict(self) -> Dict[str, Any]:
        return {
            'winner': self.winner,
            'winner_label': self.winner_label,
            'reason': self.reason,
            'duration_diff_sec': self.duration_diff_sec,
            'bitrate_diff_bps': self.bitrate_diff_bps,
            'bitrate_ratio': self.bitrate_ratio,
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
    if summary.total_duration_sec > 0 and summary.total_size > 0:
        summary.avg_bitrate_bps = int(round((summary.total_size * 8.0) / summary.total_duration_sec))
    else:
        br_weighted = sum(r.overall_bitrate_bps * max(r.duration_sec, 1.0) for r in reports if r.overall_bitrate_bps > 0)
        br_dur = sum(max(r.duration_sec, 1.0) for r in reports if r.overall_bitrate_bps > 0)
        summary.avg_bitrate_bps = int(round(br_weighted / br_dur)) if br_dur > 0 else 0

    v_weighted = sum(r.video_bitrate_bps * max(r.duration_sec, 1.0) for r in reports if r.video_bitrate_bps > 0)
    v_dur = sum(max(r.duration_sec, 1.0) for r in reports if r.video_bitrate_bps > 0)
    summary.avg_video_bitrate_bps = int(round(v_weighted / v_dur)) if v_dur > 0 else 0

    summary.gap_count = sum(r.gap_count for r in reports)
    summary.total_gap_sec = round(sum(r.total_gap_sec for r in reports), 3)
    summary.discontinuity_count = sum(r.discontinuity_count for r in reports)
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
        and summary.discontinuity_count == 0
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
        gap_evs = [a for a in side.anomalies if a.kind == 'gap']
        first_at = gap_evs[0].at_hms if gap_evs else ''
        at_note = f'（首處於 {first_at}）' if first_at else ''
        parts.append(f'出現 {side.gap_count} 處缺口共約 {side.total_gap_sec:.2f} 秒{at_note}')
    if side.discontinuity_count > 0:
        disc_evs = [a for a in side.anomalies if a.kind == 'discontinuity']
        first_at = disc_evs[0].at_hms if disc_evs else ''
        at_note = f'（首處於 {first_at}）' if first_at else ''
        parts.append(f'中途有 {side.discontinuity_count} 處串流斷點{at_note}')
    if side.backward_jump_count > 0:
        parts.append(f'時間軸倒退 {side.backward_jump_count} 次')
    if side.max_av_diff_sec > 0.35:
        parts.append(f'音畫總長相差 {side.max_av_diff_sec:.2f} 秒')
    if side.decode_error_count > 0:
        parts.append(f'局部解碼報錯 {side.decode_error_count} 處')
    if side.dropout_sec_count > 0:
        parts.append(f'嚴重掉幀 {side.dropout_sec_count} 秒')
    shortfall_evs = [a for a in side.anomalies if a.kind == 'duration_shortfall']
    if shortfall_evs:
        sf = shortfall_evs[0]
        parts.append(f'總時長短少 {_format_duration_zh(sf.duration_sec)}（疑漏錄片段或提前結束）')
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
    br_diff = right.avg_bitrate_bps - left.avg_bitrate_bps
    min_br = min(left.avg_bitrate_bps, right.avg_bitrate_bps)
    max_br = max(left.avg_bitrate_bps, right.avg_bitrate_bps)
    br_ratio = round(max_br / min_br, 3) if min_br > 0 else 1.0

    def _result(winner: str, winner_label: str, reason: str) -> ComparisonResult:
        return ComparisonResult(
            winner=winner,
            winner_label=winner_label,
            reason=reason,
            duration_diff_sec=diff_sec,
            bitrate_diff_bps=br_diff,
            bitrate_ratio=br_ratio,
            left=left,
            right=right,
        )

    # Gate 1: Readability
    if left.all_readable and not right.all_readable:
        return _result('left', left_label, f'{right_label} 檔案損壞或無法讀取，建議保留 {left_label}。')
    if right.all_readable and not left.all_readable:
        return _result('right', right_label, f'{left_label} 檔案損壞或無法讀取，建議保留 {right_label}。')
    if not left.all_readable and not right.all_readable:
        return _result('tie', '兩邊皆異常', '兩邊檔案都無法正常讀取，請檢查原始檔案狀態。')

    # Cross-side duration discrepancy check: large shortfalls must never be reported as "clean"
    abs_diff = abs(diff_sec)
    longer_dur = max(left.total_duration_sec, right.total_duration_sec)
    is_severe_shortfall = False
    is_moderate_shortfall = False
    shorter_side: Optional[SideSummary] = None
    if longer_dur > 0.0 and abs_diff > _NORMAL_HEAD_TAIL_DIFF_SEC:
        shorter_side = left if diff_sec > 0 else right
        longer_label = right_label if diff_sec > 0 else left_label
        is_severe_shortfall = abs_diff >= _SEVERE_DURATION_DIFF_SEC or (
            abs_diff >= _SEVERE_DURATION_REL_MIN_SEC
            and (abs_diff / longer_dur) >= _SEVERE_DURATION_REL_RATIO
        )
        is_moderate_shortfall = not is_severe_shortfall
        if is_severe_shortfall:
            shorter_side.health = 'damaged'
            shortfall_detail = (
                f'總時長比 {longer_label} 短少 {_format_duration_zh(abs_diff)}，'
                '疑似中途斷錄、提前結束或漏算續錄分段'
            )
        else:
            if shorter_side.health == 'clean':
                shorter_side.health = 'minor'
            shortfall_detail = (
                f'總時長比 {longer_label} 短少 {_format_duration_zh(abs_diff)}，'
                '超出正常開關播頭尾誤差，請確認是否漏錄開頭或結尾'
            )
        shorter_side.anomalies = (
            shorter_side.anomalies
            + [
                AnomalyEvent(
                    at_sec=round(shorter_side.total_duration_sec, 3),
                    at_hms=format_hms(shorter_side.total_duration_sec),
                    track='時長比對',
                    kind='duration_shortfall',
                    duration_sec=round(abs_diff, 3),
                    detail=shortfall_detail,
                )
            ]
        )[:60]

    # Gate 2: Health (no damage / gaps / severe shortfall first)
    left_clean = left.health == 'clean'
    right_clean = right.health == 'clean'

    # If the only blemish is a moderate (1–5 min) head/tail shortfall and the shorter side
    # has a dramatically higher bitrate (e.g. 原畫 vs 二壓, >=15%), allow Gate 3 to weigh bitrate first.
    major_bitrate_override = (
        is_moderate_shortfall
        and shorter_side is not None
        and shorter_side.segment_count == 1
        and shorter_side.gap_count == 0
        and shorter_side.discontinuity_count == 0
        and shorter_side.backward_jump_count == 0
        and shorter_side.dropout_sec_count == 0
        and shorter_side.decode_error_count == 0
        and shorter_side.max_av_diff_sec <= 0.35
        and min_br > 0
        and abs(br_diff) >= _BITRATE_ABS_THRESHOLD_BPS
        and (abs(br_diff) / min_br) >= _BITRATE_MAJOR_REL_THRESHOLD
        and ((shorter_side is left and br_diff < 0) or (shorter_side is right and br_diff > 0))
    )

    if not major_bitrate_override:
        if left_clean and not right_clean:
            return _result(
                'left',
                left_label,
                f'{right_label}{_describe_side_issues(right)}；{left_label} 全程 0 缺損，建議保留 {left_label}。',
            )
        if right_clean and not left_clean:
            return _result(
                'right',
                right_label,
                f'{left_label}{_describe_side_issues(left)}；{right_label} 全程 0 缺損，建議保留 {right_label}。',
            )

    if not left_clean and not right_clean:
        left_sf = sum(a.duration_sec for a in left.anomalies if a.kind == 'duration_shortfall')
        right_sf = sum(a.duration_sec for a in right.anomalies if a.kind == 'duration_shortfall')
        # Both sides have issues: severe duration shortfall & lower defect penalty tuple wins
        left_pen = (
            round(left_sf, 2) if is_severe_shortfall else 0.0,
            left.decode_error_count,
            round(left.total_gap_sec, 2),
            left.gap_count,
            max(0, left.segment_count - 1),
            left.discontinuity_count,
            round(left_sf, 2),
            left.backward_jump_count,
            round(left.max_av_diff_sec, 2),
            left.dropout_sec_count,
        )
        right_pen = (
            round(right_sf, 2) if is_severe_shortfall else 0.0,
            right.decode_error_count,
            round(right.total_gap_sec, 2),
            right.gap_count,
            max(0, right.segment_count - 1),
            right.discontinuity_count,
            round(right_sf, 2),
            right.backward_jump_count,
            round(right.max_av_diff_sec, 2),
            right.dropout_sec_count,
        )
        if left_pen < right_pen:
            return _result(
                'left',
                left_label,
                f'兩邊皆有瑕疵，但 {left_label} 缺損較少（{left_label}：{_describe_side_issues(left)}；{right_label}：{_describe_side_issues(right)}），建議優先參考 {left_label}。',
            )
        if right_pen < left_pen:
            return _result(
                'right',
                right_label,
                f'兩邊皆有瑕疵，但 {right_label} 缺損較少（{right_label}：{_describe_side_issues(right)}；{left_label}：{_describe_side_issues(left)}），建議優先參考 {right_label}。',
            )

    # Gate 3: Higher bitrate wins before small head/tail duration differences
    if min_br > 0 and abs(br_diff) >= _BITRATE_ABS_THRESHOLD_BPS:
        rel_diff = abs(br_diff) / min_br
        if rel_diff >= _BITRATE_REL_THRESHOLD:
            pct = int(round(rel_diff * 100))
            emphasis = '明顯' if rel_diff >= _BITRATE_MAJOR_REL_THRESHOLD else ''
            if br_diff > 0:
                short_note = (
                    f'（但須注意 {right_label} 比 {left_label} 短少 {_format_duration_zh(abs_diff)}）'
                    if (shorter_side is right and is_moderate_shortfall)
                    else ''
                )
                return _result(
                    'right',
                    right_label,
                    f'兩邊皆無破損，但 {right_label} 碼率{emphasis}更高（{_format_bitrate(right.avg_bitrate_bps)} vs {_format_bitrate(left.avg_bitrate_bps)}，高出 {pct}%）{short_note}，優先建議保留 {right_label}。',
                )
            short_note = (
                f'（但須注意 {left_label} 比 {right_label} 短少 {_format_duration_zh(abs_diff)}）'
                if (shorter_side is left and is_moderate_shortfall)
                else ''
            )
            return _result(
                'left',
                left_label,
                f'兩邊皆無破損，但 {left_label} 碼率{emphasis}更高（{_format_bitrate(left.avg_bitrate_bps)} vs {_format_bitrate(right.avg_bitrate_bps)}，高出 {pct}%）{short_note}，優先建議保留 {left_label}。',
            )

    # Gate 4: Equally healthy & comparable bitrate -> longer total duration wins
    if abs_diff >= 0.05:
        diff_note = (
            '屬正常頭尾差異'
            if abs_diff <= _NORMAL_HEAD_TAIL_DIFF_SEC
            else '超出正常頭尾差異，疑漏錄片段或提前結束'
        )
        if diff_sec > 0:
            return _result(
                'right',
                right_label,
                f'兩邊內部皆無破損且碼率相當，{right_label} 總時長多 {_format_duration_zh(abs_diff)}（{diff_note}），建議保留 {right_label}。',
            )
        return _result(
            'left',
            left_label,
            f'兩邊內部皆無破損且碼率相當，{left_label} 總時長多 {_format_duration_zh(abs_diff)}（{diff_note}），建議保留 {left_label}。',
        )

    return _result(
        'tie',
        '兩邊皆完整',
        '兩邊皆無中間缺損，碼率與總時長幾乎一致（時長差小於 0.05 秒），擇一保留即可。',
    )


@dataclass
class _ScannedFile:
    path: str
    room_id: Optional[int]
    streamer_hint: str
    title_hint: str
    start_ts: float
    has_parsed_time: bool
    size: int
    mtime: float = 0.0
    live_start_time: Optional[float] = None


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
    live_start_time: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _is_subpath(child: str, parent: str) -> bool:
    c = os.path.normcase(os.path.abspath(child))
    p = os.path.normcase(os.path.abspath(parent))
    if c == p:
        return True
    try:
        return os.path.commonpath([c, p]) == p
    except ValueError:
        return False


def _normalize_title_hint(raw: str) -> str:
    text = re.sub(r'\s+', ' ', raw).strip(' -_　')
    text = _RE_COMPRESSED_SUFFIX.sub('', text).strip(' -_　')
    return text.lower()


def _read_xml_live_start_time(video_path: str) -> Optional[float]:
    """Fast head-only read of blrec sidecar XML <live_start_time> (returns None if absent)."""
    stem, _ext = os.path.splitext(video_path)
    xml_path = stem + '.xml'
    if not os.path.isfile(xml_path):
        return None
    try:
        with open(xml_path, 'r', encoding='utf-8', errors='replace') as fh:
            head = fh.read(16384)
    except OSError:
        return None
    m = _RE_XML_LIVE_START.search(head)
    if not m:
        return None
    raw = m.group(1).strip()
    if not raw:
        return None
    try:
        ts = datetime.fromisoformat(raw.replace('Z', '+00:00')).timestamp()
        return ts if ts > 0.0 else None
    except ValueError:
        return None


def _extract_file_meta(path: str, root_dir: str = '') -> _ScannedFile:
    name = os.path.basename(path)
    stem, _ext = os.path.splitext(name)
    room_id: Optional[int] = None
    streamer_hint = ''
    title_hint = ''
    start_ts: Optional[float] = None

    m_bili = _RE_BILILIVE.search(stem)
    if m_bili:
        room_id = int(m_bili.group(1))
        try:
            dt = datetime.strptime(m_bili.group(2) + m_bili.group(3), '%Y%m%d%H%M%S')
            start_ts = dt.timestamp()
        except ValueError:
            pass
        if m_bili.group(4):
            title_hint = _normalize_title_hint(m_bili.group(4))

    if start_ts is None:
        m_zh = _RE_DATE_ZH.search(stem)
        if m_zh:
            with suppress(ValueError):
                dt = datetime(
                    int(m_zh.group(1)),
                    int(m_zh.group(2)),
                    int(m_zh.group(3)),
                    int(m_zh.group(4)),
                    int(m_zh.group(5)),
                    int(m_zh.group(6)),
                )
                start_ts = dt.timestamp()
                title_hint = _normalize_title_hint(stem[m_zh.end() :])

    if start_ts is None:
        m_dash = _RE_DATE_DASH.search(stem)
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
                title_hint = _normalize_title_hint(stem[m_dash.end() :])

    if start_ts is None:
        m_cmp = _RE_DATE_COMPACT.search(stem)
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
                title_hint = _normalize_title_hint(stem[m_cmp.end() :])

    m_bracket = _RE_BRACKET_STREAMER.match(stem)
    if m_bracket:
        streamer_hint = m_bracket.group(1).strip()

    # Walk ancestor directories up to root_dir to recover room_id and streamer_hint
    abs_root = os.path.normcase(os.path.abspath(root_dir)) if root_dir else ''
    cur_dir = os.path.dirname(os.path.abspath(path))
    for _ in range(5):
        if not cur_dir or (abs_root and os.path.normcase(cur_dir) == abs_root):
            break
        base_dir = os.path.basename(cur_dir)
        m_dir = _RE_ROOM_DIR.match(base_dir)
        if m_dir:
            if room_id is None:
                room_id = int(m_dir.group(1))
            if not streamer_hint and m_dir.group(2):
                streamer_hint = m_dir.group(2).strip()
            break
        parent_dir = os.path.dirname(cur_dir)
        if parent_dir == cur_dir:
            break
        cur_dir = parent_dir

    if room_id is None:
        m_name = _RE_ROOM_IN_NAME.search(name)
        if m_name:
            room_id = int(m_name.group(1))

    st = os.stat(path)
    has_parsed_time = start_ts is not None
    if start_ts is None:
        start_ts = float(st.st_mtime)

    abs_path = os.path.abspath(path)
    live_start_time = _read_xml_live_start_time(abs_path)

    return _ScannedFile(
        path=abs_path,
        room_id=room_id,
        streamer_hint=streamer_hint,
        title_hint=title_hint,
        start_ts=start_ts,
        has_parsed_time=has_parsed_time,
        size=int(st.st_size),
        mtime=float(st.st_mtime),
        live_start_time=live_start_time,
    )


def _scan_video_files(
    root_dir: str,
    *,
    exclude_dirs: Sequence[str] = (),
    skip_compressed: bool = True,
) -> List[_ScannedFile]:
    results: List[_ScannedFile] = []
    if not root_dir or not os.path.isdir(root_dir):
        return results
    abs_root = os.path.abspath(root_dir)
    norm_excludes = [os.path.normcase(os.path.abspath(d)) for d in exclude_dirs if d]

    for dirpath, dirnames, filenames in os.walk(abs_root):
        kept_dirs: List[str] = []
        for d in dirnames:
            full_d = os.path.join(dirpath, d)
            norm_d = os.path.normcase(os.path.abspath(full_d))
            if any(norm_d == ex or _is_subpath(norm_d, ex) for ex in norm_excludes):
                continue
            if skip_compressed and ('compressed' in d.lower() or '切片' in d):
                continue
            kept_dirs.append(d)
        dirnames[:] = kept_dirs

        # Deduplicate same-stem videos in the same directory (e.g. foo.flv + foo.mp4 -> keep .mp4)
        by_stem: Dict[str, Tuple[int, str]] = {}
        for fname in filenames:
            lower = fname.lower()
            if lower.endswith(('.part.mp4', '.moving', '.tmp')):
                continue
            stem_raw, ext = os.path.splitext(fname)
            ext_l = ext.lower()
            if ext_l not in _VIDEO_EXTS:
                continue
            if skip_compressed and (
                _RE_COMPRESSED_SUFFIX.search(stem_raw) or _RE_CLIP_SUFFIX.search(stem_raw)
            ):
                continue
            stem_key = os.path.normcase(stem_raw)
            prio = _VIDEO_EXT_PRIORITY.get(ext_l, 9)
            prev = by_stem.get(stem_key)
            if prev is None or prio < prev[0]:
                by_stem[stem_key] = (prio, os.path.join(dirpath, fname))

        for _prio, fpath in by_stem.values():
            with suppress(OSError):
                results.append(_extract_file_meta(fpath, root_dir=abs_root))
    return results


def _probe_and_cache_info(
    f: _ScannedFile,
    duration_cache: Dict[str, Optional[float]],
    live_start_cache: Optional[Dict[str, Optional[float]]] = None,
) -> Optional[float]:
    if f.path not in duration_cache:
        dur, embedded_live_start = probe_media_info(f.path)
        duration_cache[f.path] = dur
        if live_start_cache is not None:
            live_start_cache[f.path] = embedded_live_start
        if f.live_start_time is None and embedded_live_start is not None:
            f.live_start_time = embedded_live_start
    elif f.live_start_time is None and live_start_cache is not None:
        cached_ls = live_start_cache.get(f.path)
        if cached_ls is not None:
            f.live_start_time = cached_ls
    return duration_cache[f.path]


def _estimate_file_end_ts(
    f: _ScannedFile,
    duration_cache: Dict[str, Optional[float]],
    live_start_cache: Optional[Dict[str, Optional[float]]] = None,
) -> Optional[float]:
    if not f.has_parsed_time:
        return None
    dur = _probe_and_cache_info(f, duration_cache, live_start_cache)
    if dur is not None and dur > 0.0:
        return f.start_ts + dur
    if f.start_ts <= f.mtime <= f.start_ts + _MAX_SEGMENT_DURATION_SEC:
        return f.mtime
    return None


def _session_group_key(f: _ScannedFile) -> Tuple[Optional[int], str]:
    return (f.room_id, '' if f.room_id is not None else f.streamer_hint.lower())


def _crosses_known_boundary(
    prev_start: float,
    next_start: float,
    boundaries: Sequence[float],
) -> bool:
    if not boundaries:
        return False
    lo = prev_start + _LIVE_START_SAME_TOLERANCE_SEC
    hi = next_start + _BOUNDARY_PRE_TOLERANCE_SEC
    for b in boundaries:
        if lo < b <= hi:
            return True
    return False


def _crosses_finished_history_session(
    prev_start: float,
    next_start: float,
    room_sessions: Sequence[Dict[str, Any]],
) -> bool:
    """Return True if a finished (streamer-ended) history session ended cleanly between prev and next."""
    if not room_sessions:
        return False
    for s in room_sessions:
        if str(s.get('status') or '') != 'finished':
            continue
        s_start = float(s.get('started_at') or 0.0)
        s_end = s.get('ended_at')
        if s_end is None or s_start <= 0.0:
            continue
        s_end_f = float(s_end)
        # prev belonged to this finished session (or earlier) and next started after it ended
        if s_start - 120.0 <= prev_start <= s_end_f and s_end_f - 5.0 <= next_start:
            # Confirm next is past the end of this finished broadcast (not an overlapping same-session split)
            if next_start - prev_start > _LIVE_START_SAME_TOLERANCE_SEC:
                return True
    return False


def _group_side_sessions(
    files: Sequence[_ScannedFile],
    gap_sec: int = 1800,
    *,
    duration_cache: Optional[Dict[str, Optional[float]]] = None,
    live_start_cache: Optional[Dict[str, Optional[float]]] = None,
    known_boundaries: Optional[Dict[Tuple[Optional[int], str], List[float]]] = None,
    history_sessions_by_room: Optional[Dict[int, List[Dict[str, Any]]]] = None,
    check_embedded_live_start: bool = False,
) -> List[List[_ScannedFile]]:
    """Group multi-segment recordings from the same broadcast while separating streamer restarts."""
    if duration_cache is None:
        duration_cache = {}
    if live_start_cache is None:
        live_start_cache = {}

    by_key: Dict[Tuple[Optional[int], str], List[_ScannedFile]] = {}
    for f in files:
        by_key.setdefault(_session_group_key(f), []).append(f)

    sessions: List[List[_ScannedFile]] = []
    for key, group_files in by_key.items():
        room_id, streamer_key = key
        group_files.sort(key=lambda x: (x.start_ts, os.path.normcase(x.path)))
        if room_id is None and not streamer_key:
            for rf in group_files:
                sessions.append([rf])
            continue
        boundaries = (known_boundaries or {}).get(key, ())
        room_hist = (history_sessions_by_room or {}).get(room_id, ()) if room_id is not None else ()

        cur: List[_ScannedFile] = []
        cur_max_end: Optional[float] = None
        for rf in group_files:
            if not cur:
                cur = [rf]
                cur_max_end = None
                continue
            prev = cur[-1]
            dt = rf.start_ts - prev.start_ts
            can_merge = False

            if prev.has_parsed_time and rf.has_parsed_time and dt >= 0.0:
                if check_embedded_live_start and dt <= _MAX_SEGMENT_DURATION_SEC:
                    if prev.live_start_time is None:
                        _probe_and_cache_info(prev, duration_cache, live_start_cache)
                    if rf.live_start_time is None:
                        _probe_and_cache_info(rf, duration_cache, live_start_cache)

                # Tier 1 (authoritative): Bilibili official live_start_time
                if prev.live_start_time is not None and rf.live_start_time is not None:
                    can_merge = abs(rf.live_start_time - prev.live_start_time) <= _LIVE_START_SAME_TOLERANCE_SEC
                # Tier 2: Hard boundaries from known blrec broadcasts or finished history sessions
                elif _crosses_known_boundary(prev.start_ts, rf.start_ts, boundaries):
                    can_merge = False
                elif _crosses_finished_history_session(prev.start_ts, rf.start_ts, room_hist):
                    can_merge = False
                # Tier 3: Time-gap fallback for mid-stream disconnects
                elif dt <= 180.0:
                    can_merge = True
                elif dt <= _MAX_SEGMENT_DURATION_SEC:
                    prev_end = _estimate_file_end_ts(prev, duration_cache, live_start_cache)
                    if prev_end is not None:
                        if cur_max_end is None or prev_end > cur_max_end:
                            cur_max_end = prev_end
                    if cur_max_end is not None:
                        gap_after_end = rf.start_ts - cur_max_end
                        if -_REMUX_OVERLAP_TOLERANCE_SEC <= gap_after_end <= _RECONNECT_UNCONDITIONAL_GAP_SEC:
                            can_merge = True
                        elif (
                            _RECONNECT_UNCONDITIONAL_GAP_SEC < gap_after_end <= gap_sec
                            and bool(prev.title_hint)
                            and prev.title_hint == rf.title_hint
                        ):
                            can_merge = True
                    elif (
                        dt <= gap_sec
                        and bool(prev.title_hint)
                        and prev.title_hint == rf.title_hint
                    ):
                        can_merge = True
            if can_merge:
                cur.append(rf)
            else:
                sessions.append(cur)
                cur = [rf]
                cur_max_end = None
        if cur:
            sessions.append(cur)
    return sessions


def _sessions_compatible(l_sess: Sequence[_ScannedFile], r_sess: Sequence[_ScannedFile]) -> bool:
    l0, r0 = l_sess[0], r_sess[0]
    if l0.room_id is not None and r0.room_id is not None:
        return l0.room_id == r0.room_id
    l_name = l0.streamer_hint.strip().lower()
    r_name = r0.streamer_hint.strip().lower()
    if l_name and r_name:
        return l_name == r_name
    # Neither room_id nor streamer matches: never blindly pair unrelated files
    return False


def _build_known_boundaries(
    right_sessions: Sequence[Sequence[_ScannedFile]],
    history_sessions_by_room: Optional[Dict[int, List[Dict[str, Any]]]] = None,
) -> Dict[Tuple[Optional[int], str], List[float]]:
    """Collect authoritative broadcast start timestamps per room from blrec files & history DB."""
    by_key: Dict[Tuple[Optional[int], str], List[float]] = {}
    room_to_keys: Dict[int, set] = {}
    for sess in right_sessions:
        if not sess:
            continue
        key = _session_group_key(sess[0])
        if key[0] is None and not key[1]:
            continue
        if key[0] is not None:
            room_to_keys.setdefault(key[0], set()).add(key)
        ls = next((f.live_start_time for f in sess if f.live_start_time is not None), None)
        b_ts = ls if ls is not None else sess[0].start_ts
        by_key.setdefault(key, []).append(b_ts)

    if history_sessions_by_room:
        for rid, h_list in history_sessions_by_room.items():
            target_keys = room_to_keys.get(rid) or {(rid, '')}
            for s in h_list:
                # Only use a history session start as a broadcast boundary when it has official live_start_time
                # or follows an earlier finished broadcast (do not split a mid-stream manual restart into 2 broadcasts)
                s_live = float(s.get('live_start_time') or 0.0)
                if s_live > 0.0:
                    for key in target_keys:
                        by_key.setdefault(key, []).append(s_live)

    deduped: Dict[Tuple[Optional[int], str], List[float]] = {}
    for key, vals in by_key.items():
        vals.sort()
        out: List[float] = []
        for v in vals:
            if not out or abs(v - out[-1]) > _LIVE_START_SAME_TOLERANCE_SEC:
                out.append(v)
        deduped[key] = out
    return deduped


def pair_recording_folders(
    left_dir: str,
    right_dir: str,
    *,
    max_start_diff_sec: int = 600,
    limit: int = 50,
    history_sessions_by_room: Optional[Dict[int, List[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    left_root = os.path.abspath(os.path.expanduser(left_dir.strip())) if left_dir.strip() else ''
    right_root = os.path.abspath(os.path.expanduser(right_dir.strip())) if right_dir.strip() else ''

    if not left_root or not os.path.isdir(left_root):
        raise ValueError(f'對照資料夾（來源 A）不存在：{left_dir}')
    if not right_root or not os.path.isdir(right_root):
        raise ValueError(f'本機錄播資料夾（來源 B）不存在：{right_dir}')
    if os.path.normcase(left_root) == os.path.normcase(right_root):
        raise ValueError('來源 A 與來源 B 不能指向同一個資料夾，請分別填入錄播姬與 blrec 的資料夾路徑。')

    left_excludes = [right_root] if _is_subpath(right_root, left_root) else []
    right_excludes = [left_root] if _is_subpath(left_root, right_root) else []

    duration_cache: Dict[str, Optional[float]] = {}
    live_start_cache: Dict[str, Optional[float]] = {}

    # Group blrec (right) first so its authoritative live_start_time & history boundaries
    # prevent Source A from merging separate streamer-restarted broadcasts together.
    right_sessions = _group_side_sessions(
        _scan_video_files(right_root, exclude_dirs=right_excludes, skip_compressed=True),
        duration_cache=duration_cache,
        live_start_cache=live_start_cache,
        history_sessions_by_room=history_sessions_by_room,
        check_embedded_live_start=True,
    )
    known_boundaries = _build_known_boundaries(right_sessions, history_sessions_by_room)
    left_sessions = _group_side_sessions(
        _scan_video_files(left_root, exclude_dirs=left_excludes, skip_compressed=True),
        duration_cache=duration_cache,
        live_start_cache=live_start_cache,
        known_boundaries=known_boundaries,
        history_sessions_by_room=history_sessions_by_room,
        check_embedded_live_start=False,
    )

    used_left: set = set()
    used_right: set = set()
    matched_raw: List[Tuple[List[_ScannedFile], List[_ScannedFile], float]] = []

    for l_idx, l_sess in enumerate(left_sessions):
        l_start = l_sess[0].start_ts
        l_norm_paths = {os.path.normcase(f.path) for f in l_sess}
        best_idx: Optional[int] = None
        best_diff: float = float(max_start_diff_sec) + 1.0

        for idx, r_sess in enumerate(right_sessions):
            if idx in used_right:
                continue
            if not _sessions_compatible(l_sess, r_sess):
                continue
            if any(os.path.normcase(f.path) in l_norm_paths for f in r_sess):
                continue
            diff = abs(l_start - r_sess[0].start_ts)
            if diff <= max_start_diff_sec and diff < best_diff:
                best_diff = diff
                best_idx = idx

        if best_idx is not None:
            used_left.add(l_idx)
            used_right.add(best_idx)
            matched_raw.append((list(l_sess), list(right_sessions[best_idx]), best_diff))

    # Cross-side absorption: if one side disconnected for a long stretch and restarted while the
    # opposite side kept recording continuously, attach those leftover segments to the paired broadcast,
    # strictly respecting known streamer-restart boundaries.
    for l_files, r_files, _diff in matched_raw:
        pair_start = min(l_files[0].start_ts, r_files[0].start_ts)
        pair_live_start = next((f.live_start_time for f in r_files if f.live_start_time is not None), None)
        pair_key = _session_group_key(r_files[0])
        room_bounds = known_boundaries.get(pair_key, ())
        next_boundary = next(
            (b for b in room_bounds if b > pair_start + _LIVE_START_SAME_TOLERANCE_SEC),
            None,
        )
        end_candidates = [
            end_t
            for f in (*l_files, *r_files)
            for end_t in (_estimate_file_end_ts(f, duration_cache, live_start_cache),)
            if end_t is not None
        ]
        if not end_candidates:
            continue
        pair_end = max(end_candidates)
        if next_boundary is not None and pair_end > next_boundary:
            pair_end = next_boundary
        if pair_end <= pair_start + 60.0:
            continue

        r_norm_paths = {os.path.normcase(f.path) for f in r_files}
        for l_idx, cand in enumerate(left_sessions):
            if l_idx in used_left:
                continue
            if not _sessions_compatible(l_files, cand):
                continue
            if any(os.path.normcase(f.path) in r_norm_paths for f in cand):
                continue
            if next_boundary is not None and cand[0].start_ts >= next_boundary - _BOUNDARY_PRE_TOLERANCE_SEC:
                continue
            if pair_start <= cand[0].start_ts <= pair_end - 15.0:
                used_left.add(l_idx)
                l_files.extend(cand)
                for f in cand:
                    end_t = _estimate_file_end_ts(f, duration_cache, live_start_cache)
                    if end_t is not None and end_t > pair_end:
                        pair_end = min(end_t, next_boundary) if next_boundary is not None else end_t
        l_files.sort(key=lambda x: (x.start_ts, os.path.normcase(x.path)))

        l_norm_paths = {os.path.normcase(f.path) for f in l_files}
        for r_idx, cand in enumerate(right_sessions):
            if r_idx in used_right:
                continue
            if not _sessions_compatible(r_files, cand):
                continue
            if any(os.path.normcase(f.path) in l_norm_paths for f in cand):
                continue
            cand_live = next((f.live_start_time for f in cand if f.live_start_time is not None), None)
            if (
                pair_live_start is not None
                and cand_live is not None
                and abs(cand_live - pair_live_start) > _LIVE_START_SAME_TOLERANCE_SEC
            ):
                continue
            if next_boundary is not None and cand[0].start_ts >= next_boundary - _BOUNDARY_PRE_TOLERANCE_SEC:
                continue
            if pair_start <= cand[0].start_ts <= pair_end - 15.0:
                used_right.add(r_idx)
                r_files.extend(cand)
                for f in cand:
                    end_t = _estimate_file_end_ts(f, duration_cache, live_start_cache)
                    if end_t is not None and end_t > pair_end:
                        pair_end = min(end_t, next_boundary) if next_boundary is not None else end_t
        r_files.sort(key=lambda x: (x.start_ts, os.path.normcase(x.path)))

    used_pair_ids: set = set()
    pairs: List[PairedSession] = []
    for l_sess, r_sess, best_diff in matched_raw:
        l_start = l_sess[0].start_ts
        streamer = next(
            (x.streamer_hint for x in (*r_sess, *l_sess) if x.streamer_hint),
            '',
        )
        room_val = l_sess[0].room_id if l_sess[0].room_id is not None else r_sess[0].room_id
        pair_live = next((f.live_start_time for f in r_sess if f.live_start_time is not None), None)
        if pair_live is None and r_sess:
            _probe_and_cache_info(r_sess[0], duration_cache, live_start_cache)
            pair_live = r_sess[0].live_start_time
        base_id = f"{room_val or streamer or 'unknown'}_{int(min(l_start, r_sess[0].start_ts))}"
        pair_id = base_id
        seq = 2
        while pair_id in used_pair_ids:
            pair_id = f'{base_id}_{seq}'
            seq += 1
        used_pair_ids.add(pair_id)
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
                live_start_time=pair_live,
            )
        )

    pairs.sort(key=lambda p: p.start_ts, reverse=True)
    total_pairs = len(pairs)
    return {
        'left_dir': left_root,
        'right_dir': right_root,
        'pairs': [p.to_dict() for p in pairs[: max(1, int(limit))]],
        'total_pairs': total_pairs,
        'unpaired_left': max(0, len(left_sessions) - len(used_left)),
        'unpaired_right': max(0, len(right_sessions) - len(used_right)),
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
        abs_p = _validate_inspector_target_path(
            str(raw), _RECYCLABLE_EXTS, action_label='移至資源回收桶'
        )
        if not os.path.isfile(abs_p):
            skipped.append({'path': abs_p, 'reason': '檔案不存在'})
            continue
        _, ext = os.path.splitext(abs_p.lower())
        norm = os.path.normcase(abs_p)
        if norm not in seen:
            seen.add(norm)
            targets.append(abs_p)
        if include_sidecars and ext in _MPV_PREVIEW_EXTS:
            for sc in _collect_sidecars(abs_p):
                _, sc_ext = os.path.splitext(sc.lower())
                if sc_ext not in _RECYCLABLE_EXTS or not os.path.isfile(sc):
                    continue
                with suppress(ValueError):
                    _check_system_or_root_path(sc, action_label='移至資源回收桶')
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


_ALLOWED_MPV_BASENAMES = frozenset({'mpv', 'mpv.exe', 'mpv.com'})


def _is_allowed_mpv_path(path: str) -> bool:
    if not path:
        return False
    return os.path.basename(path.replace('\\', '/')).lower() in _ALLOWED_MPV_BASENAMES


def find_mpv_binary(preferred_path: Optional[str] = None) -> Optional[str]:
    cfg_path = (preferred_path or '').strip().strip('"').strip("'")
    if cfg_path and _is_allowed_mpv_path(cfg_path) and os.path.isfile(cfg_path):
        return cfg_path
    env_path = (os.environ.get('BLREC_MPV_PATH') or '').strip().strip('"').strip("'")
    if env_path and _is_allowed_mpv_path(env_path) and os.path.isfile(env_path):
        return env_path
    found = shutil.which('mpv')
    if found:
        return found
    return None


def _escape_ffmetadata_value(text: str) -> str:
    cleaned = ' '.join((text or '').splitlines()).strip()
    for ch in ('\\', '=', ';', '#'):
        cleaned = cleaned.replace(ch, f'\\{ch}')
    return cleaned


def _write_temp_chapters_file(
    anomalies: Sequence[Dict[str, Any]],
    *,
    duration_sec: float = 0.0,
) -> Tuple[Optional[str], int]:
    """Write a temporary FFMETADATA1 chapters file in OS temp dir (zero clutter in video folder)."""
    points: List[Tuple[int, str]] = []
    for raw in anomalies:
        if not isinstance(raw, dict):
            continue
        if str(raw.get('kind') or '') == 'duration_shortfall':
            continue
        try:
            at_sec = float(raw.get('at_sec') or 0.0)
        except (TypeError, ValueError):
            continue
        if at_sec <= 0.0:
            continue
        at_ms = int(round(at_sec * 1000.0))
        detail = str(raw.get('detail') or '').strip()
        if not detail:
            track = str(raw.get('track') or '異常')
            detail = f'{track}異常 ({format_hms(at_sec)})'
        points.append((at_ms, detail[:60]))

    if not points:
        return None, 0

    points.sort(key=lambda item: item[0])
    deduped: List[Tuple[int, str]] = []
    for at_ms, label in points:
        if not deduped or (at_ms - deduped[-1][0]) >= 2000:
            deduped.append((at_ms, label))

    last_ms = deduped[-1][0]
    end_ms = max(last_ms + 60_000, int(round(max(0.0, float(duration_sec or 0.0)) * 1000.0)))

    lines = [';FFMETADATA1\n']
    boundaries = [(0, '開頭'), *deduped]
    for idx, (start_ms, title) in enumerate(boundaries):
        next_ms = boundaries[idx + 1][0] if idx + 1 < len(boundaries) else end_ms
        if next_ms <= start_ms:
            next_ms = start_ms + 1000
        chapter_title = title if idx == 0 else f'斷點 {idx} · {title}'
        lines.append(
            f'[CHAPTER]\nTIMEBASE=1/1000\nSTART={start_ms}\nEND={next_ms}\n'
            f'title={_escape_ffmetadata_value(chapter_title)}\n'
        )

    chapter_dir = os.path.join(tempfile.gettempdir(), 'blrec_mpv_chapters')
    os.makedirs(chapter_dir, exist_ok=True)
    # Prune old temp chapter files (> 24h)
    now_ts = time.time()
    with suppress(OSError):
        for fname in os.listdir(chapter_dir):
            fpath = os.path.join(chapter_dir, fname)
            with suppress(OSError):
                if os.path.isfile(fpath) and (now_ts - os.path.getmtime(fpath)) > 86400:
                    os.remove(fpath)

    out_path = os.path.join(chapter_dir, f'chapters_{uuid.uuid4().hex[:12]}.txt')
    with open(out_path, 'w', encoding='utf-8') as f:
        f.writelines(lines)
    return out_path, len(deduped)


def launch_mpv_preview(
    path: str,
    *,
    anomalies: Sequence[Dict[str, Any]] = (),
    start_sec: Optional[float] = None,
    duration_sec: float = 0.0,
    mpv_path: Optional[str] = None,
) -> Dict[str, Any]:
    abs_path = _validate_inspector_target_path(
        path, _MPV_PREVIEW_EXTS, action_label='MPV 預覽'
    )
    if not os.path.isfile(abs_path):
        raise FileNotFoundError(f'找不到影片檔案：{path}')

    mpv_bin = find_mpv_binary(preferred_path=mpv_path)
    if not mpv_bin:
        raise FileNotFoundError(
            '找不到 MPV 播放器：請至「系統設定 → 檔案輸出」指定 mpv.exe 路徑，或將 mpv 加入系統 PATH／設定環境變數 BLREC_MPV_PATH'
        )

    chapters_path, chapters_count = _write_temp_chapters_file(
        anomalies, duration_sec=duration_sec
    )
    cmd = [mpv_bin]
    if chapters_path:
        cmd.append(f'--chapters-file={chapters_path}')
    if start_sec is not None and float(start_sec) > 0.0:
        jump_sec = max(0.0, float(start_sec) - 5.0)
        cmd.append(f'--start={jump_sec:.2f}')
    cmd.append(abs_path)

    creationflags = 0
    if os.name == 'nt':
        creationflags = (
            getattr(subprocess, 'DETACHED_PROCESS', 0x00000008)
            | getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0x00000200)
        )
    subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
        creationflags=creationflags,
    )

    if start_sec is not None and float(start_sec) > 0.0:
        msg = f'已用 MPV 開啟並跳至 {format_hms(max(0.0, float(start_sec) - 5.0))}（載入 {chapters_count} 處斷點刻度）'
    elif chapters_count > 0:
        msg = f'已用 MPV 開啟影片並載入 {chapters_count} 處斷點刻度'
    else:
        msg = '已用 MPV 開啟影片'
    return {
        'launched': True,
        'mpv_path': mpv_bin,
        'chapters_count': chapters_count,
        'message': msg,
    }
