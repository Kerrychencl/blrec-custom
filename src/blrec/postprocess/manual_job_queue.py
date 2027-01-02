from __future__ import annotations

import queue
import threading
from abc import ABC, abstractmethod
from typing import Any, Dict, Generic, List, Optional, Protocol, TypeVar

from loguru import logger

__all__ = ('ManualJobProtocol', 'ManualJobQueueManager')


class ManualJobProtocol(Protocol):
    job_id: str
    status: str
    created_at: float

    def to_dict(self) -> Dict[str, Any]: ...


JobT = TypeVar('JobT', bound=ManualJobProtocol)


class ManualJobQueueManager(Generic[JobT], ABC):
    """Shared single-worker background job queue base class for manual postprocess managers."""

    def __init__(
        self,
        *,
        worker_name: str,
        worker_label: str,
        max_job_history: int = 100,
    ) -> None:
        self._worker_name = worker_name
        self._worker_label = worker_label
        self._max_job_history = max(1, int(max_job_history))
        self._lock = threading.RLock()
        self._jobs: Dict[str, JobT] = {}
        self._queue: queue.Queue[Optional[str]] = queue.Queue()
        self._worker_thread: Optional[threading.Thread] = None
        self._stopped = False

    def has_active_jobs(self) -> bool:
        with self._lock:
            return any(job.status in ('queued', 'running') for job in self._jobs.values())

    def start(self) -> None:
        with self._lock:
            self._stopped = False
            self._ensure_worker_locked()

    def _capture_stop_state_locked(self) -> Any:
        return None

    def _abort_active_work(self, stop_state: Any) -> None:
        return None

    def _cleanup_after_stop(self, stop_state: Any) -> None:
        return None

    def stop(self, timeout: float = 5.0) -> None:
        with self._lock:
            if self._stopped:
                return
            self._stopped = True
            worker = self._worker_thread
            self._worker_thread = None
            stop_state = self._capture_stop_state_locked()

        self._abort_active_work(stop_state)

        if worker is not None and worker.is_alive():
            self._queue.put(None)
            worker.join(timeout=timeout)

        self._cleanup_after_stop(stop_state)

    def _ensure_worker_locked(self) -> None:
        if self._worker_thread is not None and self._worker_thread.is_alive():
            return
        self._worker_thread = threading.Thread(
            target=self._worker_loop,
            name=self._worker_name,
            daemon=True,
        )
        self._worker_thread.start()

    def _on_job_pruned_locked(self, job_id: str) -> None:
        return None

    def _prune_jobs_locked(self) -> None:
        if len(self._jobs) <= self._max_job_history:
            return
        removable = [
            job_id
            for job_id, job in self._jobs.items()
            if job.status in ('completed', 'failed')
        ]
        excess = len(self._jobs) - self._max_job_history
        for job_id in removable[:excess]:
            self._jobs.pop(job_id, None)
            self._on_job_pruned_locked(job_id)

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
                logger.error(
                    f'Unexpected error in {self._worker_label} worker for {job_id}: {repr(exc)}'
                )
            finally:
                self._queue.task_done()

    @abstractmethod
    def _process_job(self, job: JobT) -> None:
        raise NotImplementedError
