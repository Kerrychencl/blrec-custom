from __future__ import annotations

import asyncio
import builtins
import os
import sys
import tempfile
import threading
import unittest
from typing import Any, List, Tuple
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
import reactivex as rx
from reactivex.subject import Subject

_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src'))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from blrec.bili.danmaku_client import DanmakuClient
from blrec.flv.models import (
    AACPacketType,
    AudioTag,
    AVCPacketType,
    CodecID,
    FlvHeader,
    FrameType,
    SoundFormat,
    SoundRate,
    SoundSize,
    SoundType,
    TagType,
    VideoTag,
)
from blrec.flv.operators.dump import Dumper
from blrec.flv.operators.sort import sort as flv_sort


def _make_header() -> FlvHeader:
    return FlvHeader(signature='FLV', version=1, type_flag=5, data_offset=9)


def _make_video_tag(ts: int, *, keyframe: bool = False, body: bytes = b'\x00\x00\x00\x01') -> VideoTag:
    return VideoTag(
        offset=0,
        filtered=False,
        tag_type=TagType.VIDEO,
        data_size=5 + len(body),
        timestamp=ts,
        stream_id=0,
        body=body,
        frame_type=FrameType.KEY_FRAME if keyframe else FrameType.INNER_FRAME,
        codec_id=CodecID.AVC,
        avc_packet_type=AVCPacketType.AVC_NALU,
        composition_time=0,
    )


def _make_audio_tag(ts: int, *, body: bytes = b'\xaa\xbb') -> AudioTag:
    return AudioTag(
        offset=0,
        filtered=False,
        tag_type=TagType.AUDIO,
        data_size=2 + len(body),
        timestamp=ts,
        stream_id=0,
        body=body,
        sound_format=SoundFormat.AAC,
        sound_rate=SoundRate.F_44KHZ,
        sound_size=SoundSize.SAMPLES_16BIT,
        sound_type=SoundType.STEREO,
        aac_packet_type=AACPacketType.AAC_RAW,
    )


class _CloseCountingFile:
    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self.close_calls = 0

    @property
    def closed(self) -> bool:
        return self._inner.closed

    def write(self, data: bytes) -> int:
        return self._inner.write(data)

    def flush(self) -> None:
        self._inner.flush()

    def close(self) -> None:
        self.close_calls += 1
        self._inner.close()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


