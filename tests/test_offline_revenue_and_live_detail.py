import os
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from blrec.bili.live_monitor import LiveEventListener, LiveMonitor
from blrec.bili.models import LiveStatus, RoomInfo, UserInfo
from blrec.event import OfflineRevenueEvent, OfflineRevenueEventData, RecordingStartedEvent, RecordingStartedEventData
from blrec.history.service import HistoryService
from blrec.history.store import HistoryStore


def _make_room_info(room_id: int = 12345, title: str = '測試直播間', live_status: LiveStatus = LiveStatus.LIVE) -> RoomInfo:
    return RoomInfo(
        uid=10001,
        room_id=room_id,
        short_room_id=0,
        area_id=1,
        area_name='娛樂',
        parent_area_id=1,
        parent_area_name='娛樂',
        live_status=live_status,
        live_start_time=int(time.time()) - 60,
        online=100,
        title=title,
        cover='',
        tags='',
        description='',
    )


def _make_user_info(uid: int = 10001, name: str = '測試主播') -> UserInfo:
    return UserInfo(name=name, gender='保密', face='', uid=uid)


class TestLiveDetailAndResumedFlag(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmpdir.name, 'history.db')
        self.store = HistoryStore(self.db_path, flush_window_sec=0.05)

    def tearDown(self) -> None:
        self.store.close()
        self._tmpdir.cleanup()

    def test_ongoing_session_detail_reads_live_xml_without_archiving_or_overwriting_db(self) -> None:
        room_id = 777001
        sid = self.store.start_session(
            room_id=room_id,
            user_name='測試主播',
            title='正在錄製',
            area_name='聊天',
            started_at=time.time() - 120,
        )
        video_path = os.path.join(self._tmpdir.name, 'live_session.flv')
        xml_path = os.path.join(self._tmpdir.name, 'live_session.xml')
        with open(video_path, 'wb') as f:
            f.write(b'fakeflv')
        self.store.record_file(sid, room_id, video_path, file_size=7)

        # Write stale partial stats into DB (both interacting_users & total_revenue_yuan non-NULL)
        self.store.update_session_danmaku_stats(
            sid,
            interacting_users=1,
            danmu_count=2,
            sc_count=0,
            guard_count=0,
            gift_count=0,
            total_revenue_yuan=10.0,
            gift_revenue_yuan=10.0,
            sc_revenue_yuan=0.0,
            guard_revenue_yuan=0.0,
        )
        self.store.flush()

        # Before XML exists, ongoing session detail returns original DB values without error
        detail_no_xml = self.store.get_session_detail(sid)
        self.assertIsNotNone(detail_no_xml)
        assert detail_no_xml is not None
        self.assertEqual(detail_no_xml['total_revenue_yuan'], 10.0)
        self.assertEqual(detail_no_xml['guard_count'], 0)

        # Now write live XML containing danmu + SC + 3-tier guards (including annual governor) + gold gift
        xml_content = (
            '<?xml version="1.0" encoding="UTF-8"?>\n'
            '<i>\n'
            '  <d p="1.0,1,25,16777215,1700000001,0,abc,0" uid="101" user="觀眾A">早安</d>\n'
            '  <d p="2.0,1,25,16777215,1700000002,0,def,0" uid="102" user="觀眾B">加油</d>\n'
            '  <d p="3.0,1,25,16777215,1700000003,0,ghi,0" uid="103" user="觀眾C">好聽</d>\n'
            '  <sc ts="4.0" uid="101" user="觀眾A" price="50000" time="60">醒目留言</sc>\n'
            '  <guard ts="5.0" uid="102" user="觀眾B" giftname="舰长" count="1" price="198000" level="3"/>\n'
            '  <toast ts="5.5" uid="102" user="觀眾B" unit="月" count="1" price="138000" role="舰长" level="3">續費艦長</toast>\n'
            '  <toast ts="6.0" uid="103" user="觀眾C" unit="月" count="1" price="1998000" role="提督" level="2">開通提督</toast>\n'
            '  <toast ts="7.0" uid="104" user="觀眾D" unit="年" count="1" price="19998000" role="总督" level="1">開通年費總督</toast>\n'
            '  <gift ts="8.0" uid="105" user="觀眾E" giftname="小花花" giftcount="2" cointype="gold" price="5000"/>\n'
            '</i>\n'
        )
        with open(xml_path, 'w', encoding='utf-8') as f:
            f.write(xml_content)

        detail = self.store.get_session_detail(sid)
        self.assertIsNotNone(detail)
        assert detail is not None
        self.assertEqual(detail['danmu_count'], 3)
        self.assertEqual(detail['interacting_users'], 5)
        self.assertEqual(detail['guard_count'], 3)
        self.assertEqual(detail['guard_governor_count'], 1)
        self.assertEqual(detail['guard_admiral_count'], 1)
        self.assertEqual(detail['guard_captain_count'], 1)
        self.assertTrue(detail['guard_governor_has_annual'])
        self.assertEqual(detail['guard_governor_annual_count'], 1)
        self.assertEqual(detail['guard_governor_months'], 12)
        self.assertAlmostEqual(detail['sc_revenue_yuan'], 50.0, places=2)
        self.assertAlmostEqual(detail['gift_revenue_yuan'], 10.0, places=2)
        self.assertAlmostEqual(detail['guard_revenue_yuan'], 138.0 + 1998.0 + 19998.0, places=2)
        self.assertAlmostEqual(detail['total_revenue_yuan'], 50.0 + 10.0 + 138.0 + 1998.0 + 19998.0, places=2)

        # Safety: ongoing session must NOT archive XML or overwrite SQLite DB
        room_archive_dir = os.path.join(self.store.danmaku_archive_dir, str(room_id))
        self.assertFalse(os.path.exists(room_archive_dir))

        self.store.flush()
        conn = self.store._open_connection(readonly=True)
        try:
            row = conn.execute(
                'SELECT total_revenue_yuan, guard_count FROM recording_sessions WHERE id = ?',
                (sid,),
            ).fetchone()
            self.assertEqual(float(row['total_revenue_yuan']), 10.0)
            self.assertEqual(int(row['guard_count']), 0)
        finally:
            conn.close()

    def test_was_resumed_from_skip_persists_for_manual_and_auto_resume(self) -> None:
        # 1. Direct store API
        sid1 = self.store.start_session(
            room_id=888001,
            user_name='主播A',
            title='場次1',
            area_name='遊戲',
        )
        self.store.update_session_status(sid1, 'danmaku_only')
        self.store.flush()
        d1 = self.store.get_session_detail(sid1)
        assert d1 is not None
        self.assertFalse(d1['was_resumed_from_skip'])

        self.store.update_session_status(sid1, 'recording', mark_resumed_from_skip=True)
        self.store.flush()
        d1_after = self.store.get_session_detail(sid1)
        assert d1_after is not None
        self.assertTrue(d1_after['was_resumed_from_skip'])

        # 2. HistoryService manual resume_skipped_session & title-change auto-resume
        fake_tm = MagicMock()
        fake_tm.has_task.return_value = False
        svc = HistoryService(self.store, fake_tm, enabled=True)
        room_id_manual = 888002
        svc.mark_session_skipped_keep_files(room_id_manual)
        resumed_sid = svc.resume_skipped_session(room_id_manual)
        self.assertIsNotNone(resumed_sid)
        assert resumed_sid is not None
        self.store.flush()
        detail_manual = self.store.get_session_detail(resumed_sid)
        assert detail_manual is not None
        self.assertTrue(detail_manual['was_resumed_from_skip'])

        room_id_auto = 888003
        svc.mark_session_danmaku_only(room_id_auto)
        svc._on_event(
            RecordingStartedEvent.from_data(
                RecordingStartedEventData(_make_room_info(room_id=room_id_auto, title='新標題開錄'))
            )
        )
        self.store.flush()
        sessions = self.store.list_sessions(room_id=room_id_auto)['items']
        self.assertEqual(len(sessions), 1)
        self.assertTrue(sessions[0]['was_resumed_from_skip'])

        # 3. HistoryService._on_event handles OfflineRevenueEvent
        svc._on_event(
            OfflineRevenueEvent.from_data(
                OfflineRevenueEventData(
                    room_id=888004,
                    user_name='離線測試主播',
                    event_ts=time.time(),
                    kind='sc',
                    uid=4001,
                    sender_name='測試觀眾',
                    title='離線SC事件',
                    revenue_yuan=30.0,
                    source_cmd='sc',
                    dedup_key='svc_sc_1',
                )
            )
        )
        self.store.flush()
        hist = self.store.get_streamer_history(888004, days=7)
        self.assertEqual(hist['summary']['offline_event_count'], 1)
        self.assertAlmostEqual(hist['summary']['offline_sc_revenue_yuan'], 30.0, places=2)


