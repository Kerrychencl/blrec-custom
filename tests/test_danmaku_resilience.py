from __future__ import annotations

import asyncio
import json
import os
import sys
import unittest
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


if __name__ == '__main__':
    unittest.main()
