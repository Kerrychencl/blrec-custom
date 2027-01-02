import asyncio
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from blrec.bili.models import LiveStatus, RoomInfo, UserInfo
from blrec.setting import Settings  # noqa: F401 - avoid core/postprocess circular import
from blrec.core.recorder import Recorder
from blrec.event.event_emitter import EventEmitter
from blrec.event.event_submitters import RecorderEventSubmitter
from blrec.history.danmaku_index import clear_danmaku_cache
from blrec.history.service import HistoryService
from blrec.history.store import HistoryStore


def _make_room_info(
    room_id: int = 10001,
    *,
    title: str = '測試直播間',
    live_start_time: int = 1700000000,
    live_status: LiveStatus = LiveStatus.LIVE,
) -> RoomInfo:
    return RoomInfo(
        uid=88001,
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


def _make_user_info(uid: int = 88001, name: str = '測試主播') -> UserInfo:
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
        self.stop_calls = 0

    async def start(self) -> None:
        pass

    async def stop(self) -> None:
        self.stop_calls += 1

    async def push(self, danmu: Dict[str, Any]) -> None:
        await self._emit('danmaku_received', danmu)


class _FakeLiveMonitor(EventEmitter):
    pass


class _FakeTaskManager:
    def __init__(self, room_id: int, live: _FakeLive, recorder: Recorder) -> None:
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
        self._live = live
        self._recorder = recorder

    def get_task_data(self, room_id: int) -> Any:
        return SimpleNamespace(
            user_info=self._live.user_info,
            room_info=self._live.room_info,
            task_status=SimpleNamespace(
                running_status='recording' if self._recorder.recording else 'waiting',
                real_quality_number=10000,
                is_transcoded=False,
                real_stream_format='fmp4',
                rec_total=0,
                danmu_total=self._recorder.danmu_total,
            ),
        )

    def get_all_task_data(self) -> List[Any]:
        return [self.get_task_data(self._live.room_id)]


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
    uid: int, uname: str, gift_name: str, count: int, price: int, ts_sec: int, coin_type: str = 'gold'
) -> Dict[str, Any]:
    return {
        'cmd': 'SEND_GIFT',
        'data': {
            'giftName': gift_name,
            'num': count,
            'coin_type': coin_type,
            'price': price,
            'uid': uid,
            'uname': uname,
            'timestamp': ts_sec,
        },
    }


def _sc_packet(uid: int, uname: str, price_yuan: int, message: str, ts_sec: int) -> Dict[str, Any]:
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


def _guard_packet(uid: int, uname: str, price_gold: int, ts_sec: int) -> Dict[str, Any]:
    return {
        'cmd': 'GUARD_BUY',
        'data': {
            'gift_name': '舰长',
            'num': 1,
            'price': price_gold,
            'uid': uid,
            'username': uname,
            'guard_level': 3,
            'start_time': ts_sec,
        },
    }


