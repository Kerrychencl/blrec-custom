from __future__ import annotations

import asyncio
import hashlib
import http.server
import json
import os
import shutil
import socketserver
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from collections import namedtuple
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, List, Tuple
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlencode, urlsplit

import aiohttp
from aiohttp import web
import reactivex as rx
from reactivex.subject import Subject
import requests

_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src'))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

# Intentionally import blrec.bili.* WITHOUT any event loop preload (also exercises #11).
from blrec.bili import net as bili_net
from blrec.bili import wbi
from blrec.bili.api import AppApi, WebApi
from blrec.bili.live import Live
from blrec.disk_space import helpers as ds_helpers
from blrec.disk_space import space_reclaimer as ds_reclaimer
from blrec.disk_space.models import DiskUsage
from blrec.disk_space.space_monitor import SpaceMonitor
from blrec.disk_space.space_reclaimer import SpaceReclaimer
from blrec.flv.models import (
    AACPacketType,
    AudioTag,
    AVCPacketType,
    CodecID,
    FlvHeader,
    FrameType,
    ScriptTag,
    SoundFormat,
    SoundRate,
    SoundSize,
    SoundType,
    TagType,
    VideoTag,
)
from blrec.flv.operators.sort import sort as flv_sort
from blrec.hls.cdn_pool import (
    MultiCDNHostPool,
    SharedCDNPool,
    ThreadLocalSessionPool,
)
import blrec.setting  # noqa: F401  # match runtime import order before blrec.hls.operators
from blrec.hls.operators.playlist_fetcher import PlaylistFetcher
from blrec.hls.operators.segment_fetcher import SegmentFetcher
from blrec.inspector import comparator as inspector_comparator
from blrec.inspector import move_files_to_recycle_bin

_Usage = namedtuple('usage', ['total', 'used', 'free'])


def _touch_old(path: Path, content: bytes, age_sec: float) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    ts = time.time() - age_sec
    os.utime(path, (ts, ts))
    return path


def _make_video_tag(ts: int, *, keyframe: bool = False, offset: int = 0) -> VideoTag:
    return VideoTag(
        offset=offset,
        filtered=False,
        tag_type=TagType.VIDEO,
        data_size=9,
        timestamp=ts,
        stream_id=0,
        body=b'\x00\x00\x00\x01',
        frame_type=FrameType.KEY_FRAME if keyframe else FrameType.INNER_FRAME,
        codec_id=CodecID.AVC,
        avc_packet_type=AVCPacketType.AVC_NALU,
        composition_time=0,
    )


def _make_audio_tag(ts: int, *, offset: int = 0) -> AudioTag:
    return AudioTag(
        offset=offset,
        filtered=False,
        tag_type=TagType.AUDIO,
        data_size=4,
        timestamp=ts,
        stream_id=0,
        body=b'\xaa\xbb',
        sound_format=SoundFormat.AAC,
        sound_rate=SoundRate.F_44KHZ,
        sound_size=SoundSize.SAMPLES_16BIT,
        sound_type=SoundType.STEREO,
        aac_packet_type=AACPacketType.AAC_RAW,
    )


def _make_script_tag(ts: int = 0, *, offset: int = 0) -> ScriptTag:
    return ScriptTag(
        offset=offset,
        filtered=False,
        tag_type=TagType.SCRIPT,
        data_size=4,
        timestamp=ts,
        stream_id=0,
        body=b'meta',
    )