class TestLiveMonitorOfflineRevenue(unittest.IsolatedAsyncioTestCase):
    async def test_offline_revenue_parsing_and_filtering(self) -> None:
        live = MagicMock()
        live.room_id = 555001
        live.user_info = _make_user_info(uid=20001, name='離線主播')
        live.room_info = _make_room_info(room_id=555001, live_status=LiveStatus.PREPARING)
        live.is_living = MagicMock(return_value=False)

        danmaku_client = MagicMock()
        monitor = LiveMonitor(danmaku_client, live)

        captured = []

        class _Collector(LiveEventListener):
            async def on_offline_revenue_received(self, _live, payload) -> None:
                captured.append(payload)

        monitor.add_listener(_Collector())

        now_ts = int(time.time())

        # 1. GUARD_BUY (198000 gold seeds = 198 yuan)
        await monitor.on_danmaku_received(
            {
                'cmd': 'GUARD_BUY',
                'data': {
                    'uid': 9001,
                    'username': '艦長A',
                    'guard_level': 3,
                    'num': 1,
                    'price': 198000,
                    'gift_name': '舰长',
                    'start_time': now_ts,
                },
            }
        )

        # 2. USER_TOAST_MSG (annual guard: 1 年 -> 12 months, 1998000 gold seeds = 1998 yuan)
        await monitor.on_danmaku_received(
            {
                'cmd': 'USER_TOAST_MSG',
                'data': {
                    'uid': 9002,
                    'username': '年費提督B',
                    'guard_level': 2,
                    'num': 1,
                    'unit': '年',
                    'price': 1998000,
                    'role_name': '提督',
                    'toast_msg': '年費提督B 開通了 1年提督',
                    'start_time': now_ts + 10,
                },
            }
        )

        # 3. SUPER_CHAT_MESSAGE (price is in yuan: 50 -> 50.0)
        await monitor.on_danmaku_received(
            {
                'cmd': 'SUPER_CHAT_MESSAGE',
                'data': {
                    'id': 'sc_999',
                    'uid': 9003,
                    'user_info': {'uname': '留言C'},
                    'price': 50,
                    'rate': 1000,
                    'time': 60,
                    'message': '離線加油！',
                    'ts': now_ts + 20,
                    'gift': {'gift_name': '醒目留言', 'num': 1},
                },
            }
        )

        # 4. SEND_GIFT paid gold gift (price=10000 gold seeds * 2 = 20.0 yuan)
        await monitor.on_danmaku_received(
            {
                'cmd': 'SEND_GIFT',
                'data': {
                    'uid': 9004,
                    'uname': '送禮D',
                    'giftName': '告白氣球',
                    'num': 2,
                    'coin_type': 'gold',
                    'price': 10000,
                    'timestamp': now_ts + 30,
                    'tid': 'tid_paid_1',
                },
            }
        )

        # 5. Ignored items: silver gift, red-pocket gift, POPULARITY_RED_POCKET_NEW
        await monitor.on_danmaku_received(
            {
                'cmd': 'SEND_GIFT',
                'data': {
                    'uid': 9005,
                    'uname': '白嫖E',
                    'giftName': '辣条',
                    'num': 10,
                    'coin_type': 'silver',
                    'price': 100,
                    'timestamp': now_ts + 31,
                },
            }
        )
        await monitor.on_danmaku_received(
            {
                'cmd': 'SEND_GIFT',
                'data': {
                    'uid': 9006,
                    'uname': '紅包F',
                    'giftName': '人气红包',
                    'num': 1,
                    'coin_type': 'gold',
                    'price': 50000,
                    'timestamp': now_ts + 32,
                },
            }
        )
        await monitor.on_danmaku_received(
            {
                'cmd': 'POPULARITY_RED_POCKET_NEW',
                'data': {
                    'uid': 9007,
                    'uname': '紅包G',
                    'gift_name': '电池红包',
                    'num': 1,
                    'price': 100,
                    'start_time': now_ts + 33,
                },
            }
        )

        self.assertEqual(len(captured), 4)
        self.assertEqual(captured[0]['kind'], 'guard')
        self.assertEqual(captured[0]['source_cmd'], 'guard')
        self.assertAlmostEqual(captured[0]['revenue_yuan'], 198.0, places=2)

        self.assertEqual(captured[1]['kind'], 'guard')
        self.assertEqual(captured[1]['source_cmd'], 'toast')
        self.assertEqual(captured[1]['guard_months'], 12)
        self.assertAlmostEqual(captured[1]['revenue_yuan'], 1998.0, places=2)

        self.assertEqual(captured[2]['kind'], 'sc')
        self.assertAlmostEqual(captured[2]['revenue_yuan'], 50.0, places=2)

        self.assertEqual(captured[3]['kind'], 'gift')
        self.assertAlmostEqual(captured[3]['revenue_yuan'], 20.0, places=2)

        # 6. When streamer IS living, offline revenue must NOT be emitted
        captured.clear()
        live.is_living = MagicMock(return_value=True)
        await monitor.on_danmaku_received(
            {
                'cmd': 'SUPER_CHAT_MESSAGE',
                'data': {
                    'id': 'sc_live',
                    'uid': 9003,
                    'user_info': {'uname': '留言C'},
                    'price': 30,
                    'rate': 1000,
                    'time': 60,
                    'message': '開播中SC',
                    'ts': now_ts + 40,
                    'gift': {'gift_name': '醒目留言', 'num': 1},
                },
            }
        )
        self.assertEqual(len(captured), 0)


