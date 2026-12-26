from __future__ import annotations

import asyncio
import os
from contextlib import suppress
from pathlib import PurePath
from typing import TYPE_CHECKING, Any, Awaitable, Callable, Dict, Final, Iterable, Iterator, List, Optional, Set, Tuple, TypeVar, Union

from loguru import logger
from reactivex import Observable
from reactivex.scheduler import ThreadPoolScheduler

from blrec.logging.context import async_task_with_logger_context

from ..bili.live import Live
from ..core import Recorder, RecorderEventListener
from ..event.event_emitter import EventEmitter, EventListener
from ..exception import exception_callback, submit_exception
from ..flv.helpers import is_valid_flv_file
from ..flv.metadata_analysis import analyse_metadata
from ..flv.metadata_injection import InjectingProgress, inject_metadata
from ..path import (
    danmaku_path,
    extra_metadata_path,
    ffmpeg_metadata_path,
    playlist_path,
    record_metadata_path,
)
from ..utils.mixins import AsyncCooperationMixin, AsyncStoppableMixin, SupportDebugMixin
from .ffmpeg_metadata import make_metadata_file
from .helpers import discard_file, files_related, get_extra_metadata
from .models import DeleteStrategy, PostprocessorStatus
from .queue_store import PostprocessQueueStore
from .remux import RemuxingProgress, RemuxingResult, remux_video, summarize_remux_error
from .typing import Progress

if TYPE_CHECKING:
    from ..disk_space import SpaceReclaimer

__all__ = (
    'Postprocessor',
    'PostprocessorEventListener',
    'PostprocessorStatus',
    'DeleteStrategy',
    'EMPTY_M4S_DISCARDED_REASON',
)

EMPTY_M4S_DISCARDED_REASON: Final[str] = 'Empty 0-second m4s output discarded'

DISPLAY_PROGRESS = bool(os.environ.get('BLREC_PROGRESS'))
_T = TypeVar('_T')


class PostprocessorEventListener(EventListener):
    async def on_video_postprocessing_completed(self, postprocessor: Postprocessor, path: str) -> None: ...
    async def on_postprocessing_completed(self, postprocessor: Postprocessor, files: List[str]) -> None: ...


