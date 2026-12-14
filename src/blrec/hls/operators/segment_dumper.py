import io
from pathlib import PurePath
from typing import Any, Callable, Dict, Iterable, Optional, Tuple, Union

import attr
from loguru import logger
from reactivex import Observable, Subject, abc

from blrec.utils.ffprobe import ffprobe
from blrec.utils.operators import pipe_operator

from .segment_fetcher import InitSectionData, SegmentData

__all__ = ('SegmentDumper',)


def _stream_of(profile: Dict[str, Any], kind: str) -> Optional[Dict[str, Any]]:
    return next((s for s in profile.get('streams', []) if s.get('codec_type') == kind), None)


def _profile_fingerprint(profile: Dict[str, Any]) -> Optional[Tuple[Any, ...]]:
    streams = profile.get('streams') or []
    if not streams:
        return None
    video = _stream_of(profile, 'video')
    audio = _stream_of(profile, 'audio')
    if video is None and audio is None:
        return None
    if video is not None and not video.get('extradata_hash'):
        return None
    if audio is not None and not audio.get('extradata_hash'):
        return None
    v_fp = (
        'video',
        video.get('id'),
        video.get('codec_name'),
        video.get('codec_tag_string'),
        video.get('profile'),
        video.get('level'),
        video.get('width'),
        video.get('height'),
        video.get('coded_width'),
        video.get('coded_height'),
        video.get('pix_fmt'),
        video.get('time_base'),
        video.get('extradata_hash'),
    ) if video else None
    a_fp = (
        'audio',
        audio.get('id'),
        audio.get('codec_name'),
        audio.get('codec_tag_string'),
        audio.get('profile'),
        audio.get('level'),
        audio.get('sample_rate'),
        audio.get('channels'),
        audio.get('channel_layout'),
        audio.get('time_base'),
        audio.get('extradata_hash'),
    ) if audio else None
    return (len(streams), v_fp, a_fp)


def _check_stream_diff(
    prev: Optional[Dict[str, Any]],
    curr: Optional[Dict[str, Any]],
    keys: Iterable[str],
    label: str,
) -> None:
    if prev and curr:
        if any(prev.get(k) != curr.get(k) for k in keys):
            logger.warning(f'{label} parameters changed')
    elif bool(prev) != bool(curr):
        logger.warning(f'{label} stream added or removed')


