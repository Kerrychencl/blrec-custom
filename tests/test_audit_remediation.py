from __future__ import annotations

import asyncio
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict, List
from unittest.mock import AsyncMock, MagicMock, patch

import aiohttp
from lxml import etree
from pydantic import ValidationError

_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src'))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

import blrec.setting  # noqa: F401
from blrec.bili.danmaku_client import DanmakuClient
from blrec.bili.live_monitor import LiveMonitor
from blrec.cli.main import _warn_if_unauthenticated_lan_bind
from blrec.danmaku.io import DanmakuWriter
from blrec.history import store as store_mod
from blrec.history.danmaku_index import is_red_pocket_gift_name, normalize_guard_level
from blrec.history.service import HistoryService
from blrec.history.store import HistoryStore
from blrec.inspector.comparator import find_mpv_binary
from blrec.postprocess.manual_merge import probe_merge_plan
from blrec.postprocess.manual_remux import ManualRemuxManager
from blrec.setting.models import OutputSettings
from blrec.update.manager import UpdateError, UpdateManager


class TestDanmakuMessageLoopRecovery(unittest.IsolatedAsyncioTestCase):
    async def test_message_loop_recovers_after_max_retries_error(self) -> None:
        client = DanmakuClient(MagicMock(), MagicMock(), MagicMock(), room_id=10001)
        client._stopped = False
        client._retry_count = client._MAX_RETRIES
        client._retry_delay = 120

        sleep_calls: List[float] = []
        emitted: List[Dict[str, Any]] = []

        async def _fake_sleep(sec: float) -> None:
            sleep_calls.append(sec)

        call_num = 0

        async def _fake_receive() -> List[Dict[str, Any]]:
            nonlocal call_num
            call_num += 1
            if call_num == 1:
                raise aiohttp.WebSocketError(1006, 'Over the maximum of retries')
            client._stopped = True
            return [{'cmd': 'DANMU_MSG'}]

        async def _fake_emit(event: str, payload: Any) -> None:
            if event == 'danmaku_received':
                emitted.append(payload)

        with (
            patch.object(client, '_receive', side_effect=_fake_receive),
            patch.object(client, '_interruptible_sleep', side_effect=_fake_sleep),
            patch.object(client, '_emit', side_effect=_fake_emit),
        ):
            await client._message_loop()

        self.assertEqual(sleep_calls, [60.0])
        self.assertEqual(client._retry_count, 0)
        self.assertEqual(client._retry_delay, 0)
        self.assertEqual(emitted, [{'cmd': 'DANMU_MSG'}])

    async def test_message_loop_propagates_cancelled_error(self) -> None:
        client = DanmakuClient(MagicMock(), MagicMock(), MagicMock(), room_id=10002)
        client._stopped = False
        with patch.object(client, '_receive', side_effect=asyncio.CancelledError):
            with self.assertRaises(asyncio.CancelledError):
                await client._message_loop()


class TestHistoryServiceShutdownWait(unittest.IsolatedAsyncioTestCase):
    async def test_stop_waits_for_danmaku_stats_before_flush_and_close(self) -> None:
        call_order: List[str] = []
        mock_store = MagicMock()
        mock_store.flush.side_effect = lambda timeout=5.0: call_order.append('flush')
        mock_store.close.side_effect = lambda timeout=5.0: call_order.append('close')

        service = HistoryService(mock_store, task_manager=None, enabled=True)
        received_timeouts: List[float] = []

        def _fake_wait(timeout: float = 10.0) -> None:
            received_timeouts.append(timeout)
            call_order.append('wait_danmaku_stats')

        with patch.object(service, 'wait_danmaku_stats', side_effect=_fake_wait):
            await service.stop()

        self.assertEqual(received_timeouts, [10.0])
        self.assertEqual(call_order, ['wait_danmaku_stats', 'flush', 'close'])


