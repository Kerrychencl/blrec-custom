from __future__ import annotations

import json
import os
import re
import shutil
import statistics
import subprocess
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

from loguru import logger

_CREATE_NO_WINDOW = 0x08000000 if os.name == 'nt' else 0


def format_hms(seconds: float) -> str:
    sec = max(0.0, float(seconds))
    total_int = int(sec)
    h, rem = divmod(total_int, 3600)
    m, s = divmod(rem, 60)
    return f'{h:02d}:{m:02d}:{s:02d}'


def _find_binary(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    return name


def _parse_rate(raw: Optional[str]) -> float:
    if not raw:
        return 0.0
    text = str(raw).strip()
    if not text or text == '0/0':
        return 0.0
    try:
        if '/' in text:
            num, den = text.split('/', 1)
            d = float(den)
            return round(float(num) / d, 3) if d > 0 else 0.0
        return round(float(text), 3)
    except (ValueError, ZeroDivisionError):
        return 0.0


def _parse_float(raw: Any) -> Optional[float]:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text or text.upper() == 'N/A':
        return None
    try:
        val = float(text)
        return val if val == val else None  # reject NaN
    except ValueError:
        return None


@dataclass
class AnomalyEvent:
    at_sec: float
    at_hms: str
    track: str  # '視訊' | '音訊' | '音畫同時' | '解碼'
    kind: str  # 'gap' | 'backward_jump' | 'dropout' | 'decode_error'
    duration_sec: float
    detail: str

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class FileInspectionReport:
    path: str
    filename: str
    file_size: int = 0
    readable: bool = False
    error: str = ''
    duration_sec: float = 0.0
    video_duration_sec: Optional[float] = None
    audio_duration_sec: Optional[float] = None
    av_diff_sec: float = 0.0
    width: int = 0
    height: int = 0
    fps: float = 0.0
    video_codec: str = ''
    audio_codec: str = ''
    overall_bitrate_bps: int = 0
    video_bitrate_bps: int = 0
    audio_bitrate_bps: int = 0
    gap_count: int = 0
    total_gap_sec: float = 0.0
    discontinuity_count: int = 0
    backward_jump_count: int = 0
    dropout_sec_count: int = 0
    decode_error_count: int = 0
    anomalies: List[AnomalyEvent] = field(default_factory=list)
    health: str = 'damaged'  # 'clean' | 'minor' | 'damaged'

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d['anomalies'] = [a.to_dict() for a in self.anomalies]
        return d


_RE_HMS_TS = re.compile(r'(\d{1,2}):(\d{2}):(\d{2})(?:\.(\d{1,3}))?')
_RE_LIVE_START_COMMENT = re.compile(
    r'开播时间[：:]\s*(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:[+-]\d{2}:?\d{2})?)'
)


def _parse_iso_datetime_ts(raw: Any) -> Optional[float]:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text or text.upper() == 'NULL':
        return None
    try:
        dt = datetime.fromisoformat(text.replace('Z', '+00:00'))
        return dt.timestamp()
    except ValueError:
        return None


def _parse_hms_to_sec(raw: str) -> Optional[float]:
    m = _RE_HMS_TS.search(raw or '')
    if not m:
        return None
    h = int(m.group(1))
    mi = int(m.group(2))
    s = int(m.group(3))
    ms_str = m.group(4) or '0'
    ms = int(ms_str.ljust(3, '0')[:3])
    return round(h * 3600.0 + mi * 60.0 + s + ms / 1000.0, 3)


def extract_live_start_time_from_tags(tags: Optional[Dict[str, Any]]) -> Optional[float]:
    if not isinstance(tags, dict):
        return None
    desc = tags.get('description') or tags.get('Description')
    if isinstance(desc, str) and 'LiveStartTime' in desc:
        try:
            parsed = json.loads(desc)
            if isinstance(parsed, dict):
                ts = _parse_iso_datetime_ts(parsed.get('LiveStartTime'))
                if ts is not None and ts > 0:
                    return ts
        except (ValueError, TypeError):
            pass
    comment = tags.get('comment') or tags.get('Comment')
    if isinstance(comment, str):
        m = _RE_LIVE_START_COMMENT.search(comment)
        if m:
            ts = _parse_iso_datetime_ts(m.group(1))
            if ts is not None and ts > 0:
                return ts
    return None


def _extract_embedded_discontinuities(
    header: Dict[str, Any],
    existing_gap_times: Sequence[float],
    max_duration_sec: float = 0.0,
) -> List[AnomalyEvent]:
    """Read blrec-recorded HLS discontinuity & non-seamless FLV joinpoint markers."""
    found: List[Tuple[float, str]] = []
    fmt = header.get('format') or {}
    tags = fmt.get('tags') if isinstance(fmt, dict) else None
    comment = ''
    if isinstance(tags, dict):
        comment = str(tags.get('comment') or tags.get('Comment') or '')

    if comment:
        lines = comment.splitlines()
        in_hls_block = False
        in_flv_block = False
        for raw_ln in lines:
            ln = raw_ln.strip()
            if not ln:
                in_hls_block = False
                in_flv_block = False
                continue
            if 'HLS片段不连续位置' in ln or 'HLS片段不連續位置' in ln:
                in_hls_block = True
                in_flv_block = False
                continue
            if '流中断拼接详情' in ln or '流中斷拼接詳情' in ln:
                in_flv_block = True
                in_hls_block = False
                continue
            if in_hls_block and ('时间戳' in ln or '時間戳' in ln):
                ts = _parse_hms_to_sec(ln)
                if ts is not None and ts > 0.0:
                    found.append((ts, 'HLS 片段不連續（錄製中途曾斷線重連，畫面可能跳幀）'))
            elif in_flv_block and ('时间戳' in ln or '時間戳' in ln):
                if '无缝拼接：否' in ln or '無縫拼接：否' in ln:
                    ts = _parse_hms_to_sec(ln)
                    if ts is not None and ts > 0.0:
                        found.append((ts, 'FLV 非無縫拼接斷點（錄製中途曾斷線重連）'))

    for ch in header.get('chapters') or []:
        if not isinstance(ch, dict):
            continue
        ch_tags = ch.get('tags') or {}
        title = str(ch_tags.get('title') or '').strip()
        if not (title.startswith('斷點') or title.startswith('断点')):
            continue
        ts = _parse_float(ch.get('start_time'))
        if ts is not None and ts > 0.0:
            found.append((round(ts, 3), f'影片章節標記斷點（{title}）'))

    if not found:
        return []

    found.sort(key=lambda item: item[0])
    events: List[AnomalyEvent] = []
    seen_ts: List[float] = list(existing_gap_times)
    for ts, desc in found:
        if max_duration_sec > 0.0 and ts >= max_duration_sec - 0.5:
            continue
        if any(abs(ts - prev) <= 3.0 for prev in seen_ts):
            continue
        seen_ts.append(ts)
        events.append(
            AnomalyEvent(
                at_sec=round(ts, 3),
                at_hms=format_hms(ts),
                track='串流斷點',
                kind='discontinuity',
                duration_sec=0.0,
                detail=f'第 {format_hms(ts)} 處標記為 {desc}',
            )
        )
    return events


def probe_media_info(path: str, *, timeout: float = 5.0) -> Tuple[Optional[float], Optional[float]]:
    """Fast header-only probe returning (duration_sec, official_live_start_time_ts)."""
    if not path or not os.path.isfile(path):
        return None, None
    ffprobe = _find_binary('ffprobe')
    cmd = [
        ffprobe,
        '-v',
        'error',
        '-print_format',
        'json',
        '-show_format',
        path,
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            timeout=timeout,
            creationflags=_CREATE_NO_WINDOW,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired, OSError):
        return None, None
    if proc.returncode != 0:
        return None, None
    try:
        data = json.loads(proc.stdout or '{}')
    except json.JSONDecodeError:
        return None, None
    fmt = data.get('format') if isinstance(data, dict) else None
    if not isinstance(fmt, dict):
        return None, None
    dur_val = _parse_float(fmt.get('duration'))
    dur = dur_val if (dur_val is not None and dur_val > 0.0) else None
    live_start = extract_live_start_time_from_tags(fmt.get('tags'))
    return dur, live_start


def probe_media_duration_sec(path: str, *, timeout: float = 5.0) -> Optional[float]:
    """Fast header-only duration probe via ffprobe (returns None on failure)."""
    dur, _live_start = probe_media_info(path, timeout=timeout)
    return dur


def _probe_header(path: str, ffprobe: str) -> Tuple[Optional[Dict[str, Any]], str]:
    cmd = [
        ffprobe,
        '-v',
        'error',
        '-print_format',
        'json',
        '-show_format',
        '-show_streams',
        '-show_chapters',
        path,
    ]
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding='utf-8',
            errors='replace',
            timeout=30,
            creationflags=_CREATE_NO_WINDOW,
        )
    except FileNotFoundError:
        return None, '找不到 ffprobe，請確認 ffmpeg/ffprobe 已加入環境路徑'
    except subprocess.TimeoutExpired:
        return None, '讀取檔案標頭逾時（超過 30 秒）'
    except OSError as exc:
        return None, f'執行 ffprobe 失敗：{exc}'

    if proc.returncode != 0:
        err = (proc.stderr or '').strip() or f'ffprobe 結束碼 {proc.returncode}'
        return None, err[:300]

    try:
        data = json.loads(proc.stdout or '{}')
    except json.JSONDecodeError as exc:
        return None, f'ffprobe 回傳格式異常：{exc}'

    if not isinstance(data, dict) or not data.get('streams'):
        return None, '檔案內找不到有效的影音串流軌道'
    return data, ''


