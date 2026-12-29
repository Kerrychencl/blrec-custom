from __future__ import annotations

import asyncio
import json
import os
import sys
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, List
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp

_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src'))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

# Import blrec.setting first to avoid pre-existing circular import when loading blrec.core.*
import blrec.setting  # noqa: F401
from blrec.bili import danmaku_client as dc_mod
from blrec.bili.danmaku_client import DanmakuClient, DanmakuListener, Frame, WS
from blrec.bili.exceptions import ApiRequestError
from blrec.core.danmaku_receiver import DanmakuReceiver, _BackupDanmakuBridge
from blrec.core.models import DanmuMsg, GiftSendMsg, SuperChatMsg


def _make_auth_reply(code: int = WS.AUTH_OK) -> aiohttp.WSMessage:
    payload = Frame.encode(WS.OP_CONNECT_SUCCESS, json.dumps({'code': code}))
    return aiohttp.WSMessage(type=aiohttp.WSMsgType.BINARY, data=payload, extra=None)


def _drain_queue(q: asyncio.Queue[Any]) -> List[Any]:
    items: List[Any] = []
    while not q.empty():
        items.append(q.get_nowait())
    return items


class _RecordingListener(DanmakuListener):
    def __init__(self) -> None:
        self.connected = 0
        self.disconnected = 0
        self.reconnected = 0
        self.host_switched: List[str] = []
        self.errors: List[Exception] = []

    async def on_client_connected(self) -> None:
        self.connected += 1

    async def on_client_disconnected(self) -> None:
        self.disconnected += 1

    async def on_client_reconnected(self) -> None:
        self.reconnected += 1

    async def on_client_host_switched(self, host: str) -> None:
        self.host_switched.append(host)

    async def on_error_occurred(self, error: Exception) -> None:
        self.errors.append(error)


class TestDanmakuClientTimeoutAndPriority(unittest.IsolatedAsyncioTestCase):
    async def test_connect_websocket_timeout_enforces_limit(self) -> None:
        self.assertEqual(DanmakuClient._CONNECT_TIMEOUT_SEC, 5.0)
        session = MagicMock()

        async def _slow_ws_connect(*_args: Any, **_kwargs: Any) -> Any:
            await asyncio.sleep(5.0)
            return MagicMock()

        session.ws_connect = AsyncMock(side_effect=_slow_ws_connect)
        client = DanmakuClient(session, MagicMock(), MagicMock(), room_id=1001)
        with patch.object(client, '_CONNECT_TIMEOUT_SEC', 0.05):
            with self.assertRaises(asyncio.TimeoutError):
                await client._connect_websocket()

    async def test_priority_throttle_uses_faster_interval_and_separate_channel(self) -> None:
        sleeps: List[float] = []

        async def _fake_sleep(sec: float) -> None:
            sleeps.append(sec)

        now = {'t': 100.0}
        with (
            patch.object(dc_mod, '_LAST_CONNECT_TIME', 100.0),
            patch.object(dc_mod, '_LAST_PRIORITY_CONNECT_TIME', 100.0),
            patch.object(dc_mod, '_get_danmaku_connect_interval', return_value=1.0),
            patch.object(dc_mod.random, 'uniform', return_value=0.0),
            patch.object(dc_mod.time, 'monotonic', side_effect=lambda: now['t']),
            patch.object(dc_mod.asyncio, 'sleep', side_effect=_fake_sleep),
        ):
            await dc_mod._throttle_connect(priority=True)
            await dc_mod._throttle_connect(priority=False)

        self.assertEqual(len(sleeps), 2)
        self.assertAlmostEqual(sleeps[0], dc_mod._PRIORITY_CONNECT_INTERVAL, places=6)
        self.assertAlmostEqual(sleeps[1], 1.0, places=6)