class TestHistoryStoreResilienceAndCache(unittest.TestCase):
    def test_writer_retries_locked_batch_and_isolates_bad_op(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, 'history.db')
            store = HistoryStore(db_path, flush_window_sec=0.05)
            try:
                orig_apply = store._apply_op_on_conn
                lock_failures = {'left': 2}
                sleep_delays: List[float] = []

                def _flaky_apply(conn: sqlite3.Connection, op: str, payload: Any) -> None:
                    if lock_failures['left'] > 0 and op == 'start_session':
                        lock_failures['left'] -= 1
                        raise sqlite3.OperationalError('database is locked')
                    if op == 'bad_injected_op':
                        raise RuntimeError('corrupt payload')
                    orig_apply(conn, op, payload)

                with (
                    patch.object(store, '_apply_op_on_conn', side_effect=_flaky_apply),
                    patch.object(store_mod.time, 'sleep', side_effect=lambda d: sleep_delays.append(d)),
                ):
                    sid1 = store.start_session(room_id=101, user_name='A', title='T1')
                    store.flush(timeout=5.0)
                    self.assertEqual(sleep_delays, [0.05, 0.15])

                    # Now batch a valid op, a failing op, and another valid op together
                    sid2 = store.start_session(room_id=102, user_name='B', title='T2')
                    store._queue.put(('bad_injected_op', {}))
                    sid3 = store.start_session(room_id=103, user_name='C', title='T3')
                    store.flush(timeout=5.0)

                sessions = store.list_sessions(limit=10)['items']
                found_ids = {int(item['id']) for item in sessions}
                self.assertTrue({sid1, sid2, sid3}.issubset(found_ids))
            finally:
                store.close(timeout=5.0)

    def test_ended_session_no_xml_cache_and_invalidation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, 'history.db')
            store = HistoryStore(db_path, flush_window_sec=0.05)
            try:
                sid = store.start_session(room_id=201, user_name='Host', title='Ended')
                store.finish_session(sid, status='completed')
                store.flush(timeout=5.0)

                with patch.object(store_mod, 'discover_session_danmaku_xmls', return_value=[]) as mock_disc:
                    store.list_sessions(limit=10)
                    self.assertEqual(mock_disc.call_count, 1)

                    # Second call within TTL must hit _no_xml_checked_at cache and skip disk scan
                    store.list_sessions(limit=10)
                    self.assertEqual(mock_disc.call_count, 1)

                    # record_file invalidates the cache for that session
                    store.record_file(sid, 201, os.path.join(tmpdir, 'a.mp4'), file_size=123)
                    store.flush(timeout=5.0)
                    store.list_sessions(limit=10)
                    self.assertEqual(mock_disc.call_count, 2)

                    # recalculate_all_danmaku_stats clears the cache
                    store.recalculate_all_danmaku_stats()
                    self.assertEqual(len(store._no_xml_checked_at), 0)
            finally:
                store.close(timeout=5.0)


class TestMpvPathWhitelist(unittest.TestCase):
    def test_output_settings_mpv_path_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            for valid in ('', '/usr/bin/mpv', r'C:\Tools\mpv.exe', r'C:\Tools\MPV.COM'):
                s = OutputSettings(out_dir=tmpdir, mpv_path=valid)
                self.assertEqual(s.mpv_path, valid)

            for invalid in (
                r'C:\Windows\System32\cmd.exe',
                r'C:\Tools\run.bat',
                r'C:\Tools\run.cmd',
                r'C:\Tools\run.ps1',
                '/bin/sh',
            ):
                with self.assertRaises(ValidationError):
                    OutputSettings(out_dir=tmpdir, mpv_path=invalid)

    def test_find_mpv_binary_ignores_non_mpv_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            evil_bat = os.path.join(tmpdir, 'evil.bat')
            mpv_exe = os.path.join(tmpdir, 'mpv.exe')
            Path(evil_bat).write_text('@echo off\n', encoding='utf-8')
            Path(mpv_exe).write_text('stub', encoding='utf-8')

            with (
                patch.dict(os.environ, {'BLREC_MPV_PATH': evil_bat}, clear=False),
                patch('shutil.which', return_value='/usr/bin/mpv'),
            ):
                self.assertEqual(find_mpv_binary(evil_bat), '/usr/bin/mpv')
                self.assertEqual(find_mpv_binary(mpv_exe), mpv_exe)


class TestPathProtectionAndLanWarning(unittest.TestCase):
    def test_manual_remux_and_merge_block_root_paths(self) -> None:
        root_path = os.path.abspath(os.sep)
        remux_mgr = ManualRemuxManager()
        with self.assertRaises(ValueError):
            remux_mgr.enqueue(root_path)

        with tempfile.TemporaryDirectory() as tmpdir:
            flv_path = os.path.join(tmpdir, 'sample.flv')
            mp4_a = os.path.join(tmpdir, 'a.mp4')
            mp4_b = os.path.join(tmpdir, 'b.mp4')
            for p in (flv_path, mp4_a, mp4_b):
                Path(p).write_bytes(b'0000')

            with self.assertRaises(ValueError):
                remux_mgr.enqueue(flv_path, output_dir=root_path)
            with self.assertRaises(ValueError):
                probe_merge_plan([root_path, mp4_a])
            with self.assertRaises(ValueError):
                probe_merge_plan([mp4_a, mp4_b], output_dir=root_path)

    def test_lan_bind_warning_without_api_key(self) -> None:
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop('BLREC_API_KEY', None)
            self.assertTrue(_warn_if_unauthenticated_lan_bind('0.0.0.0', None))
            self.assertTrue(_warn_if_unauthenticated_lan_bind('::', ''))
            self.assertFalse(_warn_if_unauthenticated_lan_bind('127.0.0.1', None))
            self.assertFalse(_warn_if_unauthenticated_lan_bind('localhost', ''))
            self.assertFalse(_warn_if_unauthenticated_lan_bind('::1', ''))
            self.assertFalse(_warn_if_unauthenticated_lan_bind('0.0.0.0', 'secret-key'))


