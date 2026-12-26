from __future__ import annotations

import json
import os
import queue
import re
import shutil
import subprocess
import threading
import time
import uuid
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import PurePath
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

from loguru import logger
from lxml import etree

from ..danmaku.io import DanmakuWriter
from ..exception import ExistsError
from ..utils.job_object import assign_process_to_job
from .helpers import clean_path as _clean_path
from .helpers import norm_path_key as _norm_key
from .helpers import scan_media_files

__all__ = (
    'find_companion_danmaku',
    'scan_mergeable_files',
    'probe_media_segment',
    'probe_merge_plan',
    'merge_danmaku_xml_files',
    'ManualMergeJob',
    'ManualMergeManager',
)

_MERGEABLE_EXTS = frozenset(('.mp4', '.flv', '.m4s'))
_DIRECT_CONCAT_EXTS = frozenset(('.mp4', '.flv'))
_EXCLUDED_MP4_SUFFIXES = ('.part.mp4', '.tmp.mp4', '.merged.tmp.mp4')
_MAX_MERGE_SEGMENTS = 50
_MAX_JOB_HISTORY = 100
_AV_DRIFT_WARN_SEC = 0.5
_UNIX_EPOCH_THRESHOLD = 1_000_000_000
_FFMPEG_TIME_RE = re.compile(r'time=(\d+):(\d+):(\d+(?:\.\d+)?)')


def _parse_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num != num or num in (float('inf'), float('-inf')):
        return None
    return num


def _parse_int(value: Any) -> Optional[int]:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _parse_fps(raw: Any) -> Optional[float]:
    if not raw or not isinstance(raw, str):
        return None
    text = raw.strip()
    if '/' in text:
        parts = text.split('/', 1)
        num = _parse_float(parts[0])
        den = _parse_float(parts[1])
        if num is None or den is None or den <= 0 or num <= 0:
            return None
        return round(num / den, 3)
    val = _parse_float(text)
    if val is None or val <= 0:
        return None
    return round(val, 3)


def _is_excluded_scan_name(name: str) -> bool:
    lower = name.lower()
    if lower.endswith(_EXCLUDED_MP4_SUFFIXES):
        return True
    if '.merged.tmp.' in lower:
        return True
    return False


def _nearest_existing_dir(path: str) -> str:
    cur = os.path.abspath(path)
    while cur and not os.path.isdir(cur):
        parent = os.path.dirname(cur)
        if parent == cur:
            break
        cur = parent
    return cur or os.getcwd()


def find_companion_danmaku(video_path: str) -> Optional[str]:
    cleaned = _clean_path(video_path)
    if not cleaned:
        return None
    xml_path = str(PurePath(cleaned).with_suffix('.xml'))
    if os.path.isfile(xml_path):
        return xml_path
    return None


def scan_mergeable_files(
    directory: str,
    *,
    recursive: bool = False,
    limit: int = 200,
) -> Dict[str, Any]:
    def _build_item(
        full_path: str,
        name: str,
        parent_dir: str,
        st: os.stat_result,
        ext: str,
    ) -> Dict[str, Any]:
        xml_path = find_companion_danmaku(full_path)
        return {
            'path': full_path,
            'name': name,
            'dir': parent_dir,
            'size': int(st.st_size),
            'mtime': float(st.st_mtime),
            'ext': ext,
            'has_xml': xml_path is not None,
            'xml_path': xml_path,
        }

    return scan_media_files(
        directory,
        allowed_exts=_MERGEABLE_EXTS,
        exclude_predicate=_is_excluded_scan_name,
        item_builder=_build_item,
        recursive=recursive,
        limit=limit,
    )