class TestDanmakuClientFallbackRecovery(unittest.IsolatedAsyncioTestCase):
    async def test_polls_multiple_hosts_and_switches_seamlessly(self) -> None:
        old_ws = MagicMock()
        old_ws.closed = False
        old_ws.close = AsyncMock()

        probe_ws = MagicMock()
        probe_ws.closed = False
        probe_ws.send_bytes = AsyncMock()
        probe_ws.receive = AsyncMock(return_value=_make_auth_reply(WS.AUTH_OK))
        probe_ws.close = AsyncMock()

        attempted_urls: List[str] = []

        async def _ws_connect(url: str, **_kwargs: Any) -> Any:
            attempted_urls.append(url)
            if 'sg1.chat.bilibili.com' in url:
                raise ConnectionError('sg1 down')
            return probe_ws

        session = MagicMock()
        session.ws_connect = AsyncMock(side_effect=_ws_connect)
        webapi = MagicMock()
        webapi.get_danmu_info = AsyncMock(
            return_value={
                'token': 'fresh_token',
                'host_list': [
                    {'host': 'broadcastlv.chat.bilibili.com', 'port': 2243, 'wss_port': 443, 'ws_port': 2244},
                    {'host': 'sg1.chat.bilibili.com', 'port': 2243, 'wss_port': 443, 'ws_port': 2244},
                    {'host': 'sg2.chat.bilibili.com', 'port': 2243, 'wss_port': 443, 'ws_port': 2244},
                ],
            }
        )

        client = DanmakuClient(session, MagicMock(), webapi, room_id=2002)
        listener = _RecordingListener()
        client.add_listener(listener)
        client._stopped = False
        client._ws = old_ws
        client._connected_host = DanmakuClient._FALLBACK_HOST

        with patch.object(dc_mod, '_throttle_connect', AsyncMock()):
            switched = await client._try_recover_from_fallback()

        try:
            self.assertTrue(switched)
            self.assertEqual(
                attempted_urls,
                [
                    'wss://sg1.chat.bilibili.com:443/sub',
                    'wss://sg2.chat.bilibili.com:443/sub',
                ],
            )
            self.assertIs(client._ws, probe_ws)
            self.assertEqual(client.connected_host, 'sg2.chat.bilibili.com')
            self.assertEqual(client.danmu_token, 'fresh_token')
            old_ws.close.assert_awaited_once()
            self.assertEqual(listener.reconnected, 0)
            self.assertEqual(listener.host_switched, ['sg2.chat.bilibili.com'])
        finally:
            await client._cancel_task('_heartbeat_task')

    async def test_old_heartbeat_error_does_not_close_new_ws(self) -> None:
        old_ws = MagicMock()
        old_ws.closed = False
        old_ws.close = AsyncMock()
        probe_ws = MagicMock()
        probe_ws.closed = False
        probe_ws.close = AsyncMock()

        client = DanmakuClient(MagicMock(), MagicMock(), MagicMock(), room_id=2003)
        listener = _RecordingListener()
        client.add_listener(listener)
        client._stopped = False
        client._ws = old_ws

        async def _send_then_fail(_data: bytes) -> None:
            # Simulate seamless switch to probe_ws before old_ws.send_bytes raises
            client._ws = probe_ws
            raise ConnectionResetError('old ws closed')

        old_ws.send_bytes = AsyncMock(side_effect=_send_then_fail)

        await client._send_heartbeat()

        self.assertIs(client._ws, probe_ws)
        probe_ws.close.assert_not_awaited()
        self.assertEqual(listener.errors, [])

    async def test_352_during_fallback_recovery_backs_off_to_60_min(self) -> None:
        webapi = MagicMock()
        webapi.get_danmu_info = AsyncMock(side_effect=ApiRequestError(-352, 'risk control'))

        client = DanmakuClient(MagicMock(), MagicMock(), webapi, room_id=2004)
        client._stopped = False
        client._ws = MagicMock()
        client._connected_host = DanmakuClient._FALLBACK_HOST
        orig_info = client._danmu_info

        switched = await client._try_recover_from_fallback()

        self.assertFalse(switched)
        self.assertEqual(
            client._fallback_recovery_attempt,
            len(DanmakuClient._FALLBACK_RECOVERY_DELAYS_SEC) - 1,
        )
        self.assertIs(client._danmu_info, orig_info)
        self.assertEqual(client._risk_control_until, 0.0)

    async def test_probe_ws_closed_when_cancelled_waiting_for_reconnect_lock(self) -> None:
        old_ws = MagicMock()
        old_ws.closed = False
        old_ws.close = AsyncMock()

        probe_ws = MagicMock()
        probe_ws.closed = False
        probe_ws.send_bytes = AsyncMock()
        probe_ws.receive = AsyncMock(return_value=_make_auth_reply(WS.AUTH_OK))
        probe_ws.close = AsyncMock()

        probe_ready = asyncio.Event()

        async def _ws_connect(*_args: Any, **_kwargs: Any) -> Any:
            probe_ready.set()
            return probe_ws

        session = MagicMock()
        session.ws_connect = AsyncMock(side_effect=_ws_connect)
        webapi = MagicMock()
        webapi.get_danmu_info = AsyncMock(
            return_value={
                'token': 'fresh_token',
                'host_list': [
                    {'host': 'sg1.chat.bilibili.com', 'port': 2243, 'wss_port': 443, 'ws_port': 2244},
                ],
            }
        )

        client = DanmakuClient(session, MagicMock(), webapi, room_id=2005)
        client._stopped = False
        client._ws = old_ws
        client._connected_host = DanmakuClient._FALLBACK_HOST

        async with client._reconnect_lock:
            with patch.object(dc_mod, '_throttle_connect', AsyncMock()):
                task = asyncio.create_task(client._try_recover_from_fallback())
                await probe_ready.wait()
                # Yield so task finishes auth probe and blocks waiting for _reconnect_lock
                for _ in range(5):
                    await asyncio.sleep(0)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task

        probe_ws.close.assert_awaited_once()
        self.assertIs(client._ws, old_ws)