class Postprocessor(
    EventEmitter[PostprocessorEventListener],
    RecorderEventListener,
    AsyncStoppableMixin,
    AsyncCooperationMixin,
    SupportDebugMixin,
):
    _worker_semaphore: Final = asyncio.Semaphore(value=1)

    def __init__(
        self,
        live: Live,
        recorder: Recorder,
        *,
        remux_to_mp4: bool = False,
        inject_extra_metadata: bool = False,
        delete_source: DeleteStrategy = DeleteStrategy.AUTO,
        space_reclaimer: Optional[SpaceReclaimer] = None,
        queue_store: Optional[PostprocessQueueStore] = None,
    ) -> None:
        super().__init__()
        self._init_for_debug(live.room_id)
        self._logger_context = {'room_id': live.room_id}
        self._logger = logger.bind(**self._logger_context)
        self._live = live
        self._recorder = recorder
        self.remux_to_mp4 = remux_to_mp4
        self.inject_extra_metadata = inject_extra_metadata
        self.delete_source = delete_source
        self._space_reclaimer = space_reclaimer
        self._queue_store = queue_store
        self._status = PostprocessorStatus.WAITING
        self._postprocessing_path: Optional[str] = None
        self._postprocessing_progress: Optional[Progress] = None
        self._completed_files: List[str] = []
        self._queued_paths: Dict[str, int] = {}
        self._cancelled_paths: Set[str] = set()
        self._last_failure_reason: Optional[str] = None
        self._last_empty_output: bool = False

    @property
    def recorder(self) -> Recorder:
        return self._recorder

    @property
    def status(self) -> PostprocessorStatus:
        return self._status

    @property
    def postprocessing_path(self) -> Optional[str]:
        return self._postprocessing_path

    @property
    def postprocessing_progress(self) -> Optional[Progress]:
        return self._postprocessing_progress

    def get_completed_files(self) -> Iterator[str]:
        yield from iter(self._completed_files)

    async def on_recording_started(self, recorder: Recorder) -> None:
        self._completed_files.clear()

    def _track_queued_path(self, path: str) -> None:
        self._queued_paths[path] = self._queued_paths.get(path, 0) + 1

    def _untrack_queued_path(self, path: str) -> None:
        remaining = self._queued_paths.get(path, 0) - 1
        if remaining <= 0:
            self._queued_paths.pop(path, None)
        else:
            self._queued_paths[path] = remaining

    async def on_video_file_completed(self, recorder: Recorder, path: str) -> None:
        if path in self._queued_paths:
            self._logger.debug(f'Skipped duplicate postprocess enqueue for {path}')
            return
        if self._queue_store is not None:
            try:
                self._queue_store.enqueue(self._live.room_id, path)
            except Exception as exc:
                self._logger.warning(f'Failed to persist postprocess enqueue for {path}: {repr(exc)}')
        self._track_queued_path(path)
        self._queue.put_nowait(path)

    async def on_danmaku_file_completed(self, recorder: Recorder, path: str) -> None:
        self._completed_files.append(path)

    def enqueue_video_file(self, path: str) -> bool:
        queue = getattr(self, '_queue', None)
        if self.stopped or queue is None:
            return False
        if path in self._queued_paths:
            self._logger.debug(f'Skipped duplicate postprocess enqueue for {path}')
            return True
        if self._queue_store is not None:
            try:
                self._queue_store.enqueue(self._live.room_id, path)
            except Exception as exc:
                self._logger.warning(f'Failed to persist postprocess enqueue for {path}: {repr(exc)}')
        self._cancelled_paths.discard(os.path.normcase(os.path.abspath(path)))
        self._track_queued_path(path)
        queue.put_nowait(path)
        return True

    def cancel_pending_paths(self, paths: Iterable[str]) -> int:
        cancelled = 0
        for p in paths:
            if not p or not str(p).strip():
                continue
            norm = os.path.normcase(os.path.abspath(str(p).strip()))
            self._cancelled_paths.add(norm)
            cancelled += 1
        return cancelled

    def recover_persisted_queue(self) -> List[str]:
        if self._queue_store is None or self.stopped:
            return []
        recovered_items = self._queue_store.recover_for_room(self._live.room_id)
        requeued: List[str] = []
        for item in recovered_items:
            if item.source_path in self._queued_paths:
                continue
            self._track_queued_path(item.source_path)
            self._queue.put_nowait(item.source_path)
            requeued.append(item.source_path)
        if requeued:
            self._logger.info(f'Recovered {len(requeued)} persisted postprocess task(s) from queue')
        return requeued

    async def _do_start(self) -> None:
        self._recorder.add_listener(self)
        self._queue: asyncio.Queue[str] = asyncio.Queue()
        self._queued_paths.clear()
        self._cancelled_paths.clear()
        self._scheduler = ThreadPoolScheduler()
        self._task = asyncio.create_task(self._worker())
        self._task.add_done_callback(exception_callback)
        self._logger.debug('Started postprocessor')

    async def _do_stop(self) -> None:
        self._recorder.remove_listener(self)
        await self._queue.join()
        self._task.cancel()
        with suppress(asyncio.CancelledError):
            await self._task
        self._queued_paths.clear()
        self._cancelled_paths.clear()
        del self._queue, self._scheduler, self._task
        self._logger.debug('Stopped postprocessor')

    @async_task_with_logger_context
    async def _worker(self) -> None:
        while True:
            await self._postprocess()

    async def _postprocess(self) -> None:
        self._status = PostprocessorStatus.WAITING
        self._postprocessing_path = None
        self._postprocessing_progress = None
        video_path = await self._queue.get()
        norm_video = os.path.normcase(os.path.abspath(video_path))
        if norm_video in self._cancelled_paths:
            self._cancelled_paths.discard(norm_video)
            self._logger.info(f"Skipping cancelled postprocess path: '{video_path}'")
            self._untrack_queued_path(video_path)
            self._queue.task_done()
            return
        self._completed_files.append(video_path)

        async with self._worker_semaphore:
            self._logger.debug(f'Postprocessing... {video_path}')
            self._last_failure_reason = None
            self._last_empty_output = False
            if not os.path.isfile(video_path):
                self._logger.warning(f"Source file missing before postprocessing, skipping: '{video_path}'")
                if self._queue_store is not None:
                    with suppress(Exception):
                        self._queue_store.mark_skipped(video_path, 'Source file missing before processing')
                self._untrack_queued_path(video_path)
                self._queue.task_done()
                return

            if self._queue_store is not None:
                with suppress(Exception):
                    self._queue_store.mark_processing(video_path, room_id=self._live.room_id)

            await self._wait_for_metadata_file(video_path)
            try:
                _, ext = os.path.splitext(video_path)
                if ext == '.flv':
                    result_path = await self._process_flv(video_path)
                elif ext == '.m4s':
                    result_path = await self._process_m4s(video_path)
                else:
                    result_path = video_path

                if self._last_empty_output:
                    with suppress(ValueError):
                        self._completed_files.remove(video_path)
                    if self._queue_store is not None:
                        with suppress(Exception):
                            self._queue_store.mark_skipped(
                                video_path, EMPTY_M4S_DISCARDED_REASON
                            )
                    return

                if self._queue_store is not None:
                    with suppress(Exception):
                        if self._last_failure_reason:
                            self._queue_store.mark_failed(video_path, self._last_failure_reason)
                        else:
                            self._queue_store.mark_completed(video_path, result_path=result_path)

                if result_path != video_path:
                    self._completed_files.append(result_path)
                await self._emit('video_postprocessing_completed', self, result_path)
                await self._emit('postprocessing_completed', self, [result_path, *files_related(result_path)])
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if self._queue_store is not None:
                    with suppress(Exception):
                        self._queue_store.mark_failed(video_path, repr(exc))
                submit_exception(exc)
            finally:
                self._untrack_queued_path(video_path)
                self._queue.task_done()

    async def _process_flv(self, video_path: str) -> str:
        if not await asyncio.get_running_loop().run_in_executor(None, is_valid_flv_file, video_path):
            self._logger.warning(f'The flv file may be invalid: {video_path}')
            if os.path.getsize(video_path) < 1024**2:
                return video_path

        if self.remux_to_mp4:
            self._status = PostprocessorStatus.REMUXING
            result_path, remux_result = await self._remux_video_to_mp4(video_path)
            if remux_result.is_failed() and not remux_result.is_empty_output():
                self._last_failure_reason = summarize_remux_error(remux_result)
            if not self._debug and self._should_delete_source_files(remux_result):
                await discard_file(video_path)
        elif self.inject_extra_metadata:
            self._status = PostprocessorStatus.INJECTING
            result_path = await self._inject_extra_metadata(video_path)
        else:
            result_path = video_path

        if not self._debug:
            await discard_file(extra_metadata_path(video_path), 'DEBUG')
        return result_path

    async def _discard_m4s_sources(self, video_path: str) -> None:
        await discard_file(video_path)
        await discard_file(playlist_path(video_path))
        await discard_file(record_metadata_path(video_path), 'DEBUG')
        await discard_file(ffmpeg_metadata_path(video_path), 'DEBUG')

    async def _process_m4s(self, video_path: str) -> str:
        if not self.remux_to_mp4:
            return video_path

        self._status = PostprocessorStatus.REMUXING
        result_path, remux_result = await self._remux_video_to_mp4(video_path)
        if remux_result.is_empty_output():
            self._logger.info(
                f"Detected 0-second empty m4s output for '{video_path}', cleaning up empty artifacts"
            )
            if not self._debug:
                if result_path != video_path and os.path.isfile(result_path):
                    await discard_file(result_path, 'DEBUG')
                await self._discard_m4s_sources(video_path)
                if os.path.isfile(xml_path := danmaku_path(video_path)):
                    await discard_file(xml_path, 'DEBUG')
                self._last_empty_output = True
            return result_path

        if remux_result.is_failed():
            self._last_failure_reason = summarize_remux_error(remux_result)

        if not self._debug and self._should_delete_source_files(remux_result):
            await self._discard_m4s_sources(video_path)
        return result_path

    async def _inject_extra_metadata(self, path: str) -> str:
        self._logger.info(f"Injecting metadata for '{path}' ...")
        try:
            try:
                metadata = await get_extra_metadata(path)
            except Exception as e:
                self._logger.warning(f'Failed to get extra metadata: {repr(e)}')
                self._logger.info(f"Analysing metadata for '{path}' ...")
                await self._analyse_metadata(path)
                metadata = await get_extra_metadata(path)
            else:
                if 'keyframes' not in metadata:
                    self._logger.warning('The keyframes metadata lost')
                    self._logger.info(f"Analysing metadata for '{path}' ...")
                    await self._analyse_metadata(path)
                    metadata.update(await get_extra_metadata(path))
            await self._inject_metadata(path, metadata)
        except Exception as e:
            self._last_failure_reason = f'Metadata injection failed: {repr(e)}'
            self._logger.error(f"Failed to inject metadata for '{path}': {repr(e)}")
            submit_exception(e)
        else:
            self._logger.info(f"Successfully injected metadata for '{path}'")
        return path

    async def _remux_video_to_mp4(self, in_path: str) -> Tuple[str, RemuxingResult]:
        _, ext = os.path.splitext(in_path)
        if ext == '.flv':
            orig_in, src_path = in_path, in_path
        elif ext == '.m4s':
            orig_in, src_path = in_path, playlist_path(in_path)
        else:
            raise NotImplementedError(in_path)

        out_path = str(PurePath(src_path).with_suffix('.mp4'))
        part_path = str(PurePath(src_path).with_suffix('.part.mp4'))
        with suppress(OSError):
            if os.path.exists(part_path):
                os.remove(part_path)
        if self._space_reclaimer is not None:
            try:
                src_size = os.path.getsize(orig_in)
            except OSError:
                src_size = 0
            if src_size > 0:
                base_threshold = getattr(self._space_reclaimer, 'base_threshold', 0)
                required_bytes = int(src_size * 1.2) + max(0, int(base_threshold))
                protected_paths: List[str] = [orig_in, src_path, *self._queued_paths.keys()]
                rec_path = getattr(self._recorder, 'recording_path', None)
                if rec_path:
                    protected_paths.append(rec_path)
                try:
                    await self._space_reclaimer.free_space_for(
                        required_bytes, exclude_paths=protected_paths
                    )
                except Exception as exc:
                    self._logger.warning(f'Failed to pre-check disk space before remux: {repr(exc)}')
        metadata_path = await make_metadata_file(orig_in)
        self._logger.info(f"Remuxing '{src_path}' to '{out_path}' ...")
        remux_result = await self._remux_video(
            src_path, part_path, metadata_path, remove_filler_data=True, include_chapters=True
        )

        if remux_result.is_failed() and not remux_result.is_empty_output():
            self._logger.warning(
                f"Remuxing '{src_path}' failed with filler removal/chapters enabled; retrying in safe mode..."
            )
            with suppress(OSError):
                if os.path.exists(part_path):
                    os.remove(part_path)
            remux_result = await self._remux_video(
                src_path, part_path, metadata_path, remove_filler_data=False, include_chapters=False
            )

        if remux_result.is_empty_output():
            with suppress(OSError):
                if os.path.exists(part_path):
                    os.remove(part_path)
            result_path = out_path
        elif remux_result.is_failed():
            with suppress(OSError):
                if os.path.exists(part_path):
                    os.remove(part_path)
            self._logger.error(f"Failed to remux '{src_path}' to '{out_path}'")
            result_path = orig_in
        else:
            try:
                os.replace(part_path, out_path)
            except OSError as e:
                self._logger.error(f"Failed to finalize remuxed file '{out_path}': {repr(e)}")
                with suppress(OSError):
                    if os.path.exists(part_path):
                        os.remove(part_path)
                remux_result = RemuxingResult(1, f'{remux_result.output}\n{repr(e)}')
                result_path = orig_in
            else:
                if remux_result.is_warned():
                    self._logger.warning('Remuxing done, but ran into problems.')
                elif remux_result.is_successful():
                    self._logger.info(f"Successfully remuxed '{src_path}' to '{out_path}'")
                result_path = out_path

        self._logger.debug(f'ffmpeg output:\n{remux_result.output}')
        if not self._debug and ext == '.flv':
            await discard_file(metadata_path, 'DEBUG')
        return result_path, remux_result

    def _run_obs(
        self,
        path: str,
        obs: Observable[Any],
        *,
        on_next: Optional[Callable[[Any, Callable[[Any], None]], None]] = None,
        resolve_on_complete: bool = True,
    ) -> Awaitable[_T]:
        loop = asyncio.get_running_loop()
        future: asyncio.Future[_T] = loop.create_future()
        self._postprocessing_path = path

        def _set_result(val: Any) -> None:
            if not future.done():
                future.set_result(val)

        def _set_exception(exc: BaseException) -> None:
            if not future.done():
                future.set_exception(exc)

        def resolve(val: Any) -> None:
            with suppress(RuntimeError):
                loop.call_soon_threadsafe(_set_result, val)

        def reject(exc: BaseException) -> None:
            with suppress(RuntimeError):
                loop.call_soon_threadsafe(_set_exception, exc)

        sub = obs.subscribe(
            on_next=(lambda v: on_next(v, resolve)) if on_next else None,
            on_error=reject,
            on_completed=(lambda: resolve(None)) if resolve_on_complete else None,
            scheduler=self._scheduler,
        )
        future.add_done_callback(lambda _: sub.dispose())
        return future

    def _analyse_metadata(self, path: str) -> Awaitable[None]:
        return self._run_obs(path, analyse_metadata(path, display_progress=DISPLAY_PROGRESS))

    def _inject_metadata(self, path: str, metadata: Dict[str, Any]) -> Awaitable[None]:
        return self._run_obs(
            path,
            inject_metadata(path, metadata, display_progress=DISPLAY_PROGRESS),
            on_next=lambda v, _r: setattr(self, '_postprocessing_progress', v),
        )

    def _remux_video(
        self,
        in_path: str,
        out_path: str,
        metadata_path: str,
        *,
        remove_filler_data: bool = True,
        include_chapters: bool = True,
    ) -> Awaitable[RemuxingResult]:
        def on_next(value: Union[RemuxingProgress, RemuxingResult], resolve: Callable[[Any], None]) -> None:
            if isinstance(value, RemuxingProgress):
                self._postprocessing_progress = value
            elif isinstance(value, RemuxingResult):
                resolve(value)

        return self._run_obs(
            in_path,
            remux_video(
                in_path,
                out_path,
                metadata_path,
                display_progress=DISPLAY_PROGRESS,
                remove_filler_data=remove_filler_data,
                include_chapters=include_chapters,
            ),
            on_next=on_next,
            resolve_on_complete=False,
        )

    def _should_delete_source_files(self, remux_result: RemuxingResult) -> bool:
        if self.delete_source == DeleteStrategy.AUTO:
            return not remux_result.is_failed()
        if self.delete_source == DeleteStrategy.SAFE:
            return not remux_result.is_failed() and not remux_result.is_warned()
        return False

    async def _wait_for_metadata_file(self, video_path: str) -> None:
        _, ext = os.path.splitext(video_path)
        if ext == '.flv':
            path = extra_metadata_path(video_path)
        elif ext == '.m4s':
            path = record_metadata_path(video_path)
        else:
            return
        loop = asyncio.get_running_loop()
        for _ in range(10):
            if await loop.run_in_executor(None, os.path.isfile, path):
                return
            self._logger.debug(f'Not found metadata file: {path}')
            await asyncio.sleep(1)
        self._logger.warning(f'No such metadata file: {path}')
