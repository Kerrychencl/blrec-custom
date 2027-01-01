from __future__ import annotations

import asyncio
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional
from unittest.mock import AsyncMock, MagicMock, patch

import reactivex as rx
import requests

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / 'src'
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from pydantic import ValidationError

from blrec.bili.live import Live
from blrec.bili.models import LiveStatus, RoomInfo, UserInfo
from blrec.setting.models import RecorderOptions, RecorderSettings, Settings  # noqa: F401
from blrec.core.operators.stream_url_resolver import StreamURLResolver
from blrec.core.recorder import Recorder
from blrec.core.stream_param_holder import StreamParamHolder, StreamParams
from blrec.task.models import TaskParam, TaskStatus
from blrec.web.routers.tasks import SkipCurrentLiveRequest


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


def _make_user_info(room_id: int = 10001) -> UserInfo:
    return UserInfo(
        name=f'主播{room_id}',
        gender='女',
        face='',
        uid=room_id * 10,
    )


class _DummyResponse:
    def __init__(self, status_code: int = 200, text: str = '') -> None:
        self.status_code = status_code
        self.text = text
        self.encoding = 'utf-8'

    def __enter__(self) -> _DummyResponse:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        return False

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f'HTTP {self.status_code}')


class _DummySession:
    def __init__(self, handler: Any) -> None:
        self._handler = handler
        self.calls: List[str] = []

    def get(self, url: str, **kwargs: Any) -> _DummyResponse:
        self.calls.append(url)
        return self._handler(url, **kwargs)


class _FakeResolverLive:
    def __init__(self, live_start_time: int = 1700000000) -> None:
        self.room_id = 10001
        self.headers: Dict[str, str] = {'User-Agent': 'test'}
        self.room_info = _make_room_info(live_start_time=live_start_time)
        self.url_batches: List[List[str]] = []

    async def get_live_stream_urls(
        self,
        qn: int,
        *,
        api_platform: str = 'web',
        stream_format: str = 'fmp4',
        allow_quality_fallback: bool = False,
    ) -> List[str]:
        if not self.url_batches:
            raise RuntimeError('No url batch configured')
        return list(self.url_batches.pop(0))

    def is_living(self) -> bool:
        return self.room_info.live_status == LiveStatus.LIVE


class _FakeLiveMonitor:
    async def check_live_status(self) -> None:
        pass


class _DummyEmitter:
    def __init__(self) -> None:
        self.listeners: List[Any] = []

    def add_listener(self, listener: Any) -> None:
        if listener not in self.listeners:
            self.listeners.append(listener)

    def remove_listener(self, listener: Any) -> None:
        if listener in self.listeners:
            self.listeners.remove(listener)


class _FakeRecorderLive:
    def __init__(self, room_info: RoomInfo, user_info: UserInfo) -> None:
        self.room_id = room_info.room_id
        self.room_info = room_info
        self.user_info = user_info
        self.headers: Dict[str, str] = {}

    def is_living(self) -> bool:
        return self.room_info.live_status == LiveStatus.LIVE

    def reset_hevc_fallback(self) -> None:
        pass

    async def get_timestamp(self) -> int:
        return 1700000123


def _resolve_once(resolver: StreamURLResolver, params: StreamParams) -> str:
    results: List[str] = []
    errors: List[Exception] = []
    rx.of(params).pipe(resolver).subscribe(
        on_next=results.append,
        on_error=errors.append,
    )
    if errors:
        raise errors[0]
    assert len(results) == 1
    return results[0]


def _make_resolver(
    live: _FakeResolverLive,
    session: _DummySession,
    *,
    stream_format: str = 'fmp4',
    quality_number: int = 10000,
    prefer_origin_stream: bool = True,
) -> StreamURLResolver:
    holder = StreamParamHolder(
        stream_format=stream_format,  # type: ignore[arg-type]
        quality_number=quality_number,  # type: ignore[arg-type]
    )
    resolver = StreamURLResolver(
        live,  # type: ignore[arg-type]
        session,  # type: ignore[arg-type]
        _FakeLiveMonitor(),  # type: ignore[arg-type]
        holder,
        prefer_origin_stream=prefer_origin_stream,
    )
    return resolver


