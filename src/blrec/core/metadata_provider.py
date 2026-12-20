from __future__ import annotations

from collections import OrderedDict
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, Dict, Union

from blrec import __github__, __prog__, __version__
from blrec.bili.helpers import get_quality_name
from blrec.bili.live import Live

if TYPE_CHECKING:
    from .stream_recorder_impl import StreamRecorderImpl

__all__ = ('MetadataProvider',)


class MetadataProvider:
    def __init__(self, live: Live, stream_recorder: StreamRecorderImpl) -> None:
        super().__init__()
        self._live = live
        self._stream_recorder = stream_recorder

    def __call__(self, original_metadata: Dict[str, Any]) -> Dict[str, Any]:
        return self._make_metadata(original_metadata)

    def _make_metadata(self, original_metadata: Dict[str, Any]) -> Dict[str, Any]:
        tz = timezone(timedelta(hours=8))
        live_start_time = datetime.fromtimestamp(
            self._live.room_info.live_start_time, tz
        )
        if self._stream_recorder.stream_available_time is None:
            stream_available_time: Union[datetime, str] = 'N/A'
        else:
            stream_available_time = datetime.fromtimestamp(
                self._stream_recorder.stream_available_time, tz
            )
        if self._stream_recorder.hls_stream_available_time is None:
            hls_stream_available_time: Union[datetime, str] = 'N/A'
        else:
            hls_stream_available_time = datetime.fromtimestamp(
                self._stream_recorder.hls_stream_available_time, tz
            )
        if self._stream_recorder.record_start_time is None:
            record_start_time: Union[datetime, str] = 'N/A'
        else:
            record_start_time = datetime.fromtimestamp(
                self._stream_recorder.record_start_time, tz
            )

        assert self._stream_recorder.real_quality_number is not None
        stream_quality = '{} ({}{})'.format(
            get_quality_name(self._stream_recorder.real_quality_number),
            self._stream_recorder.real_quality_number,
            ', bluray' if '_bluray' in self._stream_recorder.stream_url else '',
        )

        return {
            'Title': self._live.room_info.title,
            'Artist': self._live.user_info.name,
            'Date': str(live_start_time),
            'Comment': f'''\
B站直播錄影
主播：{self._live.user_info.name}
標題：{self._live.room_info.title}
分區：{self._live.room_info.parent_area_name} - {self._live.room_info.area_name}
房間號：{self._live.room_info.room_id}
開播時間：{live_start_time}
開始推流時間：{stream_available_time}
HLS 串流可用時間：{hls_stream_available_time}
錄播起始時間：{record_start_time}
串流主機：{self._stream_recorder.stream_host}
串流格式：{self._stream_recorder.stream_format}
串流畫質：{stream_quality}
錄製程式：{__prog__} v{__version__} {__github__}''',
            'description': OrderedDict(
                {
                    'UserId': str(self._live.user_info.uid),
                    'UserName': self._live.user_info.name,
                    'RoomId': str(self._live.room_info.room_id),
                    'RoomTitle': self._live.room_info.title,
                    'Area': self._live.room_info.area_name,
                    'ParentArea': self._live.room_info.parent_area_name,
                    'LiveStartTime': str(live_start_time),
                    'StreamAvailableTime': str(stream_available_time),
                    'HLSStreamAvailableTime': str(hls_stream_available_time),
                    'RecordStartTime': str(record_start_time),
                    'StreamHost': self._stream_recorder.stream_host,
                    'StreamFormat': self._stream_recorder.stream_format,
                    'StreamQuality': stream_quality,
                    'Recorder': f'{__prog__} v{__version__} {__github__}',
                }
            ),
        }