class TestFlvDumper(unittest.TestCase):
    def test_same_second_collision_appends_incrementing_suffix(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            base_path = os.path.join(tmpdir, 'segment.flv')
            dumper = Dumper(path_provider=lambda: (base_path, 1700000000))
            opened: List[Tuple[str, int]] = []
            closed: List[str] = []
            dumper.file_opened.subscribe(opened.append)
            dumper.file_closed.subscribe(closed.append)

            items = [
                _make_header(),
                _make_video_tag(0, keyframe=True, body=b'seg-0-payload'),
                _make_header(),
                _make_video_tag(100, keyframe=True, body=b'seg-1-payload'),
                _make_header(),
                _make_video_tag(200, keyframe=True, body=b'seg-2-payload'),
            ]
            rx.from_iterable(items).pipe(dumper).subscribe()

            expected_paths = [
                base_path,
                os.path.join(tmpdir, 'segment_(1).flv'),
                os.path.join(tmpdir, 'segment_(2).flv'),
            ]
            self.assertEqual([p for p, _ in opened], expected_paths)
            self.assertEqual(closed, expected_paths)
            for idx, p in enumerate(expected_paths):
                self.assertTrue(os.path.isfile(p), f'Missing output file: {p}')
                with open(p, 'rb') as fp:
                    data = fp.read()
                self.assertIn(f'seg-{idx}-payload'.encode(), data)

    def test_reentrant_dispose_in_callbacks_no_deadlock_and_close_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            real_open = builtins.open
            wrapped_files: List[_CloseCountingFile] = []

            def counting_open(*args: Any, **kwargs: Any) -> Any:
                f = real_open(*args, **kwargs)
                if args and isinstance(args[0], str) and args[0].startswith(tmpdir) and 'w' in (args[1] if len(args) > 1 else ''):
                    wf = _CloseCountingFile(f)
                    wrapped_files.append(wf)
                    return wf
                return f

            # Case 1: re-entrant dispose inside size_updates callback
            error_holder: List[BaseException] = []

            def run_size_updates_case() -> None:
                try:
                    sub_holder: List[Any] = []
                    path1 = os.path.join(tmpdir, 'reentrant_size.flv')
                    dumper = Dumper(path_provider=lambda: (path1, 1700000001))
                    dumper.size_updates.subscribe(
                        lambda _sz: sub_holder[0].dispose() if sub_holder else None
                    )
                    source: Subject[Any] = Subject()
                    with patch('builtins.open', side_effect=counting_open):
                        sub = source.pipe(dumper).subscribe()
                        sub_holder.append(sub)
                        source.on_next(_make_header())
                        source.on_next(_make_video_tag(10, keyframe=True))
                except BaseException as exc:
                    error_holder.append(exc)

            t1 = threading.Thread(target=run_size_updates_case, daemon=True)
            t1.start()
            t1.join(timeout=5.0)
            self.assertFalse(t1.is_alive(), 'Deadlock detected during re-entrant dispose in size_updates')
            self.assertEqual(error_holder, [])
            self.assertEqual(len(wrapped_files), 1)
            self.assertEqual(wrapped_files[0].close_calls, 1)
            self.assertTrue(wrapped_files[0].closed)

            # Case 2: re-entrant dispose inside file_closed callback
            wrapped_files.clear()

            def run_file_closed_case() -> None:
                try:
                    sub_holder: List[Any] = []
                    path2 = os.path.join(tmpdir, 'reentrant_close.flv')
                    dumper = Dumper(path_provider=lambda: (path2, 1700000002))
                    dumper.file_closed.subscribe(
                        lambda _p: sub_holder[0].dispose() if sub_holder else None
                    )
                    source: Subject[Any] = Subject()
                    with patch('builtins.open', side_effect=counting_open):
                        sub = source.pipe(dumper).subscribe()
                        sub_holder.append(sub)
                        source.on_next(_make_header())
                        source.on_next(_make_video_tag(20, keyframe=True))
                        source.on_completed()
                except BaseException as exc:
                    error_holder.append(exc)

            t2 = threading.Thread(target=run_file_closed_case, daemon=True)
            t2.start()
            t2.join(timeout=5.0)
            self.assertFalse(t2.is_alive(), 'Deadlock detected during re-entrant dispose in file_closed')
            self.assertEqual(error_holder, [])
            self.assertEqual(len(wrapped_files), 1)
            self.assertEqual(wrapped_files[0].close_calls, 1)
            self.assertTrue(wrapped_files[0].closed)


class TestFlvSortNoReplayOnError(unittest.TestCase):
    def test_no_old_gop_replay_when_downstream_on_next_raises(self) -> None:
        source: Subject[Any] = Subject()
        received: List[Any] = []
        errors: List[Exception] = []
        should_fail = {'armed': True}

        def downstream_on_next(item: Any) -> None:
            received.append(item)
            if isinstance(item, VideoTag) and item.timestamp == 100 and should_fail['armed']:
                should_fail['armed'] = False
                raise RuntimeError('downstream failure')

        sub = source.pipe(flv_sort()).subscribe(
            on_next=downstream_on_next,
            on_error=errors.append,
        )

        # Header passes through immediately; first GOP buffered until next keyframe
        source.on_next(_make_header())
        source.on_next(_make_video_tag(100, keyframe=True))
        source.on_next(_make_audio_tag(120))
        source.on_next(_make_video_tag(140, keyframe=False))

        # Trigger push_gop_tags via next keyframe; downstream throws on ts=100
        with self.assertRaises(RuntimeError):
            source.on_next(_make_video_tag(200, keyframe=True))

        count_after_error = len(received)
        # Subsequent on_error and dispose must not replay any tags from the cleared GOP
        source.on_error(RuntimeError('upstream error'))
        sub.dispose()

        self.assertEqual(len(received), count_after_error)
        self.assertEqual(sum(1 for item in received if isinstance(item, VideoTag) and item.timestamp == 100), 1)
        self.assertEqual(sum(1 for item in received if isinstance(item, AudioTag) and item.timestamp == 120), 0)
        self.assertEqual(sum(1 for item in received if isinstance(item, VideoTag) and item.timestamp == 140), 0)


class TestDanmakuClientWsTimeout(unittest.TestCase):
    def test_connect_websocket_uses_client_ws_timeout_close_1s(self) -> None:
        session = MagicMock()
        dummy_ws = MagicMock()
        session.ws_connect = AsyncMock(return_value=dummy_ws)
        client = DanmakuClient(session, MagicMock(), MagicMock(), room_id=12345)

        asyncio.run(client._connect_websocket())

        session.ws_connect.assert_awaited_once()
        _, kwargs = session.ws_connect.call_args
        timeout = kwargs['timeout']
        ws_timeout_cls = getattr(aiohttp, 'ClientWSTimeout', None)
        if ws_timeout_cls is not None:
            self.assertIsInstance(timeout, ws_timeout_cls)
            self.assertEqual(timeout.ws_close, 1)
        else:
            self.assertEqual(timeout, 5)
        self.assertIs(client._ws, dummy_ws)


if __name__ == '__main__':
    unittest.main()