class TestDanmakuClientPinnedBackup(unittest.IsolatedAsyncioTestCase):
    async def test_pinned_auth_error_waits_for_token_update_and_recovers(self) -> None:
        token_state = {'token': 'bad_token'}
        connect_calls = 0

        ws_bad = MagicMock()
        ws_bad.closed = False
        ws_bad.send_bytes = AsyncMock()
        ws_bad.receive = AsyncMock(return_value=_make_auth_reply(WS.AUTH_TOKEN_ERROR))
        ws_bad.close = AsyncMock()

        ws_good = MagicMock()
        ws_good.closed = False
        ws_good.send_bytes = AsyncMock()
        ws_good.receive = AsyncMock(return_value=_make_auth_reply(WS.AUTH_OK))
        ws_good.close = AsyncMock()

        async def _ws_connect(*_args: Any, **_kwargs: Any) -> Any:
            nonlocal connect_calls
            connect_calls += 1
            return ws_bad if token_state['token'] == 'bad_token' else ws_good

        session = MagicMock()
        session.ws_connect = AsyncMock(side_effect=_ws_connect)

        client = DanmakuClient(
            session,
            MagicMock(),
            MagicMock(),
            room_id=3001,
            pinned_host='broadcastlv.chat.bilibili.com',
            token_provider=lambda: token_state['token'],
            silent_errors=True,
            priority=True,
        )
        client._stopped = False

        with patch.object(dc_mod, '_throttle_connect', AsyncMock()):
            ok1 = await client._connect_pinned()
            self.assertFalse(ok1)
            self.assertEqual(connect_calls, 1)
            self.assertEqual(client._failed_auth_token, 'bad_token')

            # Same token must NOT hit server again
            ok2 = await client._connect_pinned()
            self.assertFalse(ok2)
            self.assertEqual(connect_calls, 1)

            # Updating token allows recovery
            token_state['token'] = 'good_token'
            ok3 = await client._connect_pinned()
            self.assertTrue(ok3)
            self.assertEqual(connect_calls, 2)
            self.assertIsNone(client._failed_auth_token)
            self.assertTrue(client.is_connected)

        await client._cancel_task('_heartbeat_task')

    async def test_pinned_network_errors_never_raise_over_max_retries(self) -> None:
        session = MagicMock()
        session.ws_connect = AsyncMock(side_effect=ConnectionError('network down'))

        client = DanmakuClient(
            session,
            MagicMock(),
            MagicMock(),
            room_id=3002,
            max_retries=2,
            pinned_host='broadcastlv.chat.bilibili.com',
            token_provider=lambda: 'tok',
            silent_errors=True,
            priority=True,
        )
        client._stopped = False

        sleep_calls: List[float] = []

        async def _fake_sleep(sec: float) -> None:
            sleep_calls.append(sec)
            if len(sleep_calls) >= 5:
                client._stopped = True
                client._stop_event.set()

        with (
            patch.object(dc_mod, '_throttle_connect', AsyncMock()),
            patch.object(client, '_interruptible_sleep', side_effect=_fake_sleep),
        ):
            await client._message_loop()

        self.assertGreaterEqual(len(sleep_calls), 5)
        self.assertTrue(all(s <= 60.0 for s in sleep_calls))