def _merge_track_gaps(raw_gaps: Sequence[AnomalyEvent]) -> List[AnomalyEvent]:
    """Merge simultaneous video+audio gaps within 1.0s so a single drop is not double-counted."""
    if not raw_gaps:
        return []
    ordered = sorted(raw_gaps, key=lambda e: e.at_sec)
    merged: List[AnomalyEvent] = []
    for ev in ordered:
        if (
            merged
            and merged[-1].kind == 'gap'
            and ev.kind == 'gap'
            and abs(ev.at_sec - merged[-1].at_sec) <= 1.0
            and merged[-1].track != ev.track
        ):
            prev = merged[-1]
            dur = max(prev.duration_sec, ev.duration_sec)
            at_sec = min(prev.at_sec, ev.at_sec)
            merged[-1] = AnomalyEvent(
                at_sec=round(at_sec, 3),
                at_hms=format_hms(at_sec),
                track='音畫同時',
                kind='gap',
                duration_sec=round(dur, 3),
                detail=f'第 {format_hms(at_sec)} 處音畫同時出現約 {dur:.2f} 秒時間軸缺口',
            )
        else:
            merged.append(ev)
    return merged


def _scan_packets(
    path: str,
    ffprobe: str,
    *,
    video_gap_sec: float = 0.35,
    audio_gap_sec: float = 0.25,
    backward_jump_sec: float = 0.15,
    max_anomalies: int = 50,
) -> Dict[str, Any]:
    """Stream packet timestamps via ffprobe csv=p=0 with O(1) memory and no video decoding."""
    cmd = [
        ffprobe,
        '-v',
        'error',
        '-show_entries',
        'packet=codec_type,pts_time,dts_time,duration_time',
        '-of',
        'csv=p=0',
        path,
    ]
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding='utf-8',
        errors='replace',
        creationflags=_CREATE_NO_WINDOW,
    )

    first_ts: Dict[str, float] = {}
    last_ts: Dict[str, float] = {}
    prev_ts: Dict[str, float] = {}
    sec_counts: Dict[str, Dict[int, int]] = {'video': {}, 'audio': {}}
    raw_gaps: List[AnomalyEvent] = []
    backward_jumps: List[AnomalyEvent] = []
    base_ts: Optional[float] = None

    assert proc.stdout is not None
    try:
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            parts = line.split(',')
            if len(parts) < 3:
                continue
            codec_type = parts[0].strip()
            if codec_type not in ('video', 'audio'):
                continue

            pts = _parse_float(parts[1])
            dts = _parse_float(parts[2])
            # Video uses DTS first to avoid false backward jumps from B-frame PTS reordering;
            # audio has no B-frames and uses PTS first.
            ts = (dts if dts is not None else pts) if codec_type == 'video' else (pts if pts is not None else dts)
            if ts is None:
                continue

            if base_ts is None or ts < base_ts:
                base_ts = ts
            if codec_type not in first_ts:
                first_ts[codec_type] = ts
            if codec_type not in last_ts or ts > last_ts[codec_type]:
                last_ts[codec_type] = ts

            sec_bucket = int(ts)
            counts_map = sec_counts[codec_type]
            counts_map[sec_bucket] = counts_map.get(sec_bucket, 0) + 1

            prev = prev_ts.get(codec_type)
            if prev is not None:
                delta = ts - prev
                threshold = video_gap_sec if codec_type == 'video' else audio_gap_sec
                track_label = '視訊' if codec_type == 'video' else '音訊'
                rel_at = max(0.0, prev - (first_ts.get(codec_type, prev)))
                if delta > threshold:
                    raw_gaps.append(
                        AnomalyEvent(
                            at_sec=round(rel_at, 3),
                            at_hms=format_hms(rel_at),
                            track=track_label,
                            kind='gap',
                            duration_sec=round(delta, 3),
                            detail=f'第 {format_hms(rel_at)} 處{track_label}出現約 {delta:.2f} 秒時間軸缺口',
                        )
                    )
                elif delta < -backward_jump_sec:
                    backward_jumps.append(
                        AnomalyEvent(
                            at_sec=round(rel_at, 3),
                            at_hms=format_hms(rel_at),
                            track=track_label,
                            kind='backward_jump',
                            duration_sec=round(abs(delta), 3),
                            detail=f'第 {format_hms(rel_at)} 處{track_label}時間軸倒退 {abs(delta):.2f} 秒',
                        )
                    )
            prev_ts[codec_type] = ts

        stderr_text = proc.stderr.read().strip() if proc.stderr else ''
        proc.wait(timeout=30)
    finally:
        if proc.stdout is not None:
            try:
                proc.stdout.close()
            except Exception:
                pass
        if proc.stderr is not None:
            try:
                proc.stderr.close()
            except Exception:
                pass
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)

    merged_gaps = _merge_track_gaps(raw_gaps)
    gap_times = [g.at_sec for g in merged_gaps]

    # Detect severe per-second video frame dropouts (excluding first/last 2 seconds & already-flagged gaps)
    dropout_events: List[AnomalyEvent] = []
    v_counts = sec_counts['video']
    if len(v_counts) >= 10:
        min_sec = min(v_counts.keys())
        max_sec = max(v_counts.keys())
        interior = [v_counts[s] for s in range(min_sec + 2, max_sec - 1) if s in v_counts]
        if interior:
            med_fps = statistics.median(interior)
            if med_fps >= 10:
                low_thresh = max(1, int(med_fps * 0.25))
                v_base = first_ts.get('video', float(min_sec))
                for s in range(min_sec + 2, max_sec - 1):
                    cnt = v_counts.get(s, 0)
                    if cnt <= low_thresh:
                        rel_at = max(0.0, float(s) - v_base)
                        if any(abs(rel_at - gt) <= 2.0 for gt in gap_times):
                            continue
                        dropout_events.append(
                            AnomalyEvent(
                                at_sec=round(rel_at, 3),
                                at_hms=format_hms(rel_at),
                                track='視訊',
                                kind='dropout',
                                duration_sec=1.0,
                                detail=f'第 {format_hms(rel_at)} 處視訊幀數驟降（僅 {cnt} 幀/秒，常態約 {int(med_fps)} 幀/秒）',
                            )
                        )

    all_anomalies = sorted(
        [*merged_gaps, *backward_jumps, *dropout_events],
        key=lambda e: e.at_sec,
    )

    video_span = (
        max(0.0, last_ts['video'] - first_ts['video'])
        if 'video' in first_ts and 'video' in last_ts
        else None
    )
    audio_span = (
        max(0.0, last_ts['audio'] - first_ts['audio'])
        if 'audio' in first_ts and 'audio' in last_ts
        else None
    )

    return {
        'video_span_sec': video_span,
        'audio_span_sec': audio_span,
        'gap_count': len(merged_gaps),
        'total_gap_sec': round(sum(g.duration_sec for g in merged_gaps), 3),
        'backward_jump_count': len(backward_jumps),
        'dropout_sec_count': len(dropout_events),
        'anomalies': all_anomalies[:max_anomalies],
        'stderr': stderr_text,
    }


