from __future__ import annotations

import asyncio
import os
import queue
import threading
import time
import uuid
from contextlib import suppress
from dataclasses import dataclass
from pathlib import PurePath
from typing import TYPE_CHECKING, Any, Callable, Dict, Iterable, List, Optional, Tuple, Union

from loguru import logger
from reactivex.scheduler import ThreadPoolScheduler

from ..exception import ExistsError
from ..path import (
    extra_metadata_path,
    ffmpeg_metadata_path,
    playlist_path,
    record_metadata_path,
)
from .ffmpeg_metadata import make_metadata_file
from .helpers import clean_path as _clean_path
from .helpers import norm_path_key as _norm_key
from .helpers import scan_media_files
from .remux import RemuxingProgress, RemuxingResult, remux_video, summarize_remux_error

if TYPE_CHECKING:
    from ..history import HistoryStore

__all__ = (
    'ManualRemuxJob',
    'ManualRemuxManager',
    'scan_remuxable_files',
)

_REMUXABLE_EXTS = frozenset(('.flv', '.m4s'))
_MAX_JOB_HISTORY = 100


def scan_remuxable_files(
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
        mp4_path = str(PurePath(full_path).with_suffix('.mp4'))
        return {
            'path': full_path,
            'name': name,
            'dir': parent_dir,
            'size': int(st.st_size),
            'mtime': float(st.st_mtime),
            'ext': ext,
            'has_mp4': os.path.isfile(mp4_path),
        }

    return scan_media_files(
        directory,
        allowed_exts=_REMUXABLE_EXTS,
        item_builder=_build_item,
        recursive=recursive,
        limit=limit,
    )


@dataclass
class ManualRemuxJob:
    job_id: str
    source_path: str
    output_path: str
    status: str = 'queued'
    progress: float = 0.0
    delete_source: bool = False
    overwrite: bool = False
    error: str = ''
    created_at: float = 0.0
    started_at: Optional[float] = None
    finished_at: Optional[float] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            'job_id': self.job_id,
            'source_path': self.source_path,
            'output_path': self.output_path,
            'status': self.status,
            'progress': round(max(0.0, min(1.0, float(self.progress))), 4),
            'delete_source': bool(self.delete_source),
            'overwrite': bool(self.overwrite),
            'error': self.error,
            'created_at': float(self.created_at),
            'started_at': float(self.started_at) if self.started_at is not None else None,
            'finished_at': float(self.finished_at) if self.finished_at is not None else None,
        }