def _make_recorder(
    *,
    title: str = '雜談中',
    live_status: LiveStatus = LiveStatus.LIVE,
    live_start_time: int = 1700000000,
    title_filter_patterns: str = '',
    out_dir: str = '.',
    archive_dir: str = '.',
) -> tuple[Recorder, _FakeRecorderLive]:
    room_info = _make_room_info(
        title=title, live_status=live_status, live_start_time=live_start_time
    )
    user_info = _make_user_info()
    live = _FakeRecorderLive(room_info, user_info)
    recorder = Recorder(
        live,  # type: ignore[arg-type]
        _DummyEmitter(),  # type: ignore[arg-type]
        _DummyEmitter(),  # type: ignore[arg-type]
        out_dir=out_dir,
        path_template='{roomid}/{title}',
        title_filter_patterns=title_filter_patterns,
        danmaku_archive_dir=archive_dir,
    )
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
    recorder._danmaku_dumper.add_listener = MagicMock()  # type: ignore[method-assign]
    recorder._danmaku_dumper.remove_listener = MagicMock()  # type: ignore[method-assign]
    recorder._danmaku_dumper.detach_stream_and_stop_external = AsyncMock()  # type: ignore[method-assign]
    recorder._danmaku_dumper.start_internal_dump = AsyncMock()  # type: ignore[method-assign]
    recorder._danmaku_dumper.stop_internal_dump = AsyncMock(return_value=['seg0.xml'])  # type: ignore[method-assign]
    recorder._danmaku_dumper.get_internal_files = MagicMock(return_value=['seg0.xml'])  # type: ignore[method-assign]
    recorder._danmaku_dumper.clear_internal_files = MagicMock()  # type: ignore[method-assign]
    recorder._danmaku_dumper.freeze_statistics = MagicMock()  # type: ignore[method-assign]

    recorder._danmaku_receiver.start = MagicMock()  # type: ignore[method-assign]
    recorder._danmaku_receiver.stop = MagicMock()  # type: ignore[method-assign]

    recorder._raw_danmaku_dumper.enable = MagicMock()  # type: ignore[method-assign]
    recorder._raw_danmaku_dumper.disable = MagicMock()  # type: ignore[method-assign]
    recorder._raw_danmaku_dumper.add_listener = MagicMock()  # type: ignore[method-assign]
    recorder._raw_danmaku_dumper.remove_listener = MagicMock()  # type: ignore[method-assign]
    recorder._raw_danmaku_receiver.start = MagicMock()  # type: ignore[method-assign]
    recorder._raw_danmaku_receiver.stop = MagicMock()  # type: ignore[method-assign]

    recorder._cover_downloader.enable = MagicMock()  # type: ignore[method-assign]
    recorder._cover_downloader.disable = MagicMock()  # type: ignore[method-assign]
    return recorder, live


