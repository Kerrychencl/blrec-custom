import asyncio
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from lxml import etree

_REPO_SRC = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src'))
if _REPO_SRC not in sys.path:
    sys.path.insert(0, _REPO_SRC)


async def _load_blrec_modules():
    import blrec.setting  # noqa: F401  # avoid circular import order in blrec.core
    from blrec.bili.danmaku_client import DanmakuCommand
    from blrec.core.danmaku_receiver import DanmakuReceiver
    from blrec.core.models import GiftSendMsg, UserToastMsg
    from blrec.danmaku.io import DanmakuWriter
    from blrec.danmaku.models import (
        GiftSendRecord,
        GuardBuyRecord,
        Metadata,
        SuperChatRecord,
        UserToast,
    )
    from blrec.history import danmaku_index
    from blrec.history.service import HistoryService
    from blrec.history.store import HistoryStore

    return SimpleNamespace(
        DanmakuCommand=DanmakuCommand,
        DanmakuReceiver=DanmakuReceiver,
        GiftSendMsg=GiftSendMsg,
        UserToastMsg=UserToastMsg,
        DanmakuWriter=DanmakuWriter,
        GiftSendRecord=GiftSendRecord,
        GuardBuyRecord=GuardBuyRecord,
        Metadata=Metadata,
        SuperChatRecord=SuperChatRecord,
        UserToast=UserToast,
        danmaku_index=danmaku_index,
        HistoryService=HistoryService,
        HistoryStore=HistoryStore,
    )


_MODS = None


def _get_mods():
    global _MODS
    if _MODS is None:
        _MODS = asyncio.run(_load_blrec_modules())
    return _MODS


def _drain_queue(q: asyncio.Queue) -> list:
    items = []
    while not q.empty():
        items.append(q.get_nowait())
    return items


class TestDanmakuCommandsAndModels(unittest.TestCase):
    def test_danmaku_command_enum_members(self) -> None:
        mods = _get_mods()
        DanmakuCommand = mods.DanmakuCommand
        self.assertEqual(
            DanmakuCommand.POPULARITY_RED_POCKET_NEW.value,
            'POPULARITY_RED_POCKET_NEW',
        )
        self.assertEqual(
            DanmakuCommand.USER_TOAST_MSG_V2.value,
            'USER_TOAST_MSG_V2',
        )

    def test_user_toast_v2_nested_payload(self) -> None:
        mods = _get_mods()
        UserToastMsg = mods.UserToastMsg
        danmu = {
            'cmd': 'USER_TOAST_MSG_V2',
            'data': {
                'sender_uinfo': {
                    'uid': 123456,
                    'base': {'name': '航海測試員'},
                },
                'guard_info': {
                    'guard_level': 3,
                    'role_name': '舰长',
                    'start_time': 1700000100,
                },
                'pay_info': {
                    'num': 1,
                    'unit': '月',
                    'price': 138000,
                },
                'toast_msg': '<%航海測試員%> 在主播直播间开通了<%舰长%>',
            },
        }
        msg = UserToastMsg.from_danmu_v2(danmu)
        self.assertEqual(msg.uid, 123456)
        self.assertEqual(msg.username, '航海測試員')
        self.assertEqual(str(msg.guard_level), '3')
        self.assertEqual(msg.role_name, '舰长')
        self.assertEqual(msg.num, 1)
        self.assertEqual(msg.unit, '月')
        self.assertEqual(msg.price, 138000)
        self.assertEqual(msg.start_time, 1700000100)
        self.assertNotIn('<%', msg.toast_msg)
        self.assertNotIn('%>', msg.toast_msg)
        self.assertEqual(msg.toast_msg, '航海測試員 在主播直播间开通了舰长')

    def test_user_toast_v2_flat_payload_and_defaults(self) -> None:
        mods = _get_mods()
        UserToastMsg = mods.UserToastMsg
        danmu = {
            'cmd': 'USER_TOAST_MSG_V2',
            'data': {
                'uid': 654321,
                'uname': '扁平艦長',
                'guard_level': 2,
                'role_name': '提督',
                'num': 2,
                'unit': '月',
                'price': 3996000,
                'start_time': 1700000200,
                'toast_msg': '<%扁平艦長%> 开通了 <%提督%>',
            },
        }
        msg = UserToastMsg.from_danmu_v2(danmu)
        self.assertEqual(msg.uid, 654321)
        self.assertEqual(msg.username, '扁平艦長')
        self.assertEqual(str(msg.guard_level), '2')
        self.assertEqual(msg.role_name, '提督')
        self.assertEqual(msg.num, 2)
        self.assertEqual(msg.unit, '月')
        self.assertEqual(msg.price, 3996000)
        self.assertEqual(msg.start_time, 1700000200)
        self.assertEqual(msg.toast_msg, '扁平艦長 开通了 提督')

        # Missing start_time falls back to current timestamp (> 0)
        before = int(time.time())
        fallback_msg = UserToastMsg.from_danmu_v2(
            {
                'cmd': 'USER_TOAST_MSG_V2',
                'data': {
                    'uid': 777,
                    'uname': '無時間用戶',
                    'guard_level': 3,
                    'price': 138000,
                },
            }
        )
        self.assertGreaterEqual(fallback_msg.start_time, before)
        self.assertEqual(fallback_msg.num, 1)

    def test_gift_send_from_red_pocket(self) -> None:
        mods = _get_mods()
        GiftSendMsg = mods.GiftSendMsg

        # 100 batteries = ¥10 = 10000 gold seeds
        danmu = {
            'cmd': 'POPULARITY_RED_POCKET_NEW',
            'data': {
                'lot_id': 90001,
                'uid': 88888,
                'uname': '紅包老闆',
                'price': 100,
                'num': 1,
                'gift_name': '电池红包',
                'start_time': 1700000500,
            },
        }
        msg = GiftSendMsg.from_red_pocket(danmu)
        self.assertEqual(msg.gift_name, '电池红包')
        self.assertEqual(msg.count, 1)
        self.assertEqual(msg.coin_type, 'gold')
        self.assertEqual(msg.price, 10000)
        self.assertEqual(msg.uid, 88888)
        self.assertEqual(msg.uname, '紅包老闆')
        self.assertEqual(msg.timestamp, 1700000500)
        self.assertTrue(msg.is_red_pocket)

        # Normal gift defaults is_red_pocket=False
        normal_msg = GiftSendMsg(
            gift_name='小花花',
            count=1,
            coin_type='gold',
            price=100,
            uid=1,
            uname='路人',
            timestamp=1700000501,
        )
        self.assertFalse(normal_msg.is_red_pocket)

        # Fallback default gift_name and current_time
        danmu_default = {
            'cmd': 'POPULARITY_RED_POCKET_NEW',
            'data': {
                'uid': 99999,
                'uname': '預設紅包',
                'price': 500,
                'gift_name': '   ',
                'current_time': 1700000600,
            },
        }
        msg_def = GiftSendMsg.from_red_pocket(danmu_default)
        self.assertEqual(msg_def.gift_name, '人气红包')
        self.assertEqual(msg_def.count, 1)
        self.assertEqual(msg_def.coin_type, 'gold')
        self.assertEqual(msg_def.price, 50000)
        self.assertEqual(msg_def.timestamp, 1700000600)
        self.assertTrue(msg_def.is_red_pocket)


class TestDanmakuReceiverDedup(unittest.TestCase):
    def _make_receiver(self):
        mods = _get_mods()
        live = SimpleNamespace(room_id=25034104)
        client = SimpleNamespace(add_listener=lambda _l: None, remove_listener=lambda _l: None)
        return mods.DanmakuReceiver(live, client)

    def test_toast_v1_v2_deduplication_within_5s_and_expiry(self) -> None:
        mods = _get_mods()
        UserToastMsg = mods.UserToastMsg

        v1_danmu = {
            'cmd': 'USER_TOAST_MSG',
            'data': {
                'start_time': 1700001000,
                'uid': 42,
                'username': '艦長A',
                'unit': '月',
                'num': 1,
                'price': 138000,
                'role_name': '舰长',
                'guard_level': '3',
                'toast_msg': '<%艦長A%> 开通了舰长',
            },
        }
        v2_danmu = {
            'cmd': 'USER_TOAST_MSG_V2',
            'data': {
                'sender_uinfo': {'uid': 42, 'base': {'name': '艦長A'}},
                'guard_info': {'guard_level': 3, 'role_name': '舰长', 'start_time': 1700001001},
                'pay_info': {'num': 1, 'unit': '月', 'price': 138000},
                'toast_msg': '<%艦長A%> 开通了舰长',
            },
        }
        different_price_v2 = {
            'cmd': 'USER_TOAST_MSG_V2',
            'data': {
                'sender_uinfo': {'uid': 42, 'base': {'name': '艦長A'}},
                'guard_info': {'guard_level': 3, 'role_name': '舰长', 'start_time': 1700001002},
                'pay_info': {'num': 1, 'unit': '月', 'price': 198000},
                'toast_msg': '<%艦長A%> 原價續費艦長',
            },
        }

        async def _scenario():
            receiver = self._make_receiver()
            now = {'t': 100.0}
            with patch('blrec.core.danmaku_receiver.time.monotonic', side_effect=lambda: now['t']):
                await receiver.on_danmaku_received(v1_danmu)
                now['t'] = 102.0  # within 5s -> duplicate
                await receiver.on_danmaku_received(v2_danmu)
                now['t'] = 103.0  # different price -> NOT duplicate
                await receiver.on_danmaku_received(different_price_v2)
                now['t'] = 108.5  # > 5s after 102.0 -> NOT duplicate
                await receiver.on_danmaku_received(v2_danmu)
            return _drain_queue(receiver._queue)

        msgs = asyncio.run(_scenario())
        self.assertEqual(len(msgs), 3)
        self.assertTrue(all(isinstance(m, UserToastMsg) for m in msgs))
        self.assertEqual([m.price for m in msgs], [138000, 198000, 138000])

    def test_red_pocket_deduplication_within_30s_and_expiry(self) -> None:
        mods = _get_mods()
        GiftSendMsg = mods.GiftSendMsg

        rp_same_lot = {
            'cmd': 'POPULARITY_RED_POCKET_NEW',
            'data': {
                'lot_id': 777001,
                'uid': 1001,
                'uname': '老闆甲',
                'price': 200,
                'num': 1,
                'gift_name': '人气红包',
                'start_time': 1700002000,
            },
        }
        rp_other_lot = {
            'cmd': 'POPULARITY_RED_POCKET_NEW',
            'data': {
                'lot_id': 777002,
                'uid': 1001,
                'uname': '老闆甲',
                'price': 200,
                'num': 1,
                'gift_name': '人气红包',
                'start_time': 1700002005,
            },
        }

        async def _scenario():
            receiver = self._make_receiver()
            now = {'t': 500.0}
            with patch('blrec.core.danmaku_receiver.time.monotonic', side_effect=lambda: now['t']):
                await receiver.on_danmaku_received(rp_same_lot)
                now['t'] = 510.0  # same lot_id within 30s -> deduped
                await receiver.on_danmaku_received(rp_same_lot)
                now['t'] = 515.0  # different lot_id -> accepted
                await receiver.on_danmaku_received(rp_other_lot)
                now['t'] = 545.0  # > 30s after 510.0 -> accepted again
                await receiver.on_danmaku_received(rp_same_lot)
            return _drain_queue(receiver._queue)

        msgs = asyncio.run(_scenario())
        self.assertEqual(len(msgs), 3)
        self.assertTrue(all(isinstance(m, GiftSendMsg) for m in msgs))
        self.assertTrue(all(m.coin_type == 'gold' and m.price == 20000 for m in msgs))


class TestDanmakuXmlIo(unittest.TestCase):
    def test_xml_writer_preserves_raw_attributes_and_style_formatting(self) -> None:
        mods = _get_mods()
        DanmakuWriter = mods.DanmakuWriter

        # Verify client-side ¥ formatting script in _XML_STYLE
        style = DanmakuWriter._XML_STYLE
        self.assertIn('#gd', style)
        self.assertIn('#sct', style)
        self.assertIn('#gft', style)
        self.assertIn('¥', style)
        self.assertIn('p/1000', style)
        self.assertIn('免費', style)
        self.assertIn('單價', style)

        async def _write_sample(xml_path: str) -> None:
            async with DanmakuWriter(xml_path) as writer:
                await writer.write_metadata(
                    mods.Metadata(
                        user_name='測試主播',
                        room_id=12345,
                        room_title='直播測試',
                        area='虛擬主播',
                        parent_area='虛擬主播',
                        live_start_time=1700000000,
                        record_start_time=1700000000,
                        recorder='blrec test',
                    )
                )
                await writer.write_gift_send_record(
                    mods.GiftSendRecord(
                        ts=12.5,
                        uid=101,
                        user='送禮人',
                        giftname='小花花',
                        giftcount=10,
                        cointype='gold',
                        price=100,
                    )
                )
                await writer.write_guard_buy_record(
                    mods.GuardBuyRecord(
                        ts=20.0,
                        uid=102,
                        user='艦長人',
                        giftname='舰长',
                        count=1,
                        price=198000,
                        level=3,
                    )
                )
                await writer.write_super_chat_record(
                    mods.SuperChatRecord(
                        ts=30.0,
                        uid=103,
                        user='醒目人',
                        price=30000,
                        time=60,
                        message='加油！',
                    )
                )
                await writer.write_user_toast(
                    mods.UserToast(
                        ts=21.0,
                        uid=102,
                        user='艦長人',
                        unit='月',
                        count=1,
                        price=138000,
                        role='舰长',
                        level='3',
                        msg='艦長人 开通了舰长',
                    )
                )

        with tempfile.TemporaryDirectory() as tmpdir:
            xml_path = os.path.join(tmpdir, 'sample.xml')
            asyncio.run(_write_sample(xml_path))

            tree = etree.parse(xml_path)
            root = tree.getroot()

            gift = root.find('gift')
            self.assertIsNotNone(gift)
            self.assertEqual(gift.get('price'), '100')
            self.assertEqual(gift.get('giftcount'), '10')
            self.assertEqual(gift.get('cointype'), '金瓜子')
            self.assertIsNone(gift.get('red_pocket'))

            guard = root.find('guard')
            self.assertIsNotNone(guard)
            self.assertEqual(guard.get('price'), '198000')
            self.assertEqual(guard.get('count'), '1')
            self.assertEqual(guard.get('level'), '3')

            sc = root.find('sc')
            self.assertIsNotNone(sc)
            self.assertEqual(sc.get('price'), '30')
            self.assertEqual(sc.get('time'), '60')
            self.assertEqual(sc.text, '加油！')

            toast = root.find('toast')
            self.assertIsNotNone(toast)
            self.assertEqual(toast.get('price'), '138000')
            self.assertEqual(toast.get('level'), '3')