def probe_media_segment(video_path: str) -> Dict[str, Any]:
    cleaned = _clean_path(video_path)
    if not cleaned:
        raise ValueError('請提供媒體檔案路徑')
    abs_path = os.path.abspath(os.path.expanduser(cleaned))
    if not os.path.isfile(abs_path):
        raise ValueError(f"媒體檔案不存在：'{cleaned}'")

    cmd = [
        'ffprobe',
        '-v',
        'error',
        '-print_format',
        'json',
        '-show_format',
        '-show_streams',
        abs_path,
    ]
    try:
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding='utf8',
            errors='replace',
        )
    except FileNotFoundError as exc:
        raise RuntimeError('找不到 ffprobe 執行檔，請確認 FFmpeg 已安裝並在 PATH 中') from exc

    assign_process_to_job(proc)
    try:
        stdout, stderr = proc.communicate(timeout=15)
    except subprocess.TimeoutExpired as exc:
        with suppress(OSError):
            proc.kill()
        with suppress(OSError):
            proc.wait(timeout=3)
        raise RuntimeError(f"ffprobe 探測逾時（超過 15 秒）：'{os.path.basename(abs_path)}'") from exc

    if proc.returncode != 0:
        err_msg = (stderr or '').strip() or f'exit code {proc.returncode}'
        raise RuntimeError(f"ffprobe 探測失敗（{os.path.basename(abs_path)}）：{err_msg}")

    try:
        payload = json.loads(stdout or '{}')
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"ffprobe 回傳非預期格式（{os.path.basename(abs_path)}）") from exc

    streams = payload.get('streams') or []
    fmt = payload.get('format') or {}

    video_stream: Optional[Dict[str, Any]] = None
    audio_stream: Optional[Dict[str, Any]] = None
    for stream in streams:
        if not isinstance(stream, dict):
            continue
        codec_type = stream.get('codec_type')
        if codec_type == 'video' and video_stream is None:
            disp = stream.get('disposition') or {}
            if disp.get('attached_pic') == 1:
                continue
            video_stream = stream
        elif codec_type == 'audio' and audio_stream is None:
            audio_stream = stream

    if video_stream is None:
        for stream in streams:
            if isinstance(stream, dict) and stream.get('codec_type') == 'video':
                video_stream = stream
                break

    fmt_dur = _parse_float(fmt.get('duration'))
    v_dur = _parse_float(video_stream.get('duration')) if video_stream else None
    a_dur = _parse_float(audio_stream.get('duration')) if audio_stream else None

    duration_sec = 0.0
    for candidate in (fmt_dur, v_dur, a_dur):
        if candidate is not None and candidate > 0:
            duration_sec = round(candidate, 3)
            break

    video_duration_sec = round(v_dur, 3) if v_dur is not None and v_dur > 0 else None
    audio_duration_sec = round(a_dur, 3) if a_dur is not None and a_dur > 0 else None
    if video_duration_sec is not None and audio_duration_sec is not None:
        av_drift_sec = round(abs(video_duration_sec - audio_duration_sec), 3)
    else:
        av_drift_sec = 0.0

    fps: Optional[float] = None
    if video_stream is not None:
        fps = _parse_fps(video_stream.get('avg_frame_rate')) or _parse_fps(
            video_stream.get('r_frame_rate')
        )

    try:
        size = int(os.path.getsize(abs_path))
    except OSError:
        size = _parse_int(fmt.get('size')) or 0

    ext = os.path.splitext(abs_path)[1].lower()
    xml_path = find_companion_danmaku(abs_path)

    return {
        'path': abs_path,
        'name': os.path.basename(abs_path),
        'duration_sec': duration_sec,
        'video_codec': (video_stream.get('codec_name') or '').lower() if video_stream else '',
        'width': _parse_int(video_stream.get('width')) if video_stream else None,
        'height': _parse_int(video_stream.get('height')) if video_stream else None,
        'pix_fmt': (video_stream.get('pix_fmt') or '').lower() if video_stream else '',
        'fps': fps,
        'video_duration_sec': video_duration_sec,
        'audio_codec': (audio_stream.get('codec_name') or '').lower() if audio_stream else '',
        'sample_rate': _parse_int(audio_stream.get('sample_rate')) if audio_stream else None,
        'channels': _parse_int(audio_stream.get('channels')) if audio_stream else None,
        'audio_duration_sec': audio_duration_sec,
        'av_drift_sec': av_drift_sec,
        'size': size,
        'ext': ext,
        'has_xml': xml_path is not None,
        'xml_path': xml_path,
    }