class TestOriginStreamReuse(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.future_exp = int(time.time()) + 3000
        self.origin_url = f'https://cdn1.example.com/live-bvc/111/live_10001_origin/index.m3u8?expires={self.future_exp}'
        self.origin_backup = f'https://cdn2.example.com/live-bvc/111/live_10001_origin/index.m3u8?expires={self.future_exp}'
        self.bluray_url = f'https://cdn1.example.com/live-bvc/111/live_10001_origin_bluray/index.m3u8?expires={self.future_exp}'
        self.bluray_backup = f'https://cdn2.example.com/live-bvc/111/live_10001_origin_bluray/index.m3u8?expires={self.future_exp}'
        self.params = StreamParams(
            stream_format='fmp4',
            quality_number=10000,
            api_platform='web',
            use_alternative_stream=False,
        )

    async def test_reuses_cached_origin_after_reset_with_bluray_fallback(self) -> None:
        live = _FakeResolverLive(live_start_time=1700000000)
        live.url_batches = [
            [self.origin_url, self.origin_backup],
            [self.bluray_url, self.bluray_backup],
        ]
        session = _DummySession(
            lambda url, **kw: _DummyResponse(200, '#EXTM3U\n#EXT-X-TARGETDURATION:1\nseg1.m4s\n')
        )
        resolver = _make_resolver(live, session)

        first = await asyncio.to_thread(_resolve_once, resolver, self.params)
        self.assertEqual(first, self.origin_url)

        resolver.reset()
        second = await asyncio.to_thread(_resolve_once, resolver, self.params)
        self.assertEqual(second, self.origin_url)
        self.assertEqual(
            resolver.candidate_urls,
            [self.origin_url, self.origin_backup, self.bluray_url, self.bluray_backup],
        )

    async def test_fallback_to_bluray_when_probe_returns_403(self) -> None:
        live = _FakeResolverLive(live_start_time=1700000000)
        live.url_batches = [
            [self.origin_url],
            [self.bluray_url],
        ]
        session = _DummySession(lambda url, **kw: _DummyResponse(403, 'Forbidden'))
        resolver = _make_resolver(live, session)

        self.assertEqual(await asyncio.to_thread(_resolve_once, resolver, self.params), self.origin_url)
        resolver.reset()
        self.assertEqual(await asyncio.to_thread(_resolve_once, resolver, self.params), self.bluray_url)
        self.assertEqual(resolver.candidate_urls, [self.bluray_url])
        self.assertIsNone(resolver._cached_origin)

    async def test_fallback_to_bluray_when_probe_times_out(self) -> None:
        live = _FakeResolverLive(live_start_time=1700000000)
        live.url_batches = [
            [self.origin_url],
            [self.bluray_url],
        ]

        def _timeout_handler(url: str, **kw: Any) -> _DummyResponse:
            raise requests.Timeout('timed out')

        session = _DummySession(_timeout_handler)
        resolver = _make_resolver(live, session)

        self.assertEqual(await asyncio.to_thread(_resolve_once, resolver, self.params), self.origin_url)
        resolver.reset()
        self.assertEqual(await asyncio.to_thread(_resolve_once, resolver, self.params), self.bluray_url)
        self.assertIsNone(resolver._cached_origin)

    async def test_fallback_to_bluray_when_fmp4_has_endlist(self) -> None:
        live = _FakeResolverLive(live_start_time=1700000000)
        live.url_batches = [
            [self.origin_url],
            [self.bluray_url],
        ]
        session = _DummySession(
            lambda url, **kw: _DummyResponse(200, '#EXTM3U\nseg1.m4s\n#EXT-X-ENDLIST\n')
        )
        resolver = _make_resolver(live, session)

        self.assertEqual(await asyncio.to_thread(_resolve_once, resolver, self.params), self.origin_url)
        resolver.reset()
        self.assertEqual(await asyncio.to_thread(_resolve_once, resolver, self.params), self.bluray_url)
        self.assertIsNone(resolver._cached_origin)

    async def test_reuses_cached_origin_even_after_60min_expires_when_probe_succeeds(self) -> None:
        expired_ts = int(time.time()) - 4000
        expired_origin = f'https://cdn1.example.com/live-bvc/111/live_10001_origin/index.m3u8?expires={expired_ts}'
        live = _FakeResolverLive(live_start_time=1700000000)
        live.url_batches = [
            [expired_origin],
            [self.bluray_url],
        ]
        session = _DummySession(lambda url, **kw: _DummyResponse(200, '#EXTM3U\nseg1.m4s\n'))
        resolver = _make_resolver(live, session)

        self.assertEqual(await asyncio.to_thread(_resolve_once, resolver, self.params), expired_origin)
        self.assertTrue(resolver.has_cached_origin_for(1700000000))
        self.assertFalse(resolver.has_cached_origin_for(1700009999))
        resolver.reset()
        self.assertEqual(await asyncio.to_thread(_resolve_once, resolver, self.params), expired_origin)
        self.assertEqual(session.calls, [expired_origin])
        self.assertEqual(resolver.candidate_urls, [expired_origin, self.bluray_url])

        # Probe returns 403 -> clears cache and falls back to _bluray
        live_fail = _FakeResolverLive(live_start_time=1700000000)
        live_fail.url_batches = [
            [expired_origin],
            [self.bluray_url],
        ]
        fail_session = _DummySession(lambda url, **kw: _DummyResponse(403, 'Forbidden'))
        fail_resolver = _make_resolver(live_fail, fail_session)
        self.assertEqual(await asyncio.to_thread(_resolve_once, fail_resolver, self.params), expired_origin)
        fail_resolver.reset()
        self.assertEqual(await asyncio.to_thread(_resolve_once, fail_resolver, self.params), self.bluray_url)
        self.assertEqual(fail_session.calls, [expired_origin])
        self.assertIsNone(fail_resolver._cached_origin)

    async def test_flv_cached_origin_is_not_eligible_for_keepalive(self) -> None:
        live = _FakeResolverLive(live_start_time=1700000000)
        flv_origin = f'https://cdn1.example.com/live-bvc/111/live_10001_origin.flv?expires={self.future_exp}'
        live.url_batches = [[flv_origin]]
        session = _DummySession(lambda url, **kw: _DummyResponse(200, ''))
        flv_params = StreamParams(
            stream_format='flv',
            quality_number=10000,
            api_platform='web',
            use_alternative_stream=False,
        )
        resolver = _make_resolver(live, session, stream_format='flv')
        self.assertEqual(await asyncio.to_thread(_resolve_once, resolver, flv_params), flv_origin)
        self.assertFalse(resolver.has_cached_origin_for(1700000000))
        self.assertFalse(resolver.keepalive_cached_origin(1700000000))
        self.assertEqual(session.calls, [])

    async def test_hevc_always_not_overwritten_by_cached_origin_or_bluray_upgrade(self) -> None:
        live = _FakeResolverLive(live_start_time=1700000000)
        prohevc_url = f'https://cdn1.example.com/live-bvc/111/live_10001_origin_prohevc/index.m3u8?expires={self.future_exp}'
        live.url_batches = [
            [self.origin_url],
            [prohevc_url],
        ]
        session = _DummySession(lambda url, **kw: _DummyResponse(200, '#EXTM3U\nseg1.m4s\n'))
        resolver = _make_resolver(live, session)

        # First resolve caches AVC origin
        self.assertEqual(await asyncio.to_thread(_resolve_once, resolver, self.params), self.origin_url)
        self.assertTrue(resolver.has_cached_origin_for(1700000000))
        # Switch strategy to 'always' -> keepalive disabled & resolver must NOT overwrite _prohevc with cached AVC origin
        live.hevc_strategy = 'always'  # type: ignore[attr-defined]
        self.assertFalse(resolver.has_cached_origin_for(1700000000))
        resolver.reset()
        self.assertEqual(await asyncio.to_thread(_resolve_once, resolver, self.params), prohevc_url)
        self.assertEqual(session.calls, [])

        # _try_upgrade_bluray_url must also leave _prohevc and strategy=='always' untouched
        with patch.dict(os.environ, {'BLREC_TRY_RAW_STREAM': '1'}):
            u1, c1 = resolver._try_upgrade_bluray_url(self.bluray_url, [self.bluray_url], self.params)
            self.assertEqual(u1, self.bluray_url)
            self.assertEqual(c1, [self.bluray_url])
            live.hevc_strategy = 'off'  # type: ignore[attr-defined]
            u2, c2 = resolver._try_upgrade_bluray_url(prohevc_url, [prohevc_url], self.params)
            self.assertEqual(u2, prohevc_url)
            self.assertEqual(c2, [prohevc_url])
            self.assertEqual(session.calls, [])

    async def test_fallback_to_bluray_when_prefer_origin_stream_disabled(self) -> None:
        live = _FakeResolverLive(live_start_time=1700000000)
        live.url_batches = [
            [self.origin_url],
            [self.bluray_url],
        ]
        session = _DummySession(lambda url, **kw: _DummyResponse(200, '#EXTM3U\nseg1.m4s\n'))
        resolver = _make_resolver(live, session, prefer_origin_stream=False)

        self.assertEqual(await asyncio.to_thread(_resolve_once, resolver, self.params), self.origin_url)
        resolver.reset()
        self.assertEqual(await asyncio.to_thread(_resolve_once, resolver, self.params), self.bluray_url)
        self.assertEqual(session.calls, [])

    async def test_fallback_to_bluray_when_live_start_time_changes(self) -> None:
        live = _FakeResolverLive(live_start_time=1700000000)
        live.url_batches = [
            [self.origin_url],
            [self.bluray_url],
        ]
        session = _DummySession(lambda url, **kw: _DummyResponse(200, '#EXTM3U\nseg1.m4s\n'))
        resolver = _make_resolver(live, session)

        self.assertEqual(await asyncio.to_thread(_resolve_once, resolver, self.params), self.origin_url)
        live.room_info = _make_room_info(live_start_time=1700009999)
        resolver.reset()
        self.assertEqual(await asyncio.to_thread(_resolve_once, resolver, self.params), self.bluray_url)
        self.assertEqual(session.calls, [])
        self.assertIsNone(resolver._cached_origin)

    async def test_try_upgrade_bluray_cooldown_on_failure_and_keeps_fallback_on_success(self) -> None:
        live = _FakeResolverLive(live_start_time=1700000000)

        # 1) Probe fails -> triggers 15-min cooldown, second call skips probing
        fail_session = _DummySession(lambda url, **kw: _DummyResponse(403, 'Forbidden'))
        fail_resolver = _make_resolver(live, fail_session)
        with patch.dict(os.environ, {'BLREC_TRY_RAW_STREAM': '1'}):
            url1, cands1 = fail_resolver._try_upgrade_bluray_url(
                self.bluray_url, [self.bluray_url, self.bluray_backup], self.params
            )
            self.assertEqual(url1, self.bluray_url)
            self.assertEqual(cands1, [self.bluray_url, self.bluray_backup])
            self.assertEqual(len(fail_session.calls), 1)

            url2, cands2 = fail_resolver._try_upgrade_bluray_url(
                self.bluray_url, [self.bluray_url, self.bluray_backup], self.params
            )
            self.assertEqual(url2, self.bluray_url)
            self.assertEqual(cands2, [self.bluray_url, self.bluray_backup])
            # Cooldown prevented a second HTTP probe
            self.assertEqual(len(fail_session.calls), 1)

        # 2) Probe succeeds -> upgraded raw URLs first, original _bluray URLs preserved at end
        ok_session = _DummySession(lambda url, **kw: _DummyResponse(200, '#EXTM3U\nseg1.m4s\n'))
        ok_resolver = _make_resolver(live, ok_session)
        with patch.dict(os.environ, {'BLREC_TRY_RAW_STREAM': '1'}):
            up_url, up_cands = ok_resolver._try_upgrade_bluray_url(
                self.bluray_url, [self.bluray_url, self.bluray_backup], self.params
            )
            self.assertEqual(up_url, self.origin_url)
            self.assertEqual(
                up_cands,
                [self.origin_url, self.origin_backup, self.bluray_url, self.bluray_backup],
            )


class TestSkipAutoResumeOnTitleChange(unittest.IsolatedAsyncioTestCase):
    async def test_auto_resumes_on_title_change_and_preserves_internal_danmaku(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            recorder, live = _make_recorder(title='雜談中', out_dir=tmpdir, archive_dir=tmpdir)
            await recorder.start()
            self.assertTrue(recorder.recording)

            res = await recorder.skip_current_live(
                delete_files=False, auto_resume_on_title_change=True
            )
            self.assertTrue(res['skipping_current_live'])
            self.assertTrue(res['auto_resume_on_title_change'])
            self.assertTrue(recorder.skip_auto_resume_on_title_change)
            self.assertFalse(recorder.recording)
            self.assertTrue(recorder.danmaku_only_active)
            recorder._danmaku_dumper.clear_internal_files.reset_mock()

            # Title changed to non-filtered title -> auto-resume
            new_room = _make_room_info(title='歌回開始！', live_start_time=live.room_info.live_start_time)
            live.room_info = new_room
            await recorder.on_room_changed(new_room)

            self.assertFalse(recorder.skipping_current_live)
            self.assertFalse(recorder.skip_auto_resume_on_title_change)
            self.assertTrue(recorder.recording)
            self.assertFalse(recorder.danmaku_only_active)
            # Internal danmaku stopped & preserved (not cleared during _start_recording)
            recorder._danmaku_dumper.stop_internal_dump.assert_awaited()
            recorder._danmaku_dumper.clear_internal_files.assert_not_called()

    async def test_does_not_resume_when_title_unchanged_or_matches_filter_or_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            recorder, live = _make_recorder(
                title='帶貨中',
                title_filter_patterns='帶貨|廣告',
                out_dir=tmpdir,
                archive_dir=tmpdir,
            )
            await recorder.start()
            await recorder.skip_current_live(
                delete_files=False, auto_resume_on_title_change=True
            )
            self.assertTrue(recorder.skipping_current_live)

            # 1) Same title -> stay skipped
            same_room = _make_room_info(title='帶貨中', live_start_time=live.room_info.live_start_time)
            live.room_info = same_room
            await recorder.on_room_changed(same_room)
            self.assertTrue(recorder.skipping_current_live)
            self.assertFalse(recorder.recording)

            # 2) Changed title still matches filter -> stay skipped, update _skipped_title
            filtered_room = _make_room_info(title='工商廣告時間', live_start_time=live.room_info.live_start_time)
            live.room_info = filtered_room
            await recorder.on_room_changed(filtered_room)
            self.assertTrue(recorder.skipping_current_live)
            self.assertFalse(recorder.recording)
            self.assertEqual(recorder._skipped_title, '工商廣告時間')

            # 3) Disable auto_resume_on_title_change via second skip_current_live call -> stay skipped even on normal title
            res2 = await recorder.skip_current_live(
                delete_files=False, auto_resume_on_title_change=False
            )
            self.assertFalse(res2['auto_resume_on_title_change'])
            self.assertFalse(recorder.skip_auto_resume_on_title_change)

            normal_room = _make_room_info(title='正常唱歌', live_start_time=live.room_info.live_start_time)
            live.room_info = normal_room
            await recorder.on_room_changed(normal_room)
            self.assertTrue(recorder.skipping_current_live)
            self.assertFalse(recorder.recording)

    async def test_origin_cache_cleared_on_live_ended_and_new_session_reset(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            recorder, live = _make_recorder(
                title='測試', live_start_time=1700000000, out_dir=tmpdir, archive_dir=tmpdir
            )
            recorder._stream_recorder.clear_origin_cache = MagicMock()  # type: ignore[method-assign]

            await recorder.start()
            # Same live_start_time on stream reset -> do NOT clear cache
            await recorder.on_live_stream_reset(live)  # type: ignore[arg-type]
            recorder._stream_recorder.clear_origin_cache.assert_not_called()

            # New live_start_time on stream reset -> clear cache
            live.room_info = _make_room_info(title='測試', live_start_time=1700005555)
            await recorder.on_live_stream_reset(live)  # type: ignore[arg-type]
            self.assertEqual(recorder._stream_recorder.clear_origin_cache.call_count, 1)

            # on_live_ended -> clear cache
            with patch('asyncio.sleep', new=AsyncMock()):
                await recorder.on_live_ended(live)  # type: ignore[arg-type]
            self.assertEqual(recorder._stream_recorder.clear_origin_cache.call_count, 2)

    async def test_settings_and_schema_defaults(self) -> None:
        self.assertIsNone(RecorderOptions().prefer_origin_stream)
        self.assertTrue(RecorderSettings().prefer_origin_stream)
        self.assertIsNone(RecorderOptions().hevc_strategy)
        self.assertEqual(RecorderSettings().hevc_strategy, 'off')
        self.assertEqual(RecorderOptions(hevc_strategy='on_bluray').hevc_strategy, 'on_bluray')
        self.assertEqual(RecorderSettings(hevc_strategy='always').hevc_strategy, 'always')
        with self.assertRaises(ValidationError):
            RecorderOptions(hevc_strategy='invalid')  # type: ignore[arg-type]
        with self.assertRaises(ValidationError):
            RecorderSettings(hevc_strategy='invalid')  # type: ignore[arg-type]
        tp = TaskParam(
            out_dir='.',
            path_template='{roomid}',
            filesize_limit=0,
            duration_limit=0,
            base_api_urls=['https://api.bilibili.com'],
            base_live_api_urls=['https://api.live.bilibili.com'],
            base_play_info_api_urls=['https://api.live.bilibili.com'],
            user_agent='ua',
            cookie='',
            danmu_uname=False,
            record_gift_send=True,
            record_free_gifts=True,
            record_guard_buy=True,
            record_super_chat=True,
            save_raw_danmaku=False,
            stream_format='fmp4',
            recording_mode='standard',
            quality_number=10000,
            fmp4_stream_timeout=10,
            read_timeout=3,
            disconnection_timeout=600,
            buffer_size=8192,
            save_cover=False,
            cover_save_strategy='default',  # type: ignore[arg-type]
            cover_widescreen=True,
            remux_to_mp4=False,
            inject_extra_metadata=True,
            delete_source='auto',  # type: ignore[arg-type]
        )
        self.assertEqual(tp.hevc_strategy, 'off')
        self.assertTrue(SkipCurrentLiveRequest().auto_resume_on_title_change)
        self.assertFalse(
            TaskStatus(
                monitor_enabled=True,
                recorder_enabled=True,
                running_status='waiting',  # type: ignore[arg-type]
                stream_url='',
                stream_host='',
                dl_total=0,
                dl_rate=0.0,
                rec_elapsed=0.0,
                rec_total=0,
                rec_rate=0.0,
                danmu_total=0,
                danmu_rate=0.0,
                real_stream_format=None,
                real_quality_number=None,
            ).skip_auto_resume_on_title_change
        )


class TestOriginKeepaliveDuringSkip(unittest.IsolatedAsyncioTestCase):
    async def test_keepalive_runs_stops_on_single_failure_and_cancels_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            recorder, live = _make_recorder(
                title='雜談', live_start_time=1700000000, out_dir=tmpdir, archive_dir=tmpdir
            )
            await recorder.start()

            probe_results = [True, True, False, True]
            probe_calls: List[int] = []
            cache_present = {'ok': True}

            def _has_cache(ls: int) -> bool:
                return cache_present['ok'] and ls == 1700000000

            def _keepalive(ls: int) -> bool:
                probe_calls.append(ls)
                res = probe_results.pop(0) if probe_results else False
                if not res:
                    cache_present['ok'] = False
                return res

            recorder._stream_recorder.has_cached_origin_for = _has_cache  # type: ignore[method-assign]
            recorder._stream_recorder.keepalive_cached_origin = _keepalive  # type: ignore[method-assign]

            with patch.dict(
                os.environ,
                {'BLREC_ORIGIN_KEEPALIVE': '1', 'BLREC_ORIGIN_KEEPALIVE_INTERVAL_SEC': '0.02'},
            ):
                await recorder.skip_current_live(delete_files=False)
                task = recorder._origin_keepalive_task
                self.assertIsNotNone(task)
                assert task is not None
                await asyncio.wait_for(task, timeout=2.0)
                self.assertEqual(len(probe_calls), 3)
                self.assertFalse(cache_present['ok'])
                # No further probes after single failure
                await asyncio.sleep(0.06)
                self.assertEqual(len(probe_calls), 3)

            await recorder.stop()

    async def test_keepalive_cancelled_on_cancel_skip_and_live_ended_and_disabled_by_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            recorder, live = _make_recorder(
                title='雜談', live_start_time=1700000000, out_dir=tmpdir, archive_dir=tmpdir
            )
            await recorder.start()
            recorder._stream_recorder.has_cached_origin_for = lambda ls: ls == 1700000000  # type: ignore[method-assign]
            recorder._stream_recorder.keepalive_cached_origin = lambda ls: True  # type: ignore[method-assign]

            # 1) Disabled via env -> task not started
            with patch.dict(os.environ, {'BLREC_ORIGIN_KEEPALIVE': '0', 'BLREC_ORIGIN_KEEPALIVE_INTERVAL_SEC': '0.02'}):
                await recorder.skip_current_live(delete_files=False)
                self.assertIsNone(recorder._origin_keepalive_task)
            await recorder.cancel_skip_current_live()

            # 2) Cancelled on cancel_skip_current_live()
            with patch.dict(os.environ, {'BLREC_ORIGIN_KEEPALIVE': '1', 'BLREC_ORIGIN_KEEPALIVE_INTERVAL_SEC': '10'}):
                await recorder.skip_current_live(delete_files=False)
                t1 = recorder._origin_keepalive_task
                self.assertIsNotNone(t1)
                assert t1 is not None
                await recorder.cancel_skip_current_live()
                await asyncio.sleep(0)
                self.assertIsNone(recorder._origin_keepalive_task)
                self.assertTrue(t1.cancelled() or t1.done())

            # 3) Cancelled on on_live_ended()
            with patch.dict(os.environ, {'BLREC_ORIGIN_KEEPALIVE': '1', 'BLREC_ORIGIN_KEEPALIVE_INTERVAL_SEC': '10'}):
                await recorder.skip_current_live(delete_files=False)
                t2 = recorder._origin_keepalive_task
                self.assertIsNotNone(t2)
                assert t2 is not None
                with patch('asyncio.sleep', new=AsyncMock()):
                    await recorder.on_live_ended(live)  # type: ignore[arg-type]
                await asyncio.sleep(0)
                self.assertIsNone(recorder._origin_keepalive_task)
                self.assertTrue(t2.cancelled() or t2.done())

            await recorder.stop()


class TestHevcStrategySelection(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def _make_streams(*, avc_base: str, hevc_base: Optional[str]) -> List[Dict[str, Any]]:
        codecs: List[Dict[str, Any]] = [
            {
                'codec_name': 'avc',
                'current_qn': 10000,
                'accept_qn': [10000, 400],
                'base_url': avc_base,
                'url_info': [{'host': 'https://d1--ov-gotcha04.bilivideo.com', 'extra': '?expires=9999999999'}],
            }
        ]
        if hevc_base is not None:
            codecs.append(
                {
                    'codec_name': 'hevc',
                    'current_qn': 10000,
                    'accept_qn': [10000, 400],
                    'base_url': hevc_base,
                    'url_info': [{'host': 'https://d1--ov-gotcha04.bilivideo.com', 'extra': '?expires=9999999999'}],
                }
            )
        return [
            {
                'protocol_name': 'http_hls',
                'format': [{'format_name': 'fmp4', 'codec': codecs}],
            }
        ]

    async def test_three_tier_hevc_strategy_and_cooldown(self) -> None:
        live = Live(10001)
        try:
            live._room_info = _make_room_info(room_id=10001, live_start_time=1700000000)
            avc_origin = '/live-bvc/111/live_10001_origin/index.m3u8'
            avc_bluray = '/live-bvc/111/live_10001_origin_bluray/index.m3u8'
            hevc_path = '/live-bvc/111/live_10001_origin_prohevc/index.m3u8'

            # Invalid value safely falls back to 'off'
            live.hevc_strategy = 'invalid_mode'  # type: ignore[assignment]
            self.assertEqual(live.hevc_strategy, 'off')

            with patch.dict(os.environ, {'BLREC_HEVC_ROOMS': ''}):
                # 1) off -> keeps AVC even on _bluray
                live.hevc_strategy = 'off'
                with patch.object(
                    live, 'get_live_streams', new=AsyncMock(return_value=self._make_streams(avc_base=avc_bluray, hevc_base=hevc_path))
                ):
                    urls = await live.get_live_stream_urls(10000, stream_format='fmp4')
                    self.assertIn('_bluray', urls[0])

                # 2) on_bluray -> keeps AVC on true origin, switches to _prohevc on _bluray
                live.hevc_strategy = 'on_bluray'
                with patch.object(
                    live, 'get_live_streams', new=AsyncMock(return_value=self._make_streams(avc_base=avc_origin, hevc_base=hevc_path))
                ):
                    urls = await live.get_live_stream_urls(10000, stream_format='fmp4')
                    self.assertIn('live_10001_origin/index.m3u8', urls[0])
                with patch.object(
                    live, 'get_live_streams', new=AsyncMock(return_value=self._make_streams(avc_base=avc_bluray, hevc_base=hevc_path))
                ):
                    urls = await live.get_live_stream_urls(10000, stream_format='fmp4')
                    self.assertIn('_prohevc', urls[0])

                # 3) always -> switches to _prohevc even when AVC is true origin
                live.hevc_strategy = 'always'
                with patch.object(
                    live, 'get_live_streams', new=AsyncMock(return_value=self._make_streams(avc_base=avc_origin, hevc_base=hevc_path))
                ):
                    urls = await live.get_live_stream_urls(10000, stream_format='fmp4')
                    self.assertIn('_prohevc', urls[0])

                # 4) always with no HEVC stream -> falls back cleanly to AVC without error
                with patch.object(
                    live, 'get_live_streams', new=AsyncMock(return_value=self._make_streams(avc_base=avc_origin, hevc_base=None))
                ):
                    urls = await live.get_live_stream_urls(10000, stream_format='fmp4')
                    self.assertIn('live_10001_origin/index.m3u8', urls[0])

                # 5) mark_hevc_404 cooldown active -> falls back to AVC even when strategy=='always'
                live.mark_hevc_404(cooldown_sec=900.0, stream_key=hevc_path)
                with patch.object(
                    live, 'get_live_streams', new=AsyncMock(return_value=self._make_streams(avc_base=avc_origin, hevc_base=hevc_path))
                ):
                    urls = await live.get_live_stream_urls(10000, stream_format='fmp4')
                    self.assertIn('live_10001_origin/index.m3u8', urls[0])
        finally:
            await live.deinit()


if __name__ == '__main__':
    unittest.main()
