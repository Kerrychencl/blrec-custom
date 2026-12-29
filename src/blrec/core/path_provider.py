import os
import re
import threading
from datetime import datetime
from typing import Any, Optional, Tuple

from loguru import logger

from blrec.bili.live import Live
from blrec.path import escape_path
from blrec.utils.mixins import AsyncCooperationMixin

__all__ = ('PathProvider',)

_OPENCC_LOCK = threading.Lock()
_OPENCC_CONVERTER: Optional[Any] = None
_OPENCC_UNAVAILABLE: bool = False
_S2TW_OVERRIDES: Tuple[Tuple[str, str], ...] = (('法裡達', '法里達'),)


def _get_s2tw_converter() -> Optional[Any]:
    global _OPENCC_CONVERTER, _OPENCC_UNAVAILABLE
    if _OPENCC_CONVERTER is not None:
        return _OPENCC_CONVERTER
    if _OPENCC_UNAVAILABLE:
        return None
    with _OPENCC_LOCK:
        if _OPENCC_CONVERTER is not None:
            return _OPENCC_CONVERTER
        if _OPENCC_UNAVAILABLE:
            return None
        try:
            from opencc import OpenCC  # type: ignore[import]

            _OPENCC_CONVERTER = OpenCC('s2tw')
        except Exception as exc:
            _OPENCC_UNAVAILABLE = True
            logger.warning(
                f'opencc is unavailable; filename s2tw conversion will be skipped: {exc}'
            )
            return None
        return _OPENCC_CONVERTER


def _convert_to_tw(text: str) -> str:
    if not text:
        return text
    converter = _get_s2tw_converter()
    if converter is None:
        return text
    try:
        converted = str(converter.convert(text))
    except Exception:
        return text
    for wrong, right in _S2TW_OVERRIDES:
        converted = converted.replace(wrong, right)
    return converted


class PathProvider(AsyncCooperationMixin):
    def __init__(
        self,
        live: Live,
        out_dir: str,
        path_template: str,
        *,
        convert_filename_to_tw: bool = False,
    ) -> None:
        super().__init__()
        self._live = live
        self.out_dir = out_dir
        self.path_template = path_template
        self.convert_filename_to_tw = convert_filename_to_tw

    def __call__(self, timestamp: int = None) -> Tuple[str, int]:
        if timestamp is None:
            timestamp = self._call_coroutine(self._live.get_timestamp())
        path = self._make_path(timestamp)
        return path, timestamp

    def _make_path(self, timestamp: int) -> str:
        date_time = datetime.fromtimestamp(timestamp)
        uname = self._live.user_info.name
        title = self._live.room_info.title
        area = self._live.room_info.area_name
        parent_area = self._live.room_info.parent_area_name
        if self.convert_filename_to_tw:
            uname = _convert_to_tw(uname)
            title = _convert_to_tw(title)
            area = _convert_to_tw(area)
            parent_area = _convert_to_tw(parent_area)
        relpath = self.path_template.format(
            roomid=self._live.room_id,
            uname=escape_path(uname),
            title=escape_path(title),
            area=escape_path(area),
            parent_area=escape_path(parent_area),
            year=date_time.year,
            month=str(date_time.month).rjust(2, '0'),
            day=str(date_time.day).rjust(2, '0'),
            hour=str(date_time.hour).rjust(2, '0'),
            minute=str(date_time.minute).rjust(2, '0'),
            second=str(date_time.second).rjust(2, '0'),
        )

        pathname = os.path.abspath(
            os.path.expanduser(os.path.join(self.out_dir, relpath) + '.flv')
        )
        os.makedirs(os.path.dirname(pathname), exist_ok=True)
        while self._path_conflicts(pathname):
            root, ext = os.path.splitext(pathname)
            m = re.search(r'_\((\d+)\)$', root)
            if m is None:
                root += '_(1)'
            else:
                root = re.sub(r'\(\d+\)$', f'({int(m.group(1)) + 1})', root)
            pathname = root + ext

        return pathname

    @staticmethod
    def _path_conflicts(pathname: str) -> bool:
        stem, _ = os.path.splitext(pathname)
        return any(
            os.path.exists(stem + ext)
            for ext in (
                '.flv',
                '.m4s',
                '.m3u8',
                '.mp4',
                '.meta.json',
                '.m4s.meta.json',
                '.flv.meta.json',
                '.xml',
                '.jpg',
            )
        )