def probe_merge_plan(
    source_paths: List[str],
    *,
    output_dir: str = '',
    output_name: str = '',
    active_recording_paths: Iterable[str] = (),
) -> Dict[str, Any]:
    if not isinstance(source_paths, list):
        raise ValueError('source_paths 必須為路徑清單')

    cleaned_paths: List[str] = []
    for raw in source_paths:
        cleaned = _clean_path(str(raw))
        if not cleaned:
            raise ValueError('來源檔案清單包含空白路徑')
        cleaned_paths.append(cleaned)

    if len(cleaned_paths) < 2:
        raise ValueError('請至少選擇 2 個分段檔案進行合併')
    if len(cleaned_paths) > _MAX_MERGE_SEGMENTS:
        raise ValueError(f'單次最多支援合併 {_MAX_MERGE_SEGMENTS} 個分段檔案')

    abs_paths: List[str] = []
    seen_keys: set[str] = set()
    for p in cleaned_paths:
        abs_p = os.path.abspath(os.path.expanduser(p))
        if not os.path.exists(abs_p) or os.path.isdir(abs_p):
            raise ValueError(f"來源檔案不存在或為資料夾：'{p}'")
        key = _norm_key(abs_p)
        if key in seen_keys:
            raise ValueError(f"來源檔案清單包含重複路徑：'{p}'")
        seen_keys.add(key)
        abs_paths.append(abs_p)

    active_keys: set[str] = set()
    for raw_active in active_recording_paths or ():
        cleaned_active = _clean_path(str(raw_active))
        if cleaned_active:
            active_keys.add(_norm_key(os.path.abspath(os.path.expanduser(cleaned_active))))

    errors: List[str] = []
    warnings: List[str] = []
    segments: List[Dict[str, Any]] = []

    for idx, abs_p in enumerate(abs_paths, start=1):
        if _norm_key(abs_p) in active_keys:
            errors.append(
                f"第 {idx} 段（{os.path.basename(abs_p)}）正在錄製中，禁止合併正在寫入的檔案"
            )
        try:
            seg = probe_media_segment(abs_p)
        except Exception as exc:
            xml_path = find_companion_danmaku(abs_p)
            seg = {
                'path': abs_p,
                'name': os.path.basename(abs_p),
                'duration_sec': 0.0,
                'video_codec': '',
                'width': None,
                'height': None,
                'pix_fmt': '',
                'fps': None,
                'video_duration_sec': None,
                'audio_codec': '',
                'sample_rate': None,
                'channels': None,
                'audio_duration_sec': None,
                'av_drift_sec': 0.0,
                'size': int(os.path.getsize(abs_p)) if os.path.isfile(abs_p) else 0,
                'ext': os.path.splitext(abs_p)[1].lower(),
                'has_xml': xml_path is not None,
                'xml_path': xml_path,
            }
            errors.append(f"第 {idx} 段（{seg['name']}）探測失敗：{exc}")
        segments.append(seg)

    base = segments[0]
    base_ext = base['ext']
    has_m4s_error = False

    for idx, seg in enumerate(segments, start=1):
        seg_label = f"第 {idx} 段（{seg['name']}）"
        if seg['ext'] == '.m4s':
            if not has_m4s_error:
                errors.append(
                    '包含 .m4s 分段，請先使用「手動轉封裝 MP4」將 .m4s 轉封裝為 .mp4 後再進行合併'
                )
                has_m4s_error = True
        elif seg['ext'] not in _DIRECT_CONCAT_EXTS:
            errors.append(f"{seg_label}副檔名 '{seg['ext'] or '無'}' 不支援無損合併")

        if idx > 1 and seg['ext'] != base_ext:
            errors.append(
                f"{seg_label}副檔名為 {seg['ext']}，與第 1 段（{base_ext}）不一致，無法直接無損拼接"
            )

        if not seg['video_codec'] or seg['duration_sec'] <= 0:
            errors.append(f'{seg_label}缺少有效視訊軌或時長為 0，無法合併')
        elif idx > 1 and base['video_codec']:
            if seg['video_codec'] != base['video_codec']:
                errors.append(
                    f"{seg_label}影像編碼為 {seg['video_codec']}，與第 1 段（{base['video_codec']}）不一致"
                )
            if (seg['width'], seg['height']) != (base['width'], base['height']):
                errors.append(
                    f"{seg_label}解析度為 {seg['width']}x{seg['height']}，"
                    f"與第 1 段（{base['width']}x{base['height']}）不一致"
                )
            if seg['pix_fmt'] and base['pix_fmt'] and seg['pix_fmt'] != base['pix_fmt']:
                errors.append(
                    f"{seg_label}像素格式為 {seg['pix_fmt']}，與第 1 段（{base['pix_fmt']}）不一致"
                )

        if idx > 1:
            base_has_audio = bool(base['audio_codec'])
            seg_has_audio = bool(seg['audio_codec'])
            if base_has_audio != seg_has_audio:
                errors.append(
                    f"{seg_label}音訊軌有無與第 1 段不一致（第 1 段{'有' if base_has_audio else '無'}音訊，"
                    f"{seg_label}{'有' if seg_has_audio else '無'}音訊）"
                )
            elif base_has_audio and seg_has_audio:
                if seg['audio_codec'] != base['audio_codec']:
                    errors.append(
                        f"{seg_label}音訊編碼為 {seg['audio_codec']}，與第 1 段（{base['audio_codec']}）不一致"
                    )
                if seg['sample_rate'] != base['sample_rate']:
                    errors.append(
                        f"{seg_label}音訊採樣率為 {seg['sample_rate']}Hz，"
                        f"與第 1 段（{base['sample_rate']}Hz）不一致"
                    )
                if seg['channels'] != base['channels']:
                    errors.append(
                        f"{seg_label}音訊聲道數為 {seg['channels']}，"
                        f"與第 1 段（{base['channels']}）不一致"
                    )

        if seg['av_drift_sec'] >= _AV_DRIFT_WARN_SEC:
            warnings.append(
                f"{seg_label}音畫長度差達 {seg['av_drift_sec']:.2f} 秒，跨段合併後可能輕微影響後續音畫同步"
            )

    xml_count = sum(1 for seg in segments if seg['has_xml'])
    if xml_count == 0:
        warnings.append('所有分段皆無同名 .xml 彈幕檔，將僅合併影片。')
    elif xml_count < len(segments):
        warnings.append(
            f'部分分段缺少同名 .xml 彈幕檔（{xml_count}/{len(segments)} 段有彈幕），'
            '將僅合併現有彈幕並依各段影片時長維持正確時間偏移。'
        )

    out_ext = base_ext if base_ext in _DIRECT_CONCAT_EXTS else '.mp4'
    cleaned_out_dir = _clean_path(output_dir)
    if cleaned_out_dir:
        target_dir = os.path.abspath(os.path.expanduser(cleaned_out_dir))
        if os.path.isfile(target_dir):
            errors.append(f"輸出目錄指向已存在的檔案：'{cleaned_out_dir}'")
            target_dir = os.path.dirname(target_dir)
    else:
        target_dir = os.path.dirname(abs_paths[0])

    cleaned_out_name = _clean_path(output_name)
    if cleaned_out_name:
        base_name = os.path.basename(cleaned_out_name)
        if not base_name:
            base_name = f'{PurePath(abs_paths[0]).stem}_merged{out_ext}'
        elif not base_name.lower().endswith(out_ext):
            base_name = f'{base_name}{out_ext}'
    else:
        base_name = f'{PurePath(abs_paths[0]).stem}_merged{out_ext}'

    suggested_output_path = os.path.join(target_dir, base_name)
    if _norm_key(suggested_output_path) in seen_keys:
        if cleaned_out_name:
            errors.append('輸出檔案路徑不可與任何來源分段檔案相同')
        stem = PurePath(base_name).stem
        suffix = PurePath(base_name).suffix or out_ext
        counter = 1
        while True:
            candidate = os.path.join(target_dir, f'{stem}_merged_{counter}{suffix}')
            if _norm_key(candidate) not in seen_keys:
                suggested_output_path = candidate
                break
            counter += 1

    suggested_xml_path = str(PurePath(suggested_output_path).with_suffix('.xml'))

    total_size = sum(int(seg['size']) for seg in segments)
    required_bytes = int(total_size * 1.1)
    disk_free_bytes: Optional[int] = None
    try:
        usage_dir = _nearest_existing_dir(target_dir)
        disk_free_bytes = int(shutil.disk_usage(usage_dir).free)
        if disk_free_bytes < required_bytes:
            need_mb = required_bytes / (1024 * 1024)
            free_mb = disk_free_bytes / (1024 * 1024)
            errors.append(
                f'目標磁碟剩餘空間不足（需要至少 {need_mb:.1f} MB，目前剩餘 {free_mb:.1f} MB）'
            )
    except OSError as exc:
        warnings.append(f'無法檢查目標磁碟剩餘空間：{exc}')

    total_duration_sec = round(sum(float(seg['duration_sec']) for seg in segments), 3)

    return {
        'compatible': len(errors) == 0,
        'errors': errors,
        'warnings': warnings,
        'segments': segments,
        'total_duration_sec': total_duration_sec,
        'total_size': total_size,
        'required_bytes': required_bytes,
        'disk_free_bytes': disk_free_bytes,
        'xml_count': xml_count,
        'suggested_output_path': suggested_output_path,
        'suggested_xml_path': suggested_xml_path,
        'output_ext': out_ext,
    }