def _verify_local_decode(
    path: str,
    ffmpeg: str,
    anomaly_times: Sequence[float],
    *,
    window_half_sec: float = 10.0,
    max_windows: int = 5,
) -> List[AnomalyEvent]:
    """Targeted decode error check around flagged anomaly timestamps only."""
    events: List[AnomalyEvent] = []
    windows: List[float] = []
    for t in sorted(anomaly_times):
        if not windows or (t - windows[-1]) > window_half_sec * 1.5:
            windows.append(t)
        if len(windows) >= max_windows:
            break

    for center in windows:
        start = max(0.0, center - window_half_sec)
        dur = window_half_sec * 2.0
        cmd = [
            ffmpeg,
            '-v',
            'error',
            '-ss',
            f'{start:.3f}',
            '-t',
            f'{dur:.3f}',
            '-i',
            path,
            '-f',
            'null',
            '-',
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding='utf-8',
                errors='replace',
                timeout=30,
                creationflags=_CREATE_NO_WINDOW,
            )
            err_lines = [ln.strip() for ln in (proc.stderr or '').splitlines() if ln.strip()]
            if err_lines:
                snippet = err_lines[0][:160]
                events.append(
                    AnomalyEvent(
                        at_sec=round(center, 3),
                        at_hms=format_hms(center),
                        track='解碼',
                        kind='decode_error',
                        duration_sec=0.0,
                        detail=f'第 {format_hms(center)} 附近局部解碼報錯（共 {len(err_lines)} 條）：{snippet}',
                    )
                )
        except Exception as exc:
            logger.debug(f'Local decode verify failed at {center}s for {path!r}: {exc}')
    return events


