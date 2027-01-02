from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import sqlite3
import sys
import tempfile
import time
import types
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

from fastapi import FastAPI

_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src'))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from blrec.history import HistoryService, HistoryStore, clear_danmaku_cache
from blrec.history.danmaku_index import (
    discover_session_danmaku_xmls,
    search_danmaku_xml_audience,
    summarize_danmaku_xml,
)
from blrec.history.streamer_queries import _calendar_level
from blrec.utils.url import is_transcoded_stream_url


def _local_day_ts(days_ago: int, hour: int = 12, minute: int = 0) -> float:
    today = datetime.now().astimezone().replace(hour=hour, minute=minute, second=0, microsecond=0)
    return (today - timedelta(days=days_ago)).timestamp()


def _load_history_router_module() -> Any:
    """Load src/blrec/web/routers/history.py without triggering blrec.web.main / blrec.bili.net."""
    router_path = os.path.join(_SRC_DIR, 'blrec', 'web', 'routers', 'history.py')
    responses_path = os.path.join(_SRC_DIR, 'blrec', 'web', 'responses.py')
    schemas_path = os.path.join(_SRC_DIR, 'blrec', 'web', 'schemas.py')

    # Build isolated namespace packages under a private root so real blrec.web.__init__ never runs.
    pkg_root = '_test_blrec_web_stub'
    if pkg_root not in sys.modules:
        root_pkg = types.ModuleType(pkg_root)
        root_pkg.__path__ = []  # type: ignore[attr-defined]
        sys.modules[pkg_root] = root_pkg

        web_pkg = types.ModuleType(f'{pkg_root}.web')
        web_pkg.__path__ = []  # type: ignore[attr-defined]
        sys.modules[f'{pkg_root}.web'] = web_pkg

        routers_pkg = types.ModuleType(f'{pkg_root}.web.routers')
        routers_pkg.__path__ = []  # type: ignore[attr-defined]
        sys.modules[f'{pkg_root}.web.routers'] = routers_pkg

        for mod_name, file_path in (
            (f'{pkg_root}.web.schemas', schemas_path),
            (f'{pkg_root}.web.responses', responses_path),
            (f'{pkg_root}.web.routers.history', router_path),
        ):
            spec = importlib.util.spec_from_file_location(mod_name, file_path)
            assert spec is not None and spec.loader is not None
            mod = importlib.util.module_from_spec(spec)
            sys.modules[mod_name] = mod
            spec.loader.exec_module(mod)

    return sys.modules[f'{pkg_root}.web.routers.history']


async def _asgi_get(
    asgi_app: FastAPI, path: str, query_params: Optional[Dict[str, Any]] = None
) -> Tuple[int, Any]:
    qs = urlencode(
        [(k, str(v).lower() if isinstance(v, bool) else str(v)) for k, v in (query_params or {}).items()]
    ).encode('utf-8')
    scope = {
        'type': 'http',
        'asgi': {'version': '3.0'},
        'http_version': '1.1',
        'method': 'GET',
        'scheme': 'http',
        'path': path,
        'raw_path': path.encode('utf-8'),
        'query_string': qs,
        'headers': [(b'host', b'testserver'), (b'accept', b'application/json')],
        'client': ('127.0.0.1', 12345),
        'server': ('testserver', 80),
    }

    sent = False

    async def receive() -> Dict[str, Any]:
        nonlocal sent
        if not sent:
            sent = True
            return {'type': 'http.request', 'body': b'', 'more_body': False}
        return {'type': 'http.disconnect'}

    status_code = 0
    chunks: List[bytes] = []

    async def send(message: Dict[str, Any]) -> None:
        nonlocal status_code
        if message['type'] == 'http.response.start':
            status_code = int(message['status'])
        elif message['type'] == 'http.response.body':
            chunks.append(message.get('body', b''))

    await asgi_app(scope, receive, send)
    body = b''.join(chunks)
    return status_code, json.loads(body.decode('utf-8')) if body else None


class _FakeAppFacade:
    """Minimal facade exposing the same methods as Application for router testing."""

    def __init__(self, service: HistoryService, live_meta: Optional[Dict[str, Any]] = None) -> None:
        self._service = service
        self._live_meta = live_meta

    def get_streamer_history(
        self,
        room_id: int,
        *,
        days: Optional[int] = None,
        limit: int = 100,
        offset: int = 0,
        include_danmaku_stats: bool = True,
        status: Optional[str] = None,
        q: Optional[str] = None,
    ) -> Dict[str, Any]:
        return self._service.get_streamer_history(
            room_id,
            days=days,
            limit=limit,
            offset=offset,
            include_danmaku_stats=include_danmaku_stats,
            live_meta=self._live_meta,
            status=status,
            q=q,
        )

    def search_streamer_audience(
        self,
        room_id: int,
        *,
        query: str,
        limit_per_session: int = 20,
        max_sessions: int = 100,
    ) -> Dict[str, Any]:
        return self._service.search_streamer_audience(
            room_id,
            query=query,
            limit_per_session=limit_per_session,
            max_sessions=max_sessions,
        )