class TestHistoryAndSuperChatModels(unittest.TestCase):
    def test_danmu_from_history_ts_priority_and_ignores_rnd(self) -> None:
        item_check_info = {
            'text': 'hello',
            'uid': 123,
            'nickname': 'Alice',
            'mode': 1,
            'rnd': 1699998600,  # 40 min earlier - must be ignored
            'check_info': {'ts': 1700001000},
            'timeline': '2023-11-14 00:00:00',
        }
        dm1 = DanmuMsg.from_history(item_check_info)
        self.assertIsNotNone(dm1)
        assert dm1 is not None
        self.assertEqual(dm1.date, 1700001000000)
        self.assertEqual(dm1.uid, 123)
        self.assertEqual(dm1.uname, 'Alice')

        item_ms = {
            'text': 'ms_test',
            'uid': 'bad_uid',
            'nickname': 'Bob',
            'check_info': {'ts': 1700001000456},
        }
        dm2 = DanmuMsg.from_history(item_ms)
        self.assertIsNotNone(dm2)
        assert dm2 is not None
        self.assertEqual(dm2.date, 1700001000456)
        self.assertEqual(dm2.uid, 0)

        item_timeline = {
            'text': 'timeline_only',
            'uid': 456,
            'nickname': 'Carol',
            'rnd': 1699998600,
            'timeline': '2026-12-29 12:00:00',
        }
        dm3 = DanmuMsg.from_history(item_timeline)
        self.assertIsNotNone(dm3)
        assert dm3 is not None
        expected_ms = int(
            datetime(2026, 12, 29, 12, 0, 0, tzinfo=timezone(timedelta(hours=8))).timestamp() * 1000
        )
        self.assertEqual(dm3.date, expected_ms)

        item_only_rnd = {
            'text': 'rnd_only',
            'uid': 789,
            'nickname': 'Dave',
            'rnd': 1699998600,
        }
        self.assertIsNone(DanmuMsg.from_history(item_only_rnd))

    def test_super_chat_from_message_list_requires_start_time_and_computes_duration(self) -> None:
        # Must NOT fall back to ts
        no_start = {
            'ts': 1700001045,
            'price': 30,
            'message': 'missing start_time',
            'uid': 10,
            'user_info': {'uname': 'UserA'},
        }
        self.assertIsNone(SuperChatMsg.from_message_list(no_start))

        valid_sc = {
            'start_time': 1700001000,
            'end_time': 1700001060,
            'time': 15,
            'ts': 1700001045,
            'price': 50,
            'rate': 1000,
            'message': 'great stream',
            'uid': 20,
            'user_info': {'uname': 'UserB'},
            'gift': {'gift_name': '醒目留言', 'num': 1},
        }
        sc1 = SuperChatMsg.from_message_list(valid_sc)
        self.assertIsNotNone(sc1)
        assert sc1 is not None
        self.assertEqual(sc1.timestamp, 1700001000)
        self.assertEqual(sc1.time, 60)
        self.assertEqual(sc1.price, 50)
        self.assertEqual(sc1.uname, 'UserB')

        fallback_sc = {
            'start_time': 1700002000,
            'time': 30,
            'price': 30,
            'message': 'no end_time',
            'uid': 21,
            'user_info': 'invalid',
            'gift': None,
        }
        sc2 = SuperChatMsg.from_message_list(fallback_sc)
        self.assertIsNotNone(sc2)
        assert sc2 is not None
        self.assertEqual(sc2.timestamp, 1700002000)
        self.assertEqual(sc2.time, 30)
        self.assertEqual(sc2.gift_name, '醒目留言')
        self.assertEqual(sc2.count, 1)
        self.assertEqual(sc2.rate, 1000)