class TestDanmakuIndexAndRevenueSummary(unittest.TestCase):
    def setUp(self) -> None:
        _get_mods().danmaku_index.clear_danmaku_cache()

    def tearDown(self) -> None:
        _get_mods().danmaku_index.clear_danmaku_cache()

    def test_extract_event_formats_yuan_and_free(self) -> None:
        di = _get_mods().danmaku_index

        # Multi-count gold gift: 20 x 100 gold seeds = ¥2 (單價 ¥0.1)
        g_multi = etree.fromstring(
            '<gift ts="10.0" uid="1" user="A" giftname="小花花" giftcount="20" cointype="金瓜子" price="100" />'
        )
        ev = di._extract_event(g_multi)
        self.assertIsNotNone(ev)
        self.assertEqual(ev[0], 'gift')
        self.assertEqual(ev[5], '¥2 (單價 ¥0.1)')

        # Single-count gold gift: 1 x 1000 gold seeds = ¥1
        g_single = etree.fromstring(
            '<gift ts="11.0" uid="1" user="A" giftname="奶茶" giftcount="1" cointype="金瓜子" price="1000" />'
        )
        ev_s = di._extract_event(g_single)
        self.assertIsNotNone(ev_s)
        self.assertEqual(ev_s[5], '¥1')

        # Silver gift -> 免費
        g_silver = etree.fromstring(
            '<gift ts="12.0" uid="2" user="B" giftname="辣条" giftcount="5" cointype="银瓜子" price="100" />'
        )
        self.assertEqual(di._extract_event(g_silver)[5], '免費')

        # Price 0 gold gift -> 免費
        g_zero = etree.fromstring(
            '<gift ts="13.0" uid="2" user="B" giftname="粉絲團燈牌" giftcount="1" cointype="金瓜子" price="0" />'
        )
        self.assertEqual(di._extract_event(g_zero)[5], '免費')

        # Guard formatting in ¥
        guard_el = etree.fromstring(
            '<guard ts="15.0" uid="3" user="C" giftname="舰长" count="1" price="198000" level="3" />'
        )
        ev_g = di._extract_event(guard_el)
        self.assertIsNotNone(ev_g)
        self.assertEqual(ev_g[0], 'guard')
        self.assertEqual(ev_g[5], 'Lv.3 · ¥198')

        # Guard multi-count formatting
        guard_multi = etree.fromstring(
            '<guard ts="16.0" uid="3" user="C" giftname="舰长" count="2" price="198000" level="3" />'
        )
        self.assertEqual(di._extract_event(guard_multi)[5], 'Lv.3 · ¥396')

        # SC formatting
        sc_el = etree.fromstring(
            '<sc ts="20.0" uid="4" user="D" price="30" time="60">hello</sc>'
        )
        self.assertEqual(di._extract_event(sc_el)[5], '¥30 · 60s')

        # Red pocket formatting (explicit attribute, legacy name, zero price)
        rp_attr = etree.fromstring(
            '<gift ts="21.0" uid="5" user="紅包老闆" giftname="自訂名" giftcount="1" cointype="金瓜子" price="10000" red_pocket="1" />'
        )
        self.assertEqual(di._extract_event(rp_attr)[5], '紅包 ¥10（不計入流水）')

        rp_legacy = etree.fromstring(
            '<gift ts="22.0" uid="6" user="老紅包" giftname="红包" giftcount="1" cointype="金瓜子" price="50000" />'
        )
        self.assertEqual(di._extract_event(rp_legacy)[5], '紅包 ¥50（不計入流水）')

        rp_zero = etree.fromstring(
            '<gift ts="23.0" uid="7" user="哔哩哔哩直播" giftname="福利红包" giftcount="1" cointype="金瓜子" price="0" />'
        )
        self.assertEqual(di._extract_event(rp_zero)[5], '紅包（不計入流水）')

    def test_summarize_danmaku_xml_guard_toast_pairing_and_revenue(self) -> None:
        di = _get_mods().danmaku_index
        xml_content = """<?xml version="1.0" encoding="UTF-8"?>
<i>
  <d p="1.0,1,25,16777215,1700000001000,0,abc,1" uid="10" user="觀眾A">早安</d>
  <gift ts="5.0" uid="11" user="送禮金" giftname="小花花" giftcount="20" cointype="金瓜子" price="100" />
  <gift ts="6.0" uid="12" user="紅包俠" giftname="人气红包" giftcount="1" cointype="金瓜子" price="10000" />
  <gift ts="7.0" uid="13" user="白嫖銀" giftname="辣条" giftcount="99" cointype="银瓜子" price="100" />
  <gift ts="8.0" uid="14" user="零元禮" giftname="免費禮" giftcount="3" cointype="金瓜子" price="0" />
  <sc ts="15.0" uid="15" user="SC老闆" price="30" time="60">加油</sc>
  <sc ts="16.0" uid="16" user="SC大老" price="50" time="120">棒棒</sc>

  <!-- Paired guard (list 198) + toast (actual paid 138) within 5s: must use 138 and NOT double count -->
  <guard ts="100.0" uid="20" user="打折艦長" giftname="舰长" count="1" price="198000" level="3" />
  <toast ts="102.5" uid="20" user="打折艦長" unit="月" count="1" price="138000" role="舰长" level="3">打折艦長 开通了舰长</toast>

  <!-- Unmatched guard (toast is >5s away with different uid): falls back to guard price*count / 1000 = 396 -->
  <guard ts="200.0" uid="21" user="無Toast艦長" giftname="舰长" count="2" price="198000" level="3" />

  <!-- Standalone V2-only toast (no guard element): must count into guard_count and guard_revenue_yuan = 1998 -->
  <toast ts="300.0" uid="22" user="純Toast提督" unit="月" count="1" price="1998000" role="提督" level="2">純Toast提督 开通了提督</toast>
</i>
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            xml_path = os.path.join(tmpdir, 'live.xml')
            with open(xml_path, 'wt', encoding='utf-8') as fh:
                fh.write(xml_content)

            summary = di.summarize_danmaku_xml(xml_path)
            self.assertIsNotNone(summary)
            self.assertEqual(summary.danmu_count, 1)
            self.assertEqual(summary.gift_count, 4)  # includes silver & 0-price in count
            self.assertEqual(summary.sc_count, 2)
            # 1 paired + 1 unmatched guard + 1 standalone toast = 3
            self.assertEqual(summary.guard_count, 3)

            # gift revenue: (20*100)/1000 = 2.0 (red pocket 10000, silver & 0 ignored)
            self.assertAlmostEqual(summary.gift_revenue_yuan, 2.0, places=2)
            # sc revenue: 30 + 50 = 80.0
            self.assertAlmostEqual(summary.sc_revenue_yuan, 80.0, places=2)
            # guard revenue: 138.0 (paired toast) + 396.0 (unmatched guard 198*2) + 1998.0 (standalone toast) = 2532.0
            self.assertAlmostEqual(summary.guard_revenue_yuan, 2532.0, places=2)
            # guard three-tier breakdown: 0 governor, 1 admiral (¥1998), 2 captains (¥138 + ¥396 = ¥534)
            self.assertEqual(summary.guard_governor_count, 0)
            self.assertEqual(summary.guard_admiral_count, 1)
            self.assertEqual(summary.guard_captain_count, 2)
            self.assertAlmostEqual(summary.guard_governor_revenue_yuan, 0.0, places=2)
            self.assertAlmostEqual(summary.guard_admiral_revenue_yuan, 1998.0, places=2)
            self.assertAlmostEqual(summary.guard_captain_revenue_yuan, 534.0, places=2)
            # total revenue: 2 + 80 + 2532 = 2614.0
            self.assertAlmostEqual(summary.total_revenue_yuan, 2614.0, places=2)
            # Red pocket sender & standalone toast user must be included in unique_user_keys
            self.assertIn('uid:12', summary.unique_user_keys)
            self.assertIn('uid:22', summary.unique_user_keys)

            # Audience search for red pocket must indicate excluded from revenue
            rp_matches = di.search_danmaku_xml_audience(xml_path, '紅包俠')
            self.assertEqual(len(rp_matches), 1)
            self.assertEqual(rp_matches[0].extra, '紅包 ¥10（不計入流水）')

            # Audience search must reflect paired toast paid price (¥138) and standalone toast (¥1998)
            paired_matches = di.search_danmaku_xml_audience(xml_path, '打折艦長')
            self.assertEqual(len(paired_matches), 1)
            self.assertEqual(paired_matches[0].extra, 'Lv.3 · ¥138')

            unmatched_matches = di.search_danmaku_xml_audience(xml_path, '無Toast艦長')
            self.assertEqual(len(unmatched_matches), 1)
            self.assertEqual(unmatched_matches[0].extra, 'Lv.3 · ¥396')

            toast_only_matches = di.search_danmaku_xml_audience(xml_path, '純Toast提督')
            self.assertEqual(len(toast_only_matches), 1)
            self.assertEqual(toast_only_matches[0].kind, 'guard')
            self.assertEqual(toast_only_matches[0].text, '提督')
            self.assertEqual(toast_only_matches[0].extra, 'Lv.2 · ¥1998')

    def test_guard_toast_outside_5s_window_not_paired(self) -> None:
        di = _get_mods().danmaku_index
        xml_content = """<?xml version="1.0" encoding="UTF-8"?>
<i>
  <guard ts="100.0" uid="30" user="間隔太遠" giftname="舰长" count="1" price="198000" level="3" />
  <toast ts="106.0" uid="30" user="間隔太遠" unit="月" count="1" price="138000" role="舰长" level="3">間隔太遠 开通了舰长</toast>
</i>
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            xml_path = os.path.join(tmpdir, 'far.xml')
            with open(xml_path, 'wt', encoding='utf-8') as fh:
                fh.write(xml_content)

            summary = di.summarize_danmaku_xml(xml_path)
            self.assertIsNotNone(summary)
            # >5s apart -> treated as separate guard (198) + standalone toast (138)
            self.assertEqual(summary.guard_count, 2)
            self.assertAlmostEqual(summary.guard_revenue_yuan, 336.0, places=2)
            self.assertAlmostEqual(summary.total_revenue_yuan, 336.0, places=2)