class ManualRemuxManager:
    """Manages on-demand lossless remux jobs for .m4s and .flv files."""

    def __init__(
        self,
        history_store_provider: Optional[Callable[[], Optional[HistoryStore]]] = None,
        active_recording_paths_provider: Optional[Callable[[], Iterable[str]]] = None,
    ) -> None:
        self._history_store_provider = history_store_provider
        self._active_recording_paths_provider = active_recording_paths_provider
        self._lock = threading.RLock()
        self._jobs: Dict[str, ManualRemuxJob] = {}
        self._queue: queue.Queue[Optional[str]] = queue.Queue()
        self._worker_thread: Optional[threading.Thread] = None
        self._remux_scheduler = ThreadPoolScheduler(max_workers=1)
        self._active_subscription: Optional[Any] = None
        self._active_done_event: Optional[threading.Event] = None
        self._active_part_path: Optional[str] = None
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
            active_sub = self._active_subscription
            active_done = self._active_done_event
            active_part = self._active_part_path
        if active_sub is not None:
            with suppress(Exception):
                active_sub.dispose()
        if active_done is not None:
            active_done.set()
        if worker is not None and worker.is_alive():
            self._queue.put(None)
            worker.join(timeout=timeout)
        if active_part:
            with suppress(OSError):
                if os.path.exists(active_part):
                    os.remove(active_part)

    def _ensure_worker_locked(self) -> None:
        if self._worker_thread is not None and self._worker_thread.is_alive():
            return
        self._worker_thread = threading.Thread(
            target=self._worker_loop,
            name='blrec-manual-remux',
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

    def enqueue(
        self,
        source_path: str,
        *,
        output_dir: str = '',
        delete_source: bool = False,
        overwrite: bool = False,
    ) -> Dict[str, Any]:
        cleaned_src = _clean_path(source_path)
        if not cleaned_src:
            raise ValueError('請提供來源檔案路徑')
        abs_src = os.path.abspath(os.path.expanduser(cleaned_src))
        if not os.path.isfile(abs_src):
            raise ValueError(f"來源檔案不存在：'{cleaned_src}'")
        ext = os.path.splitext(abs_src)[1].lower()
        if ext not in _REMUXABLE_EXTS:
            raise ValueError(f"僅支援 .flv 或 .m4s 檔案，收到：'{ext or '無副檔名'}'")

        cleaned_out = _clean_path(output_dir)
        if cleaned_out:
            out_dir = os.path.abspath(os.path.expanduser(cleaned_out))
            if os.path.isfile(out_dir):
                raise ValueError(f"輸出目錄指向已存在的檔案：'{cleaned_out}'")
            try:
                os.makedirs(out_dir, exist_ok=True)
            except OSError as exc:
                raise ValueError(f"無法建立輸出目錄 '{cleaned_out}': {exc}") from exc
        else:
            out_dir = os.path.dirname(abs_src)

        stem = PurePath(abs_src).stem
        output_path = os.path.join(out_dir, f'{stem}.mp4')

        src_key = _norm_key(abs_src)
        dst_key = _norm_key(output_path)

        if self._active_recording_paths_provider is not None:
            active_keys = set()
            try:
                for raw_active in self._active_recording_paths_provider() or ():
                    cleaned_active = _clean_path(str(raw_active))
                    if cleaned_active:
                        active_keys.add(_norm_key(os.path.expanduser(cleaned_active)))
            except Exception as exc:
                logger.debug(f'Failed to inspect active recording paths: {repr(exc)}')
            if src_key in active_keys:
                raise ExistsError(f"該檔案正在錄製中，請等待下播後再進行手動轉封裝：'{abs_src}'")

        with self._lock:
            if self._stopped:
                self._stopped = False
            for existing in self._jobs.values():
                if existing.status in ('queued', 'running'):
                    if _norm_key(existing.source_path) == src_key:
                        raise ExistsError(f"檔案已在轉封裝佇列或處理中：'{abs_src}'")
                    if _norm_key(existing.output_path) == dst_key:
                        raise ExistsError(f"目標輸出檔案正在被其他轉封裝任務寫入：'{output_path}'")

            if os.path.exists(output_path) and not overwrite:
                raise ExistsError(f"目標 MP4 檔案已存在：'{output_path}'")

            job = ManualRemuxJob(
                job_id=uuid.uuid4().hex[:12],
                source_path=abs_src,
                output_path=output_path,
                status='queued',
                progress=0.0,
                delete_source=bool(delete_source),
                overwrite=bool(overwrite),
                created_at=time.time(),
            )
            self._jobs[job.job_id] = job
            self._prune_jobs_locked()
            self._ensure_worker_locked()
            self._queue.put(job.job_id)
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
                if job is not None:
                    self._process_job(job)
            except Exception as exc:
                logger.error(f'Unexpected error in manual remux worker for {job_id}: {repr(exc)}')
            finally:
                self._queue.task_done()

    def _resolve_input_and_metadata(self, source_path: str) -> Tuple[str, Optional[str], Optional[str]]:
        ext = os.path.splitext(source_path)[1].lower()
        temp_meta_path: Optional[str] = None
        meta_path: Optional[str] = None
        existed_before = os.path.isfile(ffmpeg_metadata_path(source_path))

        if ext == '.m4s':
            m3u8_file = playlist_path(source_path)
            if os.path.isfile(m3u8_file):
                in_path = m3u8_file
                if os.path.isfile(record_metadata_path(source_path)):
                    try:
                        meta_path = asyncio.run(make_metadata_file(source_path))
                        if not existed_before:
                            temp_meta_path = meta_path
                    except Exception as exc:
                        logger.debug(f"Manual remux skipped metadata for '{source_path}': {repr(exc)}")
                        meta_path = None
            else:
                in_path = source_path
            return in_path, meta_path, temp_meta_path

        in_path = source_path
        if os.path.isfile(extra_metadata_path(source_path)):
            try:
                meta_path = asyncio.run(make_metadata_file(source_path))
                if not existed_before:
                    temp_meta_path = meta_path
            except Exception as exc:
                logger.debug(f"Manual remux skipped FLV metadata for '{source_path}': {repr(exc)}")
                meta_path = None
        return in_path, meta_path, temp_meta_path

    def _run_remux_sync(
        self,
        in_path: str,
        out_path: str,
        metadata_path: Optional[str],
        *,
        remove_filler_data: bool,
        include_chapters: bool,
        on_progress: Callable[[float], None],
    ) -> Tuple[Optional[RemuxingResult], Optional[Exception]]:
        result_box: Dict[str, Any] = {'result': None, 'error': None}
        done_event = threading.Event()

        def on_next(val: Union[RemuxingProgress, RemuxingResult]) -> None:
            if isinstance(val, RemuxingProgress):
                if val.total > 0:
                    on_progress(min(0.99, max(0.0, val.count / float(val.total))))
            elif isinstance(val, RemuxingResult):
                result_box['result'] = val

        def on_error(err: Exception) -> None:
            result_box['error'] = err
            done_event.set()

        def on_completed() -> None:
            done_event.set()

        sub = remux_video(
            in_path,
            out_path,
            metadata_path,
            display_progress=False,
            remove_filler_data=remove_filler_data,
            include_chapters=include_chapters,
        ).subscribe(
            on_next=on_next,
            on_error=on_error,
            on_completed=on_completed,
            scheduler=self._remux_scheduler,
        )
        with self._lock:
            self._active_subscription = sub
            self._active_done_event = done_event
            already_stopped = self._stopped
        if already_stopped:
            with suppress(Exception):
                sub.dispose()
            done_event.set()
        try:
            done_event.wait()
        finally:
            with self._lock:
                if self._active_subscription is sub:
                    self._active_subscription = None
                if self._active_done_event is done_event:
                    self._active_done_event = None
            with suppress(Exception):
                sub.dispose()
        if self._stopped and result_box['error'] is None and result_box['result'] is None:
            return None, RuntimeError('手動轉封裝已中止')
        return result_box['result'], result_box['error']

    @staticmethod
    def _cleanup_source_files(source_path: str) -> None:
        ext = os.path.splitext(source_path)[1].lower()
        targets = [source_path, ffmpeg_metadata_path(source_path)]
        if ext == '.m4s':
            targets.extend([playlist_path(source_path), record_metadata_path(source_path)])
        elif ext == '.flv':
            targets.append(extra_metadata_path(source_path))
        for p in targets:
            with suppress(OSError):
                if os.path.isfile(p):
                    os.remove(p)

    def _process_job(self, job: ManualRemuxJob) -> None:
        with self._lock:
            job.status = 'running'
            job.started_at = time.time()
            job.progress = 0.0

        source_path = job.source_path
        output_path = job.output_path
        part_path = os.path.join(
            os.path.dirname(output_path),
            f'{PurePath(output_path).stem}.part.{job.job_id}.mp4',
        )
        temp_meta_path: Optional[str] = None

        def _update_progress(p: float) -> None:
            with self._lock:
                job.progress = p

        try:
            with self._lock:
                self._active_part_path = part_path
            if self._stopped:
                raise RuntimeError('手動轉封裝已中止')
            if not os.path.isfile(source_path):
                raise FileNotFoundError(f"來源檔案已不存在：'{source_path}'")

            in_path, meta_path, temp_meta_path = self._resolve_input_and_metadata(source_path)
            ext = os.path.splitext(source_path)[1].lower()
            use_filler_filter = ext == '.m4s' and in_path.lower().endswith('.m3u8')
            use_chapters = meta_path is not None

            with suppress(OSError):
                if os.path.exists(part_path):
                    os.remove(part_path)

            logger.info(f"Manual remux starting: '{in_path}' -> '{output_path}'")
            remux_res, err = self._run_remux_sync(
                in_path,
                part_path,
                meta_path,
                remove_filler_data=use_filler_filter,
                include_chapters=use_chapters,
                on_progress=_update_progress,
            )

            need_retry = (
                not self._stopped
                and err is None
                and remux_res is not None
                and (not remux_res.is_done() or (use_filler_filter and remux_res.is_failed()))
                and not remux_res.is_empty_output()
                and (use_filler_filter or meta_path is not None)
            )
            if need_retry:
                logger.warning(
                    f"Manual remux failed with metadata/filler filter for '{in_path}'; retrying in safe mode"
                )
                with suppress(OSError):
                    if os.path.exists(part_path):
                        os.remove(part_path)
                remux_res, err = self._run_remux_sync(
                    in_path,
                    part_path,
                    None,
                    remove_filler_data=False,
                    include_chapters=False,
                    on_progress=_update_progress,
                )

            if self._stopped:
                raise RuntimeError('手動轉封裝已中止')
            if err is not None:
                raise err

            output_ok = (
                remux_res is not None
                and remux_res.is_done()
                and not remux_res.is_empty_output()
                and os.path.isfile(part_path)
                and os.path.getsize(part_path) > 0
            )
            if not output_ok:
                reason = summarize_remux_error(remux_res, 'ffmpeg 轉封裝失敗或輸出為空檔')
                raise RuntimeError(reason)

            if os.path.exists(output_path) and not job.overwrite:
                raise ExistsError(f"目標 MP4 檔案已存在：'{output_path}'")

            os.replace(part_path, output_path)
            out_size = int(os.path.getsize(output_path))

            if job.delete_source:
                self._cleanup_source_files(source_path)

            history_store = (
                self._history_store_provider()
                if self._history_store_provider is not None
                else None
            )
            if history_store is not None:
                with suppress(Exception):
                    history_store.update_file_postprocess(
                        source_path,
                        postprocess_status='completed',
                        result_path=output_path,
                        postprocess_error='',
                        file_size=out_size,
                        updated_at=time.time(),
                    )

            with self._lock:
                job.status = 'completed'
                job.progress = 1.0
                job.error = ''
                job.finished_at = time.time()
            logger.info(f"Manual remux completed: '{output_path}' ({out_size} bytes)")
        except Exception as exc:
            with suppress(OSError):
                if os.path.exists(part_path):
                    os.remove(part_path)
            with self._lock:
                job.status = 'failed'
                job.error = str(exc) or repr(exc)
                job.finished_at = time.time()
            logger.warning(f"Manual remux failed for '{source_path}': {job.error}")
        finally:
            with self._lock:
                if self._active_part_path == part_path:
                    self._active_part_path = None
            if temp_meta_path:
                with suppress(OSError):
                    if os.path.isfile(temp_meta_path):
                        os.remove(temp_meta_path)
