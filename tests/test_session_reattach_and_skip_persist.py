import asyncio
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from blrec.bili.models import LiveStatus, RoomInfo, UserInfo
from blrec.setting import Settings  # noqa: F401 - avoid core/postprocess circular import
from blrec.core.recorder import Recorder
from blrec.event import (
    EventCenter,
    RecordingFinishedEvent,
    RecordingStartedEvent,
    VideoFileCompletedEvent,
    VideoFileCreatedEvent,
)
from blrec.event.event_emitter import EventEmitter
from blrec.event.event_submitters import RecorderEventSubmitter
from blrec.event.typing import (
    RecordingFinishedEventData,
    RecordingStartedEventData,
    VideoFileCompletedEventData,
    VideoFileCreatedEventData,
)
from blrec.history.danmaku_index import clear_danmaku_cache
from blrec.history.service import HistoryService
from blrec.history.store import HistoryStore


def _make_room_info(
    room_id: int = 20001,
    *,
    title: str = '測試直播間',
    live_start_time: int = 1700001000,
    live_status: LiveStatus = LiveStatus.LIVE,
) -> RoomInfo:
    return RoomInfo(
        uid=99001,
        room_id=room_id,
        short_room_id=0,
        area_id=1,
        area_name='虛擬主播',
        parent_area_id=9,
        parent_area_name='虛擬主播',
        live_status=live_status,
        live_start_time=live_start_time,
        online=100,
        title=title,
        cover='',
        tags='',
        description='',
    )


def _make_user_info(uid: int = 99001, name: str = '測試主播') -> UserInfo:
    return UserInfo(name=name, gender='女', face='', uid=uid)


class _FakeLive:
    def __init__(self, room_info: RoomInfo, user_info: UserInfo) -> None:
        self.room_info = room_info
        self.user_info = user_info
        self.room_id = room_info.room_id
        self.session = None
        self.appapi = None
        self.webapi = None
        self.headers: Dict[str, str] = {}

    def is_living(self) -> bool:
        return self.room_info.live_status == LiveStatus.LIVE

    def reset_hevc_fallback(self) -> None:
        pass


class _FakeDanmakuClient(EventEmitter):
    def __init__(self) -> None:
        super().__init__()

    async def start(self) -> None:
        pass

    async def stop(self) -> None:
        pass

    async def push(self, danmu: Dict[str, Any]) -> None:
        await self._emit('danmaku_received', danmu)


class _FakeLiveMonitor(EventEmitter):
    pass


class _FakeTaskManager:
    def __init__(
        self,
        room_id: int,
        live: _FakeLive,
        recorder: Optional[Recorder] = None,
        *,
        rec_total: int = 0,
    ) -> None:
        self._room_id = room_id
        self._live = live
        self._recorder = recorder
        self.rec_total = rec_total
        self._tasks = {
            room_id: SimpleNamespace(
                _recorder=recorder,
                get_health_snapshot=lambda: {
                    'reconnect_count': 0,
                    'stall_restart_count': 0,
                    'lost_segments': 0,
                    'lost_duration_sec': 0.0,
                },
            )
        }

    def get_task_data(self, room_id: int) -> Any:
        is_recording = bool(self._recorder.recording) if self._recorder is not None else True
        danmu_total = int(self._recorder.danmu_total) if self._recorder is not None else 0
        return SimpleNamespace(
            user_info=self._live.user_info,
            room_info=self._live.room_info,
            task_status=SimpleNamespace(
                running_status='recording' if is_recording else 'waiting',
                real_quality_number=10000,
                is_transcoded=False,
                real_stream_format='fmp4',
                dl_rate=1024.0 if is_recording else 0.0,
                rec_rate=1024.0 if is_recording else 0.0,
                rec_total=self.rec_total,
                danmu_total=danmu_total,
            ),
        )

    def get_all_task_data(self) -> List[Any]:
        return [self.get_task_data(self._room_id)]


def _danmu_packet(uid: int, uname: str, text: str, ts_sec: int) -> Dict[str, Any]:
    return {
        'cmd': 'DANMU_MSG',
        'info': [
            [0, 1, 25, 16777215, ts_sec * 1000, ts_sec, 0, f'hash{uid}'],
            text,
            [uid, uname],
        ],
    }


def _gift_packet(
    uid: int, uname: str, gift_name: str, count: int, price: int, ts_sec: int
) -> Dict[str, Any]:
    return {
        'cmd': 'SEND_GIFT',
        'data': {
            'giftName': gift_name,
            'num': count,
            'coin_type': 'gold',
            'price': price,
            'uid': uid,
            'uname': uname,
            'timestamp': ts_sec,
        },
    }


def _sc_packet(
    uid: int, uname: str, price_yuan: int, message: str, ts_sec: int
) -> Dict[str, Any]:
    return {
        'cmd': 'SUPER_CHAT_MESSAGE',
        'data': {
            'gift': {'gift_name': '醒目留言', 'num': 1},
            'price': price_yuan,
            'rate': 1000,
            'time': 60,
            'message': message,
            'uid': uid,
            'user_info': {'uname': uname},
            'ts': ts_sec,
        },
    }


def _wire_callbacks(
    recorder: Recorder, store: HistoryStore, service: HistoryService
) -> None:
    def _on_skip_changed(room_id: int, state: Optional[Dict[str, Any]]) -> None:
        if state is None:
            store.clear_room_skip_state(room_id)
        else:
            store.save_room_skip_state(
                room_id,
                live_start_time=float(state.get('live_start_time') or 0.0),
                auto_resume_on_title_change=bool(
                    state.get('auto_resume_on_title_change', True)
                ),
                skipped_title=str(state.get('skipped_title') or ''),
                delete_files=bool(state.get('delete_files', True)),
            )

    def _on_restored_dm(room_id: int, internal_files: List[str]) -> None:
        service.attach_restored_danmaku_only_session(
            room_id, internal_danmaku_files=internal_files
        )

    recorder.on_skip_state_changed = _on_skip_changed
    recorder.on_restored_danmaku_only = _on_restored_dm