class SegmentDumper:
    def __init__(self, path_provider: Callable[[Optional[int]], Tuple[str, int]]) -> None:
        self._path_provider = path_provider
        self._file_opened: Subject[Tuple[str, int]] = Subject()
        self._file_closed: Subject[str] = Subject()
        self._reset()

    def _reset(self) -> None:
        self._path: str = ''
        self._file: Optional[io.BufferedWriter] = None
        self._filesize: int = 0

    @property
    def path(self) -> str:
        return self._path

    @property
    def filesize(self) -> int:
        return self._filesize

    @property
    def file_opened(self) -> Observable[Tuple[str, int]]:
        return self._file_opened

    @property
    def file_closed(self) -> Observable[str]:
        return self._file_closed

    def __call__(
        self, source: Observable[Union[InitSectionData, SegmentData]]
    ) -> Observable[Union[InitSectionData, SegmentData]]:
        return self._dump(source)

    def _open_file(self) -> None:
        path, timestamp = self._path_provider()
        self._path = str(PurePath(path).with_suffix('.m4s'))
        self._file = open(self._path, 'wb')  # type: ignore
        logger.debug(f'Opened file: {self._path}')
        self._file_opened.on_next((self._path, timestamp))

    def _close_file(self) -> None:
        if self._file is not None and not self._file.closed:
            self._file.close()
            logger.debug(f'Closed file: {self._path}')
            self._file_closed.on_next(self._path)

    def _close_and_reset(self) -> None:
        self._close_file()
        self._reset()

    def _write_data(self, item: Union[InitSectionData, SegmentData]) -> Tuple[int, int]:
        assert self._file is not None
        offset = self._file.tell()
        size = self._file.write(item.payload)
        assert size == len(item)
        return offset, size

    def _update_filesize(self, size: int) -> None:
        self._filesize += size

    def _is_redundant(
        self, prev_init_item: Optional[InitSectionData], curr_init_item: InitSectionData
    ) -> bool:
        return prev_init_item is not None and curr_init_item.payload == prev_init_item.payload

    def _must_split_file(
        self, prev_init_item: Optional[InitSectionData], curr_init_item: InitSectionData
    ) -> bool:
        if prev_init_item is None:
            try:
                curr_profile = ffprobe(curr_init_item.payload)
                logger.debug(f'current init section profile: {curr_profile}')
            except Exception as e:
                logger.warning(f'Failed to probe initial init section: {repr(e)}')
            return True

        if prev_init_item.payload == curr_init_item.payload:
            logger.debug('the current init section is identical to the previous one')
            return False

        try:
            prev_profile = ffprobe(prev_init_item.payload)
            curr_profile = ffprobe(curr_init_item.payload)
        except Exception as e:
            logger.warning(f'Failed to probe init section diff, splitting safely: {repr(e)}')
            return True

        logger.debug(f'previous init section profile: {prev_profile}')
        logger.debug(f'current init section profile: {curr_profile}')

        prev_fp = _profile_fingerprint(prev_profile)
        curr_fp = _profile_fingerprint(curr_profile)
        if prev_fp is not None and curr_fp is not None and prev_fp == curr_fp:
            logger.debug('the current init section is semantically identical to the previous one')
            return False

        _check_stream_diff(
            _stream_of(prev_profile, 'video'),
            _stream_of(curr_profile, 'video'),
            ('codec_name', 'width', 'height', 'coded_width', 'coded_height'),
            'Video',
        )
        _check_stream_diff(
            _stream_of(prev_profile, 'audio'),
            _stream_of(curr_profile, 'audio'),
            ('codec_name', 'channels', 'sample_rate', 'bit_rate'),
            'Audio',
        )
        logger.debug(
            'must split the file because the current init section is not identical to the previous one'
        )
        return True

    def _need_split_file(self, item: Union[InitSectionData, SegmentData]) -> bool:
        return item.segment.custom_parser_values.get('split', False)

    def _dump(
        self, source: Observable[Union[InitSectionData, SegmentData]]
    ) -> Observable[Union[InitSectionData, SegmentData]]:
        last_init_item: Optional[InitSectionData] = None
        pending_init: Optional[InitSectionData] = None
        pending_split: bool = False

        def emit_item(
            observer: abc.ObserverBase[Union[InitSectionData, SegmentData]],
            item: Union[InitSectionData, SegmentData],
        ) -> None:
            offset, size = self._write_data(item)
            self._update_filesize(size)
            observer.on_next(attr.evolve(item, offset=offset))

        def on_next(
            observer: abc.ObserverBase[Union[InitSectionData, SegmentData]],
            item: Union[InitSectionData, SegmentData],
        ) -> None:
            nonlocal last_init_item, pending_init, pending_split
            if isinstance(item, InitSectionData):
                try:
                    ref_init = pending_init if pending_init is not None else last_init_item
                    if self._is_redundant(ref_init, item):
                        if self._need_split_file(item):
                            pending_split = True
                        return
                    want_split = self._must_split_file(ref_init, item) or self._need_split_file(item)
                    if self._file is not None and want_split:
                        self._close_and_reset()
                    pending_init = item
                    if want_split:
                        pending_split = True
                except Exception as e:
                    logger.error(f'Failed to process init section: {repr(e)}')
                    self._close_and_reset()
                    observer.on_error(e)
                return

            need_open = self._file is None or pending_split or self._need_split_file(item)
            try:
                if need_open:
                    init_to_write = pending_init if pending_init is not None else last_init_item
                    assert init_to_write is not None
                    if self._file is not None:
                        self._close_and_reset()
                    self._open_file()
                    emit_item(observer, init_to_write)
                    last_init_item = init_to_write
                    pending_init = None
                    pending_split = False
                emit_item(observer, item)
            except Exception as e:
                logger.error(f'Failed to write data: {repr(e)}')
                self._close_and_reset()
                observer.on_error(e)

        def on_completed(observer: abc.ObserverBase[Union[InitSectionData, SegmentData]]) -> None:
            self._close_and_reset()
            observer.on_completed()

        def on_error(observer: abc.ObserverBase[Union[InitSectionData, SegmentData]], e: Exception) -> None:
            self._close_and_reset()
            observer.on_error(e)

        def on_subscribe() -> None:
            nonlocal last_init_item, pending_init, pending_split
            last_init_item = pending_init = None
            pending_split = False

        def dispose() -> None:
            on_subscribe()
            self._close_and_reset()

        return pipe_operator(
            source,
            on_next,
            on_error=on_error,
            on_completed=on_completed,
            on_subscribe=on_subscribe,
            on_dispose=dispose,
        )
