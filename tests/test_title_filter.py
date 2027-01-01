from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import unittest
from typing import Any, List
from unittest.mock import AsyncMock, MagicMock, patch

from pydantic import ValidationError

_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src'))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from blrec.bili.models import LiveStatus, RoomInfo, UserInfo
from blrec.setting.models import RecorderOptions, RecorderSettings
from blrec.core.recorder import (
    Recorder,
    RecorderEventListener,
    compile_title_filter_patterns,
    match_title_filter,
)


def _make_room_info(
    room_id: int = 10001,
    *,
    title: str = '歌回練習',
    live_status: LiveStatus = LiveStatus.LIVE,
    live_start_time: int = 1700000000,
) -> RoomInfo:
    return RoomInfo(
        uid=room_id * 10,
        room_id=room_id,
        short_room_id=0,
        area_id=1,
        area_name='唱見電台',
        parent_area_id=1,
        parent_area_name='娛樂',
        live_status=live_status,
        live_start_time=live_start_time,
        online=100,
        title=title,
        cover='',
        tags='',
        description='',
    )


def _make_user_info(room_id: int = 10001) -> UserInfo:
    return UserInfo(
        name=f'主播{room_id}',
        gender='保密',
        face='',
        uid=room_id * 10,
    )


class _DummyEmitter:
    def __init__(self) -> None:
        self.listeners: List[Any] = []

    def add_listener(self, listener: Any) -> None:
        if listener not in self.listeners:
            self.listeners.append(listener)

    def remove_listener(self, listener: Any) -> None:
        if listener in self.listeners:
            self.listeners.remove(listener)


class _FakeLive:
    def __init__(self, room_info: RoomInfo, user_info: UserInfo) -> None:
        self.room_id = room_info.room_id
        self.room_info = room_info
        self.user_info = user_info
        self.hevc_reset_count = 0

    def is_living(self) -> bool:
        return self.room_info.live_status == LiveStatus.LIVE

    def reset_hevc_fallback(self) -> None:
        self.hevc_reset_count += 1

    async def get_timestamp(self) -> int:
        return 1700000123


class _RecordingListener(RecorderEventListener):
    def __init__(self) -> None:
        self.events: List[str] = []

    async def on_recording_started(self, recorder: Recorder) -> None:
        self.events.append('recording_started')

    async def on_recording_finished(self, recorder: Recorder) -> None:
        self.events.append('recording_finished')

    async def on_recording_cancelled(self, recorder: Recorder) -> None:
        self.events.append('recording_cancelled')


def _make_recorder(
    *,
    title: str = '歌回',
    live_status: LiveStatus = LiveStatus.LIVE,
    live_start_time: int = 1700000000,
    title_filter_patterns: str = '',
    out_dir: str = '.',
) -> tuple[Recorder, _FakeLive, _RecordingListener]:
    room_info = _make_room_info(
        title=title, live_status=live_status, live_start_time=live_start_time
    )
    user_info = _make_user_info()
    live = _FakeLive(room_info, user_info)
    danmaku_client = _DummyEmitter()
    live_monitor = _DummyEmitter()

    recorder = Recorder(
        live,  # type: ignore[arg-type]
        danmaku_client,  # type: ignore[arg-type]
        live_monitor,  # type: ignore[arg-type]
        out_dir=out_dir,
        path_template='{roomid}/{title}',
        title_filter_patterns=title_filter_patterns,
    )

    # Stub sub-components so no network or disk I/O runs during unit tests
    recorder._stream_recorder.start = AsyncMock()  # type: ignore[method-assign]
    recorder._stream_recorder.stop = AsyncMock()  # type: ignore[method-assign]
    recorder._stream_recorder.reset_health_counters = MagicMock()  # type: ignore[method-assign]
    recorder._stream_recorder.clear_files = MagicMock()  # type: ignore[method-assign]
    recorder._stream_recorder.get_files = MagicMock(return_value=[])  # type: ignore[method-assign]
    recorder._stream_recorder.update_progress_bar_info = MagicMock()  # type: ignore[method-assign]
    recorder._stream_recorder.add_listener = MagicMock()  # type: ignore[method-assign]
    recorder._stream_recorder.remove_listener = MagicMock()  # type: ignore[method-assign]

    recorder._danmaku_dumper.enable = MagicMock()  # type: ignore[method-assign]
    recorder._danmaku_dumper.disable = MagicMock()  # type: ignore[method-assign]
    recorder._danmaku_dumper.set_live_start_time = MagicMock()  # type: ignore[method-assign]
    recorder._danmaku_dumper.clear_files = MagicMock()  # type: ignore[method-assign]
    recorder._danmaku_dumper.get_files = MagicMock(return_value=[])  # type: ignore[method-assign]
    recorder._danmaku_dumper._stop_dumping = AsyncMock()  # type: ignore[method-assign]
    recorder._danmaku_dumper.add_listener = MagicMock()  # type: ignore[method-assign]
    recorder._danmaku_dumper.remove_listener = MagicMock()  # type: ignore[method-assign]
    recorder._danmaku_receiver.start = MagicMock()  # type: ignore[method-assign]
    recorder._danmaku_receiver.stop = MagicMock()  # type: ignore[method-assign]

    recorder._raw_danmaku_dumper.enable = MagicMock()  # type: ignore[method-assign]
    recorder._raw_danmaku_dumper.disable = MagicMock()  # type: ignore[method-assign]
    recorder._raw_danmaku_dumper._stop_dumping = AsyncMock()  # type: ignore[method-assign]
    recorder._raw_danmaku_dumper.add_listener = MagicMock()  # type: ignore[method-assign]
    recorder._raw_danmaku_dumper.remove_listener = MagicMock()  # type: ignore[method-assign]
    recorder._raw_danmaku_receiver.start = MagicMock()  # type: ignore[method-assign]
    recorder._raw_danmaku_receiver.stop = MagicMock()  # type: ignore[method-assign]

    recorder._cover_downloader.enable = MagicMock()  # type: ignore[method-assign]
    recorder._cover_downloader.disable = MagicMock()  # type: ignore[method-assign]
    recorder._cover_downloader.add_listener = MagicMock()  # type: ignore[method-assign]
    recorder._cover_downloader.remove_listener = MagicMock()  # type: ignore[method-assign]

    listener = _RecordingListener()
    recorder.add_listener(listener)
    return recorder, live, listener