def _make_recorder(
    live: _FakeLive,
    danmaku_client: _FakeDanmakuClient,
    live_monitor: _FakeLiveMonitor,
    out_dir: str,
    archive_dir: str,
    *,
    title_filter_patterns: str = '',
) -> tuple[Recorder, Dict[str, int]]:
    counters = {'stream_start': 0, 'stream_stop': 0}
    recorder = Recorder(
        live,  # type: ignore[arg-type]
        danmaku_client,  # type: ignore[arg-type]
        live_monitor,  # type: ignore[arg-type]
        out_dir,
        '{roomid}/{date}',
        record_gift_send=True,
        record_free_gifts=False,
        record_guard_buy=True,
        record_super_chat=True,
        title_filter_patterns=title_filter_patterns,
        danmaku_archive_dir=archive_dir,
    )

    async def _fake_start() -> None:
        counters['stream_start'] += 1

    async def _fake_stop() -> None:
        counters['stream_stop'] += 1

    recorder._stream_recorder.start = _fake_start  # type: ignore[method-assign]
    recorder._stream_recorder.stop = _fake_stop  # type: ignore[method-assign]
    return recorder, counters


class TestSessionReattachAndSkipPersist(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        clear_danmaku_cache()

    async def test_skip_state_persists_across_restart_and_merges_temp_danmaku(self) -> None:
        """場景 1：跳過狀態跨重啟無縫續接原場次，零影片寫入，關播合併兩段暫存彈幕且無孤兒檔"""
        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = os.path.join(tmpdir, 'out')
            os.makedirs(out_dir, exist_ok=True)
            db_path = os.path.join(tmpdir, 'history.db')
            room_id = 20001
            live_start = int(time.time()) - 120

            # --- 第一階段：跳過本場並寫入第一段暫存彈幕（含 SC + 禮物） ---
            store1 = HistoryStore(db_path, flush_window_sec=0.05)
            live1 = _FakeLive(
                _make_room_info(room_id=room_id, title='雜談場', live_start_time=live_start),
                _make_user_info(),
            )
            dm_client1 = _FakeDanmakuClient()
            monitor1 = _FakeLiveMonitor()
            recorder1, counters1 = _make_recorder(
                live1, dm_client1, monitor1, out_dir, store1.danmaku_archive_dir
            )
            recorder1._stopped = False
            submitter1 = RecorderEventSubmitter(recorder1)
            tm1 = _FakeTaskManager(room_id, live1, recorder1)
            service1 = HistoryService(store1, tm1, enabled=True, sample_interval_sec=60.0)
            _wire_callbacks(recorder1, store1, service1)
            service1.start()

            try:
                skip_res = await recorder1.skip_current_live(
                    delete_files=True, auto_resume_on_title_change=True
                )
                orig_session_id = service1.mark_session_danmaku_only(
                    room_id,
                    deleted_video_paths=skip_res.get('video_files') or [],
                    internal_danmaku_files=skip_res.get('internal_danmaku_files') or [],
                )
                self.assertIsNotNone(orig_session_id)

                # 驗證跳過狀態已落盤
                saved_states = store1.load_all_room_skip_states()
                self.assertIn(room_id, saved_states)
                self.assertEqual(int(saved_states[room_id]['live_start_time']), live_start)
                self.assertTrue(saved_states[room_id]['auto_resume_on_title_change'])
                self.assertEqual(saved_states[room_id]['skipped_title'], '雜談場')

                # 推送第一段彈幕（50元 SC + 20元禮物 + 普通彈幕）
                await dm_client1.push(_danmu_packet(101, '觀眾甲', '先簽到', live_start + 10))
                await dm_client1.push(_sc_packet(101, '觀眾甲', 50, '第一段SC', live_start + 15))
                await dm_client1.push(_gift_packet(102, '觀眾乙', '小心心禮盒', 1, 20000, live_start + 20))
                await asyncio.sleep(0.15)

                # 模擬突然重啟：僅結束內部寫入讓 XML 完整落盤，不觸發 DanmakuOnlySessionFinishedEvent
                seg1_files = await recorder1._danmaku_dumper.stop_internal_dump()
                recorder1._danmaku_receiver.stop()
                recorder1._danmaku_only_active = False
                self.assertEqual(len(seg1_files), 1)
                self.assertTrue(os.path.isfile(seg1_files[0]))
                self.assertGreater(os.path.getsize(seg1_files[0]), 0)

                store1.flush()
            finally:
                await service1.stop()
                store1.close()
                del submitter1

            # --- 第二階段：模擬重啟（recover + 新建 Recorder/HistoryService + 還原 skip state） ---
            store2 = HistoryStore(db_path, flush_window_sec=0.05)
            store2.recover_interrupted_sessions()
            restored_states = store2.load_all_room_skip_states()
            self.assertIn(room_id, restored_states)

            live2 = _FakeLive(
                _make_room_info(room_id=room_id, title='雜談場', live_start_time=live_start),
                _make_user_info(),
            )
            dm_client2 = _FakeDanmakuClient()
            monitor2 = _FakeLiveMonitor()
            recorder2, counters2 = _make_recorder(
                live2, dm_client2, monitor2, out_dir, store2.danmaku_archive_dir
            )
            submitter2 = RecorderEventSubmitter(recorder2)
            tm2 = _FakeTaskManager(room_id, live2, recorder2)
            service2 = HistoryService(store2, tm2, enabled=True, sample_interval_sec=60.0)
            _wire_callbacks(recorder2, store2, service2)
            service2.start()

            try:
                st = restored_states[room_id]
                recorder2.restore_skip_state(
                    live_start_time=int(st['live_start_time']),
                    auto_resume_on_title_change=bool(st['auto_resume_on_title_change']),
                    skipped_title=str(st['skipped_title']),
                    delete_files=bool(st['delete_files']),
                )
                await recorder2.start()

                # 驗證：開機第 0 秒維持跳過狀態、完全不啟動影片錄製、已啟動內部彈幕收集
                self.assertTrue(recorder2.skipping_current_live)
                self.assertFalse(recorder2.recording)
                self.assertEqual(counters2['stream_start'], 0)
                self.assertTrue(recorder2._danmaku_only_active)

                store2.flush()
                sessions_mid = store2.list_sessions(room_id=room_id)['items']
                self.assertEqual(len(sessions_mid), 1)
                self.assertEqual(sessions_mid[0]['id'], orig_session_id)
                self.assertEqual(sessions_mid[0]['status'], 'danmaku_only')
                self.assertFalse(sessions_mid[0]['was_resumed_from_skip'])

                # 推送第二段彈幕（100元 SC + 30元禮物 + 普通彈幕）
                await dm_client2.push(_danmu_packet(103, '觀眾丙', '重啟後回來了', live_start + 80))
                await dm_client2.push(_sc_packet(103, '觀眾丙', 100, '第二段SC', live_start + 85))
                await dm_client2.push(_gift_packet(104, '觀眾丁', '玫瑰花', 1, 30000, live_start + 90))
                await asyncio.sleep(0.15)

                seg2_files = recorder2._danmaku_dumper.get_internal_files()
                self.assertEqual(len(seg2_files), 1)
                self.assertNotEqual(seg2_files[0], seg1_files[0])

                # 關播
                live2.room_info = _make_room_info(
                    room_id=room_id,
                    title='雜談場',
                    live_start_time=live_start,
                    live_status=LiveStatus.PREPARING,
                )
                with patch('blrec.core.recorder.asyncio.sleep', return_value=None):
                    await recorder2.on_live_ended(live2)  # type: ignore[arg-type]

                await asyncio.sleep(0.1)
                service2.wait_danmaku_stats(timeout=5.0)
                store2.flush()

                # 驗證最終結果：同一筆 session、兩段暫存檔皆封存、流水為兩段總和、無孤兒暫存檔、跳過狀態已清除
                sessions_end = store2.list_sessions(room_id=room_id)['items']
                self.assertEqual(len(sessions_end), 1)
                s = sessions_end[0]
                self.assertEqual(s['id'], orig_session_id)
                self.assertEqual(s['status'], 'danmaku_only')
                self.assertFalse(s['was_resumed_from_skip'])
                self.assertEqual(s['sc_count'], 2)
                self.assertEqual(s['gift_count'], 2)
                self.assertAlmostEqual(float(s['total_revenue_yuan'] or 0.0), 200.0, places=2)
                self.assertAlmostEqual(float(s['sc_revenue_yuan'] or 0.0), 150.0, places=2)
                self.assertAlmostEqual(float(s['gift_revenue_yuan'] or 0.0), 50.0, places=2)

                room_archive = os.path.join(store2.danmaku_archive_dir, str(room_id))
                remaining_files = os.listdir(room_archive)
                tmp_leftovers = [f for f in remaining_files if f.startswith('tmp_live_')]
                archived_gz = [
                    f for f in remaining_files
                    if f.startswith(f'session_{orig_session_id}_') and f.endswith('.xml.gz')
                ]
                self.assertEqual(tmp_leftovers, [])
                self.assertEqual(len(archived_gz), 2)
                self.assertEqual(store2.load_all_room_skip_states(), {})
            finally:
                await recorder2.stop()
                await service2.stop()
                store2.close()
                del submitter2

    async def test_normal_recording_restart_reattaches_and_preserves_duration_and_files(self) -> None:
        """場景 2：正常錄影 600 秒後斷電重啟、隔 30 秒再續錄 100 秒關播 → 同一場、兩支檔、錄影時長約 700 秒"""
        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = os.path.join(tmpdir, 'out')
            os.makedirs(out_dir, exist_ok=True)
            db_path = os.path.join(tmpdir, 'history.db')
            room_id = 20002
            t0 = float(int(time.time()) - 1000)
            live_start = int(t0)

            seg1_path = os.path.join(out_dir, 'seg1.m4s')
            seg2_path = os.path.join(out_dir, 'seg2.m4s')
            with open(seg1_path, 'wb') as f:
                f.write(b'x' * 100000)
            with open(seg2_path, 'wb') as f:
                f.write(b'y' * 200000)

            room_info = _make_room_info(room_id=room_id, title='打遊戲', live_start_time=live_start)
            live = _FakeLive(room_info, _make_user_info())

            # --- 第一階段：錄影 600 秒後模擬斷電 ---
            store1 = HistoryStore(db_path, flush_window_sec=0.05)
            tm1 = _FakeTaskManager(room_id, live, None, rec_total=100000)
            service1 = HistoryService(store1, tm1, enabled=True, sample_interval_sec=60.0)
            service1.start()
            try:
                with patch('blrec.history.service.time.time', return_value=t0):
                    service1._on_event(
                        RecordingStartedEvent.from_data(
                            RecordingStartedEventData(room_info=room_info)
                        )
                    )
                    service1._on_event(
                        VideoFileCreatedEvent.from_data(
                            VideoFileCreatedEventData(room_id=room_id, path=seg1_path)
                        )
                    )
                    service1._on_event(
                        VideoFileCompletedEvent.from_data(
                            VideoFileCompletedEventData(room_id=room_id, path=seg1_path)
                        )
                    )
                service1._sample_once(now=t0 + 600.0)
                store1.flush()
                sessions1 = store1.list_sessions(room_id=room_id)['items']
                self.assertEqual(len(sessions1), 1)
                orig_sid = sessions1[0]['id']
            finally:
                await service1.stop()
                store1.close()

            # --- 第二階段：30 秒後重啟續錄 100 秒並正常關播 ---
            store2 = HistoryStore(db_path, flush_window_sec=0.05)
            recovered = store2.recover_interrupted_sessions()
            self.assertEqual(recovered, 1)

            tm2 = _FakeTaskManager(room_id, live, None, rec_total=200000)
            service2 = HistoryService(store2, tm2, enabled=True, sample_interval_sec=60.0)
            service2.start()
            try:
                with patch('blrec.history.service.time.time', return_value=t0 + 630.0):
                    service2._on_event(
                        RecordingStartedEvent.from_data(
                            RecordingStartedEventData(room_info=room_info)
                        )
                    )
                    service2._on_event(
                        VideoFileCreatedEvent.from_data(
                            VideoFileCreatedEventData(room_id=room_id, path=seg2_path)
                        )
                    )
                    service2._on_event(
                        VideoFileCompletedEvent.from_data(
                            VideoFileCompletedEventData(room_id=room_id, path=seg2_path)
                        )
                    )

                with patch('blrec.history.service.time.time', return_value=t0 + 730.0):
                    service2._on_event(
                        RecordingFinishedEvent.from_data(
                            RecordingFinishedEventData(room_info=room_info)
                        )
                    )

                service2.wait_danmaku_stats(timeout=5.0)
                store2.flush()

                sessions2 = store2.list_sessions(room_id=room_id)['items']
                self.assertEqual(len(sessions2), 1)
                s = sessions2[0]
                self.assertEqual(s['id'], orig_sid)
                self.assertEqual(s['status'], 'finished')
                self.assertFalse(s['is_interrupted'])
                self.assertFalse(s['was_resumed_from_skip'])
                self.assertAlmostEqual(float(s['started_at']), t0, places=2)
                self.assertAlmostEqual(float(s['ended_at']), t0 + 730.0, places=2)
                # 實際錄影時長 600 + 100 = 700 秒，不計入 30 秒重啟空檔
                self.assertAlmostEqual(float(s['duration_sec']), 700.0, delta=1.0)
                self.assertEqual(s['file_count'], 2)
                self.assertEqual(s['total_size'], 300000)

                detail = store2.get_session_detail(orig_sid)
                self.assertIsNotNone(detail)
                assert detail is not None
                file_paths = [os.path.abspath(f['source_path']) for f in detail['files']]
                self.assertIn(os.path.abspath(seg1_path), file_paths)
                self.assertIn(os.path.abspath(seg2_path), file_paths)
            finally:
                await service2.stop()
                store2.close()

    async def test_restart_with_new_live_clears_skip_state_and_starts_new_session(self) -> None:
        """場景 3：重啟時主播已開新場（不同 live_start_time）→ 自動清除跳過狀態並建立全新場次"""
        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = os.path.join(tmpdir, 'out')
            os.makedirs(out_dir, exist_ok=True)
            db_path = os.path.join(tmpdir, 'history.db')
            room_id = 20003
            old_live_start = int(time.time()) - 7200
            new_live_start = int(time.time()) - 60

            store = HistoryStore(db_path, flush_window_sec=0.05)
            old_sid = store.start_session(
                room_id=room_id,
                user_name='測試主播',
                title='上一場直播',
                started_at=float(old_live_start),
                live_start_time=float(old_live_start),
            )
            store.finish_session(
                old_sid,
                status='danmaku_only',
                ended_at=float(old_live_start + 1800),
                duration_sec=1800.0,
            )
            store.save_room_skip_state(
                room_id,
                live_start_time=float(old_live_start),
                auto_resume_on_title_change=True,
                skipped_title='上一場直播',
                delete_files=True,
            )
            store.flush()

            live = _FakeLive(
                _make_room_info(room_id=room_id, title='全新直播場', live_start_time=new_live_start),
                _make_user_info(),
            )
            dm_client = _FakeDanmakuClient()
            monitor = _FakeLiveMonitor()
            recorder, counters = _make_recorder(
                live, dm_client, monitor, out_dir, store.danmaku_archive_dir
            )
            submitter = RecorderEventSubmitter(recorder)
            tm = _FakeTaskManager(room_id, live, recorder)
            service = HistoryService(store, tm, enabled=True, sample_interval_sec=60.0)
            _wire_callbacks(recorder, store, service)
            service.start()

            try:
                saved = store.load_all_room_skip_states()[room_id]
                recorder.restore_skip_state(
                    live_start_time=int(saved['live_start_time']),
                    auto_resume_on_title_change=bool(saved['auto_resume_on_title_change']),
                    skipped_title=str(saved['skipped_title']),
                    delete_files=bool(saved['delete_files']),
                )
                await recorder.start()
                await asyncio.sleep(0.1)
                store.flush()

                # 持久化跳過狀態已清除、開始正常錄製、建立全新 session_id
                self.assertFalse(recorder.skipping_current_live)
                self.assertTrue(recorder.recording)
                self.assertEqual(counters['stream_start'], 1)
                self.assertEqual(store.load_all_room_skip_states(), {})

                sessions = store.list_sessions(room_id=room_id)['items']
                self.assertEqual(len(sessions), 2)
                new_session = sessions[0]
                self.assertNotEqual(new_session['id'], old_sid)
                self.assertEqual(new_session['status'], 'recording')
                self.assertFalse(new_session['was_resumed_from_skip'])
            finally:
                await recorder.stop()
                await service.stop()
                store.close()
                del submitter

    async def test_startup_stream_retry_without_skip_does_not_set_was_resumed_from_skip(self) -> None:
        """場景 4：未曾跳過的起錄串流重試觸發第二次 RecordingStartedEvent，不誤標 was_resumed_from_skip"""
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, 'history.db')
            room_id = 20004
            live_start = int(time.time()) - 30
            room_info = _make_room_info(room_id=room_id, title='正常開播', live_start_time=live_start)
            live = _FakeLive(room_info, _make_user_info())

            store = HistoryStore(db_path, flush_window_sec=0.05)
            tm = _FakeTaskManager(room_id, live, None)
            service = HistoryService(store, tm, enabled=True, sample_interval_sec=60.0)
            service.start()

            try:
                service._on_event(
                    RecordingStartedEvent.from_data(
                        RecordingStartedEventData(room_info=room_info)
                    )
                )
                # 尚未產生影片檔時串流重試觸發第二次 RecordingStartedEvent
                service._on_event(
                    RecordingStartedEvent.from_data(
                        RecordingStartedEventData(room_info=room_info)
                    )
                )
                store.flush()

                sessions = store.list_sessions(room_id=room_id)['items']
                self.assertEqual(len(sessions), 1)
                self.assertEqual(sessions[0]['status'], 'recording')
                self.assertFalse(sessions[0]['was_resumed_from_skip'])
            finally:
                await service.stop()
                store.close()

    async def test_restart_when_offline_clears_stale_skip_state(self) -> None:
        """補充場景：重啟時主播已下播，自動清除過期的持久化跳過狀態"""
        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = os.path.join(tmpdir, 'out')
            os.makedirs(out_dir, exist_ok=True)
            db_path = os.path.join(tmpdir, 'history.db')
            room_id = 20005
            live_start = int(time.time()) - 3600

            store = HistoryStore(db_path, flush_window_sec=0.05)
            store.save_room_skip_state(
                room_id,
                live_start_time=float(live_start),
                auto_resume_on_title_change=True,
                skipped_title='已下播場次',
                delete_files=True,
            )

            live = _FakeLive(
                _make_room_info(
                    room_id=room_id,
                    title='已下播場次',
                    live_start_time=0,
                    live_status=LiveStatus.PREPARING,
                ),
                _make_user_info(),
            )
            dm_client = _FakeDanmakuClient()
            monitor = _FakeLiveMonitor()
            recorder, counters = _make_recorder(
                live, dm_client, monitor, out_dir, store.danmaku_archive_dir
            )
            tm = _FakeTaskManager(room_id, live, recorder)
            service = HistoryService(store, tm, enabled=True, sample_interval_sec=60.0)
            _wire_callbacks(recorder, store, service)
            service.start()

            try:
                recorder.restore_skip_state(
                    live_start_time=live_start,
                    auto_resume_on_title_change=True,
                    skipped_title='已下播場次',
                    delete_files=True,
                )
                await recorder.start()

                self.assertFalse(recorder.skipping_current_live)
                self.assertFalse(recorder.recording)
                self.assertEqual(counters['stream_start'], 0)
                self.assertEqual(store.load_all_room_skip_states(), {})
            finally:
                await recorder.stop()
                await service.stop()
                store.close()

    async def test_graceful_restart_during_danmaku_only_preserves_stage1_archive_and_live_revenue(self) -> None:
        """場景 5：本場不錄正常重啟（完整 stop）保留第一段封存檔、進行中即時合計兩段流水且關播保留兩份封存"""
        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = os.path.join(tmpdir, 'out')
            os.makedirs(out_dir, exist_ok=True)
            db_path = os.path.join(tmpdir, 'history.db')
            room_id = 20006
            live_start = int(time.time()) - 180

            # --- 第一階段：跳過本場、寫入第一段彈幕並正常關機 ---
            store1 = HistoryStore(db_path, flush_window_sec=0.05)
            live1 = _FakeLive(
                _make_room_info(room_id=room_id, title='雜談場', live_start_time=live_start),
                _make_user_info(),
            )
            dm_client1 = _FakeDanmakuClient()
            monitor1 = _FakeLiveMonitor()
            recorder1, _ = _make_recorder(
                live1, dm_client1, monitor1, out_dir, store1.danmaku_archive_dir
            )
            recorder1._stopped = False
            submitter1 = RecorderEventSubmitter(recorder1)
            tm1 = _FakeTaskManager(room_id, live1, recorder1)
            service1 = HistoryService(store1, tm1, enabled=True, sample_interval_sec=60.0)
            _wire_callbacks(recorder1, store1, service1)
            service1.start()

            try:
                skip_res = await recorder1.skip_current_live(
                    delete_files=True, auto_resume_on_title_change=True
                )
                orig_session_id = service1.mark_session_danmaku_only(
                    room_id,
                    deleted_video_paths=skip_res.get('video_files') or [],
                    internal_danmaku_files=skip_res.get('internal_danmaku_files') or [],
                )
                self.assertIsNotNone(orig_session_id)
                assert orig_session_id is not None

                await dm_client1.push(_danmu_packet(201, '觀眾A', '第一段彈幕', live_start + 10))
                await dm_client1.push(_sc_packet(201, '觀眾A', 50, '第一段SC', live_start + 15))
                await dm_client1.push(_gift_packet(202, '觀眾B', '禮物A', 1, 20000, live_start + 20))
                await asyncio.sleep(0.15)

                await recorder1.stop()
                await asyncio.sleep(0.1)
                service1.wait_danmaku_stats(timeout=5.0)
                store1.flush()
            finally:
                await service1.stop()
                store1.close()
                del submitter1

            room_archive = os.path.join(tmpdir, 'danmaku_archive', str(room_id))
            stage1_files = os.listdir(room_archive)
            self.assertIn(f'session_{orig_session_id}_0.xml.gz', stage1_files)
            self.assertEqual([f for f in stage1_files if f.startswith('tmp_live_')], [])

            # --- 第二階段：正常重啟續接並驗證進行中查詢與關播合併 ---
            store2 = HistoryStore(db_path, flush_window_sec=0.05)
            store2.recover_interrupted_sessions()
            restored_states = store2.load_all_room_skip_states()
            self.assertIn(room_id, restored_states)

            live2 = _FakeLive(
                _make_room_info(room_id=room_id, title='雜談場', live_start_time=live_start),
                _make_user_info(),
            )
            dm_client2 = _FakeDanmakuClient()
            monitor2 = _FakeLiveMonitor()
            recorder2, counters2 = _make_recorder(
                live2, dm_client2, monitor2, out_dir, store2.danmaku_archive_dir
            )
            submitter2 = RecorderEventSubmitter(recorder2)
            tm2 = _FakeTaskManager(room_id, live2, recorder2)
            service2 = HistoryService(store2, tm2, enabled=True, sample_interval_sec=60.0)
            _wire_callbacks(recorder2, store2, service2)
            service2.start()

            try:
                st = restored_states[room_id]
                recorder2.restore_skip_state(
                    live_start_time=int(st['live_start_time']),
                    auto_resume_on_title_change=bool(st['auto_resume_on_title_change']),
                    skipped_title=str(st['skipped_title']),
                    delete_files=bool(st['delete_files']),
                )
                await recorder2.start()
                self.assertEqual(counters2['stream_start'], 0)
                self.assertTrue(recorder2._danmaku_only_active)

                with patch('blrec.danmaku.io.DanmakuWriter._FLUSH_INTERVAL_SEC', 0.0):
                    await dm_client2.push(_danmu_packet(203, '觀眾C', '第二段彈幕', live_start + 80))
                    await dm_client2.push(_sc_packet(203, '觀眾C', 100, '第二段SC', live_start + 85))
                    await dm_client2.push(_gift_packet(204, '觀眾D', '禮物B', 1, 30000, live_start + 90))
                    await asyncio.sleep(0.15)
                store2.flush()

                # 進行中即時查詢（list_sessions & get_streamer_history）皆應合併 Stage 1 封存 + Stage 2 暫存
                mid_list = store2.list_sessions(room_id=room_id)['items']
                self.assertEqual(len(mid_list), 1)
                self.assertEqual(mid_list[0]['id'], orig_session_id)
                self.assertAlmostEqual(float(mid_list[0]['total_revenue_yuan'] or 0.0), 200.0, places=2)
                self.assertAlmostEqual(float(mid_list[0]['sc_revenue_yuan'] or 0.0), 150.0, places=2)
                self.assertAlmostEqual(float(mid_list[0]['gift_revenue_yuan'] or 0.0), 50.0, places=2)

                mid_streamer = store2.get_streamer_history(room_id)
                self.assertEqual(len(mid_streamer['sessions']), 1)
                self.assertAlmostEqual(
                    float(mid_streamer['sessions'][0]['total_revenue_yuan'] or 0.0), 200.0, places=2
                )

                # 下播結束
                live2.room_info = _make_room_info(
                    room_id=room_id,
                    title='雜談場',
                    live_start_time=live_start,
                    live_status=LiveStatus.PREPARING,
                )
                with patch('blrec.core.recorder.asyncio.sleep', return_value=None):
                    await recorder2.on_live_ended(live2)  # type: ignore[arg-type]

                await asyncio.sleep(0.1)
                service2.wait_danmaku_stats(timeout=5.0)
                store2.flush()

                end_list = store2.list_sessions(room_id=room_id)['items']
                self.assertEqual(len(end_list), 1)
                s = end_list[0]
                self.assertEqual(s['id'], orig_session_id)
                self.assertEqual(s['status'], 'danmaku_only')
                self.assertEqual(s['sc_count'], 2)
                self.assertEqual(s['gift_count'], 2)
                self.assertAlmostEqual(float(s['total_revenue_yuan'] or 0.0), 200.0, places=2)
                self.assertAlmostEqual(float(s['sc_revenue_yuan'] or 0.0), 150.0, places=2)
                self.assertAlmostEqual(float(s['gift_revenue_yuan'] or 0.0), 50.0, places=2)

                final_files = os.listdir(room_archive)
                self.assertEqual([f for f in final_files if f.startswith('tmp_live_')], [])
                archived_gz = sorted(
                    f for f in final_files
                    if f.startswith(f'session_{orig_session_id}_') and f.endswith('.xml.gz')
                )
                self.assertEqual(
                    archived_gz,
                    [f'session_{orig_session_id}_0.xml.gz', f'session_{orig_session_id}_1.xml.gz'],
                )
            finally:
                await recorder2.stop()
                await service2.stop()
                store2.close()
                del submitter2

    async def test_restart_clears_skip_when_title_changed_during_downtime(self) -> None:
        """場景 6：重啟空檔期間改標題自動清除跳過開錄；若新標題仍命中過濾規則則維持跳過並更新標題"""
        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = os.path.join(tmpdir, 'out')
            os.makedirs(out_dir, exist_ok=True)
            db_path = os.path.join(tmpdir, 'history.db')
            live_start = int(time.time()) - 300

            # 子情境 A：新標題未命中過濾規則 → 自動清除跳過並開錄
            room_a = 20007
            store_a = HistoryStore(db_path, flush_window_sec=0.05)
            store_a.save_room_skip_state(
                room_a,
                live_start_time=float(live_start),
                auto_resume_on_title_change=True,
                skipped_title='雜談場',
                delete_files=True,
            )
            live_a = _FakeLive(
                _make_room_info(room_id=room_a, title='唱歌回', live_start_time=live_start),
                _make_user_info(),
            )
            recorder_a, counters_a = _make_recorder(
                live_a, _FakeDanmakuClient(), _FakeLiveMonitor(), out_dir, store_a.danmaku_archive_dir
            )
            tm_a = _FakeTaskManager(room_a, live_a, recorder_a)
            service_a = HistoryService(store_a, tm_a, enabled=True, sample_interval_sec=60.0)
            _wire_callbacks(recorder_a, store_a, service_a)
            service_a.start()
            try:
                st_a = store_a.load_all_room_skip_states()[room_a]
                recorder_a.restore_skip_state(
                    live_start_time=int(st_a['live_start_time']),
                    auto_resume_on_title_change=bool(st_a['auto_resume_on_title_change']),
                    skipped_title=str(st_a['skipped_title']),
                    delete_files=bool(st_a['delete_files']),
                )
                await recorder_a.start()
                self.assertFalse(recorder_a.skipping_current_live)
                self.assertTrue(recorder_a.recording)
                self.assertEqual(counters_a['stream_start'], 1)
                self.assertEqual(store_a.load_all_room_skip_states(), {})
            finally:
                await recorder_a.stop()
                await service_a.stop()
                store_a.close()

            # 子情境 B：新標題仍命中 title_filter_patterns → 維持跳過並更新持久化 skipped_title
            room_b = 20008
            store_b = HistoryStore(db_path, flush_window_sec=0.05)
            store_b.save_room_skip_state(
                room_b,
                live_start_time=float(live_start),
                auto_resume_on_title_change=True,
                skipped_title='雜談場',
                delete_files=True,
            )
            live_b = _FakeLive(
                _make_room_info(room_id=room_b, title='深夜聊天室', live_start_time=live_start),
                _make_user_info(),
            )
            recorder_b, counters_b = _make_recorder(
                live_b,
                _FakeDanmakuClient(),
                _FakeLiveMonitor(),
                out_dir,
                store_b.danmaku_archive_dir,
                title_filter_patterns='聊天',
            )
            tm_b = _FakeTaskManager(room_b, live_b, recorder_b)
            service_b = HistoryService(store_b, tm_b, enabled=True, sample_interval_sec=60.0)
            _wire_callbacks(recorder_b, store_b, service_b)
            service_b.start()
            try:
                st_b = store_b.load_all_room_skip_states()[room_b]
                recorder_b.restore_skip_state(
                    live_start_time=int(st_b['live_start_time']),
                    auto_resume_on_title_change=bool(st_b['auto_resume_on_title_change']),
                    skipped_title=str(st_b['skipped_title']),
                    delete_files=bool(st_b['delete_files']),
                )
                await recorder_b.start()
                self.assertTrue(recorder_b.skipping_current_live)
                self.assertFalse(recorder_b.recording)
                self.assertEqual(counters_b['stream_start'], 0)
                self.assertTrue(recorder_b._danmaku_only_active)
                updated = store_b.load_all_room_skip_states()
                self.assertIn(room_b, updated)
                self.assertEqual(updated[room_b]['skipped_title'], '深夜聊天室')
            finally:
                await recorder_b.stop()
                await service_b.stop()
                store_b.close()

    async def test_crash_recovery_preserves_pause_adjusted_duration_after_resume(self) -> None:
        """場景 7：跳過 3600 秒後恢復錄製 600 秒異常復原，再續錄 100 秒關播 → 最終時長約 700 秒"""
        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = os.path.join(tmpdir, 'out')
            os.makedirs(out_dir, exist_ok=True)
            db_path = os.path.join(tmpdir, 'history.db')
            room_id = 20009
            t0 = float(int(time.time()) - 5000)
            live_start = int(t0)

            seg1_path = os.path.join(out_dir, 'resume_seg1.m4s')
            seg2_path = os.path.join(out_dir, 'resume_seg2.m4s')
            with open(seg1_path, 'wb') as f:
                f.write(b'a' * 100000)
            with open(seg2_path, 'wb') as f:
                f.write(b'b' * 150000)

            room_info = _make_room_info(room_id=room_id, title='歌回', live_start_time=live_start)
            live = _FakeLive(room_info, _make_user_info())

            # --- 第一階段：跳過 3600 秒 → 恢復錄製 600 秒（心跳寫入 duration_sec=600） ---
            store1 = HistoryStore(db_path, flush_window_sec=0.05)
            tm1 = _FakeTaskManager(room_id, live, None, rec_total=100000)
            service1 = HistoryService(store1, tm1, enabled=True, sample_interval_sec=60.0)
            service1.start()
            try:
                with patch('blrec.history.service.time.time', return_value=t0):
                    orig_sid = service1.mark_session_danmaku_only(room_id)
                self.assertIsNotNone(orig_sid)

                with patch('blrec.history.service.time.time', return_value=t0 + 3600.0):
                    service1._on_event(
                        RecordingStartedEvent.from_data(
                            RecordingStartedEventData(room_info=room_info)
                        )
                    )
                    service1._on_event(
                        VideoFileCreatedEvent.from_data(
                            VideoFileCreatedEventData(room_id=room_id, path=seg1_path)
                        )
                    )
                    service1._on_event(
                        VideoFileCompletedEvent.from_data(
                            VideoFileCompletedEventData(room_id=room_id, path=seg1_path)
                        )
                    )
                service1._sample_once(now=t0 + 4200.0)
                store1.flush()
            finally:
                await service1.stop()
                store1.close()

            # --- 第二階段：異常復原後 30 秒再重啟續錄 100 秒關播 ---
            store2 = HistoryStore(db_path, flush_window_sec=0.05)
            recovered = store2.recover_interrupted_sessions()
            self.assertEqual(recovered, 1)

            after_recover = store2.list_sessions(room_id=room_id)['items'][0]
            self.assertAlmostEqual(float(after_recover['duration_sec']), 600.0, delta=1.0)

            tm2 = _FakeTaskManager(room_id, live, None, rec_total=150000)
            service2 = HistoryService(store2, tm2, enabled=True, sample_interval_sec=60.0)
            service2.start()
            try:
                with patch('blrec.history.service.time.time', return_value=t0 + 4230.0):
                    service2._on_event(
                        RecordingStartedEvent.from_data(
                            RecordingStartedEventData(room_info=room_info)
                        )
                    )
                    service2._on_event(
                        VideoFileCreatedEvent.from_data(
                            VideoFileCreatedEventData(room_id=room_id, path=seg2_path)
                        )
                    )
                    service2._on_event(
                        VideoFileCompletedEvent.from_data(
                            VideoFileCompletedEventData(room_id=room_id, path=seg2_path)
                        )
                    )
                with patch('blrec.history.service.time.time', return_value=t0 + 4330.0):
                    service2._on_event(
                        RecordingFinishedEvent.from_data(
                            RecordingFinishedEventData(room_info=room_info)
                        )
                    )

                service2.wait_danmaku_stats(timeout=5.0)
                store2.flush()

                sessions = store2.list_sessions(room_id=room_id)['items']
                self.assertEqual(len(sessions), 1)
                s = sessions[0]
                self.assertEqual(s['id'], orig_sid)
                self.assertEqual(s['status'], 'finished')
                self.assertTrue(s['was_resumed_from_skip'])
                self.assertAlmostEqual(float(s['duration_sec']), 700.0, delta=1.0)
            finally:
                await service2.stop()
                store2.close()

    async def test_reattach_skip_kept_files_preserves_previous_avg_rates(self) -> None:
        """場景 8：保留已錄檔並跳過跨重啟續接（無新速率取樣）並下播 → 保留第一階段平均速率不被洗成 0"""
        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = os.path.join(tmpdir, 'out')
            os.makedirs(out_dir, exist_ok=True)
            db_path = os.path.join(tmpdir, 'history.db')
            room_id = 20010
            t0 = float(int(time.time()) - 600)
            live_start = int(t0)

            seg1_path = os.path.join(out_dir, 'kept_seg1.m4s')
            with open(seg1_path, 'wb') as f:
                f.write(b'z' * 120000)

            room_info = _make_room_info(room_id=room_id, title='保留錄影檔', live_start_time=live_start)
            live1 = _FakeLive(room_info, _make_user_info())

            # --- 第一階段：正常錄影並寫入非零 avg_dl_rate / avg_rec_rate ---
            store1 = HistoryStore(db_path, flush_window_sec=0.05)
            tm1 = _FakeTaskManager(room_id, live1, None, rec_total=120000)
            service1 = HistoryService(store1, tm1, enabled=True, sample_interval_sec=60.0)
            service1.start()
            try:
                with patch('blrec.history.service.time.time', return_value=t0):
                    service1._on_event(
                        RecordingStartedEvent.from_data(
                            RecordingStartedEventData(room_info=room_info)
                        )
                    )
                    service1._on_event(
                        VideoFileCreatedEvent.from_data(
                            VideoFileCreatedEventData(room_id=room_id, path=seg1_path)
                        )
                    )
                    service1._on_event(
                        VideoFileCompletedEvent.from_data(
                            VideoFileCompletedEventData(room_id=room_id, path=seg1_path)
                        )
                    )
                service1._sample_once(now=t0 + 60.0)
                store1.flush()

                s1 = store1.list_sessions(room_id=room_id)['items'][0]
                orig_sid = s1['id']
                self.assertAlmostEqual(float(s1['avg_dl_rate']), 1024.0, places=2)
                self.assertAlmostEqual(float(s1['avg_rec_rate']), 1024.0, places=2)

                store1.save_room_skip_state(
                    room_id,
                    live_start_time=float(live_start),
                    auto_resume_on_title_change=True,
                    skipped_title='保留錄影檔',
                    delete_files=False,
                )
            finally:
                await service1.stop()
                store1.close()

            # --- 第二階段：以 skip_kept_files 續接（零速率取樣）並下播 ---
            store2 = HistoryStore(db_path, flush_window_sec=0.05)
            store2.recover_interrupted_sessions()
            live2 = _FakeLive(room_info, _make_user_info())
            dm_client2 = _FakeDanmakuClient()
            monitor2 = _FakeLiveMonitor()
            recorder2, counters2 = _make_recorder(
                live2, dm_client2, monitor2, out_dir, store2.danmaku_archive_dir
            )
            submitter2 = RecorderEventSubmitter(recorder2)
            tm2 = _FakeTaskManager(room_id, live2, recorder2, rec_total=0)
            service2 = HistoryService(store2, tm2, enabled=True, sample_interval_sec=60.0)
            _wire_callbacks(recorder2, store2, service2)
            service2.start()
            try:
                st = store2.load_all_room_skip_states()[room_id]
                recorder2.restore_skip_state(
                    live_start_time=int(st['live_start_time']),
                    auto_resume_on_title_change=bool(st['auto_resume_on_title_change']),
                    skipped_title=str(st['skipped_title']),
                    delete_files=bool(st['delete_files']),
                )
                await recorder2.start()
                self.assertEqual(counters2['stream_start'], 0)
                self.assertTrue(recorder2._danmaku_only_active)
                await asyncio.sleep(0.15)

                service2._sample_once(now=t0 + 120.0)
                store2.flush()
                s_mid = store2.list_sessions(room_id=room_id)['items'][0]
                self.assertAlmostEqual(float(s_mid['avg_dl_rate']), 1024.0, places=2)
                self.assertAlmostEqual(float(s_mid['avg_rec_rate']), 1024.0, places=2)

                live2.room_info = _make_room_info(
                    room_id=room_id,
                    title='保留錄影檔',
                    live_start_time=live_start,
                    live_status=LiveStatus.PREPARING,
                )
                with patch('blrec.core.recorder.asyncio.sleep', return_value=None):
                    await recorder2.on_live_ended(live2)  # type: ignore[arg-type]

                await asyncio.sleep(0.1)
                service2.wait_danmaku_stats(timeout=5.0)
                store2.flush()

                sessions = store2.list_sessions(room_id=room_id)['items']
                self.assertEqual(len(sessions), 1)
                s_end = sessions[0]
                self.assertEqual(s_end['id'], orig_sid)
                self.assertAlmostEqual(float(s_end['avg_dl_rate']), 1024.0, places=2)
                self.assertAlmostEqual(float(s_end['avg_rec_rate']), 1024.0, places=2)
            finally:
                await recorder2.stop()
                await service2.stop()
                store2.close()
                del submitter2


if __name__ == '__main__':
    unittest.main()