def merge_danmaku_xml_files(
    segments: List[Tuple[Optional[str], float]],
    output_xml_path: str,
) -> Dict[str, Any]:
    counts: Dict[str, int] = {
        'd': 0,
        'sc': 0,
        'gift': 0,
        'guard': 0,
        'toast': 0,
        'total': 0,
    }
    has_any_xml = any(bool(xml_p and os.path.isfile(xml_p)) for xml_p, _dur in segments)
    if not has_any_xml:
        return {
            'merged': False,
            'xml_path': None,
            'counts': counts,
        }

    abs_out = os.path.abspath(os.path.expanduser(_clean_path(output_xml_path)))
    out_dir = os.path.dirname(abs_out)
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)

    tmp_path = os.path.join(
        out_dir,
        f'.{os.path.basename(abs_out)}.{uuid.uuid4().hex[:8]}.tmp',
    )
    parser = etree.XMLParser(recover=True)
    metadata_written = False
    offset_sec = 0.0

    try:
        with open(tmp_path, 'wt', encoding='utf8') as fp:
            fp.write(DanmakuWriter._XML_HEAD)

            for xml_path, seg_duration in segments:
                dur = max(0.0, float(seg_duration or 0.0))
                if xml_path and os.path.isfile(xml_path):
                    tree = etree.parse(xml_path, parser)
                    root = tree.getroot()
                    if root is not None:
                        for child in root:
                            tag = child.tag
                            if not isinstance(tag, str):
                                continue
                            if tag in ('metadata', 'BililiveRecorderRecordInfo'):
                                if not metadata_written:
                                    child.tail = None
                                    serialized = etree.tostring(child, encoding='unicode').strip()
                                    fp.write(f'    {serialized}\n')
                                    metadata_written = True
                                continue
                            if tag == 'd':
                                p_attr = child.get('p')
                                if p_attr:
                                    parts = p_attr.split(',')
                                    try:
                                        orig_t = float(parts[0])
                                        parts[0] = f'{orig_t + offset_sec:.3f}'
                                        child.set('p', ','.join(parts))
                                    except (ValueError, IndexError):
                                        pass
                                child.tail = None
                                fp.write(f"    {etree.tostring(child, encoding='unicode')}\n")
                                counts['d'] += 1
                                counts['total'] += 1
                            elif tag in ('sc', 'gift', 'guard', 'toast'):
                                ts_attr = child.get('ts')
                                if ts_attr is not None:
                                    try:
                                        ts_val = float(ts_attr)
                                        if ts_val < _UNIX_EPOCH_THRESHOLD:
                                            child.set('ts', f'{ts_val + offset_sec:.3f}')
                                    except ValueError:
                                        pass
                                child.tail = None
                                fp.write(f"    {etree.tostring(child, encoding='unicode')}\n")
                                counts[tag] += 1
                                counts['total'] += 1
                offset_sec += dur

            fp.write('</i>\n')

        # Verify generated XML is well-formed before atomic replacement
        etree.parse(tmp_path)
        os.replace(tmp_path, abs_out)
    except Exception:
        with suppress(OSError):
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        raise

    return {
        'merged': True,
        'xml_path': abs_out,
        'counts': counts,
    }