class TestUpdateManagerHardening(unittest.IsolatedAsyncioTestCase):
    async def test_untrusted_release_url_and_missing_sha256_skip_auto_update(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.dict(
                os.environ,
                {'BLREC_UPDATE_DIR': tmpdir, 'BLREC_UPDATE_REPO': 'owner/repo'},
                clear=False,
            ):
                mgr = UpdateManager(MagicMock())
            mgr._can_apply = True
            mgr._auto_update_on_idle = True

            fake_release = {
                'tag_name': 'v99.0.0',
                'name': 'v99.0.0',
                'body': 'notes',
                'html_url': 'https://evil.example.com/phish',
                'published_at': '2027-01-01T00:00:00Z',
                'assets': [
                    {
                        'name': 'blrec-99.0.0-py3-none-any.whl',
                        'size': 1024,
                        'browser_download_url': 'https://github.com/owner/repo/releases/download/v99.0.0/blrec-99.0.0-py3-none-any.whl',
                    }
                ],
            }

            fake_resp = MagicMock()
            fake_resp.status = 200
            fake_resp.raise_for_status = MagicMock()
            fake_resp.json = AsyncMock(return_value=fake_release)

            resp_cm = AsyncMock()
            resp_cm.__aenter__.return_value = fake_resp
            resp_cm.__aexit__.return_value = False

            fake_session = MagicMock()
            fake_session.get.return_value = resp_cm

            session_cm = AsyncMock()
            session_cm.__aenter__.return_value = fake_session
            session_cm.__aexit__.return_value = False

            with (
                patch('aiohttp.ClientSession', return_value=session_cm),
                patch.object(mgr, '_fetch_expected_sha256', AsyncMock(return_value=None)),
                patch.object(mgr, 'apply_update', AsyncMock()) as mock_apply,
            ):
                status = await mgr.check_for_updates()

            self.assertIsNone(status['release_url'])
            mock_apply.assert_not_awaited()

    async def test_download_wheel_rejects_untrusted_redirect_url(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.dict(
                os.environ,
                {'BLREC_UPDATE_DIR': tmpdir, 'BLREC_UPDATE_REPO': 'owner/repo'},
                clear=False,
            ):
                mgr = UpdateManager(MagicMock())
            dest = os.path.join(tmpdir, 'test.whl')

            fake_resp = MagicMock()
            fake_resp.url = 'https://evil.example.com/malicious.whl'
            fake_resp.raise_for_status = MagicMock()

            resp_cm = AsyncMock()
            resp_cm.__aenter__.return_value = fake_resp
            resp_cm.__aexit__.return_value = False

            fake_session = MagicMock()
            fake_session.get.return_value = resp_cm

            session_cm = AsyncMock()
            session_cm.__aenter__.return_value = fake_session
            session_cm.__aexit__.return_value = False

            with patch('aiohttp.ClientSession', return_value=session_cm):
                with self.assertRaises(UpdateError):
                    await mgr._download_wheel(
                        'https://github.com/owner/repo/releases/download/v1/test.whl',
                        dest,
                    )


class TestUnifiedGuardAndRedPocket(unittest.TestCase):
    def test_level_zero_falls_back_to_role_name_and_shared_helpers(self) -> None:
        self.assertEqual(normalize_guard_level('0', '总督'), '1')
        self.assertEqual(normalize_guard_level('0', '提督'), '2')
        self.assertEqual(normalize_guard_level('0', '艦長'), '3')
        self.assertEqual(normalize_guard_level(0, '舰长'), '3')
        self.assertEqual(LiveMonitor._parse_guard_level('0', '艦長'), 3)
        self.assertEqual(LiveMonitor._parse_guard_level(2, ''), 2)

        self.assertTrue(is_red_pocket_gift_name('人气红包', 'user1'))
        self.assertTrue(is_red_pocket_gift_name('新春红包', '哔哩哔哩直播'))
        self.assertFalse(is_red_pocket_gift_name('小花花', 'user1'))
        self.assertEqual(
            LiveMonitor._is_red_pocket_gift_name('電池紅包', 'user1'),
            is_red_pocket_gift_name('電池紅包', 'user1'),
        )


class TestDanmakuXmlStyleAndViewerFormatting(unittest.TestCase):
    def test_xml_head_is_strict_valid_xml_and_uses_ms_time_rounding(self) -> None:
        root = etree.fromstring((DanmakuWriter._XML_HEAD + '</i>').encode('utf-8'))
        self.assertEqual(root.tag, 'i')
        style = DanmakuWriter._XML_STYLE
        self.assertIn('const ms=Math.round(Math.max(0,v)*1000)', style)
        self.assertIn('if(id==="#gd")', style)
        self.assertIn('u=p/1000,tot=u*c', style)

    def test_danmaku_viewer_html_uses_ms_time_rounding_and_aligned_guard_price(self) -> None:
        viewer_path = Path(__file__).resolve().parent.parent / 'tools' / 'danmaku-viewer' / 'danmaku_viewer.html'
        html_text = viewer_path.read_text(encoding='utf-8')
        self.assertIn('const ms = Math.round(Math.max(0, v) * 1000);', html_text)
        self.assertIn('function fmtGuardPrice(raw, count)', html_text)
        self.assertIn('const unit = n / 1000;', html_text)
        self.assertNotIn("return n >= 1000 ? `${n / 1000} 元` : `${n} 元`;", html_text)


if __name__ == '__main__':
    unittest.main()