class TestDanmakuReceiverResilience(unittest.IsolatedAsyncioTestCase):
    async def test_dual_line_dedup_uid_zero_and_red_pocket_same_second(self) -> None:
        live = SimpleNamespace(room_id=4001)
        client = SimpleNamespace(add_listener=lambda _l: None, remove_listener=lambda _l: None)
        receiver = DanmakuReceiver(live, client)  # type: ignore[arg-type]

        # 1) Same DanmuMsg within 500ms -> deduped
        dm_a1 = {
            'cmd': 'DANMU_MSG',
            'info': [[0, 1, 25, 16777215, 1700000000100, 0, 0, 'hash1'], 'hi', [101, 'U1']],
        }
        dm_a2 = {
            'cmd': 'DANMU_MSG',
            'info': [[0, 1, 25, 16777215, 1700000000400, 0, 0, 'hash1'], 'hi', [101, 'U1']],
        }
        await receiver.on_danmaku_received(dm_a1)
        await receiver.on_danmaku_received(dm_a2)

        # 2) uid == 0 from two different users (different uid_hash) -> both kept
        dm_zero_1 = {
            'cmd': 'DANMU_MSG',
            'info': [[0, 1, 25, 16777215, 1700000001000, 0, 0, 'hash_a'], '666', [0, 'AnonA']],
        }
        dm_zero_2 = {
            'cmd': 'DANMU_MSG',
            'info': [[0, 1, 25, 16777215, 1700000001100, 0, 0, 'hash_b'], '666', [0, 'AnonB']],
        }
        await receiver.on_danmaku_received(dm_zero_1)
        await receiver.on_danmaku_received(dm_zero_2)

        # 3) Two red pockets in the same second with different lot_id -> both kept
        rp1 = {
            'cmd': 'POPULARITY_RED_POCKET_NEW',
            'data': {
                'lot_id': 9001,
                'uid': 555,
                'uname': 'Boss',
                'price': 100,
                'num': 1,
                'gift_name': '人气红包',
                'start_time': 1700000005,
            },
        }
        rp2 = {
            'cmd': 'POPULARITY_RED_POCKET_NEW',
            'data': {
                'lot_id': 9002,
                'uid': 555,
                'uname': 'Boss',
                'price': 100,
                'num': 1,
                'gift_name': '人气红包',
                'start_time': 1700000005,
            },
        }
        await receiver.on_danmaku_received(rp1)
        await receiver.on_danmaku_received(rp2)
        await receiver.on_danmaku_received(rp1)  # duplicate lot_id -> dropped

        msgs = _drain_queue(receiver._queue)
        danmus = [m for m in msgs if isinstance(m, DanmuMsg)]
        gifts = [m for m in msgs if isinstance(m, GiftSendMsg)]
        self.assertEqual(len(danmus), 3)
        self.assertEqual(len(gifts), 2)

    async def test_no_duplicate_backup_on_broadcastlv_and_starts_after_host_switch(self) -> None:
        live = SimpleNamespace(room_id=4002)
        primary = DanmakuClient(MagicMock(), MagicMock(), MagicMock(), room_id=4002)
        primary._connected_host = DanmakuClient._FALLBACK_HOST
        primary._ws = MagicMock(closed=False)

        receiver = DanmakuReceiver(live, primary)  # type: ignore[arg-type]

        with patch.object(DanmakuClient, 'start', AsyncMock()), patch.object(
            DanmakuClient, 'stop', AsyncMock()
        ):
            receiver.start()
            self.assertIsNone(receiver._backup_client)

            # Primary switches back to primary host -> backup client is spawned
            primary._connected_host = 'sg1.chat.bilibili.com'
            await receiver.on_client_host_switched('sg1.chat.bilibili.com')
            self.assertIsNotNone(receiver._backup_client)
            assert receiver._backup_client is not None
            self.assertEqual(receiver._backup_client._pinned_host, DanmakuClient._FALLBACK_HOST)

            receiver.stop()
            await asyncio.sleep(0)

    async def test_dual_offline_triggers_backfill_while_single_line_offline_does_not(self) -> None:
        webapi = MagicMock()
        webapi.get_danmaku_history = AsyncMock(
            return_value={
                'room': [
                    {
                        'text': 'already_seen',
                        'uid': 1,
                        'nickname': 'U1',
                        'check_info': {'ts': 1700000102},
                    },
                    {
                        'text': 'missed_dm',
                        'uid': 2,
                        'nickname': 'U2',
                        'check_info': {'ts': 1700000103},
                    },
                ],
                'admin': [],
            }
        )
        webapi.get_super_chat_list = AsyncMock(
            return_value={
                'list': [
                    {
                        'start_time': 1700000104,
                        'end_time': 1700000164,
                        'price': 30,
                        'message': 'missed_sc',
                        'uid': 3,
                        'user_info': {'uname': 'U3'},
                        'gift': {'gift_name': '醒目留言', 'num': 1},
                    }
                ]
            }
        )
        live = SimpleNamespace(room_id=4003, webapi=webapi)
        client = SimpleNamespace(
            add_listener=lambda _l: None,
            remove_listener=lambda _l: None,
            is_connected=True,
        )
        receiver = DanmakuReceiver(live, client)  # type: ignore[arg-type]
        receiver.start()

        # Pre-seed one message so backfill dedup can be verified
        await receiver.on_danmaku_received(
            {
                'cmd': 'DANMU_MSG',
                'info': [[0, 1, 25, 16777215, 1700000102100, 0, 0, 'h1'], 'already_seen', [1, 'U1']],
            }
        )
        _drain_queue(receiver._queue)

        # Single-line offline (backup stays online) -> NO backfill
        now_wall = {'t': 1700000100.0}
        with patch('blrec.core.danmaku_receiver.time.time', side_effect=lambda: now_wall['t']):
            await receiver._on_line_online('backup')
            await receiver._on_line_offline('primary')
            now_wall['t'] = 1700000105.0
            await receiver._on_line_online('primary')
            await asyncio.sleep(0)

        webapi.get_danmaku_history.assert_not_awaited()
        webapi.get_super_chat_list.assert_not_awaited()

        # Dual-line offline for > 1s -> triggers backfill on recovery
        now_wall['t'] = 1700000100.0
        with patch('blrec.core.danmaku_receiver.time.time', side_effect=lambda: now_wall['t']):
            await receiver._on_line_offline('primary')
            await receiver._on_line_offline('backup')
            now_wall['t'] = 1700000105.0
            await receiver._on_line_online('backup')
            if receiver._backfill_task is not None:
                await receiver._backfill_task

        webapi.get_danmaku_history.assert_awaited_once_with(4003)
        webapi.get_super_chat_list.assert_awaited_once_with(4003)
        msgs = _drain_queue(receiver._queue)
        self.assertEqual(len(msgs), 2)
        self.assertIsInstance(msgs[0], DanmuMsg)
        self.assertEqual(msgs[0].text, 'missed_dm')
        self.assertIsInstance(msgs[1], SuperChatMsg)
        self.assertEqual(msgs[1].message, 'missed_sc')

        receiver.stop()

    async def test_uid_zero_ws_and_history_backfill_dedup(self) -> None:
        webapi = MagicMock()
        webapi.get_danmaku_history = AsyncMock(
            return_value={
                'room': [
                    {
                        'text': '666',
                        'uid': 0,
                        'nickname': '小***',
                        'check_info': {'ts': 1700000201},
                    },
                    {
                        'text': '666',
                        'uid': 0,
                        'nickname': '大***',
                        'check_info': {'ts': 1700000202},
                    },
                ],
                'admin': [],
            }
        )
        webapi.get_super_chat_list = AsyncMock(return_value={'list': []})
        live = SimpleNamespace(room_id=4004, webapi=webapi)
        client = SimpleNamespace(
            add_listener=lambda _l: None,
            remove_listener=lambda _l: None,
            is_connected=True,
        )
        receiver = DanmakuReceiver(live, client)  # type: ignore[arg-type]
        receiver.start()

        # Live WS message carries uid_hash, while history API does not; uname must match
        await receiver.on_danmaku_received(
            {
                'cmd': 'DANMU_MSG',
                'info': [[0, 1, 25, 16777215, 1700000201200, 0, 0, 'masked_hash'], '666', [0, '小***']],
            }
        )
        _drain_queue(receiver._queue)

        await receiver._backfill_gap(1700000199.0, 1700000205.0)
        msgs = _drain_queue(receiver._queue)
        self.assertEqual(len(msgs), 1)
        self.assertIsInstance(msgs[0], DanmuMsg)
        self.assertEqual(msgs[0].uname, '大***')
        receiver.stop()

    async def test_error_occurred_callbacks_trigger_dual_offline_backfill(self) -> None:
        webapi = MagicMock()
        webapi.get_danmaku_history = AsyncMock(
            return_value={
                'room': [
                    {
                        'text': 'from_error_gap',
                        'uid': 88,
                        'nickname': 'ErrUser',
                        'check_info': {'ts': 1700000302},
                    }
                ],
                'admin': [],
            }
        )
        webapi.get_super_chat_list = AsyncMock(return_value={'list': []})
        live = SimpleNamespace(room_id=4005, webapi=webapi)
        client = SimpleNamespace(
            add_listener=lambda _l: None,
            remove_listener=lambda _l: None,
            is_connected=True,
        )
        receiver = DanmakuReceiver(live, client)  # type: ignore[arg-type]
        bridge = _BackupDanmakuBridge(receiver)
        receiver.start()

        now_wall = {'t': 1700000300.0}
        with patch('blrec.core.danmaku_receiver.time.time', side_effect=lambda: now_wall['t']):
            await bridge.on_client_connected()
            await receiver.on_error_occurred(ConnectionError('primary dropped'))
            self.assertIsNone(receiver._both_offline_since)
            await bridge.on_error_occurred(ConnectionError('backup dropped'))
            self.assertEqual(receiver._both_offline_since, 1700000300.0)
            now_wall['t'] = 1700000304.0
            await receiver.on_client_reconnected()
            if receiver._backfill_task is not None:
                await receiver._backfill_task

        webapi.get_danmaku_history.assert_awaited_once_with(4005)
        msgs = _drain_queue(receiver._queue)
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0].text, 'from_error_gap')
        receiver.stop()


if __name__ == '__main__':
    unittest.main()