@dataclass
class ManualMergeJob:
    job_id: str
    source_paths: List[str]
    output_path: str
    output_xml_path: Optional[str] = None
    merge_danmaku: bool = True
    status: str = 'queued'
    progress: float = 0.0
    total_duration_sec: float = 0.0
    warnings: List[str] = field(default_factory=list)
    danmaku_counts: Optional[Dict[str, int]] = None
    error: str = ''
    created_at: float = 0.0
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    overwrite: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            'job_id': self.job_id,
            'source_paths': list(self.source_paths),
            'output_path': self.output_path,
            'output_xml_path': self.output_xml_path,
            'merge_danmaku': bool(self.merge_danmaku),
            'status': self.status,
            'progress': round(max(0.0, min(1.0, float(self.progress))), 4),
            'total_duration_sec': round(max(0.0, float(self.total_duration_sec)), 3),
            'warnings': list(self.warnings),
            'danmaku_counts': dict(self.danmaku_counts) if self.danmaku_counts is not None else None,
            'error': self.error,
            'created_at': float(self.created_at),
            'started_at': float(self.started_at) if self.started_at is not None else None,
            'finished_at': float(self.finished_at) if self.finished_at is not None else None,
        }


class ManualMergeManager:
    """Manages on-demand lossless concat merge jobs with companion danmaku XML offset merging."""

    def __init__(
        self,
        active_recording_paths_provider: Optional[Callable[[], Iterable[str]]] = None,
    ) -> None:
        self._active_recording_paths_provider = active_recording_paths_provider
        self._lock = threading.RLock()
        self._jobs: Dict[str, ManualMergeJob] = {}
        self._job_segments: Dict[str, List[Tuple[Optional[str], float]]] = {}
        self._queue: queue.Queue[Optional[str]] = queue.Queue()
        self._worker_thread: Optional[threading.Thread] = None
        self._active_proc: Optional[subprocess.Popen[str]] = None
        self._active_temp_files: List[str] = []
        self._stopped = False

    def has_active_jobs(self) -> bool:
        with self._lock:
            return any(job.status in ('queued', 'running') for job in self._jobs.values())

    def start(self) -> None:
        with self._lock:
            self._stopped = False
            self._ensure_worker_locked()

    def stop(self, timeout: float = 5.0) -> None:
        with self._lock:
            if self._stopped:
                return
            self._stopped = True
            worker = self._worker_thread
            self._worker_thread = None
            active_proc = self._active_proc
            temp_files = list(self._active_temp_files)

        if active_proc is not None and active_proc.poll() is None:
            with suppress(OSError):
                active_proc.terminate()
            try:
                active_proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                with suppress(OSError):
                    active_proc.kill()
                with suppress(OSError):
                    active_proc.wait(timeout=2.0)

        if worker is not None and worker.is_alive():
            self._queue.put(None)
            worker.join(timeout=timeout)

        for path in temp_files:
            with suppress(OSError):
                if os.path.exists(path):
                    os.remove(path)

    def _ensure_worker_locked(self) -> None:
        if self._worker_thread is not None and self._worker_thread.is_alive():
            return
        self._worker_thread = threading.Thread(
            target=self._worker_loop,
            name='blrec-manual-merge',
            daemon=True,
        )
        self._worker_thread.start()

    def _prune_jobs_locked(self) -> None:
        if len(self._jobs) <= _MAX_JOB_HISTORY:
            return
        removable = [
            job_id
            for job_id, job in self._jobs.items()
            if job.status in ('completed', 'failed')
        ]
        excess = len(self._jobs) - _MAX_JOB_HISTORY
        for job_id in removable[:excess]:
            self._jobs.pop(job_id, None)
            self._job_segments.pop(job_id, None)

    def _get_active_recording_paths(self) -> List[str]:
        if self._active_recording_paths_provider is None:
            return []
        try:
            return [str(p) for p in (self._active_recording_paths_provider() or ()) if p]
        except Exception as exc:
            logger.debug(f'Failed to inspect active recording paths: {repr(exc)}')
            return []

    def probe(
        self,
        source_paths: List[str],
        *,
        output_dir: str = '',
        output_name: str = '',
    ) -> Dict[str, Any]:
        return probe_merge_plan(
            source_paths,
            output_dir=output_dir,
            output_name=output_name,
            active_recording_paths=self._get_active_recording_paths(),
        )

    def enqueue(
        self,
        source_paths: List[str],
        *,
        output_dir: str = '',
        output_name: str = '',
        merge_danmaku: bool = True,
        overwrite: bool = False,
    ) -> Dict[str, Any]:
        plan = self.probe(
            source_paths,
            output_dir=output_dir,
            output_name=output_name,
        )
        if not plan['compatible']:
            raise ValueError('；'.join(plan['errors']) or '分段規格不相容，無法無損合併')

        abs_sources = [seg['path'] for seg in plan['segments']]
        source_keys = {_norm_key(p) for p in abs_sources}
        output_path = str(plan['suggested_output_path'])
        dst_key = _norm_key(output_path)

        if dst_key in source_keys:
            raise ValueError('輸出檔案路徑不可與任何來源分段檔案相同')

        will_merge_xml = bool(merge_danmaku) and any(
            bool(seg.get('xml_path')) for seg in plan['segments']
        )
        target_xml = str(PurePath(output_path).with_suffix('.xml')) if will_merge_xml else None
        target_xml_key = _norm_key(target_xml) if target_xml is not None else None
        if target_xml_key is not None:
            source_xml_keys = {
                _norm_key(seg['xml_path'])
                for seg in plan['segments']
                if seg.get('xml_path')
            }
            if target_xml_key in source_xml_keys:
                raise ValueError('目標彈幕檔案路徑不可與任何來源彈幕檔案相同')

        out_dir = os.path.dirname(output_path)
        if out_dir:
            try:
                os.makedirs(out_dir, exist_ok=True)
            except OSError as exc:
                raise ValueError(f"無法建立輸出目錄 '{out_dir}': {exc}") from exc

        with self._lock:
            if self._stopped:
                self._stopped = False

            for existing in self._jobs.values():
                if existing.status in ('queued', 'running'):
                    if _norm_key(existing.output_path) == dst_key:
                        raise ExistsError(f"目標輸出檔案正在被其他合併任務寫入：'{output_path}'")
                    if target_xml_key is not None and existing.merge_danmaku:
                        existing_segs = self._job_segments.get(existing.job_id, ())
                        if any(bool(xml_p) for xml_p, _dur in existing_segs):
                            existing_xml = str(PurePath(existing.output_path).with_suffix('.xml'))
                            if _norm_key(existing_xml) == target_xml_key:
                                raise ExistsError(
                                    f"目標彈幕檔案正在被其他合併任務寫入：'{target_xml}'"
                                )

            if os.path.exists(output_path) and not overwrite:
                raise ExistsError(f"目標輸出檔案已存在：'{output_path}'")
            if target_xml is not None and os.path.exists(target_xml) and not overwrite:
                raise ExistsError(f"目標彈幕檔案已存在：'{target_xml}'")

            job_id = uuid.uuid4().hex[:12]
            job = ManualMergeJob(
                job_id=job_id,
                source_paths=abs_sources,
                output_path=output_path,
                output_xml_path=None,
                merge_danmaku=bool(merge_danmaku),
                status='queued',
                progress=0.0,
                total_duration_sec=float(plan['total_duration_sec']),
                warnings=list(plan['warnings']),
                danmaku_counts=None,
                error='',
                created_at=time.time(),
                overwrite=bool(overwrite),
            )
            self._jobs[job_id] = job
            self._job_segments[job_id] = [
                (seg['xml_path'], float(seg['duration_sec'])) for seg in plan['segments']
            ]
            self._prune_jobs_locked()
            self._ensure_worker_locked()
            self._queue.put(job_id)
            return job.to_dict()

    def list_jobs(self) -> List[Dict[str, Any]]:
        with self._lock:
            jobs = sorted(self._jobs.values(), key=lambda j: j.created_at, reverse=True)
            return [j.to_dict() for j in jobs]

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            job = self._jobs.get(job_id)
            return job.to_dict() if job is not None else None

    def _worker_loop(self) -> None:
        while True:
            job_id = self._queue.get()
            if job_id is None:
                self._queue.task_done()
                break
            try:
                with self._lock:
                    job = self._jobs.get(job_id)
                    segments = list(self._job_segments.get(job_id, ()))
                if job is not None:
                    self._process_job(job, segments)
            except Exception as exc:
                logger.error(f'Unexpected error in manual merge worker for {job_id}: {repr(exc)}')
            finally:
                self._queue.task_done()

    @staticmethod
    def _escape_ffconcat_path(path: str) -> str:
        normalized = path.replace('\\', '/')
        return normalized.replace("'", "'\\''")

    @staticmethod
    def _read_ffmpeg_stderr(
        proc: subprocess.Popen[str],
        total_duration_sec: float,
        on_progress: Callable[[float], None],
    ) -> List[str]:
        tail_lines: List[str] = []
        if proc.stderr is None:
            return tail_lines

        buf = ''
        while True:
            chunk = proc.stderr.read(256)
            if not chunk:
                break
            buf += chunk
            parts = re.split(r'[\r\n]+', buf)
            buf = parts.pop() if parts else ''
            for line in parts:
                stripped = line.strip()
                if not stripped:
                    continue
                tail_lines.append(stripped)
                if len(tail_lines) > 25:
                    tail_lines.pop(0)
                match = _FFMPEG_TIME_RE.search(stripped)
                if match and total_duration_sec > 0:
                    hours = int(match.group(1))
                    minutes = int(match.group(2))
                    seconds = float(match.group(3))
                    cur_sec = hours * 3600 + minutes * 60 + seconds
                    on_progress(min(0.95, max(0.0, cur_sec / total_duration_sec)))

        if buf.strip():
            tail_lines.append(buf.strip())
            if len(tail_lines) > 25:
                tail_lines.pop(0)
        return tail_lines

    def _process_job(
        self,
        job: ManualMergeJob,
        segments: List[Tuple[Optional[str], float]],
    ) -> None:
        with self._lock:
            job.status = 'running'
            job.started_at = time.time()
            job.progress = 0.0

        output_path = job.output_path
        out_dir = os.path.dirname(output_path) or '.'
        out_stem = PurePath(output_path).stem
        out_ext = os.path.splitext(output_path)[1].lower() or '.mp4'

        list_path = os.path.join(out_dir, f'.{out_stem}.{job.job_id}.ffconcat.txt')
        tmp_out_path = os.path.join(out_dir, f'{out_stem}.{job.job_id}.merged.tmp{out_ext}')

        def _update_progress(p: float) -> None:
            with self._lock:
                job.progress = p

        proc: Optional[subprocess.Popen[str]] = None
        try:
            with self._lock:
                self._active_temp_files = [list_path, tmp_out_path]
            if self._stopped:
                raise RuntimeError('手動合併已中止')

            for src in job.source_paths:
                if not os.path.isfile(src):
                    raise FileNotFoundError(f"來源分段檔案已不存在：'{src}'")

            if os.path.exists(output_path) and not job.overwrite:
                raise ExistsError(f"目標輸出檔案已存在：'{output_path}'")

            os.makedirs(out_dir, exist_ok=True)
            with open(list_path, 'wt', encoding='utf8') as fp:
                fp.write('ffconcat version 1.0\n')
                for src in job.source_paths:
                    fp.write(f"file '{self._escape_ffconcat_path(src)}'\n")

            with suppress(OSError):
                if os.path.exists(tmp_out_path):
                    os.remove(tmp_out_path)

            cmd = [
                'ffmpeg',
                '-hide_banner',
                '-y',
                '-f',
                'concat',
                '-safe',
                '0',
                '-i',
                list_path,
                '-c',
                'copy',
            ]
            if out_ext == '.mp4':
                cmd.extend(['-movflags', '+faststart'])
            cmd.append(tmp_out_path)

            logger.info(
                f"Manual merge starting ({len(job.source_paths)} segments) -> '{output_path}'"
            )
            try:
                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding='utf8',
                    errors='replace',
                )
            except FileNotFoundError as exc:
                raise RuntimeError('找不到 ffmpeg 執行檔，請確認 FFmpeg 已安裝並在 PATH 中') from exc

            assign_process_to_job(proc)
            with self._lock:
                self._active_proc = proc

            tail_lines = self._read_ffmpeg_stderr(proc, job.total_duration_sec, _update_progress)
            returncode = proc.wait()

            if self._stopped:
                raise RuntimeError('手動合併已中止')
            if returncode != 0:
                detail = tail_lines[-1] if tail_lines else f'exit code {returncode}'
                raise RuntimeError(f'ffmpeg 無損合併失敗：{detail}')
            if not os.path.isfile(tmp_out_path) or os.path.getsize(tmp_out_path) <= 0:
                raise RuntimeError('ffmpeg 無損合併未產生有效輸出檔')

            if os.path.exists(output_path) and not job.overwrite:
                raise ExistsError(f"目標輸出檔案已存在：'{output_path}'")

            os.replace(tmp_out_path, output_path)
            _update_progress(0.97)

            output_xml_path: Optional[str] = None
            danmaku_counts: Optional[Dict[str, int]] = None
            if job.merge_danmaku:
                target_xml = str(PurePath(output_path).with_suffix('.xml'))
                has_any_xml = any(
                    bool(xml_p and os.path.isfile(xml_p)) for xml_p, _dur in segments
                )
                if has_any_xml and os.path.exists(target_xml) and not job.overwrite:
                    raise ExistsError(f"目標彈幕檔案已存在：'{target_xml}'")
                dm_res = merge_danmaku_xml_files(segments, target_xml)
                output_xml_path = dm_res['xml_path']
                danmaku_counts = dm_res['counts']

            with self._lock:
                job.output_xml_path = output_xml_path
                job.danmaku_counts = danmaku_counts
                job.status = 'completed'
                job.progress = 1.0
                job.error = ''
                job.finished_at = time.time()
            logger.info(f"Manual merge completed: '{output_path}'")
        except Exception as exc:
            with suppress(OSError):
                if os.path.exists(tmp_out_path):
                    os.remove(tmp_out_path)
            with self._lock:
                job.status = 'failed'
                job.error = str(exc) or repr(exc)
                job.finished_at = time.time()
            logger.warning(f"Manual merge failed for '{output_path}': {job.error}")
        finally:
            with self._lock:
                if self._active_proc is proc:
                    self._active_proc = None
                self._active_temp_files = []
            for p in (list_path, tmp_out_path):
                with suppress(OSError):
                    if os.path.exists(p):
                        os.remove(p)