def inspect_media_file(
    path: str,
    *,
    deep_verify: bool = False,
    video_gap_sec: float = 0.35,
    audio_gap_sec: float = 0.25,
) -> FileInspectionReport:
    abs_path = os.path.abspath(os.path.expanduser(path))
    report = FileInspectionReport(path=abs_path, filename=os.path.basename(abs_path))

    if not os.path.isfile(abs_path):
        report.error = '檔案不存在'
        return report

    try:
        report.file_size = os.path.getsize(abs_path)
    except OSError as exc:
        report.error = f'無法讀取檔案：{exc}'
        return report

    if report.file_size <= 0:
        report.error = '檔案大小為 0 位元組'
        return report

    ffprobe = _find_binary('ffprobe')
    header, err = _probe_header(abs_path, ffprobe)
    if header is None:
        report.error = err
        return report

    report.readable = True
    fmt = header.get('format') or {}
    fmt_dur = _parse_float(fmt.get('duration')) or 0.0
    fmt_br = _parse_float(fmt.get('bit_rate'))
    if fmt_br is not None and fmt_br > 0:
        report.overall_bitrate_bps = int(round(fmt_br))

    v_dur_hdr: Optional[float] = None
    a_dur_hdr: Optional[float] = None
    for st in header.get('streams') or []:
        ctype = st.get('codec_type')
        if ctype == 'video' and not report.video_codec:
            report.video_codec = str(st.get('codec_name') or '')
            report.width = int(st.get('width') or 0)
            report.height = int(st.get('height') or 0)
            report.fps = _parse_rate(st.get('avg_frame_rate')) or _parse_rate(st.get('r_frame_rate'))
            v_dur_hdr = _parse_float(st.get('duration'))
            v_br = _parse_float(st.get('bit_rate'))
            if v_br is not None and v_br > 0:
                report.video_bitrate_bps = int(round(v_br))
        elif ctype == 'audio' and not report.audio_codec:
            report.audio_codec = str(st.get('codec_name') or '')
            a_dur_hdr = _parse_float(st.get('duration'))
            a_br = _parse_float(st.get('bit_rate'))
            if a_br is not None and a_br > 0:
                report.audio_bitrate_bps = int(round(a_br))

    pkt = _scan_packets(
        abs_path,
        ffprobe,
        video_gap_sec=video_gap_sec,
        audio_gap_sec=audio_gap_sec,
    )

    v_dur = v_dur_hdr if (v_dur_hdr is not None and v_dur_hdr > 0) else pkt['video_span_sec']
    a_dur = a_dur_hdr if (a_dur_hdr is not None and a_dur_hdr > 0) else pkt['audio_span_sec']
    report.video_duration_sec = round(v_dur, 3) if v_dur is not None else None
    report.audio_duration_sec = round(a_dur, 3) if a_dur is not None else None

    dur_candidates = [d for d in (fmt_dur, v_dur, a_dur) if d is not None and d > 0]
    report.duration_sec = round(max(dur_candidates), 3) if dur_candidates else 0.0

    if report.overall_bitrate_bps <= 0 and report.duration_sec > 0 and report.file_size > 0:
        report.overall_bitrate_bps = int(round((report.file_size * 8.0) / report.duration_sec))

    if v_dur is not None and a_dur is not None:
        report.av_diff_sec = round(abs(v_dur - a_dur), 3)
    else:
        report.av_diff_sec = 0.0

    report.gap_count = int(pkt['gap_count'])
    report.total_gap_sec = float(pkt['total_gap_sec'])
    report.backward_jump_count = int(pkt['backward_jump_count'])
    report.dropout_sec_count = int(pkt['dropout_sec_count'])
    report.anomalies = list(pkt['anomalies'])

    disc_evs = _extract_embedded_discontinuities(
        header,
        [a.at_sec for a in report.anomalies if a.kind == 'gap'],
        max_duration_sec=report.duration_sec,
    )
    report.discontinuity_count = len(disc_evs)
    if disc_evs:
        report.anomalies = sorted([*report.anomalies, *disc_evs], key=lambda e: e.at_sec)[:60]

    if deep_verify and report.anomalies:
        ffmpeg = _find_binary('ffmpeg')
        decode_evs = _verify_local_decode(
            abs_path, ffmpeg, [a.at_sec for a in report.anomalies]
        )
        report.decode_error_count = len(decode_evs)
        if decode_evs:
            report.anomalies = sorted([*report.anomalies, *decode_evs], key=lambda e: e.at_sec)[:60]

    if (
        report.gap_count == 0
        and report.discontinuity_count == 0
        and report.backward_jump_count == 0
        and report.dropout_sec_count == 0
        and report.decode_error_count == 0
        and report.av_diff_sec <= 0.35
    ):
        report.health = 'clean'
    elif report.total_gap_sec >= 1.0 or report.decode_error_count > 0 or report.av_diff_sec > 1.0:
        report.health = 'damaged'
    else:
        report.health = 'minor'

    return report