class TestHistoryStoreRevenueMigrationAndBackfill(unittest.TestCase):
    def setUp(self) -> None:
        _get_mods().danmaku_index.clear_danmaku_cache()

    def tearDown(self) -> None:
        _get_mods().danmaku_index.clear_danmaku_cache()

    def test_legacy_db_migration_and_auto_backfill(self) -> None:
        mods = _get_mods()
        HistoryStore = mods.HistoryStore

        legacy_schema = """
        CREATE TABLE recording_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            room_id INTEGER NOT NULL,
            user_name TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL DEFAULT '',
            area_name TEXT NOT NULL DEFAULT '',
            started_at REAL NOT NULL,
            ended_at REAL,
            last_heartbeat_at REAL NOT NULL,
            duration_sec REAL NOT NULL DEFAULT 0,
            total_size INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'recording',
            is_interrupted INTEGER NOT NULL DEFAULT 0,
            interrupted_reason TEXT NOT NULL DEFAULT '',
            postprocess_status TEXT NOT NULL DEFAULT 'none',
            postprocess_summary TEXT NOT NULL DEFAULT '',
            file_count INTEGER NOT NULL DEFAULT 0,
            avg_dl_rate REAL NOT NULL DEFAULT 0,
            avg_rec_rate REAL NOT NULL DEFAULT 0,
            peak_dl_rate REAL NOT NULL DEFAULT 0,
            peak_rec_rate REAL NOT NULL DEFAULT 0,
            interacting_users INTEGER,
            danmu_count INTEGER NOT NULL DEFAULT 0,
            sc_count INTEGER NOT NULL DEFAULT 0,
            guard_count INTEGER NOT NULL DEFAULT 0,
            gift_count INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE recording_session_files (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id INTEGER NOT NULL REFERENCES recording_sessions(id) ON DELETE CASCADE,
            room_id INTEGER NOT NULL,
            source_key TEXT NOT NULL UNIQUE,
            source_path TEXT NOT NULL,
            result_path TEXT NOT NULL DEFAULT '',
            file_size INTEGER NOT NULL DEFAULT 0,
            postprocess_status TEXT NOT NULL DEFAULT 'none',
            postprocess_error TEXT NOT NULL DEFAULT '',
            updated_at REAL NOT NULL
        );
        CREATE TABLE rate_metrics (
            ts REAL NOT NULL,
            room_id INTEGER NOT NULL,
            session_id INTEGER,
            resolution INTEGER NOT NULL DEFAULT 5,
            dl_rate REAL NOT NULL DEFAULT 0,
            rec_rate REAL NOT NULL DEFAULT 0,
            max_dl_rate REAL NOT NULL DEFAULT 0,
            max_rec_rate REAL NOT NULL DEFAULT 0,
            sample_count INTEGER NOT NULL DEFAULT 1
        );
        """

        xml_content = """<?xml version="1.0" encoding="UTF-8"?>
<i>
  <d p="1.0,1,25,16777215,1700000001000,0,abc,1" uid="100" user="觀眾1">嗨</d>
  <gift ts="2.0" uid="101" user="金禮人" giftname="小花花" giftcount="10" cointype="金瓜子" price="100" />
  <gift ts="3.0" uid="102" user="銀禮人" giftname="辣条" giftcount="5" cointype="银瓜子" price="100" />
  <sc ts="4.0" uid="103" user="醒目人" price="30" time="60">推推</sc>
  <guard ts="10.0" uid="104" user="上船人" giftname="舰长" count="1" price="198000" level="3" />
  <toast ts="11.0" uid="104" user="上船人" unit="月" count="1" price="138000" role="舰长" level="3">上船人 开通了舰长</toast>
</i>
"""

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, 'legacy_history.db')
            video_path = os.path.join(tmpdir, 'rec_001.flv')
            xml_path = os.path.join(tmpdir, 'rec_001.xml')

            with open(video_path, 'wb') as fh:
                fh.write(b'fake-flv')
            with open(xml_path, 'wt', encoding='utf-8') as fh:
                fh.write(xml_content)

            now_ts = time.time() - 600.0
            conn = sqlite3.connect(db_path)
            try:
                conn.executescript(legacy_schema)
                # Pre-existing session already has interacting_users set, but NO revenue columns yet
                conn.execute(
                    """
                    INSERT INTO recording_sessions (
                        id, room_id, user_name, title, area_name,
                        started_at, ended_at, last_heartbeat_at,
                        duration_sec, total_size, status, file_count,
                        interacting_users, danmu_count, sc_count, guard_count, gift_count
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        1,
                        5224688,
                        '舊庫主播',
                        '舊紀錄標題',
                        '雜談',
                        now_ts,
                        now_ts + 300.0,
                        now_ts + 300.0,
                        300.0,
                        1024,
                        'finished',
                        1,
                        5,
                        1,
                        1,
                        1,
                        2,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO recording_session_files (
                        session_id, room_id, source_key, source_path,
                        result_path, file_size, postprocess_status, postprocess_error, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        1,
                        5224688,
                        os.path.normcase(os.path.abspath(video_path)),
                        video_path,
                        '',
                        1024,
                        'none',
                        '',
                        now_ts + 300.0,
                    ),
                )
                conn.commit()
            finally:
                conn.close()

            store = HistoryStore(db_path, flush_window_sec=0.05)
            try:
                # 1. Verify revenue columns were migrated onto the legacy DB
                chk = sqlite3.connect(db_path)
                try:
                    cols = {
                        row[1]
                        for row in chk.execute('PRAGMA table_info(recording_sessions)').fetchall()
                    }
                    for col in (
                        'total_revenue_yuan',
                        'gift_revenue_yuan',
                        'sc_revenue_yuan',
                        'guard_revenue_yuan',
                    ):
                        self.assertIn(col, cols)
                    # Before query, revenue columns are NULL on legacy row
                    pre_row = chk.execute(
                        'SELECT total_revenue_yuan FROM recording_sessions WHERE id = 1'
                    ).fetchone()
                    self.assertIsNone(pre_row[0])
                finally:
                    chk.close()

                # 2. Querying list_sessions triggers auto-backfill when total_revenue_yuan IS NULL
                listed = store.list_sessions(room_id=5224688)
                self.assertEqual(len(listed['items']), 1)
                item = listed['items'][0]
                self.assertAlmostEqual(item['gift_revenue_yuan'], 1.0, places=2)
                self.assertAlmostEqual(item['sc_revenue_yuan'], 30.0, places=2)
                self.assertAlmostEqual(item['guard_revenue_yuan'], 138.0, places=2)
                self.assertAlmostEqual(item['total_revenue_yuan'], 169.0, places=2)

                # 3. Flush async writer and verify SQLite row was persisted
                self.assertTrue(store.flush(timeout=5.0))
                chk2 = sqlite3.connect(db_path)
                try:
                    persisted = chk2.execute(
                        """
                        SELECT total_revenue_yuan, gift_revenue_yuan,
                               sc_revenue_yuan, guard_revenue_yuan
                        FROM recording_sessions WHERE id = 1
                        """
                    ).fetchone()
                    self.assertIsNotNone(persisted)
                    self.assertAlmostEqual(persisted[0], 169.0, places=2)
                    self.assertAlmostEqual(persisted[1], 1.0, places=2)
                    self.assertAlmostEqual(persisted[2], 30.0, places=2)
                    self.assertAlmostEqual(persisted[3], 138.0, places=2)
                finally:
                    chk2.close()

                # 4. get_session_detail also exposes all 4 revenue fields
                detail = store.get_session_detail(1)
                self.assertIsNotNone(detail)
                self.assertAlmostEqual(detail['total_revenue_yuan'], 169.0, places=2)
                self.assertAlmostEqual(detail['gift_revenue_yuan'], 1.0, places=2)
                self.assertAlmostEqual(detail['sc_revenue_yuan'], 30.0, places=2)
                self.assertAlmostEqual(detail['guard_revenue_yuan'], 138.0, places=2)
            finally:
                store.close()


class TestDanmakuArchiveAndPeriodRevenueSummary(unittest.TestCase):
    def setUp(self) -> None:
        _get_mods().danmaku_index.clear_danmaku_cache()

    def tearDown(self) -> None:
        _get_mods().danmaku_index.clear_danmaku_cache()

    @staticmethod
    def _make_xml(
        *,
        uid: int = 1001,
        user: str = '鐵粉A',
        danmu_text: str = '主播好！',
        gift_price: int = 100,
        gift_count: int = 10,
        sc_price: int = 30,
        toast_price: int = 138000,
    ) -> str:
        parts = [
            '<?xml version="1.0" encoding="UTF-8"?>',
            '<i>',
            f'  <d p="10.0,1,25,16777215,1700000001000,0,{uid},1" uid="{uid}" user="{user}">{danmu_text}</d>',
        ]
        if gift_price > 0 and gift_count > 0:
            parts.append(
                f'  <gift ts="12.0" uid="{uid}" user="{user}" giftname="小花花" '
                f'giftcount="{gift_count}" cointype="金瓜子" price="{gift_price}" />'
            )
        if sc_price > 0:
            parts.append(
                f'  <sc ts="20.0" uid="{uid + 1}" user="醒目老闆" price="{sc_price}" time="60">推推</sc>'
            )
        if toast_price > 0:
            parts.append(
                f'  <guard ts="30.0" uid="{uid + 2}" user="航海艦長" giftname="舰长" '
                f'count="1" price="198000" level="3" />'
            )
            parts.append(
                f'  <toast ts="31.0" uid="{uid + 2}" user="航海艦長" unit="月" count="1" '
                f'price="{toast_price}" role="舰长" level="3">航海艦長 开通了舰长</toast>'
            )
        parts.append('</i>')
        return '\n'.join(parts)

    def test_danmaku_xml_gz_archive_and_fallback_after_delete(self) -> None:
        mods = _get_mods()
        di = mods.danmaku_index
        HistoryStore = mods.HistoryStore
        HistoryService = mods.HistoryService

        xml_body = self._make_xml(
            uid=5566,
            user='歸檔觀眾',
            danmu_text='刪掉原檔也要搜得到',
            gift_price=100,
            gift_count=20,  # ¥2.0
            sc_price=50,  # ¥50.0
            toast_price=138000,  # ¥138.0 -> total ¥190.0
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, 'history.db')
            video_path = os.path.join(tmpdir, 'live_001.flv')
            xml_path = os.path.join(tmpdir, 'live_001.xml')
            empty_xml = os.path.join(tmpdir, 'empty.xml')
            missing_xml = os.path.join(tmpdir, 'missing.xml')

            with open(video_path, 'wb') as fh:
                fh.write(b'video-bytes')
            with open(xml_path, 'wt', encoding='utf-8') as fh:
                fh.write(xml_body)
            with open(empty_xml, 'wb') as fh:
                fh.write(b'')

            expected_summary = di.summarize_danmaku_xml(xml_path)
            self.assertIsNotNone(expected_summary)

            store = HistoryStore(db_path, flush_window_sec=0.05)
            try:
                now_ts = time.time() - 60.0
                room_id = 778899
                sid = store.start_session(
                    room_id=room_id,
                    user_name='歸檔測試主播',
                    title='歸檔測試場次',
                    started_at=now_ts,
                )
                store.record_file(sid, room_id, video_path, file_size=11)
                store.finish_session(sid, status='finished', ended_at=now_ts + 60.0, duration_sec=60.0)
                self.assertTrue(store.flush(timeout=5.0))

                # Direct archive_session_danmaku_xmls ignores empty & missing sources cleanly
                archived = di.archive_session_danmaku_xmls(
                    [empty_xml, missing_xml, xml_path],
                    archive_dir=store.danmaku_archive_dir,
                    room_id=room_id,
                    session_id=sid,
                )
                self.assertEqual(len(archived), 1)
                gz_path = archived[0]
                self.assertTrue(gz_path.endswith(f'session_{sid}_0.xml.gz'))
                self.assertTrue(os.path.isfile(gz_path))
                self.assertGreater(os.path.getsize(gz_path), 0)
                # Ensure no leftover .tmp files
                room_archive_dir = os.path.join(store.danmaku_archive_dir, str(room_id))
                self.assertFalse(
                    any(name.endswith('.tmp') for name in os.listdir(room_archive_dir))
                )

                # Calling archive again does not overwrite existing non-empty archive
                mtime_before = os.stat(gz_path).st_mtime_ns
                archived_again = di.archive_session_danmaku_xmls(
                    [xml_path],
                    archive_dir=store.danmaku_archive_dir,
                    room_id=room_id,
                    session_id=sid,
                )
                self.assertEqual(archived_again, [gz_path])
                self.assertEqual(os.stat(gz_path).st_mtime_ns, mtime_before)

                # Delete original XML and clear cache -> everything still works from .xml.gz!
                os.remove(xml_path)
                di.clear_danmaku_cache()

                file_rows = [{'source_path': video_path, 'result_path': ''}]
                # Without archive coordinates -> empty (backward-compatible)
                self.assertEqual(di.discover_session_danmaku_xmls(file_rows), [])
                # With archive coordinates -> falls back to .xml.gz
                discovered = di.discover_session_danmaku_xmls(
                    file_rows,
                    archive_dir=store.danmaku_archive_dir,
                    room_id=room_id,
                    session_id=sid,
                )
                self.assertEqual(discovered, [gz_path])

                # summarize_danmaku_xml returns identical metrics from .xml.gz
                gz_summary = di.summarize_danmaku_xml(gz_path)
                self.assertEqual(gz_summary, expected_summary)

                # search_streamer_audience still matches UID & username from .xml.gz
                aud = store.search_streamer_audience(room_id, query='歸檔觀眾')
                self.assertEqual(aud['matched_session_count'], 1)
                self.assertEqual(aud['total_messages'], 2)  # 1 danmu + 1 gift
                self.assertEqual(aud['matched_users'][0]['uid'], '5566')
                self.assertEqual(aud['sessions'][0]['messages'][0]['text'], '刪掉原檔也要搜得到')

                # Corrupt .xml.gz is handled cleanly without raising
                corrupt_gz = os.path.join(tmpdir, 'corrupt.xml.gz')
                with open(corrupt_gz, 'wb') as fh:
                    fh.write(b'not-a-valid-gzip-stream')
                self.assertIsNone(di.summarize_danmaku_xml(corrupt_gz))

                # Also verify HistoryService._persist_session_danmaku_stats auto-archives
                video2 = os.path.join(tmpdir, 'live_002.flv')
                xml2 = os.path.join(tmpdir, 'live_002.xml')
                with open(video2, 'wb') as fh:
                    fh.write(b'video2')
                with open(xml2, 'wt', encoding='utf-8') as fh:
                    fh.write(self._make_xml(uid=9001, user='自動歸檔用戶', sc_price=100, toast_price=0, gift_price=0))
                sid2 = store.start_session(
                    room_id=room_id,
                    user_name='歸檔測試主播',
                    title='自動歸檔場次',
                    started_at=now_ts + 120.0,
                )
                store.record_file(sid2, room_id, video2, file_size=6)
                store.finish_session(sid2, status='finished', ended_at=now_ts + 180.0, duration_sec=60.0)
                self.assertTrue(store.flush(timeout=5.0))

                svc = HistoryService(store, task_manager=None, enabled=True)
                svc._persist_session_danmaku_stats(sid2, [video2], fallback_danmu_total=1, room_id=room_id)
                self.assertTrue(store.flush(timeout=5.0))
                os.remove(xml2)
                di.clear_danmaku_cache()

                aud2 = store.search_streamer_audience(room_id, query='自動歸檔用戶')
                self.assertEqual(aud2['matched_session_count'], 1)
                self.assertEqual(aud2['sessions'][0]['session_id'], sid2)
            finally:
                store.close()

    def test_list_sessions_period_revenue_summary_filters_and_backfill(self) -> None:
        mods = _get_mods()
        HistoryStore = mods.HistoryStore

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, 'period_list.db')
            store = HistoryStore(db_path, flush_window_sec=0.05)
            try:
                now_ts = time.time()
                day = 86400.0

                # Session 1 (2 days ago, room 1001, finished): XML-only (unbackfilled in DB!)
                # gift: 10*100/1000=1.0, sc: 30.0, guard(toast): 138.0 -> total 169.0
                v1 = os.path.join(tmpdir, 's1.flv')
                x1 = os.path.join(tmpdir, 's1.xml')
                with open(v1, 'wb') as fh:
                    fh.write(b'v1')
                with open(x1, 'wt', encoding='utf-8') as fh:
                    fh.write(self._make_xml(uid=1, gift_price=100, gift_count=10, sc_price=30, toast_price=138000))
                s1 = store.start_session(
                    room_id=1001, user_name='主播甲', title='近七天場次', started_at=now_ts - 2 * day
                )
                store.record_file(s1, 1001, v1, file_size=100)
                store.finish_session(s1, status='finished', ended_at=now_ts - 2 * day + 3600, duration_sec=3600)

                # Session 2 (15 days ago, room 1002, finished): XML-only (unbackfilled, tests cross-page backfill!)
                # gift: 5*1000/1000=5.0, sc: 50.0, guard: 0.0 -> total 55.0
                v2 = os.path.join(tmpdir, 's2.flv')
                x2 = os.path.join(tmpdir, 's2.xml')
                with open(v2, 'wb') as fh:
                    fh.write(b'v2')
                with open(x2, 'wt', encoding='utf-8') as fh:
                    fh.write(self._make_xml(uid=2, gift_price=1000, gift_count=5, sc_price=50, toast_price=0))
                s2 = store.start_session(
                    room_id=1002, user_name='主播乙', title='近三十天場次', started_at=now_ts - 15 * day
                )
                store.record_file(s2, 1002, v2, file_size=200)
                store.finish_session(s2, status='finished', ended_at=now_ts - 15 * day + 3600, duration_sec=3600)

                # Session 3 (60 days ago, room 1001, cancelled): persisted revenue in DB
                # gift: 20.0, sc: 100.0, guard: 198.0 -> total 318.0
                s3 = store.start_session(
                    room_id=1001, user_name='主播甲', title='六十天前舊場次', started_at=now_ts - 60 * day
                )
                store.finish_session(s3, status='cancelled', ended_at=now_ts - 60 * day + 1800, duration_sec=1800)
                store.update_session_danmaku_stats(
                    s3,
                    interacting_users=10,
                    danmu_count=20,
                    sc_count=1,
                    guard_count=1,
                    gift_count=2,
                    total_revenue_yuan=318.0,
                    gift_revenue_yuan=20.0,
                    sc_revenue_yuan=100.0,
                    guard_revenue_yuan=198.0,
                )

                # Session 4 (3 days ago, room 1001, finished): NO XML and NULL revenue (must NOT increment revenue_session_count)
                s4 = store.start_session(
                    room_id=1001, user_name='主播甲', title='無彈幕場次', started_at=now_ts - 3 * day
                )
                store.finish_session(s4, status='finished', ended_at=now_ts - 3 * day + 600, duration_sec=600)
                self.assertTrue(store.flush(timeout=5.0))

                # 1. 30-day window via start_ts WITH limit=1 (s2 is on page 2 & unbackfilled -> summary must still include BOTH s1 & s2!)
                res_30d = store.list_sessions(start_ts=now_ts - 30 * day, limit=1, offset=0)
                self.assertEqual(len(res_30d['items']), 1)
                self.assertEqual(res_30d['total'], 3)  # s1, s4, s2
                sum_30 = res_30d['summary']
                self.assertEqual(sum_30['revenue_session_count'], 2)
                self.assertAlmostEqual(sum_30['gift_revenue_yuan'], 6.0, places=2)
                self.assertAlmostEqual(sum_30['sc_revenue_yuan'], 80.0, places=2)
                self.assertAlmostEqual(sum_30['guard_revenue_yuan'], 138.0, places=2)
                self.assertAlmostEqual(sum_30['total_revenue_yuan'], 224.0, places=2)

                # Ensure lazy archive was also created for s1 and s2 during backfill
                self.assertTrue(store.flush(timeout=5.0))
                self.assertTrue(
                    os.path.isfile(os.path.join(store.danmaku_archive_dir, '1001', f'session_{s1}_0.xml.gz'))
                )
                self.assertTrue(
                    os.path.isfile(os.path.join(store.danmaku_archive_dir, '1002', f'session_{s2}_0.xml.gz'))
                )

                # 2. 7-day window via start_ts (only s1 has revenue; s4 has NULL revenue)
                res_7d = store.list_sessions(start_ts=now_ts - 7 * day)
                sum_7 = res_7d['summary']
                self.assertEqual(sum_7['revenue_session_count'], 1)
                self.assertAlmostEqual(sum_7['gift_revenue_yuan'], 1.0, places=2)
                self.assertAlmostEqual(sum_7['sc_revenue_yuan'], 30.0, places=2)
                self.assertAlmostEqual(sum_7['guard_revenue_yuan'], 138.0, places=2)
                self.assertAlmostEqual(sum_7['total_revenue_yuan'], 169.0, places=2)

                # 3. All-time (no start_ts): s1 + s2 + s3
                res_all = store.list_sessions()
                sum_all = res_all['summary']
                self.assertEqual(sum_all['revenue_session_count'], 3)
                self.assertAlmostEqual(sum_all['gift_revenue_yuan'], 26.0, places=2)
                self.assertAlmostEqual(sum_all['sc_revenue_yuan'], 180.0, places=2)
                self.assertAlmostEqual(sum_all['guard_revenue_yuan'], 336.0, places=2)
                self.assertAlmostEqual(sum_all['total_revenue_yuan'], 542.0, places=2)

                # 4. Filter by status='cancelled' & q='主播甲'
                res_cancelled = store.list_sessions(status='cancelled', q='主播甲')
                sum_c = res_cancelled['summary']
                self.assertEqual(sum_c['revenue_session_count'], 1)
                self.assertAlmostEqual(sum_c['total_revenue_yuan'], 318.0, places=2)

                # 5. days=7 matches 7-day start_ts result
                res_days_7 = store.list_sessions(days=7)
                self.assertEqual(res_days_7['summary']['revenue_session_count'], 1)
                self.assertAlmostEqual(res_days_7['summary']['total_revenue_yuan'], 169.0, places=2)
            finally:
                store.close()

    def test_get_streamer_history_period_revenue_summary(self) -> None:
        mods = _get_mods()
        HistoryStore = mods.HistoryStore

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, 'streamer_rev.db')
            store = HistoryStore(db_path, flush_window_sec=0.05)
            try:
                now_ts = time.time()
                day = 86400.0
                room_id = 888001

                # Session A (2 days ago): gift=2.0, sc=30.0, guard=138.0 -> total=170.0
                va = os.path.join(tmpdir, 'a.flv')
                xa = os.path.join(tmpdir, 'a.xml')
                with open(va, 'wb') as fh:
                    fh.write(b'va')
                with open(xa, 'wt', encoding='utf-8') as fh:
                    fh.write(self._make_xml(uid=11, gift_price=100, gift_count=20, sc_price=30, toast_price=138000))
                sa = store.start_session(room_id=room_id, user_name='流水主播', title='場A', started_at=now_ts - 2 * day)
                store.record_file(sa, room_id, va, file_size=50)
                store.finish_session(sa, status='finished', ended_at=now_ts - 2 * day + 1800, duration_sec=1800)

                # Session B (20 days ago): gift=10.0, sc=50.0, guard=0.0 -> total=60.0
                vb = os.path.join(tmpdir, 'b.flv')
                xb = os.path.join(tmpdir, 'b.xml')
                with open(vb, 'wb') as fh:
                    fh.write(b'vb')
                with open(xb, 'wt', encoding='utf-8') as fh:
                    fh.write(self._make_xml(uid=12, gift_price=1000, gift_count=10, sc_price=50, toast_price=0))
                sb = store.start_session(room_id=room_id, user_name='流水主播', title='場B', started_at=now_ts - 20 * day)
                store.record_file(sb, room_id, vb, file_size=50)
                store.finish_session(sb, status='finished', ended_at=now_ts - 20 * day + 1800, duration_sec=1800)

                # Session C (50 days ago): gift=5.0, sc=100.0, guard=1998.0 -> total=2103.0
                vc = os.path.join(tmpdir, 'c.flv')
                xc = os.path.join(tmpdir, 'c.xml')
                with open(vc, 'wb') as fh:
                    fh.write(b'vc')
                with open(xc, 'wt', encoding='utf-8') as fh:
                    fh.write(self._make_xml(uid=13, gift_price=500, gift_count=10, sc_price=100, toast_price=1998000))
                sc_sid = store.start_session(room_id=room_id, user_name='流水主播', title='場C', started_at=now_ts - 50 * day)
                store.record_file(sc_sid, room_id, vc, file_size=50)
                store.finish_session(sc_sid, status='finished', ended_at=now_ts - 50 * day + 1800, duration_sec=1800)

                # Session D (1 day ago): NO XML -> excluded from revenue_session_count
                sd = store.start_session(room_id=room_id, user_name='流水主播', title='場D無XML', started_at=now_ts - 1 * day)
                store.finish_session(sd, status='finished', ended_at=now_ts - 1 * day + 600, duration_sec=600)

                self.assertTrue(store.flush(timeout=5.0))

                # days=7 -> only Session A
                h7 = store.get_streamer_history(room_id, days=7)['summary']
                self.assertEqual(h7['revenue_session_count'], 1)
                self.assertAlmostEqual(h7['gift_revenue_yuan'], 2.0, places=2)
                self.assertAlmostEqual(h7['sc_revenue_yuan'], 30.0, places=2)
                self.assertAlmostEqual(h7['guard_revenue_yuan'], 138.0, places=2)
                self.assertAlmostEqual(h7['total_revenue_yuan'], 170.0, places=2)

                # days=30 -> Session A + B
                h30 = store.get_streamer_history(room_id, days=30)['summary']
                self.assertEqual(h30['revenue_session_count'], 2)
                self.assertAlmostEqual(h30['gift_revenue_yuan'], 12.0, places=2)
                self.assertAlmostEqual(h30['sc_revenue_yuan'], 80.0, places=2)
                self.assertAlmostEqual(h30['guard_revenue_yuan'], 138.0, places=2)
                self.assertAlmostEqual(h30['total_revenue_yuan'], 230.0, places=2)

                # days=None (all-time) -> Session A + B + C
                hall = store.get_streamer_history(room_id, days=None)['summary']
                self.assertEqual(hall['revenue_session_count'], 3)
                self.assertAlmostEqual(hall['gift_revenue_yuan'], 17.0, places=2)
                self.assertAlmostEqual(hall['sc_revenue_yuan'], 180.0, places=2)
                self.assertAlmostEqual(hall['guard_revenue_yuan'], 2136.0, places=2)
                self.assertAlmostEqual(hall['total_revenue_yuan'], 2333.0, places=2)

                # Empty / no-revenue room -> 0.0 and revenue_session_count == 0
                hempty = store.get_streamer_history(999999, days=30)['summary']
                self.assertEqual(hempty['revenue_session_count'], 0)
                self.assertEqual(hempty['total_revenue_yuan'], 0.0)
                self.assertEqual(hempty['gift_revenue_yuan'], 0.0)
                self.assertEqual(hempty['sc_revenue_yuan'], 0.0)
                self.assertEqual(hempty['guard_revenue_yuan'], 0.0)
            finally:
                store.close()

    def test_recording_session_not_prematurely_archived_and_stale_archive_refreshed(self) -> None:
        mods = _get_mods()
        di = mods.danmaku_index
        HistoryStore = mods.HistoryStore

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, 'history.db')
            store = HistoryStore(db_path)
            try:
                room_id = 23075997
                video_path = os.path.join(tmpdir, 'live_mid.m4s')
                xml_path = os.path.join(tmpdir, 'live_mid.xml')
                with open(video_path, 'wb') as fh:
                    fh.write(b'video')
                # Mid-stream partial XML (unclosed, only gifts worth ¥59.1, no guards yet)
                partial_xml = (
                    '<?xml version="1.0" encoding="UTF-8"?>\n<i>\n'
                    '  <d p="10.0,1,25,16777215,1700000010000,0,a,1" uid="101" user="早鳥觀眾">來了</d>\n'
                    '  <gift ts="20.0" uid="101" user="早鳥觀眾" giftname="花" giftcount="1" cointype="金瓜子" price="59100" />\n'
                )
                with open(xml_path, 'wt', encoding='utf-8') as fh:
                    fh.write(partial_xml)

                sid = store.start_session(
                    room_id=room_id,
                    user_name='測試主播',
                    title='錄製中場次',
                    started_at=time.time() - 3600.0,
                )
                store.record_file(sid, room_id, video_path, file_size=100)
                self.assertTrue(store.flush(timeout=5.0))

                # Viewing global history, streamer history, and audience search while still recording
                # must NOT create a premature partial archive in danmaku_archive/.
                store.list_sessions(limit=10)
                store.get_streamer_history(room_id)
                store.search_streamer_audience(room_id, query='早鳥觀眾')
                self.assertTrue(store.flush(timeout=5.0))

                gz_path = os.path.join(
                    store.danmaku_archive_dir, str(room_id), f'session_{sid}_0.xml.gz'
                )
                self.assertFalse(os.path.exists(gz_path))

                # Simulate an older partial archive existing on disk before stream finishes
                di.archive_session_danmaku_xmls(
                    [xml_path],
                    archive_dir=store.danmaku_archive_dir,
                    room_id=room_id,
                    session_id=sid,
                )
                self.assertTrue(os.path.isfile(gz_path))
                self.assertEqual(di.summarize_danmaku_xml(gz_path).guard_count, 0)

                # Stream finishes and writes 3 guards (¥198 * 3 = ¥594) + closing </i>
                full_xml = (
                    partial_xml
                    + '  <guard ts="5633.0" uid="201" user="艦長一" giftname="舰长" count="1" price="198000" level="3" />\n'
                    + '  <toast ts="5633.0" uid="201" user="艦長一" unit="月" count="1" price="198000" role="舰长" level="3">上艦</toast>\n'
                    + '  <guard ts="5643.0" uid="201" user="艦長一" giftname="舰长" count="1" price="198000" level="3" />\n'
                    + '  <toast ts="5643.0" uid="201" user="艦長一" unit="月" count="1" price="198000" role="舰长" level="3">上艦</toast>\n'
                    + '  <guard ts="11882.0" uid="202" user="艦長二" giftname="舰长" count="1" price="198000" level="3" />\n'
                    + '  <toast ts="11882.0" uid="202" user="艦長二" unit="月" count="1" price="198000" role="舰长" level="3">上艦</toast>\n'
                    + '</i>\n'
                )
                with open(xml_path, 'wt', encoding='utf-8') as fh:
                    fh.write(full_xml)

                store.finish_session(sid, status='finished', ended_at=time.time(), duration_sec=12000.0)
                self.assertTrue(store.flush(timeout=5.0))

                # Calling archive_session_danmaku_xmls after XML grew must refresh the stale .xml.gz
                di.archive_session_danmaku_xmls(
                    [xml_path],
                    archive_dir=store.danmaku_archive_dir,
                    room_id=room_id,
                    session_id=sid,
                )
                # Remove original XML (simulating user moving it to BililiveRecorder folder)
                os.remove(xml_path)
                di.clear_danmaku_cache()

                hist = store.get_streamer_history(room_id)
                sess = hist['sessions'][0]
                self.assertEqual(sess['guard_count'], 3)
                self.assertAlmostEqual(sess['guard_revenue_yuan'], 594.0, places=2)
                self.assertAlmostEqual(sess['gift_revenue_yuan'], 59.1, places=2)
                self.assertAlmostEqual(sess['total_revenue_yuan'], 653.1, places=2)
            finally:
                store.close()

    def test_truncated_archive_does_not_clobber_higher_stored_revenue(self) -> None:
        mods = _get_mods()
        di = mods.danmaku_index
        HistoryStore = mods.HistoryStore

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, 'history.db')
            store = HistoryStore(db_path)
            try:
                room_id = 638257
                video_path = os.path.join(tmpdir, 'live_trunc.m4s')
                xml_path = os.path.join(tmpdir, 'live_trunc.xml')
                with open(video_path, 'wb') as fh:
                    fh.write(b'video')
                partial_xml = (
                    '<?xml version="1.0" encoding="UTF-8"?>\n<i>\n'
                    '  <d p="10.0,1,25,16777215,1700000010000,0,a,1" uid="301" user="觀眾甲">hi</d>\n'
                    '  <gift ts="20.0" uid="301" user="觀眾甲" giftname="花" giftcount="1" cointype="金瓜子" price="2500" />\n'
                )
                with open(xml_path, 'wt', encoding='utf-8') as fh:
                    fh.write(partial_xml)

                sid = store.start_session(
                    room_id=room_id,
                    user_name='秋葵測試',
                    title='截斷保護測試',
                    started_at=time.time() - 7200.0,
                )
                store.record_file(sid, room_id, video_path, file_size=100)
                store.finish_session(sid, status='finished', ended_at=time.time(), duration_sec=7000.0)
                # DB already persisted complete finished stats (1 guard ¥168 + ¥156 SC + ¥2.5 gift = ¥326.5)
                store.update_session_danmaku_stats(
                    sid,
                    interacting_users=50,
                    danmu_count=300,
                    sc_count=9,
                    guard_count=1,
                    gift_count=48,
                    total_revenue_yuan=326.5,
                    gift_revenue_yuan=2.5,
                    sc_revenue_yuan=156.0,
                    guard_revenue_yuan=168.0,
                )
                self.assertTrue(store.flush(timeout=5.0))

                # Suppose only a truncated archive survived after original XML was moved
                di.archive_session_danmaku_xmls(
                    [xml_path],
                    archive_dir=store.danmaku_archive_dir,
                    room_id=room_id,
                    session_id=sid,
                )
                os.remove(xml_path)
                di.clear_danmaku_cache()

                hist = store.get_streamer_history(room_id)
                self.assertTrue(store.flush(timeout=5.0))
                sess = hist['sessions'][0]
                self.assertEqual(sess['guard_count'], 1)
                self.assertAlmostEqual(sess['guard_revenue_yuan'], 168.0, places=2)
                self.assertAlmostEqual(sess['total_revenue_yuan'], 326.5, places=2)
            finally:
                store.close()

    def test_red_pocket_xml_writer_and_real_gift_revenue(self) -> None:
        mods = _get_mods()
        DanmakuWriter = mods.DanmakuWriter
        di = mods.danmaku_index

        async def _write_xml(xml_path: str) -> None:
            async with DanmakuWriter(xml_path) as writer:
                await writer.write_metadata(
                    mods.Metadata(
                        user_name='紅包測試主播',
                        room_id=5566,
                        room_title='紅包流水驗證',
                        area='聊天',
                        parent_area='娛樂',
                        live_start_time=1700000000,
                        record_start_time=1700000000,
                        recorder='blrec test',
                    )
                )
                # Red pocket with red_pocket=True -> must emit red_pocket="1"
                await writer.write_gift_send_record(
                    mods.GiftSendRecord(
                        ts=10.0,
                        uid=701,
                        user='發紅包老闆',
                        giftname='电池红包',
                        giftcount=1,
                        cointype='gold',
                        price=100000,
                        red_pocket=True,
                    )
                )
                # Legacy red pocket without red_pocket attribute
                await writer.write_gift_send_record(
                    mods.GiftSendRecord(
                        ts=11.0,
                        uid=702,
                        user='舊檔紅包',
                        giftname='红包',
                        giftcount=1,
                        cointype='gold',
                        price=50000,
                        red_pocket=False,
                    )
                )
                # Real gold gift sent by viewer after grabbing red pocket -> counted!
                await writer.write_gift_send_record(
                    mods.GiftSendRecord(
                        ts=25.0,
                        uid=703,
                        user='送禮觀眾',
                        giftname='小花花',
                        giftcount=50,
                        cointype='gold',
                        price=100,
                        red_pocket=False,
                    )
                )

        with tempfile.TemporaryDirectory() as tmpdir:
            xml_path = os.path.join(tmpdir, 'rp_flow.xml')
            asyncio.run(_write_xml(xml_path))

            root = etree.parse(xml_path).getroot()
            gifts = root.findall('gift')
            self.assertEqual(len(gifts), 3)
            self.assertEqual(gifts[0].get('red_pocket'), '1')
            self.assertIsNone(gifts[1].get('red_pocket'))
            self.assertIsNone(gifts[2].get('red_pocket'))

            summary = di.summarize_danmaku_xml(xml_path)
            self.assertIsNotNone(summary)
            self.assertEqual(summary.gift_count, 3)
            self.assertEqual(len(summary.unique_user_keys), 3)
            # Only the 50 x 100 gold seeds (= ¥5) real gift counts
            self.assertAlmostEqual(summary.gift_revenue_yuan, 5.0, places=2)
            self.assertAlmostEqual(summary.total_revenue_yuan, 5.0, places=2)

            rp_hits = di.search_danmaku_xml_audience(xml_path, '發紅包老闆')
            self.assertEqual(len(rp_hits), 1)
            self.assertIn('不計入流水', rp_hits[0].extra)

    def test_guard_three_tiers_and_recalculate_all_danmaku_stats(self) -> None:
        mods = _get_mods()
        di = mods.danmaku_index
        HistoryStore = mods.HistoryStore

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, 'history.db')
            store = HistoryStore(db_path)
            try:
                room_id = 778899
                now_ts = time.time()

                # Session 1: XML with red pocket (¥100), real gift (¥5),
                # 1 governor (guard+toast paired ¥19998), 1 admiral (standalone toast ¥1998),
                # 1 captain (guard with empty level inferred from giftname ¥198)
                vid1 = os.path.join(tmpdir, 's1.m4s')
                xml1 = os.path.join(tmpdir, 's1.xml')
                with open(vid1, 'wb') as fh:
                    fh.write(b'v1')
                xml1_content = """<?xml version="1.0" encoding="UTF-8"?>
<i>
  <d p="1.0,1,25,16777215,1700000001000,0,a,1" uid="801" user="觀眾A">hi</d>
  <gift ts="5.0" uid="802" user="紅包俠" giftname="人气红包" giftcount="1" cointype="金瓜子" price="100000" red_pocket="1" />
  <gift ts="6.0" uid="803" user="真實送禮" giftname="小花花" giftcount="50" cointype="金瓜子" price="100" />
  <guard ts="10.0" uid="804" user="總督大老" giftname="总督" count="1" price="19998000" level="1" />
  <toast ts="12.0" uid="804" user="總督大老" unit="月" count="1" price="19998000" role="总督" level="1">總督大老 开通了总督</toast>
  <toast ts="20.0" uid="805" user="純提督" unit="月" count="1" price="1998000" role="提督" level="2">純提督 开通了提督</toast>
  <guard ts="30.0" uid="806" user="無等級艦長" giftname="舰长" count="1" price="198000" level="" />
</i>
"""
                with open(xml1, 'wt', encoding='utf-8') as fh:
                    fh.write(xml1_content)

                s1 = store.start_session(
                    room_id=room_id,
                    user_name='航海測試主播',
                    title='含舊紅包灌水場次',
                    started_at=now_ts - 7200.0,
                )
                store.record_file(s1, room_id, vid1, file_size=200)
                store.finish_session(s1, status='finished', ended_at=now_ts - 3600.0, duration_sec=3600.0)
                # Simulate old DB state: red pocket ¥100 was inflated into gift_revenue_yuan, and 3-tier cols are 0
                store.update_session_danmaku_stats(
                    s1,
                    interacting_users=6,
                    danmu_count=1,
                    sc_count=0,
                    guard_count=3,
                    gift_count=2,
                    total_revenue_yuan=22299.0,  # 105 gift + 22194 guard
                    gift_revenue_yuan=105.0,
                    sc_revenue_yuan=0.0,
                    guard_revenue_yuan=22194.0,
                )

                # Session 2: Legacy finished session with NO XML on disk/archive
                s2 = store.start_session(
                    room_id=room_id,
                    user_name='航海測試主播',
                    title='無XML舊場次',
                    started_at=now_ts - 14400.0,
                )
                store.finish_session(s2, status='finished', ended_at=now_ts - 10800.0, duration_sec=3600.0)
                store.update_session_danmaku_stats(
                    s2,
                    interacting_users=10,
                    danmu_count=20,
                    sc_count=0,
                    guard_count=2,
                    gift_count=0,
                    total_revenue_yuan=396.0,
                    gift_revenue_yuan=0.0,
                    sc_revenue_yuan=0.0,
                    guard_revenue_yuan=396.0,
                )

                # Session 3: Active recording session (must be skipped by recalculate_all_danmaku_stats)
                s3 = store.start_session(
                    room_id=room_id,
                    user_name='航海測試主播',
                    title='錄製中場次',
                    started_at=now_ts - 60.0,
                )
                self.assertTrue(store.flush(timeout=5.0))

                # Run full recalculation
                recalc = store.recalculate_all_danmaku_stats()
                self.assertEqual(
                    recalc,
                    {'total': 2, 'updated': 1, 'skipped_no_xml': 1, 'skipped_truncated': 0},
                )

                # Verify list_sessions returns updated 3-tier fields and corrected revenue
                listed = store.list_sessions(room_id=room_id)
                by_id = {it['id']: it for it in listed['items']}
                it1 = by_id[s1]
                self.assertAlmostEqual(it1['gift_revenue_yuan'], 5.0, places=2)
                self.assertAlmostEqual(it1['guard_revenue_yuan'], 22194.0, places=2)
                self.assertAlmostEqual(it1['total_revenue_yuan'], 22199.0, places=2)
                self.assertEqual(it1['guard_count'], 3)
                self.assertEqual(it1['guard_governor_count'], 1)
                self.assertEqual(it1['guard_admiral_count'], 1)
                self.assertEqual(it1['guard_captain_count'], 1)
                self.assertAlmostEqual(it1['guard_governor_revenue_yuan'], 19998.0, places=2)
                self.assertAlmostEqual(it1['guard_admiral_revenue_yuan'], 1998.0, places=2)
                self.assertAlmostEqual(it1['guard_captain_revenue_yuan'], 198.0, places=2)

                # Legacy session without XML preserves guard_count=2 & guard_revenue_yuan=396.0
                it2 = by_id[s2]
                self.assertEqual(it2['guard_count'], 2)
                self.assertEqual(it2['guard_governor_count'], 0)
                self.assertEqual(it2['guard_admiral_count'], 0)
                self.assertEqual(it2['guard_captain_count'], 0)
                self.assertAlmostEqual(it2['guard_revenue_yuan'], 396.0, places=2)
                self.assertAlmostEqual(it2['total_revenue_yuan'], 396.0, places=2)

                # list_sessions summary aggregates 3-tier counts & revenues
                lsum = listed['summary']
                self.assertEqual(lsum['guard_governor_count'], 1)
                self.assertEqual(lsum['guard_admiral_count'], 1)
                self.assertEqual(lsum['guard_captain_count'], 1)
                self.assertAlmostEqual(lsum['guard_governor_revenue_yuan'], 19998.0, places=2)
                self.assertAlmostEqual(lsum['guard_admiral_revenue_yuan'], 1998.0, places=2)
                self.assertAlmostEqual(lsum['guard_captain_revenue_yuan'], 198.0, places=2)
                self.assertAlmostEqual(lsum['total_revenue_yuan'], 22595.0, places=2)

                # get_streamer_history returns 3-tier fields in both summary and sessions
                hist = store.get_streamer_history(room_id)
                hsum = hist['summary']
                self.assertEqual(hsum['guard_governor_count'], 1)
                self.assertEqual(hsum['guard_admiral_count'], 1)
                self.assertEqual(hsum['guard_captain_count'], 1)
                self.assertAlmostEqual(hsum['guard_governor_revenue_yuan'], 19998.0, places=2)
                self.assertAlmostEqual(hsum['guard_admiral_revenue_yuan'], 1998.0, places=2)
                self.assertAlmostEqual(hsum['guard_captain_revenue_yuan'], 198.0, places=2)
                self.assertAlmostEqual(hsum['gift_revenue_yuan'], 5.0, places=2)

                hs_by_id = {s['id']: s for s in hist['sessions']}
                self.assertEqual(hs_by_id[s1]['guard_governor_count'], 1)
                self.assertEqual(hs_by_id[s1]['guard_admiral_count'], 1)
                self.assertEqual(hs_by_id[s1]['guard_captain_count'], 1)
                self.assertEqual(hs_by_id[s2]['guard_count'], 2)
                self.assertEqual(hs_by_id[s2]['guard_captain_count'], 0)
                self.assertIn(s3, hs_by_id)
            finally:
                store.close()

    def test_guard_months_and_annual_flag_end_to_end(self) -> None:
        from blrec.history.danmaku_index import summarize_danmaku_xml
        from blrec.history.store import HistoryStore

        with tempfile.TemporaryDirectory() as tmpdir:
            # 1) 1x 12-month annual captain (2046元) + 2x single-month captains (138元 + 198元)
            xml_mixed = os.path.join(tmpdir, 'mixed_annual.xml')
            with open(xml_mixed, 'w', encoding='utf-8') as f:
                f.write(
                    '<?xml version="1.0" encoding="UTF-8"?><i>\n'
                    '  <guard ts="10.0" uid="101" user="AnnualUser" level="3" count="12" price="198000" giftname="舰长"/>\n'
                    '  <toast ts="10.5" uid="101" user="AnnualUser" level="3" count="12" unit="月" price="2046000" role="舰长"/>\n'
                    '  <guard ts="20.0" uid="102" user="RenewUser" level="3" count="1" price="198000" giftname="舰长"/>\n'
                    '  <toast ts="20.2" uid="102" user="RenewUser" level="3" count="1" unit="月" price="138000" role="舰长"/>\n'
                    '  <guard ts="30.0" uid="103" user="NormalUser" level="3" count="1" price="198000" giftname="舰长"/>\n'
                    '  <toast ts="30.3" uid="103" user="NormalUser" level="3" count="1" unit="月" price="198000" role="舰长"/>\n'
                    '</i>\n'
                )

            s_mixed = summarize_danmaku_xml(xml_mixed)
            self.assertIsNotNone(s_mixed)
            assert s_mixed is not None
            self.assertEqual(s_mixed.guard_count, 3)
            self.assertEqual(s_mixed.guard_captain_count, 3)
            self.assertEqual(s_mixed.guard_months, 14)
            self.assertTrue(s_mixed.guard_has_annual)
            self.assertAlmostEqual(s_mixed.guard_revenue_yuan, 2382.0, places=2)

            # 2) unit="年" with count="1" => 12 months & guard_has_annual=True
            xml_unit_year = os.path.join(tmpdir, 'unit_year.xml')
            with open(xml_unit_year, 'w', encoding='utf-8') as f:
                f.write(
                    '<?xml version="1.0" encoding="UTF-8"?><i>\n'
                    '  <toast ts="15.0" uid="201" user="YearUser" level="3" count="1" unit="年" price="2046000" role="舰长"/>\n'
                    '</i>\n'
                )

            s_year = summarize_danmaku_xml(xml_unit_year)
            self.assertIsNotNone(s_year)
            assert s_year is not None
            self.assertEqual(s_year.guard_count, 1)
            self.assertEqual(s_year.guard_months, 12)
            self.assertTrue(s_year.guard_has_annual)

            # 3) All single-month guards => guard_months == guard_count & guard_has_annual=False
            xml_monthly = os.path.join(tmpdir, 'monthly_only.xml')
            with open(xml_monthly, 'w', encoding='utf-8') as f:
                f.write(
                    '<?xml version="1.0" encoding="UTF-8"?><i>\n'
                    '  <guard ts="10.0" uid="301" user="M1" level="3" count="1" price="198000" giftname="舰长"/>\n'
                    '  <toast ts="10.2" uid="301" user="M1" level="3" count="1" unit="月" price="198000" role="舰长"/>\n'
                    '  <guard ts="20.0" uid="302" user="M2" level="3" count="1" price="198000" giftname="舰长"/>\n'
                    '  <toast ts="20.2" uid="302" user="M2" level="3" count="1" unit="月" price="138000" role="舰长"/>\n'
                    '</i>\n'
                )

            s_monthly = summarize_danmaku_xml(xml_monthly)
            self.assertIsNotNone(s_monthly)
            assert s_monthly is not None
            self.assertEqual(s_monthly.guard_count, 2)
            self.assertEqual(s_monthly.guard_months, 2)
            self.assertFalse(s_monthly.guard_has_annual)

            # 4) End-to-end via HistoryStore: recalculate_all_danmaku_stats, list_sessions, get_streamer_history
            db_path = os.path.join(tmpdir, 'history.db')
            store = HistoryStore(db_path)
            try:
                room_id = 778899
                now = time.time()
                sid1 = store.start_session(
                    room_id=room_id,
                    user_name='AnnualStreamer',
                    title='Annual Live',
                    started_at=now - 7200,
                )
                store.record_file(sid1, room_id, xml_mixed, file_size=1024)
                store.finish_session(
                    sid1,
                    status='finished',
                    ended_at=now - 5400,
                    duration_sec=1800.0,
                )

                sid2 = store.start_session(
                    room_id=room_id,
                    user_name='AnnualStreamer',
                    title='Monthly Live',
                    started_at=now - 3600,
                )
                store.record_file(sid2, room_id, xml_monthly, file_size=1024)
                store.finish_session(
                    sid2,
                    status='finished',
                    ended_at=now - 1800,
                    duration_sec=1800.0,
                )
                store.flush(timeout=5.0)

                recalc = store.recalculate_all_danmaku_stats()
                self.assertEqual(
                    recalc,
                    {'total': 2, 'updated': 2, 'skipped_no_xml': 0, 'skipped_truncated': 0},
                )

                listed = store.list_sessions(room_id=room_id)
                by_id = {it['id']: it for it in listed['items']}
                self.assertEqual(by_id[sid1]['guard_count'], 3)
                self.assertEqual(by_id[sid1]['guard_months'], 14)
                self.assertIs(by_id[sid1]['guard_has_annual'], True)
                self.assertAlmostEqual(by_id[sid1]['guard_revenue_yuan'], 2382.0, places=2)

                self.assertEqual(by_id[sid2]['guard_count'], 2)
                self.assertEqual(by_id[sid2]['guard_months'], 2)
                self.assertIs(by_id[sid2]['guard_has_annual'], False)

                lsum = listed['summary']
                self.assertEqual(lsum['guard_months'], 16)
                self.assertIs(lsum['guard_has_annual'], True)

                hist = store.get_streamer_history(room_id)
                hsum = hist['summary']
                self.assertEqual(hsum['guard_count'], 5)
                self.assertEqual(hsum['guard_months'], 16)
                self.assertIs(hsum['guard_has_annual'], True)

                hs_by_id = {s['id']: s for s in hist['sessions']}
                self.assertEqual(hs_by_id[sid1]['guard_months'], 14)
                self.assertIs(hs_by_id[sid1]['guard_has_annual'], True)
                self.assertEqual(hs_by_id[sid2]['guard_months'], 2)
                self.assertIs(hs_by_id[sid2]['guard_has_annual'], False)
            finally:
                store.close()

    def test_guard_months_and_annual_isolated_per_tier(self) -> None:
        from blrec.history.danmaku_index import summarize_danmaku_xml
        from blrec.history.store import HistoryStore

        with tempfile.TemporaryDirectory() as tmpdir:
            # Session 1: 1x single-month admiral + 1x 12-month annual captain + 1x single-month captain
            xml_mixed_tiers = os.path.join(tmpdir, 'mixed_tiers.xml')
            with open(xml_mixed_tiers, 'w', encoding='utf-8') as f:
                f.write(
                    '<?xml version="1.0" encoding="UTF-8"?><i>\n'
                    '  <guard ts="10.0" uid="501" user="Adm1" level="2" count="1" price="1998000" giftname="提督"/>\n'
                    '  <toast ts="10.2" uid="501" user="Adm1" level="2" count="1" unit="月" price="1998000" role="提督"/>\n'
                    '  <guard ts="20.0" uid="502" user="CapAnnual" level="3" count="12" price="198000" giftname="舰长"/>\n'
                    '  <toast ts="20.2" uid="502" user="CapAnnual" level="3" count="12" unit="月" price="2046000" role="舰长"/>\n'
                    '  <guard ts="30.0" uid="503" user="Cap1" level="3" count="1" price="198000" giftname="舰长"/>\n'
                    '  <toast ts="30.2" uid="503" user="Cap1" level="3" count="1" unit="月" price="198000" role="舰长"/>\n'
                    '</i>\n'
                )

            s1 = summarize_danmaku_xml(xml_mixed_tiers)
            self.assertIsNotNone(s1)
            assert s1 is not None
            self.assertEqual(s1.guard_admiral_count, 1)
            self.assertEqual(s1.guard_admiral_months, 1)
            self.assertFalse(s1.guard_admiral_has_annual)
            self.assertEqual(s1.guard_captain_count, 2)
            self.assertEqual(s1.guard_captain_months, 13)
            self.assertTrue(s1.guard_captain_has_annual)
            self.assertEqual(s1.guard_governor_count, 0)
            self.assertEqual(s1.guard_governor_months, 0)
            self.assertFalse(s1.guard_governor_has_annual)
            self.assertEqual(s1.guard_months, 14)
            self.assertTrue(s1.guard_has_annual)

            # Session 2: 1x 12-month annual admiral (via <guard>+<toast>)
            xml_annual_admiral = os.path.join(tmpdir, 'annual_admiral.xml')
            with open(xml_annual_admiral, 'w', encoding='utf-8') as f:
                f.write(
                    '<?xml version="1.0" encoding="UTF-8"?><i>\n'
                    '  <guard ts="15.0" uid="601" user="AdmYear" level="2" count="12" price="1998000" giftname="提督"/>\n'
                    '  <toast ts="15.2" uid="601" user="AdmYear" level="2" count="12" unit="月" price="20000000" role="提督"/>\n'
                    '</i>\n'
                )

            # Session 3: 1x 12-month annual governor (standalone <toast> fallback without <guard>)
            xml_annual_governor = os.path.join(tmpdir, 'annual_governor.xml')
            with open(xml_annual_governor, 'w', encoding='utf-8') as f:
                f.write(
                    '<?xml version="1.0" encoding="UTF-8"?><i>\n'
                    '  <toast ts="25.0" uid="701" user="GovYear" level="1" count="1" unit="年" price="200000000" role="总督"/>\n'
                    '</i>\n'
                )

            db_path = os.path.join(tmpdir, 'tier_history.db')
            store = HistoryStore(db_path)
            try:
                room_id = 889900
                now = time.time()
                sid1 = store.start_session(
                    room_id=room_id, user_name='TierStreamer', title='Mixed', started_at=now - 10800
                )
                store.record_file(sid1, room_id, xml_mixed_tiers, file_size=512)
                store.finish_session(sid1, status='finished', ended_at=now - 9000, duration_sec=1800.0)

                sid2 = store.start_session(
                    room_id=room_id, user_name='TierStreamer', title='AnnualAdm', started_at=now - 7200
                )
                store.record_file(sid2, room_id, xml_annual_admiral, file_size=512)
                store.finish_session(sid2, status='finished', ended_at=now - 5400, duration_sec=1800.0)

                sid3 = store.start_session(
                    room_id=room_id, user_name='TierStreamer', title='AnnualGov', started_at=now - 3600
                )
                store.record_file(sid3, room_id, xml_annual_governor, file_size=512)
                store.finish_session(sid3, status='finished', ended_at=now - 1800, duration_sec=1800.0)
                store.flush(timeout=5.0)

                store.recalculate_all_danmaku_stats()
                listed = store.list_sessions(room_id=room_id)
                by_id = {it['id']: it for it in listed['items']}

                # Session 1: only captain has annual, admiral is single-month
                self.assertEqual(by_id[sid1]['guard_admiral_count'], 1)
                self.assertEqual(by_id[sid1]['guard_admiral_months'], 1)
                self.assertIs(by_id[sid1]['guard_admiral_has_annual'], False)
                self.assertEqual(by_id[sid1]['guard_captain_count'], 2)
                self.assertEqual(by_id[sid1]['guard_captain_months'], 13)
                self.assertIs(by_id[sid1]['guard_captain_has_annual'], True)
                self.assertEqual(by_id[sid1]['guard_governor_months'], 0)
                self.assertIs(by_id[sid1]['guard_governor_has_annual'], False)

                # Session 2: only admiral has annual
                self.assertEqual(by_id[sid2]['guard_admiral_months'], 12)
                self.assertIs(by_id[sid2]['guard_admiral_has_annual'], True)
                self.assertEqual(by_id[sid2]['guard_governor_months'], 0)
                self.assertIs(by_id[sid2]['guard_governor_has_annual'], False)
                self.assertEqual(by_id[sid2]['guard_captain_months'], 0)
                self.assertIs(by_id[sid2]['guard_captain_has_annual'], False)

                # Session 3: only governor has annual
                self.assertEqual(by_id[sid3]['guard_governor_months'], 12)
                self.assertIs(by_id[sid3]['guard_governor_has_annual'], True)
                self.assertEqual(by_id[sid3]['guard_admiral_months'], 0)
                self.assertIs(by_id[sid3]['guard_admiral_has_annual'], False)
                self.assertEqual(by_id[sid3]['guard_captain_months'], 0)
                self.assertIs(by_id[sid3]['guard_captain_has_annual'], False)

                # list_sessions summary
                lsum = listed['summary']
                self.assertEqual(lsum['guard_months'], 38)
                self.assertIs(lsum['guard_has_annual'], True)
                self.assertEqual(lsum['guard_governor_months'], 12)
                self.assertEqual(lsum['guard_admiral_months'], 13)
                self.assertEqual(lsum['guard_captain_months'], 13)
                self.assertIs(lsum['guard_governor_has_annual'], True)
                self.assertIs(lsum['guard_admiral_has_annual'], True)
                self.assertIs(lsum['guard_captain_has_annual'], True)

                # get_streamer_history summary
                hist = store.get_streamer_history(room_id)
                hsum = hist['summary']
                self.assertEqual(hsum['guard_months'], 38)
                self.assertIs(hsum['guard_has_annual'], True)
                self.assertEqual(hsum['guard_governor_months'], 12)
                self.assertEqual(hsum['guard_admiral_months'], 13)
                self.assertEqual(hsum['guard_captain_months'], 13)
                self.assertIs(hsum['guard_governor_has_annual'], True)
                self.assertIs(hsum['guard_admiral_has_annual'], True)
                self.assertIs(hsum['guard_captain_has_annual'], True)
            finally:
                store.close()

    def test_legacy_official_red_pocket_without_attr_excluded_from_revenue(self) -> None:
        from blrec.history.danmaku_index import (
            search_danmaku_xml_audience,
            summarize_danmaku_xml,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            xml_path = os.path.join(tmpdir, 'legacy_official_rp.xml')
            with open(xml_path, 'w', encoding='utf-8') as f:
                f.write(
                    '<?xml version="1.0" encoding="UTF-8"?><i>\n'
                    '  <gift ts="10.0" uid="9617619" user="哔哩哔哩直播" giftname="红包" giftcount="1" cointype="金瓜子" price="150000"/>\n'
                    '  <gift ts="315.0" uid="1001" user="觀眾甲" giftname="疯狂应援" giftcount="1" cointype="金瓜子" price="10000"/>\n'
                    '</i>\n'
                )

            summary = summarize_danmaku_xml(xml_path)
            self.assertIsNotNone(summary)
            assert summary is not None
            self.assertAlmostEqual(summary.gift_revenue_yuan, 10.0, places=2)
            self.assertAlmostEqual(summary.total_revenue_yuan, 10.0, places=2)
            self.assertEqual(summary.gift_count, 2)

            matches = search_danmaku_xml_audience(xml_path, '哔哩哔哩直播')
            self.assertEqual(len(matches), 1)
            self.assertIn('不計入流水', matches[0].extra)

    def test_recalculate_all_skips_truncated_xml(self) -> None:
        from blrec.history.store import HistoryStore

        with tempfile.TemporaryDirectory() as tmpdir:
            trunc_xml = os.path.join(tmpdir, 'truncated_session.xml')
            with open(trunc_xml, 'w', encoding='utf-8') as f:
                f.write(
                    '<?xml version="1.0" encoding="UTF-8"?><i>\n'
                    '  <d p="1.0,1,25,16777215,1700000001,0,0,0" uid="1001" user="U1">hello</d>\n'
                    '  <d p="2.0,1,25,16777215,1700000002,0,0,0" uid="1002" user="U2">world</d>\n'
                    '  <gift ts="3.0" uid="1001" user="U1" giftname="小花花" giftcount="1" cointype="金瓜子" price="5000"/>\n'
                    '</i>\n'
                )

            db_path = os.path.join(tmpdir, 'history.db')
            store = HistoryStore(db_path)
            try:
                room_id = 889900
                now = time.time()
                sid = store.start_session(
                    room_id=room_id,
                    user_name='TruncStreamer',
                    title='Truncated Live',
                    started_at=now - 3600,
                )
                store.record_file(sid, room_id, trunc_xml, file_size=512)
                store.finish_session(
                    sid,
                    status='finished',
                    ended_at=now - 1800,
                    duration_sec=1800.0,
                )
                store.update_session_danmaku_stats(
                    sid,
                    interacting_users=120,
                    danmu_count=1000,
                    sc_count=0,
                    guard_count=0,
                    gift_count=10,
                    total_revenue_yuan=500.0,
                    gift_revenue_yuan=500.0,
                    sc_revenue_yuan=0.0,
                    guard_revenue_yuan=0.0,
                )
                self.assertTrue(store.flush(timeout=5.0))

                recalc = store.recalculate_all_danmaku_stats()
                self.assertEqual(recalc['skipped_truncated'], 1)
                self.assertEqual(recalc['updated'], 0)
                self.assertEqual(
                    recalc,
                    {'total': 1, 'updated': 0, 'skipped_no_xml': 0, 'skipped_truncated': 1},
                )

                listed = store.list_sessions(room_id=room_id)
                self.assertEqual(len(listed['items']), 1)
                it = listed['items'][0]
                self.assertEqual(it['danmu_count'], 1000)
                self.assertAlmostEqual(it['total_revenue_yuan'], 500.0, places=2)
                self.assertAlmostEqual(it['gift_revenue_yuan'], 500.0, places=2)
            finally:
                store.close()

    def test_guard_tier_annual_count_and_summary(self) -> None:
        from blrec.history.danmaku_index import summarize_danmaku_xml
        from blrec.history.store import HistoryStore

        with tempfile.TemporaryDirectory() as tmpdir:
            # Session 1: 2 monthly captains + 1 annual captain (count=3, annual=1, months=14)
            #            + 1 monthly admiral + 1 annual admiral (count=2, annual=1, months=13)
            xml1 = os.path.join(tmpdir, 'guard_mix_1.xml')
            with open(xml1, 'w', encoding='utf-8') as f:
                f.write(
                    '<?xml version="1.0" encoding="UTF-8"?><i>\n'
                    '  <guard ts="10.0" uid="101" user="船員A" giftname="舰长" count="1" price="198000" level="3"/>\n'
                    '  <guard ts="20.0" uid="102" user="船員B" giftname="舰长" count="1" price="198000" level="3"/>\n'
                    '  <guard ts="30.0" uid="103" user="年艦C" giftname="舰长" count="12" price="198000" level="3"/>\n'
                    '  <toast ts="30.5" uid="103" user="年艦C" unit="年" count="1" price="1980000" role="舰长" level="3">年艦C 开通了年费舰长</toast>\n'
                    '  <guard ts="40.0" uid="104" user="提督D" giftname="提督" count="1" price="1998000" level="2"/>\n'
                    '  <guard ts="50.0" uid="105" user="年提E" giftname="提督" count="12" price="1998000" level="2"/>\n'
                    '</i>\n'
                )

            # Session 2: toast-only fallback with 2 annual governors + 1 annual captain
            xml2 = os.path.join(tmpdir, 'guard_mix_2.xml')
            with open(xml2, 'w', encoding='utf-8') as f:
                f.write(
                    '<?xml version="1.0" encoding="UTF-8"?><i>\n'
                    '  <toast ts="10.0" uid="201" user="年總A" unit="年" count="1" price="199980000" role="总督" level="1">年總A 开通了总督</toast>\n'
                    '  <toast ts="20.0" uid="202" user="年總B" unit="月" count="12" price="199980000" role="总督" level="1">年總B 开通了总督</toast>\n'
                    '  <toast ts="30.0" uid="203" user="年艦F" unit="年" count="1" price="1980000" role="舰长" level="3">年艦F 开通了舰长</toast>\n'
                    '</i>\n'
                )

            s1_sum = summarize_danmaku_xml(xml1)
            self.assertIsNotNone(s1_sum)
            assert s1_sum is not None
            self.assertEqual(s1_sum.guard_captain_count, 3)
            self.assertEqual(s1_sum.guard_captain_annual_count, 1)
            self.assertEqual(s1_sum.guard_captain_months, 14)
            self.assertTrue(s1_sum.guard_captain_has_annual)
            self.assertEqual(s1_sum.guard_admiral_count, 2)
            self.assertEqual(s1_sum.guard_admiral_annual_count, 1)
            self.assertEqual(s1_sum.guard_admiral_months, 13)
            self.assertTrue(s1_sum.guard_admiral_has_annual)
            self.assertEqual(s1_sum.guard_governor_annual_count, 0)

            s2_sum = summarize_danmaku_xml(xml2)
            self.assertIsNotNone(s2_sum)
            assert s2_sum is not None
            self.assertEqual(s2_sum.guard_governor_count, 2)
            self.assertEqual(s2_sum.guard_governor_annual_count, 2)
            self.assertEqual(s2_sum.guard_governor_months, 24)
            self.assertTrue(s2_sum.guard_governor_has_annual)
            self.assertEqual(s2_sum.guard_captain_count, 1)
            self.assertEqual(s2_sum.guard_captain_annual_count, 1)
            self.assertEqual(s2_sum.guard_captain_months, 12)

            db_path = os.path.join(tmpdir, 'history.db')
            store = HistoryStore(db_path)
            try:
                room_id = 778899
                now = time.time()
                sid1 = store.start_session(
                    room_id=room_id, user_name='AnnualStreamer', title='S1', started_at=now - 7200
                )
                store.record_file(sid1, room_id, xml1, file_size=512)
                store.finish_session(sid1, status='finished', ended_at=now - 3600, duration_sec=3600.0)

                sid2 = store.start_session(
                    room_id=room_id, user_name='AnnualStreamer', title='S2', started_at=now - 3000
                )
                store.record_file(sid2, room_id, xml2, file_size=512)
                store.finish_session(sid2, status='finished', ended_at=now - 600, duration_sec=2400.0)
                self.assertTrue(store.flush(timeout=5.0))

                # list_sessions triggers backfill and aggregates summary
                listed = store.list_sessions(room_id=room_id)
                self.assertTrue(store.flush(timeout=5.0))
                by_id = {int(it['id']): it for it in listed['items']}
                self.assertEqual(by_id[sid1]['guard_captain_count'], 3)
                self.assertEqual(by_id[sid1]['guard_captain_annual_count'], 1)
                self.assertEqual(by_id[sid1]['guard_captain_months'], 14)
                self.assertEqual(by_id[sid1]['guard_admiral_annual_count'], 1)
                self.assertEqual(by_id[sid1]['guard_governor_annual_count'], 0)
                self.assertEqual(by_id[sid2]['guard_governor_annual_count'], 2)
                self.assertEqual(by_id[sid2]['guard_captain_annual_count'], 1)

                lsum = listed['summary']
                self.assertEqual(lsum['guard_governor_annual_count'], 2)
                self.assertEqual(lsum['guard_admiral_annual_count'], 1)
                self.assertEqual(lsum['guard_captain_annual_count'], 2)

                # Second list_sessions reads directly from persisted SQLite columns
                listed2 = store.list_sessions(room_id=room_id)
                lsum2 = listed2['summary']
                self.assertEqual(lsum2['guard_governor_annual_count'], 2)
                self.assertEqual(lsum2['guard_admiral_annual_count'], 1)
                self.assertEqual(lsum2['guard_captain_annual_count'], 2)

                # get_streamer_history summary
                hist = store.get_streamer_history(room_id)
                hsum = hist['summary']
                self.assertEqual(hsum['guard_governor_annual_count'], 2)
                self.assertEqual(hsum['guard_admiral_annual_count'], 1)
                self.assertEqual(hsum['guard_captain_annual_count'], 2)
                h_by_id = {int(it['id']): it for it in hist['sessions']}
                self.assertEqual(h_by_id[sid1]['guard_captain_annual_count'], 1)
                self.assertEqual(h_by_id[sid2]['guard_governor_annual_count'], 2)
            finally:
                store.close()

    def test_pagination_recalculate_skip_open_sessions_and_recover_open_danmaku_only(self) -> None:
        mods = _get_mods()
        HistoryStore = mods.HistoryStore

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, 'history.db')
            store = HistoryStore(db_path)
            try:
                room_id = 889900
                now = time.time()

                xml_body = (
                    '<?xml version="1.0" encoding="UTF-8"?>\n<i>\n'
                    '  <d p="10.0,1,25,16777215,1700000010000,0,a,1" uid="101" user="觀眾A">早安</d>\n'
                    '  <gift ts="20.0" uid="101" user="觀眾A" giftname="花" giftcount="1" cointype="金瓜子" price="59100" />\n'
                )
                rec_video = os.path.join(tmpdir, 'rec_open.m4s')
                rec_xml = os.path.join(tmpdir, 'rec_open.xml')
                dm_video = os.path.join(tmpdir, 'dm_open.m4s')
                dm_xml = os.path.join(tmpdir, 'dm_open.xml')
                fin_video = os.path.join(tmpdir, 'fin_done.m4s')
                fin_xml = os.path.join(tmpdir, 'fin_done.xml')
                for vpath, xpath, closed in (
                    (rec_video, rec_xml, False),
                    (dm_video, dm_xml, False),
                    (fin_video, fin_xml, True),
                ):
                    with open(vpath, 'wb') as fh:
                        fh.write(b'video')
                    with open(xpath, 'wt', encoding='utf-8') as fh:
                        fh.write(xml_body + ('</i>\n' if closed else ''))

                # 1) Finished session (oldest, appears on offset=1 / later page or page 2)
                fin_sid = store.start_session(
                    room_id=room_id,
                    user_name='測試主播',
                    title='已結束場次',
                    started_at=now - 7200.0,
                )
                store.record_file(fin_sid, room_id, fin_video, file_size=100)
                store.finish_session(
                    fin_sid,
                    status='finished',
                    ended_at=now - 3600.0,
                    duration_sec=3600.0,
                )

                # 2) Open danmaku_only session (ended_at IS NULL)
                dm_sid = store.start_session(
                    room_id=room_id,
                    user_name='測試主播',
                    title='跳過直播中',
                    started_at=now - 1800.0,
                )
                store.record_file(dm_sid, room_id, dm_video, file_size=0)
                store.update_session_status(dm_sid, 'danmaku_only', reset_size=True)

                # 3) Active recording session (ended_at IS NULL)
                rec_sid = store.start_session(
                    room_id=room_id,
                    user_name='測試主播',
                    title='錄製中',
                    started_at=now - 300.0,
                )
                store.record_file(rec_sid, room_id, rec_video, file_size=100)
                self.assertTrue(store.flush(timeout=5.0))

                # Advance last_heartbeat_at on the open danmaku_only session to verify recovery timestamp
                conn = sqlite3.connect(db_path)
                try:
                    conn.execute(
                        'UPDATE recording_sessions SET last_heartbeat_at = ? WHERE id = ?',
                        (now - 600.0, dm_sid),
                    )
                    conn.commit()
                finally:
                    conn.close()

                # Paginating (offset=1, limit=1) triggers find_unbackfilled_revenue_sessions
                # excluding current page IDs; must NOT prematurely archive or backfill open sessions.
                store.list_sessions(room_id=room_id, limit=1, offset=1)
                store.list_sessions(room_id=room_id, limit=1, offset=2)
                self.assertTrue(store.flush(timeout=5.0))

                rec_gz = os.path.join(
                    store.danmaku_archive_dir, str(room_id), f'session_{rec_sid}_0.xml.gz'
                )
                dm_gz = os.path.join(
                    store.danmaku_archive_dir, str(room_id), f'session_{dm_sid}_0.xml.gz'
                )
                self.assertFalse(os.path.exists(rec_gz))
                self.assertFalse(os.path.exists(dm_gz))

                def _read_db_row(session_id: int):
                    c = sqlite3.connect(db_path)
                    try:
                        r = c.execute(
                            'SELECT status, ended_at, total_revenue_yuan '
                            'FROM recording_sessions WHERE id = ?',
                            (session_id,),
                        ).fetchone()
                        assert r is not None
                        return str(r[0]), r[1], r[2]
                    finally:
                        c.close()

                rec_status, rec_ended, rec_rev = _read_db_row(rec_sid)
                dm_status, dm_ended, dm_rev = _read_db_row(dm_sid)
                self.assertEqual(rec_status, 'recording')
                self.assertIsNone(rec_ended)
                self.assertIsNone(rec_rev)
                self.assertEqual(dm_status, 'danmaku_only')
                self.assertIsNone(dm_ended)
                self.assertIsNone(dm_rev)

                # recalculate_all_danmaku_stats must skip both status='recording' and open danmaku_only
                recalc = store.recalculate_all_danmaku_stats()
                self.assertTrue(store.flush(timeout=5.0))
                self.assertEqual(recalc['total'], 1)
                self.assertFalse(os.path.exists(rec_gz))
                self.assertFalse(os.path.exists(dm_gz))

                _, _, rec_rev_after = _read_db_row(rec_sid)
                _, _, dm_rev_after = _read_db_row(dm_sid)
                self.assertIsNone(rec_rev_after)
                self.assertIsNone(dm_rev_after)

                # recover_interrupted_sessions must recover the recording session (rowcount == 1)
                # and also close the open danmaku_only session while keeping status='danmaku_only'.
                recovered = store.recover_interrupted_sessions()
                self.assertEqual(recovered, 1)
                self.assertTrue(store.flush(timeout=5.0))

                rec_recovered = store.get_session_detail(rec_sid)
                dm_recovered = store.get_session_detail(dm_sid)
                assert rec_recovered is not None and dm_recovered is not None
                self.assertEqual(rec_recovered['status'], 'interrupted')
                self.assertIsNotNone(rec_recovered['ended_at'])
                self.assertEqual(dm_recovered['status'], 'danmaku_only')
                self.assertIsNotNone(dm_recovered['ended_at'])
                self.assertAlmostEqual(dm_recovered['ended_at'], now - 600.0, places=2)
                self.assertAlmostEqual(dm_recovered['duration_sec'], 1200.0, places=2)
            finally:
                store.close()


class TestScDurationUnitsSilverGiftAndArchiveDedup(unittest.TestCase):
    def setUp(self) -> None:
        _get_mods().danmaku_index.clear_danmaku_cache()

    def tearDown(self) -> None:
        _get_mods().danmaku_index.clear_danmaku_cache()

    def test_sc_price_normalization_uses_duration_and_silver_lantern_is_free(self) -> None:
        di = _get_mods().danmaku_index

        # Genuine ¥1000 (3600s) and ¥2000 (7200s) SCs must NOT be divided by 1000
        self.assertAlmostEqual(di._normalize_sc_yuan(1000.0, 3600.0), 1000.0, places=2)
        self.assertAlmostEqual(di._normalize_sc_yuan(2000.0, 7200.0), 2000.0, places=2)
        # Legacy gold-seed small SC (2000 for 5s = ¥2) and normal SC (30000 for 60s = ¥30)
        self.assertAlmostEqual(di._normalize_sc_yuan(2000.0, 5.0), 2.0, places=2)
        self.assertAlmostEqual(di._normalize_sc_yuan(30000.0, 60.0), 30.0, places=2)

        xml_content = """<?xml version="1.0" encoding="UTF-8"?>
<i>
  <sc ts="10.0" uid="101" user="大佬A" price="1000" time="3600">一千元醒目留言</sc>
  <sc ts="20.0" uid="102" user="大佬B" price="2000" time="7200">兩千元醒目留言</sc>
  <sc ts="30.0" uid="103" user="舊版鋼鏰" price="2000" time="5">兩元小SC</sc>
  <sc ts="40.0" uid="104" user="舊版SC" price="30000" time="60">三十元舊SC</sc>
  <gift ts="50.0" uid="201" user="銀燈牌" giftname="粉丝团灯牌" giftcount="3" cointype="银瓜子" price="1000" />
  <gift ts="51.0" uid="202" user="金燈牌" giftname="粉丝团灯牌" giftcount="2" cointype="金瓜子" price="100" />
</i>
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            xml_path = os.path.join(tmpdir, 'units.xml')
            with open(xml_path, 'wt', encoding='utf-8') as fh:
                fh.write(xml_content)

            summary = di.summarize_danmaku_xml(xml_path)
            self.assertIsNotNone(summary)
            self.assertEqual(summary.sc_count, 4)
            self.assertAlmostEqual(summary.sc_revenue_yuan, 3032.0, places=2)
            # Only gold lantern (2 * 100 / 1000 = 0.2) counts; silver 1000 is free
            self.assertAlmostEqual(summary.gift_revenue_yuan, 0.2, places=2)
            self.assertAlmostEqual(summary.total_revenue_yuan, 3032.2, places=2)

            m_small = di.search_danmaku_xml_audience(xml_path, '舊版鋼鏰')
            self.assertEqual(len(m_small), 1)
            self.assertEqual(m_small[0].extra, '¥2 · 5s')

            m_big = di.search_danmaku_xml_audience(xml_path, '大佬A')
            self.assertEqual(len(m_big), 1)
            self.assertEqual(m_big[0].extra, '¥1000 · 3600s')

            m_silver = di.search_danmaku_xml_audience(xml_path, '銀燈牌')
            self.assertEqual(len(m_silver), 1)
            self.assertEqual(m_silver[0].extra, '免費')

        # Embedded XML XSLT style must inspect coin type so silver 1000 is not shown as ¥1
        style = _get_mods().DanmakuWriter._XML_STYLE
        self.assertIn('data-coin', style)
        self.assertIn('data-rp', style)
        self.assertIn('免費（銀瓜子）', style)

    def test_archive_and_summarize_dedup_identical_content_and_prune_stale_segments(self) -> None:
        import shutil
        di = _get_mods().danmaku_index
        xml_a = """<?xml version="1.0" encoding="UTF-8"?>
<i>
  <d p="1.0,1,25,16777215,1700000001000,0,10,1" uid="10" user="A">第一段</d>
  <sc ts="5.0" uid="11" user="SC1" price="1000" time="3600">一千元</sc>
</i>
"""
        xml_b = """<?xml version="1.0" encoding="UTF-8"?>
<i>
  <d p="2.0,1,25,16777215,1700000002000,0,12,2" uid="12" user="B">第二段</d>
  <sc ts="6.0" uid="13" user="SC2" price="50" time="120">五十元</sc>
</i>
"""
        with tempfile.TemporaryDirectory() as tmpdir:
            p1 = os.path.join(tmpdir, 'seg_a.xml')
            p1_copy = os.path.join(tmpdir, 'seg_a_dup.xml')
            p2 = os.path.join(tmpdir, 'seg_b.xml')
            arch_dir = os.path.join(tmpdir, 'archive')

            for p, content in ((p1, xml_a), (p1_copy, xml_a), (p2, xml_b)):
                with open(p, 'wt', encoding='utf-8') as fh:
                    fh.write(content)

            # 1. Archiving duplicate sources must only write 2 distinct .xml.gz files
            archived = di.archive_session_danmaku_xmls(
                [p1, p1_copy, p2],
                archive_dir=arch_dir,
                room_id=999,
                session_id=42,
                force=True,
            )
            self.assertEqual(len(archived), 2)

            # 2. Simulate stale leftover session_42_2.xml.gz duplicating seg 0 on disk
            room_arch = os.path.join(arch_dir, '999')
            stale_dup = os.path.join(room_arch, 'session_42_2.xml.gz')
            shutil.copy2(archived[0], stale_dup)

            # summarize_danmaku_xmls must deduplicate identical .xml.gz content on read
            agg, readable = di.summarize_danmaku_xmls([archived[0], archived[1], stale_dup])
            self.assertIsNotNone(agg)
            self.assertEqual(readable, 2)
            self.assertEqual(agg.danmu_count, 2)
            self.assertEqual(agg.sc_count, 2)
            self.assertAlmostEqual(agg.sc_revenue_yuan, 1050.0, places=2)

            # 3. force=True re-archiving with 1 source must prune stale duplicate session_42_2
            #    while preserving distinct historical segment session_42_1 (no data loss)
            archived2 = di.archive_session_danmaku_xmls(
                [p1],
                archive_dir=arch_dir,
                room_id=999,
                session_id=42,
                force=True,
            )
            self.assertEqual(len(archived2), 1)
            remaining = sorted(os.listdir(room_arch))
            self.assertEqual(remaining, ['session_42_0.xml.gz', 'session_42_1.xml.gz'])

            # 4. Audience search must also deduplicate identical archive files
            db_path = os.path.join(tmpdir, 'history.db')
            store = _get_mods().HistoryStore(db_path, flush_window_sec=0.05)
            try:
                now_ts = time.time() - 60.0
                sid = store.start_session(
                    room_id=999,
                    user_name='測試主播',
                    title='重複檔觀眾反查',
                    started_at=now_ts,
                )
                store.finish_session(sid, status='finished', ended_at=now_ts + 60.0, duration_sec=60.0)
                self.assertTrue(store.flush(timeout=5.0))

                # Place 2 identical .xml.gz archives for this session
                s_arch_dir = os.path.join(store.danmaku_archive_dir, '999')
                os.makedirs(s_arch_dir, exist_ok=True)
                shutil.copy2(archived[0], os.path.join(s_arch_dir, f'session_{sid}_0.xml.gz'))
                shutil.copy2(archived[0], os.path.join(s_arch_dir, f'session_{sid}_1.xml.gz'))

                aud = store.search_streamer_audience(999, query='SC1')
                self.assertEqual(aud['total_messages'], 1)
                self.assertEqual(len(aud['sessions'][0]['messages']), 1)

                # 5. HistoryService._persist_session_danmaku_stats must still clean up
                #    temp internal XMLs when duplicate content reduces archived count
                sid2 = store.start_session(
                    room_id=999,
                    user_name='測試主播',
                    title='暫存去重清理',
                    started_at=now_ts + 120.0,
                )
                store.finish_session(sid2, status='danmaku_only', ended_at=now_ts + 180.0, duration_sec=60.0)
                self.assertTrue(store.flush(timeout=5.0))

                tmp_int_1 = os.path.join(s_arch_dir, 'tmp_live_1_seg0.xml')
                tmp_int_2 = os.path.join(s_arch_dir, 'tmp_live_1_seg1.xml')
                with open(tmp_int_1, 'wt', encoding='utf-8') as fh:
                    fh.write(xml_a)
                with open(tmp_int_2, 'wt', encoding='utf-8') as fh:
                    fh.write(xml_a)

                svc = _get_mods().HistoryService(store, task_manager=None, enabled=True)
                svc._persist_session_danmaku_stats(
                    sid2,
                    [],
                    room_id=999,
                    internal_xml_paths=[tmp_int_1, tmp_int_2],
                    cleanup_internal_xmls=True,
                )
                self.assertTrue(store.flush(timeout=5.0))
                self.assertFalse(os.path.exists(tmp_int_1))
                self.assertFalse(os.path.exists(tmp_int_2))
                self.assertTrue(os.path.isfile(os.path.join(s_arch_dir, f'session_{sid2}_0.xml.gz')))
                self.assertFalse(os.path.exists(os.path.join(s_arch_dir, f'session_{sid2}_1.xml.gz')))
            finally:
                store.close()


if __name__ == '__main__':
    unittest.main(verbosity=2)