class TestOfflineRevenueStoreAndQueries(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self._tmpdir.name, 'history.db')
        self.store = HistoryStore(self.db_path, flush_window_sec=0.05)

    def tearDown(self) -> None:
        self.store.close()
        self._tmpdir.cleanup()

    def test_guard_toast_5s_dedup_and_streamer_history_and_audience_search(self) -> None:
        room_id = 666001
        now_ts = time.time()

        # Pair 1: GUARD_BUY arrives first (198), then USER_TOAST_MSG within 5s (138 discounted),
        # then USER_TOAST_MSG_V2 dup within 5s -> should end up as ONE row with 138.0 and source_cmd='toast'
        self.store.record_offline_revenue(
            room_id=room_id,
            user_name='測試主播',
            event_ts=now_ts - 100.0,
            kind='guard',
            uid=3001,
            sender_name='艦長甲',
            title='舰长',
            guard_level=3,
            guard_months=1,
            count=1,
            revenue_yuan=198.0,
            source_cmd='guard',
            dedup_key='g1',
        )
        self.store.record_offline_revenue(
            room_id=room_id,
            user_name='測試主播',
            event_ts=now_ts - 98.0,
            kind='guard',
            uid=3001,
            sender_name='艦長甲',
            title='艦長甲 續費了 1個月艦長',
            guard_level=3,
            guard_months=1,
            count=1,
            revenue_yuan=138.0,
            source_cmd='toast',
            dedup_key='t1',
        )
        self.store.record_offline_revenue(
            room_id=room_id,
            user_name='測試主播',
            event_ts=now_ts - 97.5,
            kind='guard',
            uid=3001,
            sender_name='艦長甲',
            title='艦長甲 續費了 1個月艦長',
            guard_level=3,
            guard_months=1,
            count=1,
            revenue_yuan=138.0,
            source_cmd='toast_v2',
            dedup_key='t1_v2',
        )

        # Pair 2: USER_TOAST_MSG arrives first (annual admiral, 12 months, 1998.0),
        # then GUARD_BUY within 5s -> GUARD_BUY must be skipped
        self.store.record_offline_revenue(
            room_id=room_id,
            user_name='測試主播',
            event_ts=now_ts - 50.0,
            kind='guard',
            uid=3002,
            sender_name='提督乙',
            title='提督乙 開通了 1年提督',
            guard_level=2,
            guard_months=12,
            count=12,
            revenue_yuan=1998.0,
            source_cmd='toast',
            dedup_key='t2',
        )
        self.store.record_offline_revenue(
            room_id=room_id,
            user_name='測試主播',
            event_ts=now_ts - 49.0,
            kind='guard',
            uid=3002,
            sender_name='提督乙',
            title='提督',
            guard_level=2,
            guard_months=1,
            count=1,
            revenue_yuan=1998.0,
            source_cmd='guard',
            dedup_key='g2',
        )

        # Offline SC + Offline Gold Gift
        self.store.record_offline_revenue(
            room_id=room_id,
            user_name='測試主播',
            event_ts=now_ts - 30.0,
            kind='sc',
            uid=3003,
            sender_name='留言丙',
            title='下播也支持',
            revenue_yuan=50.0,
            source_cmd='sc',
            dedup_key='sc1',
        )
        self.store.record_offline_revenue(
            room_id=room_id,
            user_name='測試主播',
            event_ts=now_ts - 20.0,
            kind='gift',
            uid=3004,
            sender_name='禮物丁',
            title='小電視',
            count=2,
            revenue_yuan=25.0,
            source_cmd='gift',
            dedup_key='gift1',
        )
        self.store.flush()

        # Verify streamer history summary & top-level offline_revenue_events
        hist = self.store.get_streamer_history(room_id, days=7)
        summary = hist['summary']
        self.assertEqual(summary['total_sessions'], 0)
        self.assertEqual(summary['total_duration_sec'], 0.0)
        self.assertEqual(summary['active_days_365'], 0)
        self.assertEqual(hist['calendar'], [])

        self.assertEqual(summary['offline_event_count'], 4)
        self.assertEqual(summary['offline_guard_count'], 2)
        self.assertAlmostEqual(summary['offline_guard_revenue_yuan'], 138.0 + 1998.0, places=2)
        self.assertAlmostEqual(summary['offline_sc_revenue_yuan'], 50.0, places=2)
        self.assertAlmostEqual(summary['offline_gift_revenue_yuan'], 25.0, places=2)
        self.assertAlmostEqual(summary['offline_revenue_yuan'], 138.0 + 1998.0 + 50.0 + 25.0, places=2)

        # Merged into main summary & 3-tier guard stats
        self.assertAlmostEqual(summary['total_revenue_yuan'], 2211.0, places=2)
        self.assertAlmostEqual(summary['guard_revenue_yuan'], 2136.0, places=2)
        self.assertAlmostEqual(summary['sc_revenue_yuan'], 50.0, places=2)
        self.assertAlmostEqual(summary['gift_revenue_yuan'], 25.0, places=2)
        self.assertEqual(summary['guard_count'], 2)
        self.assertEqual(summary['guard_captain_count'], 1)
        self.assertEqual(summary['guard_admiral_count'], 1)
        self.assertEqual(summary['guard_months'], 13)
        self.assertTrue(summary['guard_has_annual'])
        self.assertTrue(summary['guard_admiral_has_annual'])
        self.assertEqual(summary['guard_admiral_annual_count'], 1)

        events = hist['offline_revenue_events']
        self.assertEqual(len(events), 4)
        # Newest first
        self.assertEqual(events[0]['kind'], 'gift')
        self.assertEqual(events[-1]['sender_name'], '艦長甲')
        self.assertAlmostEqual(events[-1]['revenue_yuan'], 138.0, places=2)

        # Verify search_streamer_audience finds offline revenue by name and by uid
        res_name = self.store.search_streamer_audience(room_id, query='艦長甲')
        self.assertEqual(res_name['total_messages'], 1)
        self.assertEqual(len(res_name['matched_users']), 1)
        self.assertEqual(res_name['matched_users'][0]['uid'], '3001')
        self.assertEqual(len(res_name['sessions']), 1)
        self.assertEqual(res_name['sessions'][0]['session_id'], 0)
        self.assertEqual(res_name['sessions'][0]['title'], '未開播離線流水')
        self.assertEqual(res_name['sessions'][0]['status'], 'offline_revenue')

        res_uid = self.store.search_streamer_audience(room_id, query='3003')
        self.assertEqual(res_uid['total_messages'], 1)
        self.assertEqual(res_uid['sessions'][0]['messages'][0]['kind'], 'sc')
        self.assertEqual(res_uid['sessions'][0]['messages'][0]['text'], '下播也支持')

    def test_consecutive_offline_guards_within_5s_both_recorded(self) -> None:
        room_id = 666002
        now_ts = time.time()

        # Two back-to-back captain purchases by the same viewer 2s apart (each sends guard + toast + toast_v2)
        for idx, offset in enumerate((20.0, 18.0), start=1):
            ts = now_ts - offset
            self.store.record_offline_revenue(
                room_id=room_id,
                user_name='連開測試主播',
                event_ts=ts,
                kind='guard',
                uid=4001,
                sender_name='連開艦長',
                title='舰长',
                guard_level=3,
                guard_months=1,
                count=1,
                revenue_yuan=198.0,
                source_cmd='guard',
                dedup_key=f'consec_g_{idx}',
            )
            self.store.record_offline_revenue(
                room_id=room_id,
                user_name='連開測試主播',
                event_ts=ts + 0.2,
                kind='guard',
                uid=4001,
                sender_name='連開艦長',
                title='連開艦長 續費了 1個月艦長',
                guard_level=3,
                guard_months=1,
                count=1,
                revenue_yuan=138.0,
                source_cmd='toast',
                dedup_key=f'consec_t_{idx}',
            )
            self.store.record_offline_revenue(
                room_id=room_id,
                user_name='連開測試主播',
                event_ts=ts + 0.4,
                kind='guard',
                uid=4001,
                sender_name='連開艦長',
                title='連開艦長 續費了 1個月艦長',
                guard_level=3,
                guard_months=1,
                count=1,
                revenue_yuan=138.0,
                source_cmd='toast_v2',
                dedup_key=f'consec_tv2_{idx}',
            )

        # Re-delivering an exact duplicate dedup_key must NOT create a 3rd row
        self.store.record_offline_revenue(
            room_id=room_id,
            user_name='連開測試主播',
            event_ts=now_ts - 17.6,
            kind='guard',
            uid=4001,
            sender_name='連開艦長',
            title='連開艦長 續費了 1個月艦長',
            guard_level=3,
            guard_months=1,
            count=1,
            revenue_yuan=138.0,
            source_cmd='toast_v2',
            dedup_key='consec_tv2_2',
        )
        self.store.flush()

        hist = self.store.get_streamer_history(room_id, days=7)
        self.assertEqual(hist['summary']['offline_event_count'], 2)
        self.assertEqual(hist['summary']['offline_guard_count'], 2)
        self.assertEqual(hist['summary']['guard_captain_count'], 2)
        self.assertAlmostEqual(hist['summary']['offline_revenue_yuan'], 276.0, places=2)
        self.assertEqual(len(hist['offline_revenue_events']), 2)


if __name__ == '__main__':
    unittest.main()