class _ReusableThreadingHTTPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class TestIssue2RecycleJsonlWhitelist(unittest.TestCase):
    def test_move_files_to_recycle_bin_includes_jsonl_sidecar_and_direct_jsonl(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            mp4 = tmp_path / 'session_01.mp4'
            xml = tmp_path / 'session_01.xml'
            jsonl = tmp_path / 'session_01.jsonl'
            meta = tmp_path / 'session_01.meta.json'
            jpg = tmp_path / 'session_01.jpg'
            for fp in (mp4, xml, jsonl, meta, jpg):
                fp.write_bytes(b'data')

            captured: List[List[str]] = []

            def _fake_recycle(targets):
                captured.append(list(targets))
                return True, ''

            with patch.object(
                inspector_comparator, '_send_to_windows_recycle_bin', side_effect=_fake_recycle
            ):
                res = move_files_to_recycle_bin([str(mp4)], include_sidecars=True)

            self.assertEqual(len(captured), 1)
            recycled_names = {os.path.basename(p) for p in captured[0]}
            self.assertIn('session_01.mp4', recycled_names)
            self.assertIn('session_01.jsonl', recycled_names)
            self.assertIn('session_01.xml', recycled_names)
            self.assertIn('session_01.meta.json', recycled_names)
            self.assertIn('session_01.jpg', recycled_names)
            self.assertEqual(set(res['recycled']), set(captured[0]))

            # Direct .jsonl path should also be accepted by the whitelist
            captured.clear()
            with patch.object(
                inspector_comparator, '_send_to_windows_recycle_bin', side_effect=_fake_recycle
            ):
                res_direct = move_files_to_recycle_bin([str(jsonl)], include_sidecars=False)

            self.assertEqual(len(captured), 1)
            self.assertEqual(captured[0], [os.path.abspath(str(jsonl))])
            self.assertEqual(res_direct['recycled'], [os.path.abspath(str(jsonl))])


class TestIssue3AppApiTimestamp(unittest.TestCase):
    def test_app_params_uses_current_utc_epoch_and_valid_signature(self) -> None:
        async def _run() -> Tuple[dict, int, int]:
            async with aiohttp.ClientSession() as session:
                api = AppApi(session, room_id=12345)
                before = int(time.time())
                params = api._app_params({'room_id': 12345})
                after = int(time.time())
                return params, before, after

        params, before, after = asyncio.run(_run())
        ts = params['ts']
        self.assertIsInstance(ts, int)
        # Must match real UTC epoch seconds, NOT UTC+8 shifted by -28800s
        self.assertGreaterEqual(ts, before - 1)
        self.assertLessEqual(ts, after + 1)

        # Verify MD5 signature is genuinely valid for the returned params
        unsigned = {k: v for k, v in params.items() if k != 'sign'}
        ordered = dict(sorted(unsigned.items()))
        expected_sign = hashlib.md5(
            (urlencode(ordered, doseq=True) + AppApi._appsec).encode()
        ).hexdigest()
        self.assertEqual(params['sign'], expected_sign)


class TestIssue4SpaceReclaimerCustomRoomDir(unittest.TestCase):
    def test_on_space_no_enough_reclaims_custom_dir_overflow_without_false_same_volume(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            global_root = tmp_path / 'global_disk_e'
            custom_root = tmp_path / 'custom_disk_d'
            overflow_root = tmp_path / 'global_disk_e_overflow'

            global_vid = _touch_old(global_root / 'room_1' / 'global_old.mp4', b'G' * 4096, age_sec=90000)
            custom_old = _touch_old(custom_root / 'room_2' / 'custom_old.mp4', b'C' * 4096, age_sec=90000)
            custom_xml = _touch_old(custom_root / 'room_2' / 'custom_old.xml', b'<i/>', age_sec=90000)
            custom_active = _touch_old(custom_root / 'room_2' / 'active.flv', b'A' * 4096, age_sec=90000)

            custom_free = [500]
            norm_custom = os.path.normcase(os.path.abspath(str(custom_root)))
            norm_global = os.path.normcase(os.path.abspath(str(global_root)))
            norm_overflow = os.path.normcase(os.path.abspath(str(overflow_root)))

            def fake_disk_usage(path: str):
                norm = os.path.normcase(os.path.abspath(path))
                if norm.startswith(norm_custom):
                    return _Usage(10_000, 10_000 - custom_free[0], custom_free[0])
                # Both global_root and overflow_root have plenty of space
                return _Usage(100_000, 10_000, 90_000)

            def fake_same_volume(src: str, dst: str) -> bool:
                # Simulate global_root and overflow_root on E:, custom_root on D:
                s = os.path.normcase(os.path.abspath(src))
                d = os.path.normcase(os.path.abspath(dst))
                s_vol = 'D' if s.startswith(norm_custom) else 'E'
                d_vol = 'D' if d.startswith(norm_custom) else 'E'
                return s_vol == d_vol

            orig_move = ds_helpers._move_file_safe_sync

            def tracked_move(src_path: str, dst_path: str, *, min_target_free: int = 0):
                size = os.path.getsize(src_path) if os.path.isfile(src_path) else 0
                ok, reason, final_dst = orig_move(src_path, dst_path, min_target_free=min_target_free)
                if ok and os.path.normcase(os.path.abspath(src_path)).startswith(norm_custom):
                    custom_free[0] += size
                return ok, reason, final_dst

            alerts: List[str] = []

            async def on_alert(msg: str) -> None:
                alerts.append(msg)

            with (
                patch.object(shutil, 'disk_usage', side_effect=fake_disk_usage),
                patch.object(ds_helpers, '_move_file_safe_sync', side_effect=tracked_move),
                patch.object(ds_reclaimer, 'is_same_volume', side_effect=fake_same_volume),
            ):
                monitor = SpaceMonitor(str(global_root), extra_paths=[str(custom_root)], space_threshold=2000)
                reclaimer = SpaceReclaimer(
                    monitor,
                    str(global_root),
                    recycle_records=False,
                    overflow_dir=str(overflow_root),
                    overflow_reserve=1000,
                    overflow_fallback_delete=False,
                    protected_paths_provider=lambda: [str(custom_active)],
                    on_overflow_alert=on_alert,
                )
                asyncio.run(
                    reclaimer.on_space_no_enough(
                        str(custom_root), 2000, DiskUsage(10_000, 9_500, 500)
                    )
                )

            self.assertEqual(alerts, [])
            # Custom dir's old completed group was moved to overflow
            self.assertFalse(custom_old.exists())
            self.assertFalse(custom_xml.exists())
            self.assertEqual((overflow_root / 'room_2' / 'custom_old.mp4').read_bytes(), b'C' * 4096)
            self.assertEqual((overflow_root / 'room_2' / 'custom_old.xml').read_bytes(), b'<i/>')
            # Active file in custom dir & files in global_root remain untouched
            self.assertTrue(custom_active.exists())
            self.assertTrue(global_vid.exists())
            self.assertGreater(custom_free[0], 2000)

    def test_on_space_no_enough_refuses_when_custom_dir_shares_volume_with_overflow(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            global_root = tmp_path / 'global_disk_e'
            custom_root = tmp_path / 'custom_disk_d'
            overflow_root = tmp_path / 'overflow_disk_d'

            custom_old = _touch_old(custom_root / 'room_2' / 'keep.mp4', b'K' * 2048, age_sec=90000)
            norm_global = os.path.normcase(os.path.abspath(str(global_root)))

            def fake_same_volume(src: str, dst: str) -> bool:
                s = os.path.normcase(os.path.abspath(src))
                d = os.path.normcase(os.path.abspath(dst))
                s_vol = 'E' if s.startswith(norm_global) else 'D'
                d_vol = 'E' if d.startswith(norm_global) else 'D'
                return s_vol == d_vol

            alerts: List[str] = []

            async def on_alert(msg: str) -> None:
                alerts.append(msg)

            with (
                patch.object(shutil, 'disk_usage', return_value=_Usage(10_000, 9_500, 500)),
                patch.object(ds_reclaimer, 'is_same_volume', side_effect=fake_same_volume),
            ):
                monitor = SpaceMonitor(str(global_root), space_threshold=2000)
                reclaimer = SpaceReclaimer(
                    monitor,
                    str(global_root),
                    recycle_records=False,
                    overflow_dir=str(overflow_root),
                    overflow_reserve=100,
                    on_overflow_alert=on_alert,
                )
                asyncio.run(
                    reclaimer.on_space_no_enough(
                        str(custom_root), 2000, DiskUsage(10_000, 9_500, 500)
                    )
                )

            self.assertTrue(custom_old.exists())
            self.assertEqual(len(alerts), 1)
            self.assertIn('同一磁碟分區', alerts[0])

    def test_on_space_no_enough_deletes_in_custom_dir_and_empty_path_falls_back_to_self_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            global_root = tmp_path / 'global_root'
            custom_root = tmp_path / 'custom_root'

            global_old = _touch_old(global_root / 'r1' / 'g_old.mp4', b'G' * 3000, age_sec=90000)
            custom_old = _touch_old(custom_root / 'r2' / 'c_old.mp4', b'C' * 3000, age_sec=90000)

            norm_custom = os.path.normcase(os.path.abspath(str(custom_root)))
            free_by_root = {'custom': 500, 'global': 500}

            def fake_disk_usage(path: str):
                key = 'custom' if os.path.normcase(os.path.abspath(path)).startswith(norm_custom) else 'global'
                f = free_by_root[key]
                return _Usage(10_000, 10_000 - f, f)

            orig_delete = ds_reclaimer.delete_file

            async def tracked_delete(path: str, *args, **kwargs):
                size = os.path.getsize(path) if os.path.isfile(path) else 0
                await orig_delete(path, *args, **kwargs)
                key = 'custom' if os.path.normcase(os.path.abspath(path)).startswith(norm_custom) else 'global'
                free_by_root[key] += size

            with (
                patch.object(shutil, 'disk_usage', side_effect=fake_disk_usage),
                patch.object(ds_reclaimer, 'delete_file', side_effect=tracked_delete),
            ):
                monitor = SpaceMonitor(str(global_root), space_threshold=2000)
                reclaimer = SpaceReclaimer(monitor, str(global_root), recycle_records=True)

                # 1) Custom path event only deletes from custom_root
                asyncio.run(
                    reclaimer.on_space_no_enough(str(custom_root), 2000, DiskUsage(10_000, 9_500, 500))
                )
                self.assertFalse(custom_old.exists())
                self.assertTrue(global_old.exists())
                # Empty subdir under custom_root was cleaned up
                self.assertFalse((custom_root / 'r2').exists())

                # 2) Empty path falls back to self.path (global_root)
                asyncio.run(
                    reclaimer.on_space_no_enough('', 2000, DiskUsage(10_000, 9_500, 500))
                )
                self.assertFalse(global_old.exists())


class TestIssue5LiveCheckConnectivityNoLeak(unittest.TestCase):
    def test_check_connectivity_releases_pooled_connection_under_limit_one(self) -> None:
        async def _run() -> Tuple[List[bool], int, int]:
            head_hits = 0

            async def handle_head(_request: web.Request) -> web.Response:
                nonlocal head_hits
                head_hits += 1
                return web.Response(status=200)

            app = web.Application()
            app.router.add_route('HEAD', '/', handle_head)
            runner = web.AppRunner(app)
            await runner.setup()
            site = web.TCPSite(runner, '127.0.0.1', 0)
            await site.start()
            port = site._server.sockets[0].getsockname()[1]

            live = Live(room_id=12345)
            await live.deinit()  # close default session before attaching limit=1 test session

            connector = aiohttp.TCPConnector(limit=1)
            session = aiohttp.ClientSession(
                connector=connector, raise_for_status=True, timeout=aiohttp.ClientTimeout(total=2)
            )
            orig_head = session.head

            def _redirect_head(url: str, **kwargs: Any):
                return orig_head(f'http://127.0.0.1:{port}/', **kwargs)

            session.head = _redirect_head  # type: ignore[method-assign]
            live._session = session

            try:
                results: List[bool] = []
                for _ in range(5):
                    # With a leaked response on limit=1, the 2nd call would hang and time out.
                    ok = await asyncio.wait_for(live.check_connectivity(), timeout=2.0)
                    results.append(ok)
                    self.assertEqual(len(connector._acquired), 0)
                return results, head_hits, len(connector._acquired)
            finally:
                await session.close()
                await runner.cleanup()

        results, hits, acquired_after = asyncio.run(_run())
        self.assertEqual(results, [True, True, True, True, True])
        self.assertEqual(hits, 5)
        self.assertEqual(acquired_after, 0)


class TestIssue6FlvSortOperator(unittest.TestCase):
    def _run_sort(self, items: List[Any]) -> List[Any]:
        out: List[Any] = []
        rx.from_iterable(items).pipe(flv_sort()).subscribe(on_next=out.append)
        return out

    def test_preserves_early_audio_and_sorts_mixed_gop(self) -> None:
        header = FlvHeader(signature='FLV', version=1, type_flag=5, data_offset=9)
        script = _make_script_tag(0)
        # Video tags start at ts=100; audio includes ts=20 and ts=80 BEFORE first video,
        # plus ties (100, 200) and trailing audio (250), arriving out of order relative to video.
        gop = [
            header,
            script,
            _make_video_tag(100, keyframe=True),
            _make_video_tag(200),
            _make_video_tag(300),
            _make_audio_tag(20),
            _make_audio_tag(80),
            _make_audio_tag(100),
            _make_audio_tag(150),
            _make_audio_tag(200),
            _make_audio_tag(350),
        ]

        out = self._run_sort(gop)
        self.assertIsInstance(out[0], FlvHeader)
        self.assertIsInstance(out[1], ScriptTag)
        media = out[2:]
        self.assertEqual(len(media), 9)
        summary = [(t.tag_type, t.timestamp) for t in media]
        self.assertEqual(
            summary,
            [
                (TagType.AUDIO, 20),
                (TagType.AUDIO, 80),
                (TagType.VIDEO, 100),
                (TagType.AUDIO, 100),
                (TagType.AUDIO, 150),
                (TagType.VIDEO, 200),
                (TagType.AUDIO, 200),
                (TagType.VIDEO, 300),
                (TagType.AUDIO, 350),
            ],
        )

    def test_pure_audio_gop_never_dropped(self) -> None:
        audio_only = [_make_audio_tag(10), _make_audio_tag(33), _make_audio_tag(56), _make_audio_tag(79)]
        out = self._run_sort(audio_only)
        self.assertEqual(len(out), 4)
        self.assertEqual([t.timestamp for t in out], [10, 33, 56, 79])

    def test_large_gop_linear_time_merge(self) -> None:
        # 20,000 tags (10k video + 10k audio) would stall with O(N^2) list.insert(0/1)
        items: List[Any] = [_make_video_tag(0, keyframe=True)]
        items.extend(_make_video_tag(i * 40) for i in range(1, 10_000))
        items.extend(_make_audio_tag(i * 40 - 20) for i in range(10_000))

        t0 = time.monotonic()
        out = self._run_sort(items)
        elapsed = time.monotonic() - t0

        self.assertEqual(len(out), 20_000)
        timestamps = [t.timestamp for t in out]
        self.assertEqual(timestamps, sorted(timestamps))
        self.assertLess(elapsed, 2.0, f'Expected O(N) merge to finish fast, took {elapsed:.2f}s')


class TestIssue9WebApi352NoDoubleRetry(unittest.TestCase):
    def test_code_minus_352_does_not_retry_in_base_api_and_refreshes_wbi_once(self) -> None:
        new_img = '11111111111111111111111111111111'
        new_sub = '22222222222222222222222222222222'
        expected_new_key = wbi.make_key(new_img, new_sub)
        stale_key = wbi.make_key(
            'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa',
            'bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb',
        )

        orig_key = WebApi._wbi_key
        orig_mtime = WebApi._wbi_key_mtime

        async def _run() -> Tuple[dict, int, int, int, float]:
            stale_hits = 0
            fresh_hits = 0
            nav_hits = 0

            async def handle_nav(_request: web.Request) -> web.Response:
                nonlocal nav_hits
                nav_hits += 1
                return web.json_response(
                    {
                        'code': 0,
                        'data': {
                            'wbi_img': {
                                'img_url': f'https://i0.hdslb.com/bfs/wbi/{new_img}.png',
                                'sub_url': f'https://i0.hdslb.com/bfs/wbi/{new_sub}.png',
                            }
                        },
                    }
                )

            async def handle_room_info(request: web.Request) -> web.Response:
                nonlocal stale_hits, fresh_hits
                qs = parse_qs(request.query_string)
                w_rid = (qs.get('w_rid') or [''])[0]
                wts = int((qs.get('wts') or ['0'])[0])
                room_id = (qs.get('room_id') or [''])[0]
                expected_query = wbi.build_query(expected_new_key, wts, [('room_id', room_id)])
                expected_rid = parse_qs(expected_query)['w_rid'][0]
                if w_rid != expected_rid:
                    stale_hits += 1
                    return web.json_response({'code': -352, 'message': '风控校验失败'})
                fresh_hits += 1
                return web.json_response({'code': 0, 'data': {'room_info': {'room_id': int(room_id)}}})

            app = web.Application()
            app.router.add_get('/x/web-interface/nav', handle_nav)
            app.router.add_get('/xlive/web-room/v1/index/getInfoByRoom', handle_room_info)
            runner = web.AppRunner(app)
            await runner.setup()
            site = web.TCPSite(runner, '127.0.0.1', 0)
            await site.start()
            port = site._server.sockets[0].getsockname()[1]
            base_url = f'http://127.0.0.1:{port}'

            WebApi._wbi_key = stale_key
            WebApi._wbi_key_mtime = 0.0
            try:
                async with aiohttp.ClientSession(raise_for_status=True) as session:
                    api = WebApi(session, room_id=60989)
                    api.base_api_urls = [base_url]
                    api.base_live_api_urls = [base_url]
                    t0 = time.monotonic()
                    data = await api.get_info_by_room(60989)
                    elapsed = time.monotonic() - t0
                    return data, stale_hits, nav_hits, fresh_hits, elapsed
            finally:
                WebApi._wbi_key = orig_key
                WebApi._wbi_key_mtime = orig_mtime
                await runner.cleanup()

        data, stale_hits, nav_hits, fresh_hits, elapsed = asyncio.run(_run())
        self.assertEqual(data, {'room_info': {'room_id': 60989}})
        # Inner BaseApi MUST NOT retry on -352: exactly 1 stale hit before WBI refresh!
        self.assertEqual(stale_hits, 1)
        self.assertEqual(nav_hits, 1)
        self.assertEqual(fresh_hits, 1)
        self.assertLess(elapsed, 2.0)


class TestIssue10MultiCDNSessionCleanup(unittest.TestCase):
    def test_thread_local_session_pool_tracks_and_closes_all_worker_sessions(self) -> None:
        pool = ThreadLocalSessionPool(pool_connections=4, pool_maxsize=4)
        closed_ids: List[int] = []
        created_ids: List[int] = []
        lock = threading.Lock()
        barrier = threading.Barrier(4)

        def _worker() -> int:
            s = pool.get()
            orig_close = s.close

            def _tracked_close() -> None:
                with lock:
                    closed_ids.append(id(s))
                orig_close()

            s.close = _tracked_close  # type: ignore[method-assign]
            with lock:
                created_ids.append(id(s))
            # Calling get() again on the same thread reuses the same session
            self.assertIs(pool.get(), s)
            barrier.wait(timeout=5)
            return id(s)

        with ThreadPoolExecutor(max_workers=4) as executor:
            futs = [executor.submit(_worker) for _ in range(4)]
            for f in futs:
                f.result(timeout=5)

        self.assertEqual(len(set(created_ids)), 4)
        self.assertEqual(pool.tracked_count(), 4)

        closed_count = pool.close_all()
        self.assertEqual(closed_count, 4)
        self.assertEqual(pool.tracked_count(), 0)
        self.assertEqual(set(closed_ids), set(created_ids))

        # After close_all(), calling get() creates a brand-new session rather than reusing closed one
        fresh = pool.get()
        self.assertNotIn(id(fresh), created_ids)
        self.assertEqual(pool.close_all(), 1)

    def test_probe_playlist_and_segment_fetchers_close_sessions_on_cleanup(self) -> None:
        class _Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                body = b'#EXTM3U\n#EXT-X-VERSION:7\n#EXTINF:1.0,\nseg0.m4s\n'
                self.send_response(200)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, _fmt: str, *_args: Any) -> None:
                return

        server = _ReusableThreadingHTTPServer(('127.0.0.1', 0), _Handler)
        port = server.server_address[1]
        server_thread = threading.Thread(target=server.serve_forever, daemon=True)
        server_thread.start()

        try:
            # 1) MultiCDNHostPool.probe_candidates_async closes its probe sessions when finished
            cdn_pool = MultiCDNHostPool()
            cdn_pool.add(f'127.0.0.1:{port}', proven=False)
            probe_url = f'http://127.0.0.1:{port}/live-bvc/1/seg0.m4s'
            probe_closed = 0
            orig_probe_close_all = cdn_pool._session_pool.close_all

            def _wrapped_probe_close_all() -> int:
                nonlocal probe_closed
                n = orig_probe_close_all()
                probe_closed += n
                return n

            cdn_pool._session_pool.close_all = _wrapped_probe_close_all  # type: ignore[method-assign]
            cdn_pool.probe_candidates_async(probe_url, headers={})
            deadline = time.monotonic() + 5.0
            while cdn_pool._probing and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertFalse(cdn_pool._probing)
            self.assertEqual(cdn_pool._session_pool.tracked_count(), 0)
            self.assertGreaterEqual(probe_closed, 1)
            self.assertTrue(cdn_pool._health[f'127.0.0.1:{port}'].proven)

            # 2) PlaylistFetcher dispose() closes all tracked thread-local sessions
            live = MagicMock()
            live.room_id = 12345
            live.headers = {}
            resolver = MagicMock()
            resolver.candidate_urls = ()
            pl_fetcher = PlaylistFetcher(live, requests.Session(), stream_url_resolver=resolver)
            pl_subject: Subject[str] = Subject()
            pl_sub = pl_fetcher(pl_subject).subscribe(on_next=lambda _x: None, on_error=lambda _e: None)

            # Exercise _fetch_playlist_from_host against real local server
            text, _used = pl_fetcher._fetch_playlist_from_host(
                cdn_pool, f'127.0.0.1:{port}', f'http://127.0.0.1:{port}/index.m3u8'
            )
            self.assertIn('#EXTM3U', text)
            self.assertGreaterEqual(pl_fetcher._session_pool.tracked_count(), 1)
            pl_sessions = list(pl_fetcher._session_pool._sessions.values())
            pl_closed_flags = [False] * len(pl_sessions)
            for idx, sess in enumerate(pl_sessions):
                orig_close = sess.close

                def _mark_pl_close(i: int = idx, fn=orig_close) -> None:
                    pl_closed_flags[i] = True
                    fn()

                sess.close = _mark_pl_close  # type: ignore[method-assign]
            pl_sub.dispose()
            self.assertEqual(pl_fetcher._session_pool.tracked_count(), 0)
            self.assertTrue(all(pl_closed_flags))

            # 3) SegmentFetcher dispose() closes all tracked thread-local sessions
            seg_fetcher = SegmentFetcher(live, requests.Session(), resolver, SharedCDNPool())
            seg_subject: Subject[Any] = Subject()
            seg_sub = seg_fetcher._fetch_multi_cdn(seg_subject).subscribe(
                on_next=lambda _x: None, on_error=lambda _e: None
            )
            data = seg_fetcher._download_from_host(
                cdn_pool,
                f'http://127.0.0.1:{port}/live-bvc/1/seg0.m4s',
                f'127.0.0.1:{port}',
                threading.Event(),
            )
            self.assertIn(b'#EXTM3U', data)
            self.assertGreaterEqual(seg_fetcher._session_pool.tracked_count(), 1)
            seg_sessions = list(seg_fetcher._session_pool._sessions.values())
            seg_closed_flags = [False] * len(seg_sessions)
            for idx, sess in enumerate(seg_sessions):
                orig_close = sess.close

                def _mark_seg_close(i: int = idx, fn=orig_close) -> None:
                    seg_closed_flags[i] = True
                    fn()

                sess.close = _mark_seg_close  # type: ignore[method-assign]
            seg_sub.dispose()
            self.assertEqual(seg_fetcher._session_pool.tracked_count(), 0)
            self.assertTrue(all(seg_closed_flags))
        finally:
            server.shutdown()
            server.server_close()


class TestIssue11BiliNetLazyConnector(unittest.TestCase):
    def test_import_bili_net_and_callers_without_event_loop_in_fresh_process(self) -> None:
        code = (
            "import sys; "
            f"sys.path.insert(0, {_SRC_DIR!r}); "
            "import blrec.bili.net as net; "
            "import blrec.bili.live as live; "
            "import blrec.bili.helpers as helpers; "
            "import blrec.setting; "
            "import blrec.core.cover_downloader as cover; "
            "assert len(net._connectors) == 0, 'connector must not be created at import time'; "
            "assert getattr(net.connector, '_acquired', None) is None; "
            "assert getattr(net.connector, '_conns', None) is None; "
            "assert net.connector.closed is True; "
            "print('IMPORT_OK')"
        )
        proc = subprocess.run(
            [sys.executable, '-c', code],
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(proc.returncode, 0, f'stderr:\n{proc.stderr}\nstdout:\n{proc.stdout}')
        self.assertIn('IMPORT_OK', proc.stdout)

    def test_lazy_connector_binds_per_loop_and_works_with_real_http_requests(self) -> None:
        async def _use_once() -> aiohttp.TCPConnector:
            async def _ping(_req: web.Request) -> web.Response:
                return web.Response(text='pong')

            app = web.Application()
            app.router.add_get('/ping', _ping)
            runner = web.AppRunner(app)
            await runner.setup()
            site = web.TCPSite(runner, '127.0.0.1', 0)
            await site.start()
            port = site._server.sockets[0].getsockname()[1]

            try:
                conn1 = bili_net.get_connector()
                conn2 = bili_net.get_connector()
                self.assertIs(conn1, conn2)
                self.assertIsInstance(conn1, aiohttp.TCPConnector)

                # Both get_connector() and legacy `bili_net.connector` proxy work with real HTTP
                async with aiohttp.ClientSession(
                    connector=bili_net.connector,
                    connector_owner=False,
                    timeout=bili_net.timeout,
                ) as session:
                    async with session.get(f'http://127.0.0.1:{port}/ping') as resp:
                        body = await resp.text()
                        self.assertEqual(body, 'pong')

                await bili_net.close_connector()
                return conn1
            finally:
                await runner.cleanup()

        first_conn = asyncio.run(_use_once())
        second_conn = asyncio.run(_use_once())
        self.assertTrue(first_conn.closed)
        self.assertTrue(second_conn.closed)
        self.assertIsNot(first_conn, second_conn)


if __name__ == '__main__':
    unittest.main()
