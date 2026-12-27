import io
import os
import threading
from typing import Callable, Optional, Tuple

from loguru import logger
from reactivex import Observable, Subject, abc

from blrec.utils.operators import pipe_operator

from ..io import FlvWriter
from ..models import FlvHeader
from .typing import FLVStream, FLVStreamItem

__all__ = ('Dumper',)


class Dumper:
    def __init__(self, path_provider: Callable[..., Tuple[str, int]], buffer_size: Optional[int] = None) -> None:
        self.buffer_size = buffer_size or io.DEFAULT_BUFFER_SIZE
        self._path_provider = path_provider
        self._file_opened: Subject[Tuple[str, int]] = Subject()
        self._file_closed: Subject[str] = Subject()
        self._size_updates: Subject[int] = Subject()
        self._timestamp_updates: Subject[int] = Subject()
        self._lock = threading.Lock()
        self._prev_path: str = ''
        self._reset()

    def _reset(self) -> None:
        with self._lock:
            self._path: str = ''
            self._file: Optional[io.BufferedReader] = None
            self._flv_writer: Optional[FlvWriter] = None

    @property
    def path(self) -> str:
        with self._lock:
            return self._path

    @property
    def file_opened(self) -> Observable[Tuple[str, int]]:
        return self._file_opened

    @property
    def file_closed(self) -> Observable[str]:
        return self._file_closed

    @property
    def size_updates(self) -> Observable[int]:
        return self._size_updates

    @property
    def timestamp_updates(self) -> Observable[int]:
        return self._timestamp_updates

    @staticmethod
    def _normalize_path(path: str) -> str:
        return os.path.normcase(os.path.abspath(path))

    def _open_file(self) -> None:
        path, timestamp = self._path_provider()
        with self._lock:
            if self._normalize_path(path) == self._prev_path or os.path.exists(path):
                stem, ext = os.path.splitext(path)
                suffix = 1
                while True:
                    candidate = f'{stem}_({suffix}){ext}'
                    if self._normalize_path(candidate) != self._prev_path and not os.path.exists(candidate):
                        path = candidate
                        break
                    suffix += 1
            self._file = open(path, 'wb', buffering=self.buffer_size)  # type: ignore
            self._path = path
            self._prev_path = self._normalize_path(path)
            self._flv_writer = FlvWriter(self._file)
        logger.debug(f'Opened file: {path}')
        self._file_opened.on_next((path, timestamp))

    def _close_file(self) -> None:
        with self._lock:
            file_obj = self._file
            closed_path = self._path
            self._file = None
            self._flv_writer = None
            self._path = ''
        if file_obj is not None and not file_obj.closed:
            file_obj.close()
            logger.debug(f'Closed file: {closed_path}')
            self._file_closed.on_next(closed_path)

    def _close_and_reset(self) -> None:
        self._close_file()
        self._reset()

    def __call__(self, source: FLVStream) -> FLVStream:
        def on_next(observer: abc.ObserverBase[FLVStreamItem], item: FLVStreamItem) -> None:
            try:
                written_size: Optional[int] = None
                written_ts: Optional[int] = None
                if isinstance(item, FlvHeader):
                    self._close_file()
                    self._open_file()
                    with self._lock:
                        if self._flv_writer is not None:
                            written_size = self._flv_writer.write_header(item)
                            written_ts = 0
                else:
                    with self._lock:
                        if self._flv_writer is not None:
                            written_size = self._flv_writer.write_tag(item)
                            written_ts = item.timestamp
                if written_size is not None:
                    self._size_updates.on_next(written_size)
                if written_ts is not None:
                    self._timestamp_updates.on_next(written_ts)
                observer.on_next(item)
            except Exception as e:
                self._close_and_reset()
                observer.on_error(e)

        def on_completed(observer: abc.ObserverBase[FLVStreamItem]) -> None:
            self._close_and_reset()
            observer.on_completed()

        def on_error(observer: abc.ObserverBase[FLVStreamItem], e: Exception) -> None:
            self._close_and_reset()
            observer.on_error(e)

        return pipe_operator(
            source,
            on_next,
            on_error=on_error,
            on_completed=on_completed,
            on_subscribe=self._close_and_reset,
            on_dispose=self._close_and_reset,
        )