class TestSkipLiveDanmakuOnly(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        clear_danmaku_cache()

    async def _build_pipeline(
        self,
        tmpdir: str,
        *,
        room_id: int = 10001,
        live_start_time: int = 1700000000,
    ) -> Dict[str, Any]:
        out_dir = os.path.join(tmpdir, 'out')
        os.makedirs(out_dir, exist_ok=True)
        db_path = os.path.join(tmpdir, 'history.db')
        store = HistoryStore(db_path, flush_window_sec=0.05)

        live = _FakeLive(
            _make_room_info(room_id=room_id, live_start_time=live_start_time),
            _make_user_info(uid=88001, name='測試主播'),
        )
        danmaku_client = _FakeDanmakuClient()
        live_monitor = _FakeLiveMonitor()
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
            danmaku_archive_dir=store.danmaku_archive_dir,
        )
        # Mark recorder as running (not stopped) and stub stream_recorder start/stop
        recorder._stopped = False

        async def _noop_async() -> None:
            return None

        recorder._stream_recorder.start = _noop_async  # type: ignore[method-assign]
        recorder._stream_recorder.stop = _noop_async  # type: ignore[method-assign]

        submitter = RecorderEventSubmitter(recorder)
        task_manager = _FakeTaskManager(room_id, live, recorder)
        service = HistoryService(store, task_manager, enabled=True, sample_interval_sec=60.0)
        service.start()

        return {
            'out_dir': out_dir,
            'store': store,
            'service': service,
            'live': live,
            'danmaku_client': danmaku_client,
            'live_monitor': live_monitor,
            'recorder': recorder,
            'submitter': submitter,
            'task_manager': task_manager,
        }

    async def test_case1_skip_at_live_start_archives_internal_danmaku_only(self) -> None:
        """案例 1：剛開播即按本場不錄 → 關播"""
        with tempfile.TemporaryDirectory() as tmpdir:
            env = await self._build_pipeline(tmpdir, room_id=10001, live_start_time=1700001000)
            store: HistoryStore = env['store']
            service: HistoryService = env['service']
            recorder: Recorder = env['recorder']
            danmaku_client: _FakeDanmakuClient = env['danmaku_client']
            live: _FakeLive = env['live']
            out_dir: str = env['out_dir']
            try:
                # Live just started, recorder is NOT recording yet -> user clicks skip_current_live
                res = await recorder.skip_current_live(delete_files=True)
                self.assertTrue(res['skipping_current_live'])
                self.assertTrue(res['internal_danmaku_active'])
                self.assertEqual(len(res['internal_danmaku_files']), 1)

                sid = service.mark_session_danmaku_only(
                    10001,
                    deleted_video_paths=res['video_files'],
                    internal_danmaku_files=res['internal_danmaku_files'],
                )
                self.assertIsNotNone(sid)
                assert sid is not None

                # Backdate started_at slightly so duration_sec > 0 deterministically
                with service._state_lock:
                    service._active_sessions[10001].started_at -= 12.5

                # Push danmu, SC, gift, guard while in danmaku_only mode
                now = int(time.time())
                await danmaku_client.push(_danmu_packet(101, '觀眾甲', '早安主播', now))
                await danmaku_client.push(_danmu_packet(102, '觀眾乙', '今天好開心', now + 1))
                await danmaku_client.push(_sc_packet(101, '觀眾甲', 30, '支持一下', now + 2))
                await danmaku_client.push(_gift_packet(103, '觀眾丙', '小花花', 2, 1000, now + 3))
                await danmaku_client.push(_guard_packet(104, '艦長丁', 198000, now + 4))
                await asyncio.sleep(0.15)

                # End live (skip 3s wait)
                async def _fast_sleep(_sec: float) -> None:
                    return None

                with patch('blrec.core.recorder.asyncio.sleep', side_effect=_fast_sleep):
                    await recorder.on_live_ended(live)  # type: ignore[arg-type]

                service.wait_danmaku_stats(timeout=5.0)
                store.flush(timeout=5.0)

                # 1) out_dir has NO files at all
                out_files = [p for p in Path(out_dir).rglob('*') if p.is_file()]
                self.assertEqual(out_files, [])

                # 2) danmaku_archive/<room_id>/session_<sid>_*.xml.gz exists & tmp_*.xml removed
                room_archive = Path(store.danmaku_archive_dir) / '10001'
                gz_files = sorted(room_archive.glob(f'session_{sid}_*.xml.gz'))
                tmp_xmls = list(room_archive.glob('tmp_*.xml'))
                self.assertEqual(len(gz_files), 1)
                self.assertEqual(tmp_xmls, [])

                # 3) DB session status == 'danmaku_only', total_size == 0, duration_sec > 0, stats accurate
                detail = store.get_session_detail(sid)
                self.assertIsNotNone(detail)
                assert detail is not None
                self.assertEqual(detail['status'], 'danmaku_only')
                self.assertEqual(detail['total_size'], 0)
                self.assertGreater(detail['duration_sec'], 0.0)
                self.assertEqual(detail['danmu_count'], 2)
                self.assertEqual(detail['sc_count'], 1)
                self.assertEqual(detail['gift_count'], 1)
                self.assertEqual(detail['guard_count'], 1)
                self.assertEqual(detail['interacting_users'], 4)
                # Revenue: SC 30 + gift (2 * 1000 / 1000 = 2.0) + guard (198000 / 1000 = 198.0) = 230.0
                self.assertAlmostEqual(detail['total_revenue_yuan'], 230.0, places=2)

                # 4) search_streamer_audience works on archived danmaku_only session
                audience = store.search_streamer_audience(10001, query='觀眾甲')
                self.assertEqual(audience['matched_session_count'], 1)
                self.assertGreaterEqual(audience['total_messages'], 2)
                self.assertEqual(audience['matched_users'][0]['user'], '觀眾甲')
            finally:
                await service.stop()

    async def test_case2_skip_mid_recording_preserves_pre_and_post_segments_without_duplication(self) -> None:
        """案例 2：錄一段後按本場不錄 → 關播"""
        with tempfile.TemporaryDirectory() as tmpdir:
            env = await self._build_pipeline(tmpdir, room_id=10002, live_start_time=1700002000)
            store: HistoryStore = env['store']
            service: HistoryService = env['service']
            recorder: Recorder = env['recorder']
            danmaku_client: _FakeDanmakuClient = env['danmaku_client']
            live: _FakeLive = env['live']
            out_dir: str = env['out_dir']
            try:
                # Start normal recording
                await recorder._start_recording()
                self.assertTrue(recorder.recording)
                self.assertFalse(recorder._danmaku_receiver.stopped)

                # Create an external video, danmaku XML, and cover file in out_dir
                room_out = os.path.join(out_dir, '10002')
                os.makedirs(room_out, exist_ok=True)
                stem = os.path.join(room_out, 'seg1')
                video_path = f'{stem}.m4s'
                ext_xml_path = f'{stem}.xml'
                cover_path = f'{stem}.jpg'
                Path(video_path).write_bytes(b'fake-video-bytes-12345')
                Path(cover_path).write_bytes(b'fake-cover')

                recorder._stream_recorder._impl._files.append(video_path)
                recorder._session_cover_files.append(cover_path)
                await recorder.on_video_file_created(video_path, int(time.time()))
                await recorder._danmaku_dumper.on_video_file_created(video_path, int(time.time()))
                await asyncio.sleep(0.05)

                # Push segment 1 (pre-skip) danmu + gift
                now = int(time.time())
                await danmaku_client.push(_danmu_packet(201, '老粉一號', '前段彈幕', now))
                await danmaku_client.push(_gift_packet(202, '老粉二號', '辣條金', 1, 5000, now + 1))
                await asyncio.sleep(0.15)
                self.assertTrue(os.path.isfile(ext_xml_path))

                # Click skip_current_live mid-recording
                res = await recorder.skip_current_live(delete_files=True)
                self.assertFalse(recorder.recording)
                self.assertTrue(res['internal_danmaku_active'])
                # Should have 2 internal segments: copied pre-skip seg0 + active seg1
                self.assertEqual(len(res['internal_danmaku_files']), 2)
                # DanmakuClient and DanmakuReceiver were NOT stopped
                self.assertEqual(danmaku_client.stop_calls, 0)
                self.assertFalse(recorder._danmaku_receiver.stopped)

                # All external artifacts deleted
                self.assertFalse(os.path.exists(video_path))
                self.assertFalse(os.path.exists(ext_xml_path))
                self.assertFalse(os.path.exists(cover_path))

                sid = service.mark_session_danmaku_only(
                    10002,
                    deleted_video_paths=res['video_files'],
                    internal_danmaku_files=res['internal_danmaku_files'],
                )
                self.assertIsNotNone(sid)
                assert sid is not None
                with service._state_lock:
                    service._active_sessions[10002].started_at -= 20.0

                # Push segment 2 (post-skip) danmu (overlapping user 201) + SC
                await danmaku_client.push(_danmu_packet(201, '老粉一號', '後段彈幕', now + 5))
                await danmaku_client.push(_sc_packet(203, '新粉三號', 50, '後段SC', now + 6))
                await asyncio.sleep(0.15)

                async def _fast_sleep(_sec: float) -> None:
                    return None

                with patch('blrec.core.recorder.asyncio.sleep', side_effect=_fast_sleep):
                    await recorder.on_live_ended(live)  # type: ignore[arg-type]

                service.wait_danmaku_stats(timeout=5.0)
                store.flush(timeout=5.0)

                # out_dir completely empty
                out_files = [p for p in Path(out_dir).rglob('*') if p.is_file()]
                self.assertEqual(out_files, [])

                # Both segments archived to .xml.gz and temp .xml deleted
                room_archive = Path(store.danmaku_archive_dir) / '10002'
                gz_files = sorted(room_archive.glob(f'session_{sid}_*.xml.gz'))
                self.assertEqual(len(gz_files), 2)
                self.assertEqual(list(room_archive.glob('tmp_*.xml')), [])

                detail = store.get_session_detail(sid)
                self.assertIsNotNone(detail)
                assert detail is not None
                self.assertEqual(detail['status'], 'danmaku_only')
                self.assertEqual(detail['total_size'], 0)
                self.assertEqual(detail['files'], [])
                self.assertEqual(detail['danmu_count'], 2)
                self.assertEqual(detail['gift_count'], 1)
                self.assertEqual(detail['sc_count'], 1)
                # Unique interacting users: 201, 202, 203 => 3 (no double-count of 201)
                self.assertEqual(detail['interacting_users'], 3)
                # Revenue: gift 5.0 + SC 50.0 = 55.0
                self.assertAlmostEqual(detail['total_revenue_yuan'], 55.0, places=2)
            finally:
                await service.stop()

    async def test_case3_resume_recording_mid_skip_merges_into_single_finished_session(self) -> None:
        """案例 3：本場不錄中途按恢復錄製 → 關播"""
        with tempfile.TemporaryDirectory() as tmpdir:
            env = await self._build_pipeline(tmpdir, room_id=10003, live_start_time=1700003000)
            store: HistoryStore = env['store']
            service: HistoryService = env['service']
            recorder: Recorder = env['recorder']
            danmaku_client: _FakeDanmakuClient = env['danmaku_client']
            out_dir: str = env['out_dir']
            try:
                # Track DanmakuReceiver.stop calls to verify zero interruption during skip -> resume
                receiver_stop_calls = 0
                orig_receiver_stop = recorder._danmaku_receiver._do_stop

                def _tracked_receiver_stop() -> None:
                    nonlocal receiver_stop_calls
                    receiver_stop_calls += 1
                    orig_receiver_stop()

                recorder._danmaku_receiver._do_stop = _tracked_receiver_stop  # type: ignore[method-assign]

                # Skip at live start
                skip_res = await recorder.skip_current_live(delete_files=True)
                sid = service.mark_session_danmaku_only(
                    10003,
                    deleted_video_paths=skip_res['video_files'],
                    internal_danmaku_files=skip_res['internal_danmaku_files'],
                )
                self.assertIsNotNone(sid)
                assert sid is not None
                with service._state_lock:
                    service._active_sessions[10003].started_at -= 30.0

                # Push danmu & SC during skipped period
                now = int(time.time())
                await danmaku_client.push(_danmu_packet(301, '跳過觀眾', '跳過期間彈幕', now))
                await danmaku_client.push(_sc_packet(302, '跳過土豪', 30, '跳過期間SC', now + 1))
                await asyncio.sleep(0.15)

                # Resume recording mid-live
                resumed_sid = service.resume_skipped_session(10003)
                self.assertEqual(resumed_sid, sid)
                cancel_res = await recorder.cancel_skip_current_live()
                self.assertTrue(cancel_res['resumed_recording'])
                self.assertTrue(recorder.recording)
                self.assertFalse(recorder.danmaku_only_active)

                # DanmakuClient and DanmakuReceiver were NEVER stopped during skip -> resume
                self.assertEqual(danmaku_client.stop_calls, 0)
                self.assertEqual(receiver_stop_calls, 0)
                self.assertFalse(recorder._danmaku_receiver.stopped)

                # Simulate resumed external video + danmaku file
                room_out = os.path.join(out_dir, '10003')
                os.makedirs(room_out, exist_ok=True)
                video_path = os.path.join(room_out, 'resumed.m4s')
                ext_xml_path = os.path.join(room_out, 'resumed.xml')
                Path(video_path).write_bytes(b'resumed-video-payload-bytes')

                recorder._stream_recorder._impl._files.append(video_path)
                await recorder.on_video_file_created(video_path, int(time.time()))
                await recorder._danmaku_dumper.on_video_file_created(video_path, int(time.time()))
                await asyncio.sleep(0.05)

                # Push post-resume danmu + gift
                await danmaku_client.push(_danmu_packet(303, '恢復觀眾', '恢復後彈幕', now + 10))
                await danmaku_client.push(_gift_packet(301, '跳過觀眾', '大禮物', 1, 10000, now + 11))
                await asyncio.sleep(0.15)

                await recorder.on_video_file_completed(video_path)
                await recorder._danmaku_dumper.on_video_file_completed(video_path)

                # Finish recording
                await recorder._stop_recording()
                service.wait_danmaku_stats(timeout=5.0)
                store.flush(timeout=5.0)

                # Verify ONLY ONE session exists in DB with the SAME session_id and status == 'finished'
                listed = store.list_sessions(room_id=10003)
                self.assertEqual(listed['total'], 1)
                self.assertEqual(listed['items'][0]['id'], sid)
                self.assertEqual(listed['items'][0]['status'], 'finished')

                detail = store.get_session_detail(sid)
                self.assertIsNotNone(detail)
                assert detail is not None
                self.assertEqual(detail['status'], 'finished')
                self.assertGreater(detail['total_size'], 0)
                # Combined stats: 2 danmu (301, 303), 1 SC (302, 30 yuan), 1 gift (301, 10 yuan) => 3 unique users, 40 yuan
                self.assertEqual(detail['danmu_count'], 2)
                self.assertEqual(detail['sc_count'], 1)
                self.assertEqual(detail['gift_count'], 1)
                self.assertEqual(detail['interacting_users'], 3)
                self.assertAlmostEqual(detail['total_revenue_yuan'], 40.0, places=2)

                # Internal tmp_*.xml removed, external resumed.xml preserved, and both segments archived
                room_archive = Path(store.danmaku_archive_dir) / '10003'
                self.assertEqual(list(room_archive.glob('tmp_*.xml')), [])
                self.assertEqual(len(list(room_archive.glob(f'session_{sid}_*.xml.gz'))), 2)
                self.assertTrue(os.path.isfile(ext_xml_path))
            finally:
                await service.stop()

    def test_case4_global_and_streamer_history_kpi_caliber(self) -> None:
        """案例 4：全站與主播歷史 KPI 口徑驗證"""
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, 'history.db')
            store = HistoryStore(db_path, flush_window_sec=0.05)
            try:
                now = time.time()
                # Session 1: finished
                s1 = store.start_session(
                    room_id=20001, user_name='主播A', title='場次1', started_at=now - 7200
                )
                store.finish_session(
                    s1, status='finished', ended_at=now - 3600, duration_sec=3600.0, total_size=1_000_000
                )
                store.update_session_danmaku_stats(
                    s1,
                    interacting_users=10,
                    danmu_count=100,
                    sc_count=1,
                    gift_count=2,
                    guard_count=0,
                    total_revenue_yuan=50.0,
                    gift_revenue_yuan=20.0,
                    sc_revenue_yuan=30.0,
                    guard_revenue_yuan=0.0,
                )

                # Session 2: finished
                s2 = store.start_session(
                    room_id=20001, user_name='主播A', title='場次2', started_at=now - 3500
                )
                store.finish_session(
                    s2, status='finished', ended_at=now - 1700, duration_sec=1800.0, total_size=2_000_000
                )
                store.update_session_danmaku_stats(
                    s2,
                    interacting_users=20,
                    danmu_count=200,
                    sc_count=0,
                    gift_count=5,
                    guard_count=1,
                    total_revenue_yuan=250.0,
                    gift_revenue_yuan=52.0,
                    sc_revenue_yuan=0.0,
                    guard_revenue_yuan=198.0,
                )

                # Session 3: danmaku_only (excluded from session count, duration, bytes; INCLUDED in revenue, danmu, total)
                s3 = store.start_session(
                    room_id=20001, user_name='主播A', title='本場不錄場次', started_at=now - 1600
                )
                store.finish_session(
                    s3, status='danmaku_only', ended_at=now - 100, duration_sec=1500.0, total_size=0
                )
                store.update_session_danmaku_stats(
                    s3,
                    interacting_users=30,
                    danmu_count=300,
                    sc_count=2,
                    gift_count=3,
                    guard_count=0,
                    total_revenue_yuan=100.0,
                    gift_revenue_yuan=40.0,
                    sc_revenue_yuan=60.0,
                    guard_revenue_yuan=0.0,
                )
                store.flush(timeout=5.0)

                # 1) Global list_sessions
                global_res = store.list_sessions(room_id=20001)
                self.assertEqual(global_res['total'], 3)
                gsum = global_res['summary']
                self.assertEqual(gsum['total_sessions'], 2)
                self.assertEqual(gsum['danmaku_only_count'], 1)
                self.assertEqual(gsum['finished_count'], 2)
                self.assertEqual(gsum['total_bytes'], 3_000_000)
                self.assertAlmostEqual(gsum['total_revenue_yuan'], 400.0, places=2)
                self.assertAlmostEqual(gsum['gift_revenue_yuan'], 112.0, places=2)
                self.assertAlmostEqual(gsum['sc_revenue_yuan'], 90.0, places=2)
                self.assertAlmostEqual(gsum['guard_revenue_yuan'], 198.0, places=2)
                self.assertEqual(gsum['revenue_session_count'], 3)

                # 2) Streamer get_streamer_history
                streamer_res = store.get_streamer_history(20001, include_danmaku_stats=False)
                self.assertEqual(streamer_res['total'], 3)
                self.assertEqual(len(streamer_res['sessions']), 3)
                ssum = streamer_res['summary']
                self.assertEqual(ssum['total_sessions'], 2)
                self.assertEqual(ssum['danmaku_only_count'], 1)
                self.assertAlmostEqual(ssum['total_duration_sec'], 5400.0, places=2)
                self.assertEqual(ssum['total_bytes'], 3_000_000)
                self.assertEqual(ssum['total_danmu'], 600)
                self.assertAlmostEqual(ssum['total_revenue_yuan'], 400.0, places=2)
                self.assertAlmostEqual(ssum['gift_revenue_yuan'], 112.0, places=2)
                self.assertAlmostEqual(ssum['sc_revenue_yuan'], 90.0, places=2)
                self.assertAlmostEqual(ssum['guard_revenue_yuan'], 198.0, places=2)
                self.assertEqual(ssum['revenue_session_count'], 3)
                self.assertEqual(ssum['avg_interacting_users'], 20)
            finally:
                store.close()

    async def test_case5_skip_keep_files_preserves_video_and_archives_both_segments(self) -> None:
        """案例 5：保留前段影片＋背景續收後半段內部彈幕 → 關播"""
        with tempfile.TemporaryDirectory() as tmpdir:
            env = await self._build_pipeline(tmpdir, room_id=10005, live_start_time=1700005000)
            store: HistoryStore = env['store']
            service: HistoryService = env['service']
            recorder: Recorder = env['recorder']
            danmaku_client: _FakeDanmakuClient = env['danmaku_client']
            live: _FakeLive = env['live']
            out_dir: str = env['out_dir']
            try:
                completed_video_events: List[str] = []

                class _VideoCompletedListener:
                    async def on_video_file_completed(self, _rec: Any, path: str) -> None:
                        completed_video_events.append(path)

                listener = _VideoCompletedListener()
                recorder.add_listener(listener)  # type: ignore[arg-type]

                await recorder._start_recording()
                self.assertTrue(recorder.recording)

                room_out = os.path.join(out_dir, '10005')
                os.makedirs(room_out, exist_ok=True)
                stem = os.path.join(room_out, 'seg1')
                video_path = f'{stem}.m4s'
                ext_xml_path = f'{stem}.xml'
                cover_path = f'{stem}.jpg'
                video_payload = b'keep-seg1-video-bytes-0123456789'
                Path(video_path).write_bytes(video_payload)
                Path(cover_path).write_bytes(b'keep-seg1-cover')

                recorder._stream_recorder._impl._files.append(video_path)
                recorder._session_cover_files.append(cover_path)
                await recorder.on_video_file_created(video_path, int(time.time()))
                await recorder._danmaku_dumper.on_video_file_created(video_path, int(time.time()))
                await asyncio.sleep(0.05)

                # Simulate StreamRecorder.stop() emitting video_file_completed for seg1
                async def _stop_with_complete() -> None:
                    await recorder.on_video_file_completed(video_path)

                recorder._stream_recorder.stop = _stop_with_complete  # type: ignore[method-assign]

                now = int(time.time())
                await danmaku_client.push(_danmu_packet(501, '前段觀眾', '前段彈幕', now))
                await danmaku_client.push(_gift_packet(502, '前段送禮', '小心心金', 2, 2000, now + 1))
                await asyncio.sleep(0.15)
                self.assertTrue(os.path.isfile(ext_xml_path))

                # Skip current live with delete_files=False (keep recorded files)
                res = await recorder.skip_current_live(delete_files=False)
                self.assertFalse(recorder.recording)
                self.assertFalse(res['delete_files'])
                self.assertEqual(res['deleted_files'], [])
                self.assertTrue(res['internal_danmaku_active'])
                self.assertEqual(len(res['internal_danmaku_files']), 1)

                # 1) video_file_completed was emitted (not suppressed)
                self.assertIn(video_path, completed_video_events)

                # 2) External video / xml / cover are ALL preserved on disk
                self.assertTrue(os.path.isfile(video_path))
                self.assertTrue(os.path.isfile(ext_xml_path))
                self.assertTrue(os.path.isfile(cover_path))
                self.assertEqual(danmaku_client.stop_calls, 0)
                self.assertFalse(recorder._danmaku_receiver.stopped)

                service.mark_session_skipped_keep_files(
                    10005,
                    internal_danmaku_files=res['internal_danmaku_files'],
                )
                with service._state_lock:
                    state = service._active_sessions[10005]
                    sid = state.session_id
                    # 50s total elapsed, 30s paused => ~20s actual recorded duration
                    state.started_at -= 50.0
                    assert state.video_paused_at is not None
                    state.video_paused_at -= 30.0

                # 3) Post-skip danmu / SC / gift continue into internal temp XML
                await danmaku_client.push(_danmu_packet(501, '前段觀眾', '後段續收彈幕', now + 5))
                await danmaku_client.push(_sc_packet(503, '後段土豪', 30, '後段SC', now + 6))
                await danmaku_client.push(_gift_packet(504, '後段禮物', '棒棒糖', 1, 5000, now + 7))
                await asyncio.sleep(0.15)

                # 4) Live ends
                async def _fast_sleep(_sec: float) -> None:
                    return None

                with patch('blrec.core.recorder.asyncio.sleep', side_effect=_fast_sleep):
                    await recorder.on_live_ended(live)  # type: ignore[arg-type]

                service.wait_danmaku_stats(timeout=5.0)
                store.flush(timeout=5.0)

                detail = store.get_session_detail(sid)
                self.assertIsNotNone(detail)
                assert detail is not None
                self.assertEqual(detail['status'], 'cancelled')
                self.assertEqual(detail['total_size'], len(video_payload))
                self.assertGreaterEqual(detail['duration_sec'], 15.0)
                self.assertLessEqual(detail['duration_sec'], 28.0)
                self.assertEqual(len(detail['files']), 1)

                # Combined stats without duplication:
                # 2 danmu (501 x2), 1 SC (503, 30 yuan), 2 gifts (502: 4 yuan, 504: 5 yuan)
                # Unique users: 501, 502, 503, 504 => 4; Revenue: 30 + 4 + 5 = 39.0
                self.assertEqual(detail['danmu_count'], 2)
                self.assertEqual(detail['sc_count'], 1)
                self.assertEqual(detail['gift_count'], 2)
                self.assertEqual(detail['interacting_users'], 4)
                self.assertAlmostEqual(detail['total_revenue_yuan'], 39.0, places=2)

                # .xml.gz archived for both segments, internal tmp_*.xml cleaned, external files intact
                room_archive = Path(store.danmaku_archive_dir) / '10005'
                self.assertEqual(len(list(room_archive.glob(f'session_{sid}_*.xml.gz'))), 2)
                self.assertEqual(list(room_archive.glob('tmp_*.xml')), [])
                self.assertTrue(os.path.isfile(video_path))
                self.assertTrue(os.path.isfile(ext_xml_path))
                self.assertTrue(os.path.isfile(cover_path))
            finally:
                await service.stop()

    async def test_case6_skip_keep_files_then_resume_merges_into_single_finished_session(self) -> None:
        """案例 6：保留前段影片 → 中途點恢復錄製 → 關播"""
        with tempfile.TemporaryDirectory() as tmpdir:
            env = await self._build_pipeline(tmpdir, room_id=10006, live_start_time=1700006000)
            store: HistoryStore = env['store']
            service: HistoryService = env['service']
            recorder: Recorder = env['recorder']
            danmaku_client: _FakeDanmakuClient = env['danmaku_client']
            out_dir: str = env['out_dir']
            try:
                receiver_stop_calls = 0
                orig_receiver_stop = recorder._danmaku_receiver._do_stop

                def _tracked_receiver_stop() -> None:
                    nonlocal receiver_stop_calls
                    receiver_stop_calls += 1
                    orig_receiver_stop()

                recorder._danmaku_receiver._do_stop = _tracked_receiver_stop  # type: ignore[method-assign]

                # Segment 1: normal recording
                await recorder._start_recording()
                room_out = os.path.join(out_dir, '10006')
                os.makedirs(room_out, exist_ok=True)
                seg1_video = os.path.join(room_out, 'seg1.m4s')
                seg1_xml = os.path.join(room_out, 'seg1.xml')
                seg1_bytes = b'seg1-video-payload-11111'
                Path(seg1_video).write_bytes(seg1_bytes)

                recorder._stream_recorder._impl._files.append(seg1_video)
                await recorder.on_video_file_created(seg1_video, int(time.time()))
                await recorder._danmaku_dumper.on_video_file_created(seg1_video, int(time.time()))
                await asyncio.sleep(0.05)

                async def _stop_seg1() -> None:
                    await recorder.on_video_file_completed(seg1_video)

                recorder._stream_recorder.stop = _stop_seg1  # type: ignore[method-assign]

                now = int(time.time())
                await danmaku_client.push(_danmu_packet(601, '一號觀眾', '第一段彈幕', now))
                await danmaku_client.push(_gift_packet(602, '二號觀眾', '小花', 1, 3000, now + 1))
                await asyncio.sleep(0.15)

                # Skip with delete_files=False
                skip_res = await recorder.skip_current_live(delete_files=False)
                self.assertTrue(skip_res['internal_danmaku_active'])
                service.mark_session_skipped_keep_files(
                    10006,
                    internal_danmaku_files=skip_res['internal_danmaku_files'],
                )
                with service._state_lock:
                    state = service._active_sessions[10006]
                    sid = state.session_id
                    # 60s elapsed, 25s paused => ~35s actual recorded duration
                    state.started_at -= 60.0
                    assert state.video_paused_at is not None
                    state.video_paused_at -= 25.0

                # Pause period: internal danmaku
                await danmaku_client.push(_danmu_packet(603, '三號觀眾', '暫停期彈幕', now + 5))
                await danmaku_client.push(_sc_packet(601, '一號觀眾', 30, '暫停期SC', now + 6))
                await asyncio.sleep(0.15)

                # Resume recording mid-live
                async def _noop_async() -> None:
                    return None

                recorder._stream_recorder.stop = _noop_async  # type: ignore[method-assign]

                resumed_sid = service.resume_skipped_session(10006)
                self.assertEqual(resumed_sid, sid)
                cancel_res = await recorder.cancel_skip_current_live()
                self.assertTrue(cancel_res['resumed_recording'])
                self.assertTrue(recorder.recording)
                self.assertFalse(recorder.danmaku_only_active)

                # 1) DanmakuClient and DanmakuReceiver NEVER disconnected during skip -> resume
                self.assertEqual(danmaku_client.stop_calls, 0)
                self.assertEqual(receiver_stop_calls, 0)
                self.assertFalse(recorder._danmaku_receiver.stopped)

                # Segment 2: resumed recording
                seg2_video = os.path.join(room_out, 'seg2.m4s')
                seg2_xml = os.path.join(room_out, 'seg2.xml')
                seg2_bytes = b'seg2-video-payload-2222222222'
                Path(seg2_video).write_bytes(seg2_bytes)

                recorder._stream_recorder._impl._files.append(seg2_video)
                await recorder.on_video_file_created(seg2_video, int(time.time()))
                await recorder._danmaku_dumper.on_video_file_created(seg2_video, int(time.time()))
                await asyncio.sleep(0.05)

                await danmaku_client.push(_danmu_packet(604, '四號觀眾', '恢復後彈幕', now + 10))
                await danmaku_client.push(_guard_packet(602, '二號觀眾', 198000, now + 11))
                await asyncio.sleep(0.15)

                await recorder.on_video_file_completed(seg2_video)
                await recorder._danmaku_dumper.on_video_file_completed(seg2_video)

                # Finish recording normally
                await recorder._stop_recording()
                service.wait_danmaku_stats(timeout=5.0)
                store.flush(timeout=5.0)

                # 2) Same session_id, status == 'finished', both video segments included
                listed = store.list_sessions(room_id=10006)
                self.assertEqual(listed['total'], 1)
                self.assertEqual(listed['items'][0]['id'], sid)
                self.assertEqual(listed['items'][0]['status'], 'finished')

                detail = store.get_session_detail(sid)
                self.assertIsNotNone(detail)
                assert detail is not None
                self.assertEqual(detail['status'], 'finished')
                self.assertEqual(len(detail['files']), 2)
                self.assertEqual(detail['total_size'], len(seg1_bytes) + len(seg2_bytes))
                self.assertGreaterEqual(detail['duration_sec'], 25.0)
                self.assertLessEqual(detail['duration_sec'], 45.0)

                # 3) All 3 segments (ext1 + internal + ext2) counted accurately without duplication:
                # 3 danmu (601, 603, 604), 1 gift (602, 3 yuan), 1 SC (601, 30 yuan), 1 guard (602, 198 yuan)
                # Unique users: 601, 602, 603, 604 => 4; Revenue: 3 + 30 + 198 = 231.0
                self.assertEqual(detail['danmu_count'], 3)
                self.assertEqual(detail['gift_count'], 1)
                self.assertEqual(detail['sc_count'], 1)
                self.assertEqual(detail['guard_count'], 1)
                self.assertEqual(detail['interacting_users'], 4)
                self.assertAlmostEqual(detail['total_revenue_yuan'], 231.0, places=2)

                # Both external XMLs preserved, internal tmp_*.xml deleted, 3 .xml.gz archived
                room_archive = Path(store.danmaku_archive_dir) / '10006'
                self.assertEqual(len(list(room_archive.glob(f'session_{sid}_*.xml.gz'))), 3)
                self.assertEqual(list(room_archive.glob('tmp_*.xml')), [])
                self.assertTrue(os.path.isfile(seg1_xml))
                self.assertTrue(os.path.isfile(seg2_xml))
            finally:
                await service.stop()

    async def test_regression1_stream_reset_new_live_title_filtered_finishes_danmaku_only(self) -> None:
        """回歸 1：on_live_stream_reset 偵測新開播且標題命中過濾時，上一場 danmaku_only 仍正確收尾"""
        with tempfile.TemporaryDirectory() as tmpdir:
            env = await self._build_pipeline(tmpdir, room_id=10007, live_start_time=1700007000)
            service: HistoryService = env['service']
            recorder: Recorder = env['recorder']
            live: _FakeLive = env['live']
            try:
                finished_events: List[List[str]] = []

                class _FinishedListener:
                    async def on_danmaku_only_session_finished(
                        self, _rec: Any, internal_files: List[str]
                    ) -> None:
                        finished_events.append(list(internal_files))

                recorder.add_listener(_FinishedListener())  # type: ignore[arg-type]

                await recorder.skip_current_live(delete_files=True)
                self.assertTrue(recorder.danmaku_only_active)

                # Simulate new live_start_time with a title matching title_filter_patterns
                recorder.title_filter_patterns = '雜談'
                live.room_info = _make_room_info(
                    room_id=10007,
                    title='深夜雜談回',
                    live_start_time=1700009999,
                    live_status=LiveStatus.LIVE,
                )

                await recorder.on_live_stream_reset(live)  # type: ignore[arg-type]

                self.assertFalse(recorder.danmaku_only_active)
                self.assertEqual(len(finished_events), 1)
                self.assertFalse(recorder.recording)
                self.assertTrue(recorder._title_filtered)
            finally:
                await service.stop()

    async def test_regression2_partial_archive_failure_preserves_internal_tmp_xml(self) -> None:
        """回歸 2：外部＋內部共 2 份非空 XML 若僅成功壓縮 1 份，內部暫存 XML 不得被誤刪"""
        with tempfile.TemporaryDirectory() as tmpdir:
            env = await self._build_pipeline(tmpdir, room_id=10008, live_start_time=1700008000)
            store: HistoryStore = env['store']
            service: HistoryService = env['service']
            out_dir: str = env['out_dir']
            try:
                sid = store.start_session(
                    room_id=10008, user_name='測試主播', title='壓縮失敗測試', started_at=time.time() - 60
                )
                room_out = os.path.join(out_dir, '10008')
                os.makedirs(room_out, exist_ok=True)
                video_path = os.path.join(room_out, 'seg1.m4s')
                ext_xml = os.path.join(room_out, 'seg1.xml')
                Path(video_path).write_bytes(b'video-bytes')
                Path(ext_xml).write_text('<i><d p="0,1,25,16777215,0,0,0,0">ext</d></i>', encoding='utf-8')

                room_archive = os.path.join(store.danmaku_archive_dir, '10008')
                os.makedirs(room_archive, exist_ok=True)
                tmp_xml = os.path.join(room_archive, 'tmp_partial_seg0.xml')
                Path(tmp_xml).write_text('<i><d p="1,1,25,16777215,0,0,0,0">int</d></i>', encoding='utf-8')

                # Simulate only 1 of 2 non-empty raw XMLs archived successfully
                with patch(
                    'blrec.history.service.archive_session_danmaku_xmls',
                    return_value=[os.path.join(room_archive, f'session_{sid}_000.xml.gz')],
                ):
                    service._persist_session_danmaku_stats(
                        sid,
                        [video_path],
                        0,
                        10008,
                        internal_xml_paths=[tmp_xml],
                        cleanup_internal_xmls=True,
                    )

                self.assertTrue(os.path.isfile(tmp_xml))
                self.assertTrue(os.path.isfile(ext_xml))
            finally:
                await service.stop()

    async def test_regression3_frozen_statistics_reset_on_next_live_skip_at_start(self) -> None:
        """回歸 3：上一場凍結殘留的彈幕計數，在下一場剛開播即跳過並關播時不會被沿用"""
        with tempfile.TemporaryDirectory() as tmpdir:
            env = await self._build_pipeline(tmpdir, room_id=10009, live_start_time=1700009000)
            store: HistoryStore = env['store']
            service: HistoryService = env['service']
            recorder: Recorder = env['recorder']
            danmaku_client: _FakeDanmakuClient = env['danmaku_client']
            live: _FakeLive = env['live']
            try:
                # Simulate stale frozen danmaku count from a previous live session
                recorder._danmaku_dumper._statistics.reset()
                recorder._danmaku_dumper._statistics.submit(50)
                recorder._danmaku_dumper.freeze_statistics()
                self.assertEqual(recorder.danmu_total, 50)
                self.assertTrue(recorder._danmaku_dumper._statistics.frozen)

                # New live starts and user immediately skips
                res = await recorder.skip_current_live(delete_files=True)
                self.assertEqual(recorder.danmu_total, 0)
                self.assertFalse(recorder._danmaku_dumper._statistics.frozen)

                sid = service.mark_session_danmaku_only(
                    10009,
                    deleted_video_paths=res['video_files'],
                    internal_danmaku_files=res['internal_danmaku_files'],
                )
                self.assertIsNotNone(sid)
                assert sid is not None

                now = int(time.time())
                await danmaku_client.push(_danmu_packet(901, '新場觀眾', '唯一彈幕', now))
                await asyncio.sleep(0.15)

                async def _fast_sleep(_sec: float) -> None:
                    return None

                with patch('blrec.core.recorder.asyncio.sleep', side_effect=_fast_sleep):
                    await recorder.on_live_ended(live)  # type: ignore[arg-type]

                service.wait_danmaku_stats(timeout=5.0)
                store.flush(timeout=5.0)

                self.assertTrue(recorder._danmaku_dumper._statistics.frozen)
                detail = store.get_session_detail(sid)
                self.assertIsNotNone(detail)
                assert detail is not None
                self.assertEqual(detail['danmu_count'], 1)
            finally:
                await service.stop()

    def test_regression4_streamer_calendar_scheme_a_danmaku_only(self) -> None:
        """回歸 4：方案 A — get_streamer_history 的 calendar 獨立標記 danmaku_only（含混合日與純跳過日），且 active_days_365 不計入純跳過錄製日"""
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, 'history.db')
            store = HistoryStore(db_path, flush_window_sec=0.05)
            try:
                now = time.time()
                # Day A (yesterday): 1 finished + 1 danmaku_only (mixed day)
                s1 = store.start_session(
                    room_id=20002, user_name='主播B', title='正常錄製', started_at=now - 86400
                )
                store.finish_session(
                    s1, status='finished', ended_at=now - 84600, duration_sec=1800.0, total_size=500_000
                )
                s1_skip = store.start_session(
                    room_id=20002, user_name='主播B', title='同日跳過', started_at=now - 86400
                )
                store.finish_session(
                    s1_skip, status='danmaku_only', ended_at=now - 86100, duration_sec=300.0, total_size=0
                )
                # Day B (today): danmaku_only only
                s2 = store.start_session(
                    room_id=20002, user_name='主播B', title='本場不錄', started_at=now - 600
                )
                store.finish_session(
                    s2, status='danmaku_only', ended_at=now - 60, duration_sec=540.0, total_size=0
                )
                store.flush(timeout=5.0)

                res = store.get_streamer_history(20002, include_danmaku_stats=False)
                self.assertEqual(res['summary']['active_days_365'], 1)
                self.assertEqual(len(res['calendar']), 2)

                rec_days = [c for c in res['calendar'] if c['session_count'] > 0]
                skip_days = [c for c in res['calendar'] if c['session_count'] == 0]
                self.assertEqual(len(rec_days), 1)
                self.assertEqual(len(skip_days), 1)

                rec_day = rec_days[0]
                self.assertEqual(rec_day['session_count'], 1)
                self.assertEqual(rec_day['duration_sec'], 1800.0)
                self.assertEqual(rec_day['danmaku_only_count'], 1)
                self.assertEqual(rec_day['danmaku_only_duration_sec'], 300.0)
                self.assertGreaterEqual(rec_day['level'], 1)

                skip_day = skip_days[0]
                self.assertEqual(skip_day['session_count'], 0)
                self.assertEqual(skip_day['duration_sec'], 0.0)
                self.assertEqual(skip_day['danmaku_only_count'], 1)
                self.assertEqual(skip_day['danmaku_only_duration_sec'], 540.0)
                self.assertEqual(skip_day['level'], 0)
            finally:
                store.close()

    async def test_danmaku_writer_auto_flush_after_metadata_and_interval(self) -> None:
        """驗證 DanmakuWriter 寫入 metadata 後立即落盤非空，超過 5 秒自動 flush，不破壞 complete()"""
        from lxml import etree
        from blrec.danmaku.io import DanmakuWriter
        from blrec.danmaku.models import Danmu, Metadata

        with tempfile.TemporaryDirectory() as tmpdir:
            xml_path = os.path.join(tmpdir, 'auto_flush.xml')
            clock = {'t': 100.0}
            with patch('blrec.danmaku.io.time.monotonic', side_effect=lambda: clock['t']):
                writer = DanmakuWriter(xml_path)
                await writer.init()
                await writer.write_metadata(
                    Metadata(
                        user_name='測試主播',
                        room_id=10010,
                        room_title='自動落盤測試',
                        area='虛擬主播',
                        parent_area='虛擬主播',
                        live_start_time=1700000000,
                        record_start_time=1700000000,
                        recorder='blrec test',
                    )
                )
                # Metadata flushed immediately without closing file
                self.assertGreater(os.path.getsize(xml_path), 0)
                raw_after_meta = Path(xml_path).read_text(encoding='utf-8')
                self.assertIn('<metadata>', raw_after_meta)
                self.assertFalse(raw_after_meta.endswith('</i>'))

                # Write first danmu within 5s interval
                clock['t'] = 102.0
                await writer.write_danmu(
                    Danmu(
                        stime=1.0, mode=1, size=25, color=16777215,
                        date=1700000001, pool=0, uid_hash='h1', uid='101',
                        uname='觀眾A', dmid=1, text='第一條彈幕',
                    )
                )

                # Advance past 5s interval and write second danmu -> triggers flush
                clock['t'] = 106.0
                await writer.write_danmu(
                    Danmu(
                        stime=6.0, mode=1, size=25, color=16777215,
                        date=1700000006, pool=0, uid_hash='h2', uid='102',
                        uname='觀眾B', dmid=2, text='第二條彈幕',
                    )
                )
                raw_after_interval = Path(xml_path).read_text(encoding='utf-8')
                self.assertIn('第一條彈幕', raw_after_interval)
                self.assertIn('第二條彈幕', raw_after_interval)
                self.assertFalse(raw_after_interval.endswith('</i>'))

                await writer.complete()

            final_text = Path(xml_path).read_text(encoding='utf-8')
            self.assertTrue(final_text.endswith('</i>'))
            root = etree.parse(xml_path).getroot()
            self.assertEqual(len(root.xpath('/i/d')), 2)

    async def test_skip_delete_heartbeat_resume_duration_and_archive_guard(self) -> None:
        """開錄 → 刪檔跳過（danmaku_only）→ _sample_once 即時更新心跳與 danmu_count → 恢復錄製 → 關播"""
        from blrec.history.danmaku_index import (
            archive_session_danmaku_xmls,
            discover_session_danmaku_xmls,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            env = await self._build_pipeline(tmpdir, room_id=10011, live_start_time=1700011000)
            store: HistoryStore = env['store']
            service: HistoryService = env['service']
            recorder: Recorder = env['recorder']
            danmaku_client: _FakeDanmakuClient = env['danmaku_client']
            out_dir: str = env['out_dir']
            try:
                # 1) Start normal recording with initial segment
                await recorder._start_recording()
                room_out = os.path.join(out_dir, '10011')
                os.makedirs(room_out, exist_ok=True)
                seg1_video = os.path.join(room_out, 'seg1.m4s')
                Path(seg1_video).write_bytes(b'initial-video-bytes')
                recorder._stream_recorder._impl._files.append(seg1_video)
                await recorder.on_video_file_created(seg1_video, int(time.time()))
                await recorder._danmaku_dumper.on_video_file_created(seg1_video, int(time.time()))
                await asyncio.sleep(0.05)

                now = time.time()
                await danmaku_client.push(_danmu_packet(501, '前段觀眾', '前段彈幕', int(now)))
                await asyncio.sleep(0.1)

                # Backdate started_at by 600s before skipping with delete_files=True
                with service._state_lock:
                    service._active_sessions[10011].started_at = now - 600.0

                # 2) Skip with delete_files=True -> becomes danmaku_only
                skip_res = await recorder.skip_current_live(delete_files=True)
                sid = service.mark_session_danmaku_only(
                    10011,
                    deleted_video_paths=skip_res['video_files'],
                    internal_danmaku_files=skip_res['internal_danmaku_files'],
                )
                self.assertIsNotNone(sid)
                assert sid is not None
                with service._state_lock:
                    st = service._active_sessions[10011]
                    self.assertTrue(st.danmaku_only)
                    self.assertEqual(st.video_paused_at, st.started_at)

                # 3) Push danmu during skip and trigger _sample_once -> updates heartbeat & danmu_count, no fake metrics
                await danmaku_client.push(_danmu_packet(502, '跳過觀眾', '跳過彈幕', int(now) + 1))
                await asyncio.sleep(0.1)
                self.assertGreaterEqual(recorder.danmu_total, 2)

                service._sample_once(now=now + 5.0)
                store.flush(timeout=5.0)
                mid_detail = store.get_session_detail(sid)
                self.assertIsNotNone(mid_detail)
                assert mid_detail is not None
                self.assertEqual(mid_detail['status'], 'danmaku_only')
                self.assertEqual(mid_detail['danmu_count'], recorder.danmu_total)
                self.assertAlmostEqual(mid_detail['last_heartbeat_at'], now + 5.0, places=2)
                self.assertEqual(mid_detail['metrics'], [])

                # 4) Resume recording
                resumed_sid = service.resume_skipped_session(10011)
                self.assertEqual(resumed_sid, sid)
                cancel_res = await recorder.cancel_skip_current_live()
                self.assertTrue(cancel_res['resumed_recording'])

                seg2_video = os.path.join(room_out, 'seg2.m4s')
                seg2_xml = os.path.join(room_out, 'seg2.xml')
                Path(seg2_video).write_bytes(b'resumed-video-bytes-abcdef')
                recorder._stream_recorder._impl._files.append(seg2_video)
                await recorder.on_video_file_created(seg2_video, int(time.time()))
                await recorder._danmaku_dumper.on_video_file_created(seg2_video, int(time.time()))
                await asyncio.sleep(0.05)

                await danmaku_client.push(_danmu_packet(503, '恢復觀眾', '恢復彈幕', int(now) + 10))
                await asyncio.sleep(0.1)

                # Sample during resumed recording: duration_sec must exclude the ~600s skipped period
                sample_resumed_ts = time.time() + 10.0
                service._sample_once(now=sample_resumed_ts)
                store.flush(timeout=5.0)
                resumed_detail = store.get_session_detail(sid)
                self.assertIsNotNone(resumed_detail)
                assert resumed_detail is not None
                self.assertLess(resumed_detail['duration_sec'], 60.0)

                # 5) Complete video & finish recording normally
                await recorder.on_video_file_completed(seg2_video)
                await recorder._danmaku_dumper.on_video_file_completed(seg2_video)
                await recorder._stop_recording()
                service.wait_danmaku_stats(timeout=5.0)
                store.flush(timeout=5.0)

                final_detail = store.get_session_detail(sid)
                self.assertIsNotNone(final_detail)
                assert final_detail is not None
                self.assertEqual(final_detail['status'], 'finished')
                # Final duration must exclude the ~600s deleted/skipped window
                self.assertLess(final_detail['duration_sec'], 60.0)
                self.assertEqual(final_detail['danmu_count'], 3)

                # 6) Verify archived multi-segment XMLs and overwrite guard
                room_archive = Path(store.danmaku_archive_dir) / '10011'
                gz_files = sorted(room_archive.glob(f'session_{sid}_*.xml.gz'))
                # Pre-skip seg0 + skip internal seg1 + resumed external seg2 => 3 archives (no duplicates)
                self.assertEqual(len(gz_files), 3)
                seg0_bytes_before = gz_files[0].read_bytes()

                # discover_session_danmaku_xmls must prefer the 3 archived segments over the 1 external XML
                discovered = discover_session_danmaku_xmls(
                    [{'source_path': seg2_video}],
                    archive_dir=store.danmaku_archive_dir,
                    room_id=10011,
                    session_id=sid,
                )
                self.assertEqual(len(discovered), 3)
                self.assertTrue(all(p.endswith('.xml.gz') for p in discovered))

                # archive_session_danmaku_xmls(..., force=False) must NOT overwrite session_{sid}_0.xml.gz
                guarded = archive_session_danmaku_xmls(
                    [seg2_xml],
                    archive_dir=store.danmaku_archive_dir,
                    room_id=10011,
                    session_id=sid,
                    force=False,
                )
                self.assertEqual(len(guarded), 3)
                self.assertEqual(gz_files[0].read_bytes(), seg0_bytes_before)
            finally:
                if recorder.recording:
                    await recorder._stop_recording()
                await service.stop()

    async def test_double_skip_delete_then_resume_duration_not_double_subtracted(self) -> None:
        """同一場內兩次「本場不錄（刪檔）→ 恢復錄製」後下播，最終 duration_sec 不得重複扣除先前暫停時長"""
        with tempfile.TemporaryDirectory() as tmpdir:
            env = await self._build_pipeline(tmpdir, room_id=10012, live_start_time=1700012000)
            store: HistoryStore = env['store']
            service: HistoryService = env['service']
            recorder: Recorder = env['recorder']
            out_dir: str = env['out_dir']
            try:
                await recorder._start_recording()
                room_out = os.path.join(out_dir, '10012')
                os.makedirs(room_out, exist_ok=True)

                # Segment 1 before first skip
                seg1_video = os.path.join(room_out, 'seg1.m4s')
                Path(seg1_video).write_bytes(b'seg1-bytes')
                recorder._stream_recorder._impl._files.append(seg1_video)
                await recorder.on_video_file_created(seg1_video, int(time.time()))
                await recorder._danmaku_dumper.on_video_file_created(seg1_video, int(time.time()))
                await asyncio.sleep(0.05)

                now = time.time()
                with service._state_lock:
                    service._active_sessions[10012].started_at = now - 1000.0

                # 1st skip (delete_files=True) -> resume
                skip1 = await recorder.skip_current_live(delete_files=True)
                sid = service.mark_session_danmaku_only(
                    10012,
                    deleted_video_paths=skip1['video_files'],
                    internal_danmaku_files=skip1['internal_danmaku_files'],
                )
                self.assertIsNotNone(sid)
                assert sid is not None
                service.resume_skipped_session(10012)
                await recorder.cancel_skip_current_live()

                # Segment 2 recorded briefly, then 2nd skip (delete_files=True) -> resume
                seg2_video = os.path.join(room_out, 'seg2.m4s')
                Path(seg2_video).write_bytes(b'seg2-bytes')
                recorder._stream_recorder._impl._files.append(seg2_video)
                await recorder.on_video_file_created(seg2_video, int(time.time()))
                await recorder._danmaku_dumper.on_video_file_created(seg2_video, int(time.time()))
                await asyncio.sleep(0.05)

                skip2 = await recorder.skip_current_live(delete_files=True)
                sid2 = service.mark_session_danmaku_only(
                    10012,
                    deleted_video_paths=skip2['video_files'],
                    internal_danmaku_files=skip2['internal_danmaku_files'],
                )
                self.assertEqual(sid2, sid)
                with service._state_lock:
                    st = service._active_sessions[10012]
                    self.assertEqual(st.video_paused_total_sec, 0.0)
                    self.assertEqual(st.video_paused_at, st.started_at)

                service.resume_skipped_session(10012)
                await recorder.cancel_skip_current_live()

                # Segment 3 recorded for a simulated 120s window before stream ends
                seg3_video = os.path.join(room_out, 'seg3.m4s')
                Path(seg3_video).write_bytes(b'seg3-final-video-bytes')
                recorder._stream_recorder._impl._files.append(seg3_video)
                await recorder.on_video_file_created(seg3_video, int(time.time()))
                await recorder._danmaku_dumper.on_video_file_created(seg3_video, int(time.time()))
                await asyncio.sleep(0.05)

                with service._state_lock:
                    # Shift started_at back by 120s after final resume so final segment elapsed ~120s
                    service._active_sessions[10012].started_at -= 120.0

                await recorder.on_video_file_completed(seg3_video)
                await recorder._danmaku_dumper.on_video_file_completed(seg3_video)
                await recorder._stop_recording()
                service.wait_danmaku_stats(timeout=5.0)
                store.flush(timeout=5.0)

                final_detail = store.get_session_detail(sid)
                self.assertIsNotNone(final_detail)
                assert final_detail is not None
                self.assertEqual(final_detail['status'], 'finished')
                self.assertGreaterEqual(final_detail['duration_sec'], 100.0)
                self.assertLessEqual(final_detail['duration_sec'], 150.0)
            finally:
                if recorder.recording:
                    await recorder._stop_recording()
                await service.stop()

    async def test_ongoing_danmaku_only_live_revenue_updates_in_realtime(self) -> None:
        """本場不錄進行中，全站歷史、單場詳情與主播個人歷史的總流水均應即時更新且不提前封存"""
        from blrec.danmaku.io import DanmakuWriter

        with tempfile.TemporaryDirectory() as tmpdir:
            room_id = 10013
            live_start = 1700013000
            env = await self._build_pipeline(
                tmpdir, room_id=room_id, live_start_time=live_start
            )
            store: HistoryStore = env['store']
            service: HistoryService = env['service']
            recorder: Recorder = env['recorder']
            danmaku_client: _FakeDanmakuClient = env['danmaku_client']
            live: _FakeLive = env['live']
            try:
                with patch.object(DanmakuWriter, '_FLUSH_INTERVAL_SEC', 0.0):
                    res = await recorder.skip_current_live(delete_files=True)
                    sid = service.mark_session_danmaku_only(
                        room_id,
                        deleted_video_paths=res['video_files'],
                        internal_danmaku_files=res['internal_danmaku_files'],
                    )
                    self.assertIsNotNone(sid)
                    assert sid is not None

                    # Plant an unrelated older broadcast temp XML to verify isolation by live_start_time
                    room_archive = Path(store.danmaku_archive_dir) / str(room_id)
                    orphan_xml = room_archive / f'tmp_live_{live_start - 7200}_deadbeef_seg0.xml'
                    orphan_xml.write_text(
                        '<?xml version="1.0" encoding="utf-8"?><i>'
                        '<sc ts="1.0" uid="999" user="舊場觀眾" price="500" time="300">舊場SC</sc>'
                        '</i>',
                        encoding='utf-8',
                    )

                    # Push live danmu + SC + gift while stream is still ongoing (not ended!)
                    now = int(time.time())
                    await danmaku_client.push(_danmu_packet(201, '即時觀眾甲', '加油', now))
                    await danmaku_client.push(_sc_packet(201, '即時觀眾甲', 30, '支持本場', now + 1))
                    await danmaku_client.push(_gift_packet(202, '即時觀眾乙', '小花花', 2, 1000, now + 2))
                    await asyncio.sleep(0.15)
                    store.flush(timeout=5.0)

                    # 1) Global list_sessions shows live revenue on both item AND summary
                    listed = store.list_sessions(room_id=room_id, limit=10)
                    self.assertEqual(len(listed['items']), 1)
                    self.assertEqual(listed['items'][0]['status'], 'danmaku_only')
                    self.assertIsNone(listed['items'][0]['ended_at'])
                    self.assertAlmostEqual(listed['items'][0]['total_revenue_yuan'], 32.0, places=2)
                    self.assertAlmostEqual(listed['items'][0]['sc_revenue_yuan'], 30.0, places=2)
                    self.assertAlmostEqual(listed['items'][0]['gift_revenue_yuan'], 2.0, places=2)
                    self.assertAlmostEqual(listed['summary']['total_revenue_yuan'], 32.0, places=2)

                    # 2) Single session detail shows live revenue
                    detail = store.get_session_detail(sid)
                    self.assertIsNotNone(detail)
                    assert detail is not None
                    self.assertAlmostEqual(detail['total_revenue_yuan'], 32.0, places=2)
                    self.assertEqual(detail['interacting_users'], 2)

                    # 3) Streamer history shows live revenue on both session AND summary, without premature .xml.gz
                    sh = store.get_streamer_history(room_id)
                    self.assertAlmostEqual(sh['sessions'][0]['total_revenue_yuan'], 32.0, places=2)
                    self.assertAlmostEqual(sh['summary']['total_revenue_yuan'], 32.0, places=2)
                    self.assertEqual(list(room_archive.glob(f'session_{sid}_*.xml.gz')), [])

                    # 4) Live audience search works on ongoing danmaku_only session
                    aud = store.search_streamer_audience(room_id, query='即時觀眾甲')
                    self.assertEqual(aud['matched_session_count'], 1)
                    self.assertGreaterEqual(aud['total_messages'], 2)

                    # 5) Another SC arrives -> next query reflects updated ¥82.0 immediately
                    await danmaku_client.push(_sc_packet(203, '即時觀眾丙', 50, '再來一筆', now + 3))
                    await asyncio.sleep(0.15)

                    listed2 = store.list_sessions(room_id=room_id, limit=10)
                    self.assertAlmostEqual(listed2['items'][0]['total_revenue_yuan'], 82.0, places=2)
                    self.assertAlmostEqual(listed2['summary']['total_revenue_yuan'], 82.0, places=2)
                    # Page 2 (offset=1, ongoing item not on page) still includes live revenue in summary
                    listed_page2 = store.list_sessions(room_id=room_id, limit=1, offset=1)
                    self.assertEqual(listed_page2['items'], [])
                    self.assertAlmostEqual(listed_page2['summary']['total_revenue_yuan'], 82.0, places=2)
                    sh2 = store.get_streamer_history(room_id)
                    self.assertAlmostEqual(sh2['sessions'][0]['total_revenue_yuan'], 82.0, places=2)
                    self.assertAlmostEqual(sh2['summary']['total_revenue_yuan'], 82.0, places=2)
            finally:
                async def _fast_sleep(_sec: float) -> None:
                    return None

                with patch('blrec.core.recorder.asyncio.sleep', side_effect=_fast_sleep):
                    await recorder.on_live_ended(live)  # type: ignore[arg-type]
                service.wait_danmaku_stats(timeout=5.0)
                await service.stop()


if __name__ == '__main__':
    unittest.main()