class TestTitleFilterSettingsValidation(unittest.TestCase):
    def test_valid_multiline_patterns_and_newline_normalization(self) -> None:
        opts = RecorderOptions(title_filter_patterns='雜談\r\n\r\n王者|火影\rOB')
        self.assertEqual(opts.title_filter_patterns, '雜談\n\n王者|火影\nOB')

    def test_empty_string_and_none_inheritance(self) -> None:
        opts_default = RecorderOptions()
        self.assertIsNone(opts_default.title_filter_patterns)

        opts_none = RecorderOptions(title_filter_patterns=None)
        self.assertIsNone(opts_none.title_filter_patterns)

        opts_empty = RecorderOptions(title_filter_patterns='')
        self.assertEqual(opts_empty.title_filter_patterns, '')

    def test_invalid_regex_raises_validation_error_with_line_number(self) -> None:
        with self.assertRaises(ValidationError) as ctx:
            RecorderOptions(title_filter_patterns='王者\n[unclosed')
        self.assertIn('line 2', str(ctx.exception))

    def test_legacy_recorder_settings_defaults_to_empty_string(self) -> None:
        settings = RecorderSettings.parse_obj({'streamFormat': 'flv', 'qualityNumber': 10000})
        self.assertEqual(settings.title_filter_patterns, '')

    def test_compile_title_filter_patterns_skips_invalid_lines_without_crashing(self) -> None:
        compiled = compile_title_filter_patterns('王者\n[bad_regex\n火影')
        self.assertEqual([raw for raw, _ in compiled], ['王者', '火影'])
        self.assertEqual(match_title_filter('今晚打火影', compiled), '火影')


class TestTitleFilterRealWorldPattern(unittest.TestCase):
    PATTERN = (
        r'^(?!.*[歌唱]).*(?:火影|手瓦|瓦手|无畏契约|無畏契約|王者|wzry|'
        r'影之刃|航天训练|航天訓練|ob然后|ob然後|唠|嘮)'
    )

    def test_singing_titles_pass_and_gaming_titles_match(self) -> None:
        compiled = compile_title_filter_patterns(self.PATTERN)

        singing_titles = [
            '深夜歌回，點歌走起',
            '今天唱歌不打王者',
            '邊唱邊聊火影主題曲',
            '週末歌台練習',
            '唱歌啦！無畏契約賽後放鬆',
        ]
        for title in singing_titles:
            self.assertIsNone(match_title_filter(title, compiled), f'Should allow singing title: {title}')

        gaming_titles = [
            '火影忍者決鬥場衝分',
            '手瓦排位連勝',
            '瓦手日常上分',
            '无畏契约觀賽 OB',
            '無畏契約大師賽解說',
            '王者榮耀五排',
            'WZRY 巔峰賽',
            '影之刃零試玩',
            '航天训练打卡',
            '航天訓練直播',
            'OB然后下播',
            'ob然後吃飯',
            '今晚純唠嗑',
            '睡前嘮兩句',
        ]
        for title in gaming_titles:
            matched = match_title_filter(title, compiled)
            self.assertEqual(matched, self.PATTERN, f'Should filter gaming title: {title}')