class TestDanmakuIndex(unittest.TestCase):
    def setUp(self) -> None:
        clear_danmaku_cache()

    def test_blrec_and_bililive_xml_parsing_and_tolerance(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)

            # 1. blrec XML with style block, control chars, HTML entities, all 4 event types, empty speaker
            blrec_xml = tmp_path / 'blrec_sample.xml'
            blrec_content = (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<i>\n'
                '  <BlrecXmlStyle><z:stylesheet xmlns:z="http://www.w3.org/1999/XSL/Transform">'
                '<z:template match="/"><d>fake</d></z:template></z:stylesheet></BlrecXmlStyle>\n'
                '  <metadata><user_name>TestStreamer</user_name></metadata>\n'
                '  <d p="12.500,1,25,16777215,1700000000000,0,abc123,1" uid="10001" user="Alice">Hello &amp;lt;3\x00\x0b</d>\n'
                '  <d p="15.000,1,25,16777215,1700000001000,0,abc123,2" uid="10001" user="Alice">Second msg</d>\n'
                '  <d p="20.000,1,25,16777215,1700000002000,0,0,3" uid="0" user="">anon empty</d>\n'
                '  <sc ts="30.250" uid="10002" user="BobSC" price="50" time="60">Super chat!\x08</sc>\n'
                '  <guard ts="45.000" uid="10003" user="CarolGuard" giftname="舰长" count="1" price="198000" level="3" />\n'
                '  <gift ts="60.500" uid="10001" user="Alice" giftname="辣条" giftcount="10" cointype="银瓜子" price="1000" />\n'
                '</i>\n'
            )
            blrec_xml.write_bytes(blrec_content.encode('utf-8'))

            summary = summarize_danmaku_xml(str(blrec_xml))
            self.assertIsNotNone(summary)
            assert summary is not None
            self.assertEqual(summary.danmu_count, 3)  # 3 <d> tags (style <d> is not direct child of <i>)
            self.assertEqual(len(summary.unique_user_keys), 3)  # 10001, 10002, 10003 (empty anon ignored)

            # Audience lookup on blrec XML: by UID
            alice_hits = search_danmaku_xml_audience(str(blrec_xml), '10001')
            self.assertEqual(len(alice_hits), 3)  # 2 danmu + 1 gift
            self.assertEqual(alice_hits[0].kind, 'd')
            self.assertEqual(alice_hits[0].text, 'Hello <3')
            self.assertEqual(alice_hits[2].kind, 'gift')
            self.assertIn('辣条', alice_hits[2].text)

            # 2. BililiveRecorder XML (uid inside p[6], no uid attr on <d>, plus masked uid=0 with username)
            bili_xml = tmp_path / 'bililive_sample.xml'
            bili_xml.write_text(
                '<?xml version="1.0" encoding="utf-8"?>\n'
                '<i>\n'
                '  <BililiveRecorder version="2.20.0" />\n'
                '  <BililiveRecorderRecordInfo roomid="25034104" name="Milk" title="Test" />\n'
                '  <d p="5.25,1,25,16777215,1700000000000,0,22899234,0" user="ExamBot">bililive msg</d>\n'
                '  <d p="8.00,1,25,16777215,1700000001000,0,0,0" user="MaskedViewer">masked uid msg</d>\n'
                '  <guard ts="12.0" uid="34257084" user="Poppit" level="3" count="2" price="396000" />\n'
                '</i>\n',
                encoding='utf-8',
            )
            b_summary = summarize_danmaku_xml(str(bili_xml))
            self.assertIsNotNone(b_summary)
            assert b_summary is not None
            self.assertEqual(b_summary.danmu_count, 2)
            self.assertEqual(len(b_summary.unique_user_keys), 3)
            self.assertIn('uid:22899234', b_summary.unique_user_keys)
            self.assertIn('user:maskedviewer', b_summary.unique_user_keys)
            self.assertIn('uid:34257084', b_summary.unique_user_keys)

            # Case-insensitive username substring match
            masked_hits = search_danmaku_xml_audience(str(bili_xml), 'maskedVIEW')
            self.assertEqual(len(masked_hits), 1)
            self.assertEqual(masked_hits[0].user, 'MaskedViewer')
            self.assertEqual(masked_hits[0].uid, '')

            # Guard without giftname maps level 3 -> 艦長
            guard_hits = search_danmaku_xml_audience(str(bili_xml), '34257084')
            self.assertEqual(len(guard_hits), 1)
            self.assertEqual(guard_hits[0].kind, 'guard')
            self.assertEqual(guard_hits[0].text, '艦長 x2')

            # 3. Truncated XML (missing closing </i>) still recovers gracefully
            trunc_xml = tmp_path / 'truncated.xml'
            trunc_xml.write_text(
                '<?xml version="1.0" encoding="utf-8"?>\n'
                '<i>\n'
                '  <d p="1.0,1,25,16777215,1700000000000,0,777,0" user="TruncUser">survived</d>\n',
                encoding='utf-8',
            )
            t_summary = summarize_danmaku_xml(str(trunc_xml))
            self.assertIsNotNone(t_summary)
            assert t_summary is not None
            self.assertEqual(t_summary.danmu_count, 1)
            self.assertEqual(len(t_summary.unique_user_keys), 1)

            # 4. Completely corrupted non-XML garbage returns None without raising
            corrupt_xml = tmp_path / 'corrupt.xml'
            corrupt_xml.write_bytes(b'\x89PNG\r\n\x1a\n\x00\x00not valid xml at all {{{')
            self.assertIsNone(summarize_danmaku_xml(str(corrupt_xml)))
            self.assertEqual(search_danmaku_xml_audience(str(corrupt_xml), 'a'), [])

            # 5. Missing file returns None
            self.assertIsNone(summarize_danmaku_xml(str(tmp_path / 'does_not_exist.xml')))

    def test_cache_invalidation_on_file_update(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            xml_path = Path(tmp) / 'dynamic.xml'
            xml_path.write_text(
                '<?xml version="1.0" encoding="utf-8"?><i>'
                '<d p="1.0,1,25,16777215,1700000000000,0,101,0" user="U1">hi</d>'
                '</i>',
                encoding='utf-8',
            )
            s1 = summarize_danmaku_xml(str(xml_path))
            self.assertIsNotNone(s1)
            assert s1 is not None
            self.assertEqual(len(s1.unique_user_keys), 1)

            # Modify file (size changes -> cache key invalidates automatically)
            xml_path.write_text(
                '<?xml version="1.0" encoding="utf-8"?><i>'
                '<d p="1.0,1,25,16777215,1700000000000,0,101,0" user="U1">hi</d>'
                '<d p="2.0,1,25,16777215,1700000001000,0,102,0" user="U2">yo</d>'
                '</i>',
                encoding='utf-8',
            )
            s2 = summarize_danmaku_xml(str(xml_path))
            self.assertIsNotNone(s2)
            assert s2 is not None
            self.assertEqual(len(s2.unique_user_keys), 2)

    def test_discover_session_danmaku_xmls_dedup_and_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            vid1 = tmp_path / 'part1.flv'
            xml1 = tmp_path / 'part1.xml'
            vid2 = tmp_path / 'part2.mp4'  # no sibling xml
            explicit_xml = tmp_path / 'explicit.xml'

            vid1.write_bytes(b'flv')
            xml1.write_text('<i></i>', encoding='utf-8')
            vid2.write_bytes(b'mp4')
            explicit_xml.write_text('<i></i>', encoding='utf-8')

            rows = [
                {'source_path': str(vid1), 'result_path': str(tmp_path / 'part1.mp4')},
                {'source_path': str(xml1), 'result_path': '', 'file_kind': 'danmaku'},
                {'source_path': str(vid2), 'result_path': ''},
                {'source_path': str(explicit_xml), 'result_path': ''},
                {'source_path': str(tmp_path / 'deleted.xml'), 'result_path': ''},
            ]
            found = discover_session_danmaku_xmls(rows)
            self.assertEqual(len(found), 2)
            self.assertEqual(
                {os.path.normcase(p) for p in found},
                {os.path.normcase(str(xml1.resolve())), os.path.normcase(str(explicit_xml.resolve()))},
            )


class TestStreamerHistoryAndRouter(unittest.TestCase):
    def setUp(self) -> None:
        clear_danmaku_cache()

    def _seed_store(self, tmp_path: Path) -> Tuple[HistoryStore, Dict[str, int]]:
        db_path = tmp_path / 'history.db'
        store = HistoryStore(str(db_path))
        room_id = 25034104

        # Session 1: today, finished, 1800s (level 1), blrec XML with 3 users (1001, 1002, 1003)
        s1_start = _local_day_ts(0, hour=10)
        s1_id = store.start_session(
            room_id=room_id,
            user_name='MilkTea',
            title='Morning Stream',
            area_name='Chat',
            started_at=s1_start,
            title_history=[
                {'ts': s1_start, 'title': 'Morning Stream'},
                {'ts': s1_start + 600, 'title': 'Morning Stream (Updated)'},
            ],
        )
        store.finish_session(
            s1_id,
            status='finished',
            ended_at=s1_start + 1800,
            duration_sec=1800.0,
            total_size=500_000,
            user_name='MilkTea',
            title='Morning Stream (Updated)',
            area_name='Chat',
            title_history=[
                {'ts': s1_start, 'title': 'Morning Stream'},
                {'ts': s1_start + 600, 'title': 'Morning Stream (Updated)'},
            ],
        )
        s1_vid = tmp_path / 's1.flv'
        s1_xml = tmp_path / 's1.xml'
        s1_vid.write_bytes(b'0' * 100)
        s1_xml.write_text(
            '<?xml version="1.0" encoding="utf-8"?><i>'
            '<d p="10.0,1,25,16777215,1700000000000,0,1001,1" uid="1001" user="AlphaFan">hello s1</d>'
            '<d p="20.0,1,25,16777215,1700000001000,0,1001,2" uid="1001" user="AlphaFan">nice stream</d>'
            '<d p="30.0,1,25,16777215,1700000002000,0,1002,3" uid="1002" user="BetaViewer">yo</d>'
            '<sc ts="40.0" uid="1003" user="GammaSC" price="30" time="60">go go go</sc>'
            '</i>',
            encoding='utf-8',
        )
        store.record_file(s1_id, room_id, str(s1_vid), file_size=500_000)

        # Session 2 & 3: 3 days ago on SAME local day -> 2000s + 3000s = 5000s (level 2)
        s2_start = _local_day_ts(3, hour=9)
        s2_id = store.start_session(
            room_id=room_id, user_name='MilkTea', title='Day3 Part 1', area_name='Chat', started_at=s2_start
        )
        store.finish_session(
            s2_id, status='finished', ended_at=s2_start + 2000, duration_sec=2000.0, total_size=600_000
        )
        s2_vid = tmp_path / 's2.mp4'
        s2_xml = tmp_path / 's2.xml'
        s2_vid.write_bytes(b'0' * 100)
        # BililiveRecorder format; shares user 1001 with s1 + adds new user 1004
        s2_xml.write_text(
            '<?xml version="1.0" encoding="utf-8"?><i>'
            '<BililiveRecorder version="2.20.0" />'
            '<d p="5.0,1,25,16777215,1700000000000,0,1001,0" user="AlphaFan">back again!</d>'
            '<d p="15.0,1,25,16777215,1700000001000,0,1004,0" user="DeltaUser">first time</d>'
            '<guard ts="25.0" uid="1001" user="AlphaFan" level="3" count="1" price="198000" />'
            '</i>',
            encoding='utf-8',
        )
        store.record_file(s2_id, room_id, str(s2_vid), file_size=600_000)

        s3_start = _local_day_ts(3, hour=15)
        s3_id = store.start_session(
            room_id=room_id, user_name='MilkTea', title='Day3 Part 2 Interrupted', area_name='Chat', started_at=s3_start
        )
        store.finish_session(
            s3_id, status='interrupted', ended_at=s3_start + 3000, duration_sec=3000.0, total_size=700_000
        )
        # Corrupted xml for s3 -> interacting_users should be None
        s3_vid = tmp_path / 's3.flv'
        s3_xml = tmp_path / 's3.xml'
        s3_vid.write_bytes(b'0' * 100)
        s3_xml.write_bytes(b'corrupted garbage')
        store.record_file(s3_id, room_id, str(s3_vid), file_size=700_000)

        # Session 4: 20 days ago, cancelled, 9000s (level 3), no xml file on disk
        s4_start = _local_day_ts(20, hour=14)
        s4_id = store.start_session(
            room_id=room_id, user_name='MilkTea', title='Day20 Cancelled', area_name='Chat', started_at=s4_start
        )
        store.finish_session(
            s4_id, status='cancelled', ended_at=s4_start + 9000, duration_sec=9000.0, total_size=800_000
        )
        store.record_file(s4_id, room_id, str(tmp_path / 'missing_s4.flv'), file_size=800_000)

        # Session 5: 60 days ago, finished, 16000s (level 4), no xml
        s5_start = _local_day_ts(60, hour=14)
        s5_id = store.start_session(
            room_id=room_id, user_name='MilkTea', title='Day60 Marathon', area_name='Chat', started_at=s5_start
        )
        store.finish_session(
            s5_id, status='finished', ended_at=s5_start + 16000, duration_sec=16000.0, total_size=1_000_000
        )

        # Session 6: 400 days ago (outside 365-day calendar), recording status
        s6_start = _local_day_ts(400, hour=14)
        s6_id = store.start_session(
            room_id=room_id, user_name='OldName', title='Old Stream', area_name='OldArea', started_at=s6_start
        )

        # Unrelated room session to confirm strict room_id isolation
        other_id = store.start_session(
            room_id=99999, user_name='OtherStreamer', title='Other', area_name='Other', started_at=s1_start
        )
        store.finish_session(other_id, status='finished', ended_at=s1_start + 500, duration_sec=500.0, total_size=100)

        store.flush()
        return store, {
            'room_id': room_id,
            's1': s1_id,
            's2': s2_id,
            's3': s3_id,
            's4': s4_id,
            's5': s5_id,
            's6': s6_id,
        }

    def test_calendar_levels_boundaries(self) -> None:
        self.assertEqual(_calendar_level(0.0, session_count=0), 0)
        self.assertEqual(_calendar_level(0.0, session_count=1), 1)
        self.assertEqual(_calendar_level(3599.9, session_count=1), 1)
        self.assertEqual(_calendar_level(3600.0, session_count=1), 2)
        self.assertEqual(_calendar_level(7199.9, session_count=1), 2)
        self.assertEqual(_calendar_level(7200.0, session_count=1), 3)
        self.assertEqual(_calendar_level(14399.9, session_count=1), 3)
        self.assertEqual(_calendar_level(14400.0, session_count=1), 4)

    def test_streamer_history_summary_calendar_and_filters(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store, ids = self._seed_store(Path(tmp))
            try:
                room_id = ids['room_id']
                res = store.get_streamer_history(room_id)

                # Metadata fallback from latest DB session
                self.assertEqual(res['room_id'], room_id)
                self.assertEqual(res['user_name'], 'MilkTea')
                self.assertEqual(res['uid'], 0)
                self.assertEqual(res['face'], '')
                self.assertEqual(res['area_name'], 'Chat')
                self.assertEqual(res['parent_area_name'], '')
                self.assertEqual(res['live_status'], 0)

                summary = res['summary']
                self.assertEqual(summary['total_sessions'], 6)
                self.assertEqual(summary['finished_count'], 3)
                self.assertEqual(summary['interrupted_count'], 1)
                self.assertEqual(summary['cancelled_count'], 1)
                self.assertEqual(summary['recording_count'], 1)
                self.assertAlmostEqual(summary['total_duration_sec'], 1800 + 2000 + 3000 + 9000 + 16000, places=2)
                self.assertEqual(summary['total_bytes'], 500_000 + 600_000 + 700_000 + 800_000 + 1_000_000)
                self.assertEqual(summary['total_danmu'], 5)  # 3 in s1 + 2 in s2
                self.assertEqual(summary['sessions_with_danmaku_xml'], 2)
                # s1 has 3 unique users (1001,1002,1003), s2 has 2 (1001,1004) -> avg round(5/2)=2, total unique=4
                self.assertEqual(summary['avg_interacting_users'], round((3 + 2) / 2))
                self.assertEqual(summary['total_unique_interacting_users'], 4)
                # 4 active days within past 365 days (day 0, day 3, day 20, day 60; day 400 excluded)
                self.assertEqual(summary['active_days_365'], 4)

                # Verify calendar levels across the 4 active days
                cal_by_level = sorted(c['level'] for c in res['calendar'])
                self.assertEqual(cal_by_level, [1, 2, 3, 4])
                cal_by_date = {c['date']: c for c in res['calendar']}
                day3_key = datetime.fromtimestamp(_local_day_ts(3, hour=12)).date().isoformat()
                self.assertEqual(cal_by_date[day3_key]['session_count'], 2)
                self.assertAlmostEqual(cal_by_date[day3_key]['duration_sec'], 5000.0, places=2)
                self.assertEqual(cal_by_date[day3_key]['danmu_count'], 2)
                self.assertEqual(cal_by_date[day3_key]['level'], 2)

                # Verify per-session fields including title_history & interacting_users
                by_id = {s['id']: s for s in res['sessions']}
                self.assertEqual(len(by_id[ids['s1']]['title_history']), 2)
                self.assertEqual(by_id[ids['s1']]['interacting_users'], 3)
                self.assertEqual(by_id[ids['s1']]['danmaku_xml_count'], 1)
                self.assertEqual(by_id[ids['s2']]['interacting_users'], 2)
                self.assertIsNone(by_id[ids['s3']]['interacting_users'])  # corrupted xml
                self.assertEqual(by_id[ids['s3']]['danmaku_xml_count'], 1)
                self.assertIsNone(by_id[ids['s4']]['interacting_users'])  # missing xml
                self.assertEqual(by_id[ids['s4']]['danmaku_xml_count'], 0)

                # days=7 filters summary/sessions to s1, s2, s3 while calendar stays 365 days
                res_7d = store.get_streamer_history(room_id, days=7, limit=2, offset=1)
                self.assertEqual(res_7d['total'], 3)
                self.assertEqual(res_7d['limit'], 2)
                self.assertEqual(res_7d['offset'], 1)
                self.assertEqual(len(res_7d['sessions']), 2)
                self.assertEqual(res_7d['summary']['total_sessions'], 3)
                self.assertEqual(res_7d['summary']['active_days_365'], 4)

                # include_danmaku_stats=False skips XML parsing
                res_fast = store.get_streamer_history(room_id, include_danmaku_stats=False)
                self.assertIsNone(res_fast['summary']['avg_interacting_users'])
                self.assertIsNone(res_fast['summary']['total_unique_interacting_users'])
                self.assertEqual(res_fast['summary']['sessions_with_danmaku_xml'], 0)
                self.assertIsNone(res_fast['sessions'][0]['interacting_users'])
            finally:
                store.close()

    def test_audience_lookup_uid_and_username(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store, ids = self._seed_store(Path(tmp))
            try:
                room_id = ids['room_id']

                # 1. Lookup by UID across s1 and s2
                res_uid = store.search_streamer_audience(room_id, query='1001', limit_per_session=1)
                self.assertEqual(res_uid['room_id'], room_id)
                self.assertEqual(res_uid['query'], '1001')
                self.assertEqual(res_uid['scanned_session_count'], 6)
                self.assertEqual(res_uid['matched_session_count'], 2)
                self.assertEqual(res_uid['total_messages'], 4)  # 2 in s1 + 2 in s2
                self.assertEqual(len(res_uid['matched_users']), 1)
                self.assertEqual(res_uid['matched_users'][0]['uid'], '1001')
                self.assertEqual(res_uid['matched_users'][0]['user'], 'AlphaFan')
                self.assertEqual(res_uid['matched_users'][0]['total_messages'], 4)
                self.assertEqual(res_uid['matched_users'][0]['session_count'], 2)

                # Sessions sorted by started_at DESC, and limit_per_session=1 respected while message_count=2
                self.assertEqual(res_uid['sessions'][0]['session_id'], ids['s1'])
                self.assertEqual(res_uid['sessions'][0]['message_count'], 2)
                self.assertEqual(len(res_uid['sessions'][0]['messages']), 1)
                self.assertEqual(res_uid['sessions'][1]['session_id'], ids['s2'])
                self.assertEqual(res_uid['sessions'][1]['message_count'], 2)
                self.assertEqual(len(res_uid['sessions'][1]['messages']), 1)

                # 2. Lookup by case-insensitive username substring (with warm cache!)
                res_name = store.search_streamer_audience(room_id, query='gammas')
                self.assertEqual(res_name['matched_session_count'], 1)
                self.assertEqual(res_name['total_messages'], 1)
                msg = res_name['sessions'][0]['messages'][0]
                self.assertEqual(msg['kind'], 'sc')
                self.assertEqual(msg['uid'], '1003')
                self.assertEqual(msg['user'], 'GammaSC')
                self.assertEqual(msg['text'], 'go go go')
                self.assertIn('¥30', msg['extra'])

                # 3. max_sessions caps scanned_session_count
                res_cap = store.search_streamer_audience(room_id, query='1001', max_sessions=1)
                self.assertEqual(res_cap['scanned_session_count'], 1)
                self.assertEqual(res_cap['matched_session_count'], 1)
                self.assertEqual(res_cap['total_messages'], 2)
            finally:
                store.close()

    def test_fastapi_router_endpoints(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store, ids = self._seed_store(Path(tmp))
            try:
                room_id = ids['room_id']
                service = HistoryService(store, task_manager=None, enabled=True)
                live_meta = {
                    'user_name': 'MilkTeaLive',
                    'uid': 88888,
                    'face': 'https://i0.hdslb.com/bfs/face/test.jpg',
                    'area_name': 'Virtual',
                    'parent_area_name': 'VUP',
                    'live_status': 1,
                }

                history_router_mod = _load_history_router_module()
                history_router_mod.app = _FakeAppFacade(service, live_meta=live_meta)

                api = FastAPI()
                api.include_router(history_router_mod.router)

                async def run_checks() -> None:
                    # 1. GET /api/v1/history/streamers/{room_id}
                    code, data = await _asgi_get(api, f'/api/v1/history/streamers/{room_id}')
                    self.assertEqual(code, 200)
                    self.assertEqual(data['room_id'], room_id)
                    self.assertEqual(data['user_name'], 'MilkTeaLive')
                    self.assertEqual(data['uid'], 88888)
                    self.assertEqual(data['face'], live_meta['face'])
                    self.assertEqual(data['area_name'], 'Virtual')
                    self.assertEqual(data['parent_area_name'], 'VUP')
                    self.assertEqual(data['live_status'], 1)
                    self.assertEqual(data['summary']['total_sessions'], 6)
                    self.assertEqual(data['summary']['total_danmu'], 5)
                    self.assertEqual(data['summary']['total_unique_interacting_users'], 4)
                    self.assertEqual(data['total'], 6)

                    # 2. Query params: days, limit, offset, include_danmaku_stats
                    code_q, data_q = await _asgi_get(
                        api,
                        f'/api/v1/history/streamers/{room_id}',
                        {'days': 7, 'limit': 2, 'offset': 0, 'include_danmaku_stats': False},
                    )
                    self.assertEqual(code_q, 200)
                    self.assertEqual(data_q['total'], 3)
                    self.assertEqual(len(data_q['sessions']), 2)
                    self.assertIsNone(data_q['summary']['avg_interacting_users'])

                    # 3. GET /api/v1/history/streamers/{room_id}/audience
                    code_a, data_a = await _asgi_get(
                        api,
                        f'/api/v1/history/streamers/{room_id}/audience',
                        {'q': 'alphafan', 'limit_per_session': 20, 'max_sessions': 50},
                    )
                    self.assertEqual(code_a, 200)
                    self.assertEqual(data_a['room_id'], room_id)
                    self.assertEqual(data_a['query'], 'alphafan')
                    self.assertEqual(data_a['total_messages'], 4)
                    self.assertEqual(data_a['matched_session_count'], 2)
                    self.assertEqual(len(data_a['matched_users']), 1)
                    self.assertEqual(data_a['matched_users'][0]['uid'], '1001')

                    # 4. Query validation (empty q -> 422, invalid days=0 -> 422)
                    code_bad_q, _ = await _asgi_get(
                        api, f'/api/v1/history/streamers/{room_id}/audience', {'q': ''}
                    )
                    self.assertEqual(code_bad_q, 422)
                    code_bad_days, _ = await _asgi_get(
                        api, f'/api/v1/history/streamers/{room_id}', {'days': 0}
                    )
                    self.assertEqual(code_bad_days, 422)

                asyncio.run(run_checks())
            finally:
                store.close()


class TestTranscodedQualityAndGhostCleanup(unittest.TestCase):
    def test_is_transcoded_stream_url(self) -> None:
        self.assertTrue(
            is_transcoded_stream_url(
                'https://d1--cn-gotcha01.bilivideo.com/live-bvc/12345/live_1_2_bluray/index.m3u8?expires=1'
            )
        )
        self.assertTrue(
            is_transcoded_stream_url(
                'https://cn-sh.bilivideo.com/live-bvc/live_1_2/index.m3u8?suffix=bluray&foo=1'
            )
        )
        self.assertTrue(
            is_transcoded_stream_url(
                'https://cn-sh.bilivideo.com/live-bvc/live_1_2_prohevc.flv'
            )
        )
        self.assertTrue(
            is_transcoded_stream_url(
                'https://cn-sh.bilivideo.com/live-bvc/live_1_2_minihevc'
            )
        )
        self.assertTrue(
            is_transcoded_stream_url(
                'https://cn-sh.bilivideo.com/live-bvc/live_1_2_HEVC/index.m3u8'
            )
        )
        self.assertTrue(
            is_transcoded_stream_url(
                'https://cn-sh.bilivideo.com/live-bvc/live_1_2/index.m3u8?suffix=origin_prohevc'
            )
        )
        self.assertFalse(
            is_transcoded_stream_url(
                'https://d1--cn-gotcha01.bilivideo.com/live-bvc/12345/live_1_2/index.m3u8?expires=1'
            )
        )
        self.assertFalse(
            is_transcoded_stream_url(
                'https://cn-sh.bilivideo.com/live-bvc/live_1_2.flv'
            )
        )
        self.assertFalse(
            is_transcoded_stream_url(
                'https://cn-sh.bilivideo.com/live-bvc/live_1_2_bluray_other/index.m3u8'
            )
        )
        self.assertFalse(is_transcoded_stream_url(''))

        async def _check_bili_helpers_reexport() -> None:
            import blrec.setting  # noqa: F401  # match app startup import order
            from blrec.bili.helpers import is_transcoded_stream_url as helper_fn
            from blrec.task.models import RunningStatus, TaskStatus

            self.assertIs(helper_fn, is_transcoded_stream_url)
            ts = TaskStatus(
                monitor_enabled=True,
                recorder_enabled=True,
                running_status=RunningStatus.RECORDING,
                stream_url='https://cdn.example/live_1_bluray/index.m3u8',
                stream_host='cdn.example',
                dl_total=0,
                dl_rate=0.0,
                rec_elapsed=0.0,
                rec_total=0,
                rec_rate=0.0,
                danmu_total=0,
                danmu_rate=0.0,
                real_stream_format='fmp4',
                real_quality_number=10000,
                is_transcoded=True,
            )
            self.assertTrue(ts.is_transcoded)
            ts_default = TaskStatus(
                monitor_enabled=True,
                recorder_enabled=True,
                running_status=RunningStatus.WAITING,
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
            )
            self.assertFalse(ts_default.is_transcoded)

        asyncio.run(_check_bili_helpers_reexport())

    def test_quality_columns_migration_and_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / 'legacy_quality.db'
            now_ts = time.time()
            # Legacy table WITHOUT quality_number, is_transcoded, stream_format
            conn = sqlite3.connect(str(db_path))
            conn.executescript(
                f"""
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
                    peak_rec_rate REAL NOT NULL DEFAULT 0
                );
                INSERT INTO recording_sessions (
                    id, room_id, user_name, title, started_at, ended_at, last_heartbeat_at,
                    duration_sec, total_size, status, file_count
                ) VALUES (1, 25034104, 'Legacy', 'Old', {now_ts - 3600}, {now_ts - 1800}, {now_ts - 1800}, 1800, 10000, 'finished', 1);
                """
            )
            conn.commit()
            conn.close()

            store = HistoryStore(str(db_path))
            try:
                legacy = store.get_session_detail(1)
                self.assertIsNotNone(legacy)
                assert legacy is not None
                self.assertIsNone(legacy['quality_number'])
                self.assertFalse(legacy['is_transcoded'])
                self.assertEqual(legacy['stream_format'], '')

                # Simulate session starting before stream URL resolves, then heartbeat resolves transcoded URL
                class _FakeRoomInfo:
                    room_id = 25034104
                    title = 'Live Stream'
                    area_name = 'Chat'

                class _FakeUserInfo:
                    name = 'MilkTea'

                class _FakeTaskStatus:
                    running_status = 'recording'
                    dl_rate = 1200.0
                    rec_rate = 1100.0
                    rec_total = 4096
                    real_quality_number = 10000
                    stream_url = 'https://cdn.example/live-bvc/live_1_2_bluray/index.m3u8'
                    real_stream_format = 'fmp4'  # no is_transcoded attr -> fallback to stream_url when recording bytes > 0

                class _FakeTaskData:
                    room_info = _FakeRoomInfo()
                    user_info = _FakeUserInfo()
                    task_status = _FakeTaskStatus()

                class _FakeTaskManager:
                    def get_all_task_data(self) -> List[Any]:
                        return [_FakeTaskData()]

                    def get_task_data(self, rid: int) -> Any:
                        return _FakeTaskData()

                service = HistoryService(store, _FakeTaskManager(), enabled=True)
                state = service._start_active_session_locked(
                    25034104,
                    user_name='MilkTea',
                    title='Live Stream',
                    area_name='Chat',
                    now=now_ts - 60,
                )
                service._sample_once(now=now_ts - 30)
                store.flush()

                live_detail = store.get_session_detail(state.session_id)
                self.assertIsNotNone(live_detail)
                assert live_detail is not None
                self.assertEqual(live_detail['quality_number'], 10000)
                self.assertTrue(live_detail['is_transcoded'])
                self.assertEqual(live_detail['stream_format'], 'fmp4')

                # Finish with cleared stream fields -> persisted quality/transcode/format remain intact
                store.finish_session(
                    state.session_id,
                    status='finished',
                    ended_at=now_ts,
                    duration_sec=60.0,
                    total_size=8192,
                )
                store.flush()

                finished_detail = store.get_session_detail(state.session_id)
                self.assertIsNotNone(finished_detail)
                assert finished_detail is not None
                self.assertEqual(finished_detail['quality_number'], 10000)
                self.assertTrue(finished_detail['is_transcoded'])
                self.assertEqual(finished_detail['stream_format'], 'fmp4')

                streamer = store.get_streamer_history(25034104)
                latest = streamer['sessions'][0]
                self.assertEqual(latest['quality_number'], 10000)
                self.assertTrue(latest['is_transcoded'])
                self.assertEqual(latest['stream_format'], 'fmp4')
            finally:
                store.close()

    def test_remove_empty_m4s_and_startup_ghost_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            db_path = tmp_path / 'ghost_test.db'
            store = HistoryStore(str(db_path))
            try:
                now_ts = time.time()
                service = HistoryService(store, task_manager=None, enabled=True)

                # 1. Live removal via on_postprocess_item_updated when 0-second m4s is discarded
                s1 = store.start_session(
                    room_id=100, user_name='Tester', title='Live Ghost', started_at=now_ts - 300
                )
                real_flv = tmp_path / 'real.flv'
                real_mp4 = tmp_path / 'real.mp4'
                empty_m4s = tmp_path / 'empty_tail.m4s'
                real_mp4.write_bytes(b'R' * 500_000)

                store.record_file(s1, 100, str(real_flv), file_size=500_000)
                store.update_file_postprocess(
                    str(real_flv),
                    postprocess_status='completed',
                    result_path=str(real_mp4),
                    file_size=500_000,
                )
                store.record_file(s1, 100, str(empty_m4s), file_size=1024)
                store.flush()

                before = store.get_session_detail(s1)
                assert before is not None
                self.assertEqual(before['file_count'], 2)
                self.assertEqual(before['total_size'], 501_024)

                class _DiscardedItem:
                    room_id = 100
                    source_path = str(empty_m4s)
                    status = 'skipped'
                    result_path = ''
                    error = 'Empty 0-second m4s output discarded'
                    updated_at = now_ts

                service.on_postprocess_item_updated(_DiscardedItem())
                store.flush()

                after = store.get_session_detail(s1)
                assert after is not None
                self.assertEqual(after['file_count'], 1)
                self.assertEqual(after['total_size'], 500_000)
                self.assertEqual(after['postprocess_status'], 'completed')
                self.assertEqual(len(after['files']), 1)
                self.assertEqual(after['files'][0]['source_path'], str(real_flv))

                # 2. Session whose ONLY file was a 0-second m4s -> recomputes to 0 files / 0 size / none
                s_only = store.start_session(
                    room_id=100, user_name='Tester', title='Only Ghost', started_at=now_ts - 200
                )
                only_m4s = tmp_path / 'only_empty.m4s'
                store.record_file(s_only, 100, str(only_m4s), file_size=750)
                store.finish_session(s_only, status='finished', ended_at=now_ts - 190, duration_sec=10.0, total_size=750)
                store.flush()

                store.remove_session_file(100, str(only_m4s))
                store.flush()

                only_detail = store.get_session_detail(s_only)
                assert only_detail is not None
                self.assertEqual(only_detail['file_count'], 0)
                self.assertEqual(only_detail['total_size'], 0)
                self.assertEqual(only_detail['postprocess_status'], 'none')
                self.assertEqual(only_detail['files'], [])

                # 3. Startup cleanup_empty_ghost_files() removes deleted <=8KB .m4s ghosts and preserves real files
                s2 = store.start_session(
                    room_id=200, user_name='Tester2', title='Startup Cleanup', started_at=now_ts - 100
                )
                ghost_a = tmp_path / 'ghost_a.m4s'  # missing on disk, <=8KB -> DELETE
                ghost_b = tmp_path / 'GHOST_B.M4S'  # missing src & missing result, 0B -> DELETE
                existing_m4s = tmp_path / 'still_on_disk.m4s'  # exists on disk -> KEEP
                remuxed_m4s = tmp_path / 'remuxed_src.m4s'  # src gone, result mp4 exists -> KEEP
                remuxed_mp4 = tmp_path / 'remuxed_src.mp4'
                large_deleted_m4s = tmp_path / 'large_deleted.m4s'  # >8192 bytes -> KEEP
                small_deleted_flv = tmp_path / 'small_deleted.flv'  # not .m4s -> KEEP

                existing_m4s.write_bytes(b'x' * 2048)
                remuxed_mp4.write_bytes(b'm' * 4096)

                store.record_file(s2, 200, str(ghost_a), file_size=1024)
                store.record_file(s2, 200, str(ghost_b), file_size=0)
                store.update_file_postprocess(
                    str(ghost_b),
                    postprocess_status='completed',
                    result_path=str(tmp_path / 'GHOST_B.mp4'),
                    file_size=0,
                )
                store.record_file(s2, 200, str(existing_m4s), file_size=2048)
                store.record_file(s2, 200, str(remuxed_m4s), file_size=4096)
                store.update_file_postprocess(
                    str(remuxed_m4s),
                    postprocess_status='completed',
                    result_path=str(remuxed_mp4),
                    file_size=4096,
                )
                store.record_file(s2, 200, str(large_deleted_m4s), file_size=50_000)
                store.record_file(s2, 200, str(small_deleted_flv), file_size=512)
                store.finish_session(s2, status='finished', ended_at=now_ts, duration_sec=100.0)
                store.flush()

                cleaned = store.cleanup_empty_ghost_files()
                self.assertEqual(cleaned, 2)

                s2_detail = store.get_session_detail(s2)
                assert s2_detail is not None
                self.assertEqual(s2_detail['file_count'], 4)
                self.assertEqual(s2_detail['total_size'], 2048 + 4096 + 50_000 + 512)
                remaining_paths = {f['source_path'] for f in s2_detail['files']}
                self.assertNotIn(str(ghost_a), remaining_paths)
                self.assertNotIn(str(ghost_b), remaining_paths)
                self.assertIn(str(existing_m4s), remaining_paths)
                self.assertIn(str(remuxed_m4s), remaining_paths)
                self.assertIn(str(large_deleted_m4s), remaining_paths)
                self.assertIn(str(small_deleted_flv), remaining_paths)
            finally:
                store.close()

    def test_danmaku_stats_persist_after_xml_deleted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            db_path = tmp_path / 'persist_stats.db'
            store = HistoryStore(str(db_path))
            try:
                now_ts = time.time()
                sid = store.start_session(
                    room_id=30288341,
                    user_name='PersistStreamer',
                    title='Stats Persist',
                    started_at=now_ts - 600,
                )
                vid = tmp_path / 'stream.mp4'
                xml = tmp_path / 'stream.xml'
                vid.write_bytes(b'0' * 100)
                xml.write_text(
                    '<?xml version="1.0" encoding="utf-8"?><i>'
                    '<d p="1.0,1,25,16777215,1700000000000,0,101,1" uid="101" user="U1">hi</d>'
                    '<d p="2.0,1,25,16777215,1700000001000,0,102,2" uid="102" user="U2">yo</d>'
                    '<sc ts="3.0" uid="101" user="U1" price="30" time="60">sc!</sc>'
                    '<gift ts="4.0" uid="103" user="U3" giftname="花花" giftcount="1" cointype="gold" price="100" />'
                    '</i>',
                    encoding='utf-8',
                )
                store.record_file(sid, 30288341, str(vid), file_size=100)
                store.finish_session(sid, status='finished', ended_at=now_ts, duration_sec=600.0)
                store.flush()

                # First read parses XML and auto-backfills DB
                first = store.get_streamer_history(30288341)
                store.flush()
                s_first = first['sessions'][0]
                self.assertEqual(s_first['interacting_users'], 3)
                self.assertEqual(s_first['danmu_count'], 2)
                self.assertEqual(s_first['sc_count'], 1)
                self.assertEqual(s_first['gift_count'], 1)

                # Delete XML and clear cache -> DB fallback retains all stats!
                xml.unlink()
                clear_danmaku_cache()
                after = store.get_streamer_history(30288341)
                s_after = after['sessions'][0]
                self.assertEqual(s_after['interacting_users'], 3)
                self.assertEqual(s_after['danmu_count'], 2)
                self.assertEqual(s_after['sc_count'], 1)
                self.assertEqual(s_after['gift_count'], 1)
                self.assertEqual(s_after['guard_governor_count'], 0)
                self.assertEqual(s_after['guard_admiral_count'], 0)
                self.assertEqual(s_after['guard_captain_count'], 0)
                self.assertEqual(after['summary']['guard_governor_count'], 0)
                self.assertEqual(after['summary']['guard_admiral_count'], 0)
                self.assertEqual(after['summary']['guard_captain_count'], 0)
            finally:
                store.close()

    def test_guard_tier_months_and_annual_isolated_in_streamer_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / 'history.db'
            xml1 = Path(tmpdir) / 's1_mixed.xml'
            xml1.write_text(
                '<?xml version="1.0" encoding="utf-8"?><i>'
                '<guard ts="10.0" uid="11" user="AdmSingle" level="2" count="1" price="1998000" giftname="提督"/>'
                '<toast ts="10.1" uid="11" user="AdmSingle" level="2" count="1" unit="月" price="1998000" role="提督"/>'
                '<guard ts="20.0" uid="12" user="CapAnnual" level="3" count="12" price="198000" giftname="舰长"/>'
                '<toast ts="20.1" uid="12" user="CapAnnual" level="3" count="12" unit="月" price="2046000" role="舰长"/>'
                '<guard ts="30.0" uid="13" user="CapSingle" level="3" count="1" price="198000" giftname="舰长"/>'
                '<toast ts="30.1" uid="13" user="CapSingle" level="3" count="1" unit="月" price="198000" role="舰长"/>'
                '</i>',
                encoding='utf-8',
            )
            xml2 = Path(tmpdir) / 's2_annual_gov_adm.xml'
            xml2.write_text(
                '<?xml version="1.0" encoding="utf-8"?><i>'
                '<guard ts="10.0" uid="21" user="AdmAnnual" level="2" count="12" price="1998000" giftname="提督"/>'
                '<toast ts="10.1" uid="21" user="AdmAnnual" level="2" count="12" unit="月" price="20000000" role="提督"/>'
                '<guard ts="20.0" uid="22" user="GovAnnual" level="1" count="12" price="19998000" giftname="总督"/>'
                '<toast ts="20.1" uid="22" user="GovAnnual" level="1" count="12" unit="月" price="200000000" role="总督"/>'
                '</i>',
                encoding='utf-8',
            )

            store = HistoryStore(str(db_path))
            try:
                room_id = 30288342
                sid1 = store.start_session(
                    room_id=room_id, user_name='TierTest', title='S1', started_at=1700000000.0
                )
                store.record_file(sid1, room_id, str(xml1), file_size=xml1.stat().st_size)
                store.finish_session(sid1, status='finished', ended_at=1700003600.0, duration_sec=3600.0)

                sid2 = store.start_session(
                    room_id=room_id, user_name='TierTest', title='S2', started_at=1700010000.0
                )
                store.record_file(sid2, room_id, str(xml2), file_size=xml2.stat().st_size)
                store.finish_session(sid2, status='finished', ended_at=1700013600.0, duration_sec=3600.0)
                store.flush()

                first = store.get_streamer_history(room_id)
                store.flush()

                by_id = {s['id']: s for s in first['sessions']}
                # S1: admiral 1 month (no annual), captain 13 months (annual), governor 0
                self.assertEqual(by_id[sid1]['guard_admiral_count'], 1)
                self.assertEqual(by_id[sid1]['guard_admiral_months'], 1)
                self.assertIs(by_id[sid1]['guard_admiral_has_annual'], False)
                self.assertEqual(by_id[sid1]['guard_captain_count'], 2)
                self.assertEqual(by_id[sid1]['guard_captain_months'], 13)
                self.assertIs(by_id[sid1]['guard_captain_has_annual'], True)
                self.assertEqual(by_id[sid1]['guard_governor_count'], 0)
                self.assertEqual(by_id[sid1]['guard_governor_months'], 0)
                self.assertIs(by_id[sid1]['guard_governor_has_annual'], False)
                self.assertEqual(by_id[sid1]['guard_months'], 14)
                self.assertIs(by_id[sid1]['guard_has_annual'], True)

                # S2: admiral 12 months (annual), governor 12 months (annual), captain 0
                self.assertEqual(by_id[sid2]['guard_admiral_count'], 1)
                self.assertEqual(by_id[sid2]['guard_admiral_months'], 12)
                self.assertIs(by_id[sid2]['guard_admiral_has_annual'], True)
                self.assertEqual(by_id[sid2]['guard_governor_count'], 1)
                self.assertEqual(by_id[sid2]['guard_governor_months'], 12)
                self.assertIs(by_id[sid2]['guard_governor_has_annual'], True)
                self.assertEqual(by_id[sid2]['guard_captain_count'], 0)
                self.assertEqual(by_id[sid2]['guard_captain_months'], 0)
                self.assertIs(by_id[sid2]['guard_captain_has_annual'], False)

                # Summary across both sessions
                hsum = first['summary']
                self.assertEqual(hsum['guard_governor_months'], 12)
                self.assertEqual(hsum['guard_admiral_months'], 13)
                self.assertEqual(hsum['guard_captain_months'], 13)
                self.assertIs(hsum['guard_governor_has_annual'], True)
                self.assertIs(hsum['guard_admiral_has_annual'], True)
                self.assertIs(hsum['guard_captain_has_annual'], True)
                self.assertEqual(hsum['guard_months'], 38)
                self.assertIs(hsum['guard_has_annual'], True)

                # Delete XMLs & clear cache -> DB fallback retains all 6 per-tier fields
                xml1.unlink()
                xml2.unlink()
                clear_danmaku_cache()
                after = store.get_streamer_history(room_id)
                after_by_id = {s['id']: s for s in after['sessions']}
                self.assertEqual(after_by_id[sid1]['guard_admiral_months'], 1)
                self.assertIs(after_by_id[sid1]['guard_admiral_has_annual'], False)
                self.assertEqual(after_by_id[sid1]['guard_captain_months'], 13)
                self.assertIs(after_by_id[sid1]['guard_captain_has_annual'], True)
                self.assertEqual(after['summary']['guard_governor_months'], 12)
                self.assertEqual(after['summary']['guard_admiral_months'], 13)
                self.assertEqual(after['summary']['guard_captain_months'], 13)
                self.assertIs(after['summary']['guard_governor_has_annual'], True)
                self.assertIs(after['summary']['guard_admiral_has_annual'], True)
                self.assertIs(after['summary']['guard_captain_has_annual'], True)
            finally:
                store.close()

    def test_live_duration_vs_recorded_duration_split(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = HistoryStore(str(Path(tmp) / 'history.db'))
            try:
                room_id = 972474
                # Day 0: finished normally (2h recorded == 2h live)
                d0 = _local_day_ts(0, hour=19)
                sid0 = store.start_session(
                    room_id=room_id, user_name='Farida', title='Normal', started_at=d0
                )
                store.finish_session(
                    sid0, status='finished', ended_at=d0 + 7200, duration_sec=7200.0
                )

                # Day 1: cancelled mid-stream (recorded 3h, streamer stayed live 5h)
                d1 = _local_day_ts(1, hour=19)
                sid1 = store.start_session(
                    room_id=room_id, user_name='Farida', title='StoppedEarly', started_at=d1
                )
                store.finish_session(
                    sid1, status='cancelled', ended_at=d1 + 18000, duration_sec=10800.0
                )

                # Day 2: danmaku_only skipped whole stream (recorded 0h, streamer live 4h)
                d2 = _local_day_ts(2, hour=19)
                sid2 = store.start_session(
                    room_id=room_id, user_name='Farida', title='Skipped', started_at=d2
                )
                store.finish_session(
                    sid2, status='danmaku_only', ended_at=d2 + 14400, duration_sec=14400.0
                )
                store.flush()

                res = store.get_streamer_history(room_id)
                summary = res['summary']
                # Recorded duration excludes danmaku_only and unrecorded tail: 2h + 3h = 5h
                self.assertAlmostEqual(summary['total_duration_sec'], 18000.0, places=1)
                # Live duration includes full broadcast span across all 3 days: 2h + 5h + 4h = 11h
                self.assertAlmostEqual(summary['total_live_duration_sec'], 39600.0, places=1)
                self.assertEqual(summary['active_days_365'], 2)
                self.assertEqual(summary['live_days_365'], 3)

                cal_by_date = {c['date']: c for c in res['calendar']}
                d1_key = datetime.fromtimestamp(d1).date().isoformat()
                d2_key = datetime.fromtimestamp(d2).date().isoformat()
                self.assertAlmostEqual(cal_by_date[d1_key]['duration_sec'], 10800.0, places=1)
                self.assertAlmostEqual(cal_by_date[d1_key]['live_duration_sec'], 18000.0, places=1)
                self.assertAlmostEqual(cal_by_date[d2_key]['duration_sec'], 0.0, places=1)
                self.assertAlmostEqual(cal_by_date[d2_key]['live_duration_sec'], 14400.0, places=1)
            finally:
                store.close()

    def test_streamer_history_status_and_query_filter_across_pages(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = HistoryStore(str(Path(tmp) / 'history.db'))
            try:
                room_id = 998877
                # Create 5 sessions across multiple pages (sorted newest-first)
                t0 = _local_day_ts(4, hour=20)
                sid_old_title = store.start_session(
                    room_id=room_id,
                    user_name='FilterHost',
                    title='最終標題',
                    started_at=t0,
                    title_history=[
                        {'ts': t0, 'title': '歷史舊標題 Alpha'},
                        {'ts': t0 + 600, 'title': '最終標題'},
                    ],
                )
                store.finish_session(sid_old_title, status='finished', ended_at=t0 + 3600, duration_sec=3600.0)

                t1 = _local_day_ts(3, hour=20)
                sid_interrupted_flag = store.start_session(
                    room_id=room_id, user_name='FilterHost', title='異常中斷場', started_at=t1
                )
                store.finish_session(
                    sid_interrupted_flag,
                    status='finished',
                    ended_at=t1 + 1800,
                    duration_sec=1800.0,
                )

                t2 = _local_day_ts(2, hour=20)
                sid_danmaku_only = store.start_session(
                    room_id=room_id, user_name='FilterHost', title='純彈幕場', started_at=t2
                )
                store.finish_session(
                    sid_danmaku_only, status='danmaku_only', ended_at=t2 + 1200, duration_sec=1200.0
                )

                t3 = _local_day_ts(1, hour=20)
                sid_interrupted_status = store.start_session(
                    room_id=room_id, user_name='FilterHost', title='崩潰中斷場', started_at=t3
                )
                store.finish_session(
                    sid_interrupted_status, status='interrupted', ended_at=t3 + 900, duration_sec=900.0
                )

                t4 = _local_day_ts(0, hour=20)
                sid_latest = store.start_session(
                    room_id=room_id, user_name='FilterHost', title='最新正常場', started_at=t4
                )
                store.finish_session(sid_latest, status='finished', ended_at=t4 + 3600, duration_sec=3600.0)
                store.flush()
                import sqlite3
                conn = sqlite3.connect(str(Path(tmp) / 'history.db'))
                try:
                    conn.execute(
                        'UPDATE recording_sessions SET is_interrupted = 1 WHERE id = ?',
                        (sid_interrupted_flag,),
                    )
                    conn.commit()
                finally:
                    conn.close()

                # Baseline summary: 4 non-danmaku_only sessions (sid_danmaku_only excluded from total_sessions)
                base = store.get_streamer_history(room_id, limit=2, offset=0)
                self.assertEqual(base['summary']['total_sessions'], 4)
                self.assertEqual(base['total'], 5)
                self.assertEqual(len(base['sessions']), 2)

                # status='interrupted' matches both status=='interrupted' and is_interrupted==True across pages
                res_int = store.get_streamer_history(room_id, limit=2, offset=0, status='interrupted')
                self.assertEqual(res_int['total'], 2)
                self.assertEqual(
                    [s['id'] for s in res_int['sessions']],
                    [sid_interrupted_status, sid_interrupted_flag],
                )
                self.assertEqual(res_int['summary']['total_sessions'], 4)

                # status='danmaku_only' finds the skipped session even though it's on page 2 unfiltered
                res_dm = store.get_streamer_history(room_id, limit=2, offset=0, status='danmaku_only')
                self.assertEqual(res_dm['total'], 1)
                self.assertEqual([s['id'] for s in res_dm['sessions']], [sid_danmaku_only])
                self.assertEqual(res_dm['summary']['total_sessions'], 4)

                # q='歷史舊標題' matches title_history on the oldest session (page 3 unfiltered)
                res_q = store.get_streamer_history(room_id, limit=2, offset=0, q='  歷史舊標題 alpha ')
                self.assertEqual(res_q['total'], 1)
                self.assertEqual([s['id'] for s in res_q['sessions']], [sid_old_title])
                self.assertEqual(res_q['summary']['total_sessions'], 4)

                # Verify FastAPI router passes status and q through end-to-end
                router_mod = _load_history_router_module()
                service = HistoryService(store, task_manager=None, enabled=True)
                router_mod.app = _FakeAppFacade(service)
                asgi_app = FastAPI()
                asgi_app.include_router(router_mod.router)
                code, payload = asyncio.run(
                    _asgi_get(
                        asgi_app,
                        f'/api/v1/history/streamers/{room_id}',
                        {'limit': 2, 'offset': 0, 'q': '歷史舊標題'},
                    )
                )
                self.assertEqual(code, 200)
                self.assertEqual(payload['total'], 1)
                self.assertEqual([s['id'] for s in payload['sessions']], [sid_old_title])
                self.assertEqual(payload['summary']['total_sessions'], 4)
            finally:
                store.close()


if __name__ == '__main__':
    unittest.main()