class TestRecorderTitleFilterBehavior(unittest.IsolatedAsyncioTestCase):
    async def test_do_start_and_stream_events_skip_when_title_matches(self) -> None:
        recorder, live, listener = _make_recorder(
            title='今晚打王者五排',
            live_status=LiveStatus.LIVE,
            title_filter_patterns='王者\n火影',
        )
        await recorder.start()
        self.assertFalse(recorder.recording)
        self.assertTrue(recorder.title_filtered)
        self.assertEqual(recorder.matched_title_filter, '王者')
        self.assertEqual(listener.events, [])

        # Stream available and stream reset must NOT start recording while title still matches
        await recorder.on_live_stream_available(live)  # type: ignore[arg-type]
        await recorder.on_live_stream_reset(live)  # type: ignore[arg-type]
        self.assertFalse(recorder.recording)
        self.assertTrue(recorder.title_filtered)
        recorder._stream_recorder.start.assert_not_awaited()
        self.assertEqual(listener.events, [])

        await recorder.stop()

    async def test_live_began_skips_when_title_matches(self) -> None:
        recorder, live, listener = _make_recorder(
            title='準備中',
            live_status=LiveStatus.PREPARING,
            title_filter_patterns='火影',
        )
        await recorder.start()
        self.assertFalse(recorder.recording)
        self.assertFalse(recorder.title_filtered)

        live.room_info = _make_room_info(title='火影決鬥場', live_status=LiveStatus.LIVE)
        await recorder.on_live_began(live)  # type: ignore[arg-type]
        self.assertFalse(recorder.recording)
        self.assertTrue(recorder.title_filtered)
        self.assertEqual(recorder.matched_title_filter, '火影')
        self.assertEqual(listener.events, [])

        await recorder.stop()

    async def test_room_changed_starts_recording_when_title_unmatched(self) -> None:
        recorder, live, listener = _make_recorder(
            title='王者榮耀上分',
            live_status=LiveStatus.LIVE,
            title_filter_patterns='王者',
        )
        await recorder.start()
        self.assertFalse(recorder.recording)
        self.assertTrue(recorder.title_filtered)

        new_info = _make_room_info(title='深夜歌回', live_status=LiveStatus.LIVE)
        live.room_info = new_info
        await recorder.on_room_changed(new_info)

        self.assertTrue(recorder.recording)
        self.assertFalse(recorder.title_filtered)
        self.assertIsNone(recorder.matched_title_filter)
        self.assertEqual(listener.events, ['recording_started'])

        await recorder.stop()

    async def test_room_changed_stops_recording_keeps_files_and_emits_finished(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            recorded_file = os.path.join(tmpdir, 'part1.flv')
            with open(recorded_file, 'wb') as f:
                f.write(b'FLV-DATA')

            recorder, live, listener = _make_recorder(
                title='深夜歌回',
                live_status=LiveStatus.LIVE,
                title_filter_patterns='王者',
                out_dir=tmpdir,
            )
            recorder._stream_recorder.get_files = MagicMock(return_value=[recorded_file])  # type: ignore[method-assign]

            await recorder.start()
            self.assertTrue(recorder.recording)
            self.assertEqual(listener.events, ['recording_started'])

            new_info = _make_room_info(title='下班打王者', live_status=LiveStatus.LIVE)
            live.room_info = new_info
            await recorder.on_room_changed(new_info)

            self.assertFalse(recorder.recording)
            self.assertTrue(recorder.title_filtered)
            self.assertEqual(recorder.matched_title_filter, '王者')
            self.assertEqual(listener.events, ['recording_started', 'recording_finished'])
            self.assertNotIn('recording_cancelled', listener.events)
            self.assertTrue(os.path.isfile(recorded_file), 'Recorded file must be preserved')

            await recorder.stop()

    async def test_live_ended_clears_title_filtered(self) -> None:
        recorder, live, _ = _make_recorder(
            title='火影決鬥場',
            live_status=LiveStatus.LIVE,
            title_filter_patterns='火影',
        )
        await recorder.start()
        self.assertTrue(recorder.title_filtered)
        self.assertEqual(recorder.matched_title_filter, '火影')

        live.room_info = _make_room_info(title='火影決鬥場', live_status=LiveStatus.PREPARING)
        with patch('blrec.core.recorder.asyncio.sleep', new=AsyncMock()):
            await recorder.on_live_ended(live)  # type: ignore[arg-type]

        self.assertFalse(recorder.title_filtered)
        self.assertIsNone(recorder.matched_title_filter)
        await recorder.stop()

    async def test_manual_skip_current_live_not_overridden_by_room_changed(self) -> None:
        recorder, live, listener = _make_recorder(
            title='歌回',
            live_status=LiveStatus.LIVE,
            title_filter_patterns='王者',
        )
        await recorder.start()
        self.assertTrue(recorder.recording)

        await recorder.skip_current_live(delete_files=False, auto_resume_on_title_change=False)
        self.assertTrue(recorder.skipping_current_live)
        self.assertFalse(recorder.recording)

        # Title changes to a non-filtered title; manual skip must remain in effect
        new_info = _make_room_info(title='純唱歌時間', live_status=LiveStatus.LIVE)
        live.room_info = new_info
        await recorder.on_room_changed(new_info)

        self.assertTrue(recorder.skipping_current_live)
        self.assertFalse(recorder.recording)
        self.assertEqual(listener.events.count('recording_started'), 1)

        await recorder.stop()

    async def test_live_pattern_update_reevaluates_immediately(self) -> None:
        recorder, live, listener = _make_recorder(
            title='王者五排',
            live_status=LiveStatus.LIVE,
            title_filter_patterns='',
        )
        await recorder.start()
        self.assertTrue(recorder.recording)

        # Update filter while live -> stops recording with recording_finished
        recorder.title_filter_patterns = '王者'
        await asyncio.sleep(0)
        if recorder._title_filter_eval_task is not None:
            await recorder._title_filter_eval_task
        self.assertFalse(recorder.recording)
        self.assertTrue(recorder.title_filtered)
        self.assertEqual(listener.events, ['recording_started', 'recording_finished'])

        # Clear filter while live -> resumes recording immediately
        recorder.title_filter_patterns = ''
        await asyncio.sleep(0)
        if recorder._title_filter_eval_task is not None:
            await recorder._title_filter_eval_task
        self.assertTrue(recorder.recording)
        self.assertFalse(recorder.title_filtered)
        self.assertEqual(
            listener.events,
            ['recording_started', 'recording_finished', 'recording_started'],
        )

        await recorder.stop()

    async def test_live_stream_available_starts_full_recording_after_title_unmatched(self) -> None:
        recorder, live, listener = _make_recorder(
            title='準備中',
            live_status=LiveStatus.PREPARING,
            title_filter_patterns='火影',
        )
        await recorder.start()
        self.assertFalse(recorder.recording)

        # on_live_began matches title filter -> skipped
        live.room_info = _make_room_info(title='火影決鬥場', live_status=LiveStatus.LIVE)
        await recorder.on_live_began(live)  # type: ignore[arg-type]
        self.assertFalse(recorder.recording)
        self.assertTrue(recorder.title_filtered)
        self.assertEqual(listener.events, [])

        # Title changes to non-matching, then live stream becomes available
        live.room_info = _make_room_info(title='深夜歌回', live_status=LiveStatus.LIVE)
        await recorder.on_live_stream_available(live)  # type: ignore[arg-type]

        self.assertTrue(recorder.recording)
        self.assertFalse(recorder.title_filtered)
        self.assertIsNone(recorder.matched_title_filter)
        recorder._stream_recorder.start.assert_awaited_once()
        self.assertEqual(listener.events, ['recording_started'])

        await recorder.stop()

    async def test_cancel_skip_clears_title_filtered_state_when_resuming(self) -> None:
        recorder, live, listener = _make_recorder(
            title='王者五排',
            live_status=LiveStatus.LIVE,
            title_filter_patterns='王者',
        )
        await recorder.start()
        self.assertFalse(recorder.recording)
        self.assertTrue(recorder.title_filtered)
        self.assertEqual(recorder.matched_title_filter, '王者')

        await recorder.skip_current_live(delete_files=False)
        self.assertTrue(recorder.skipping_current_live)
        self.assertFalse(recorder.recording)

        await recorder.cancel_skip_current_live()
        self.assertFalse(recorder.skipping_current_live)
        self.assertTrue(recorder.recording)
        self.assertFalse(recorder.title_filtered)
        self.assertIsNone(recorder.matched_title_filter)
        self.assertIn('recording_started', listener.events)

        await recorder.stop()


if __name__ == '__main__':
    unittest.main()
