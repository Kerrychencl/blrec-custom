from __future__ import annotations

import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src'))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from blrec.history.store import HistoryStore
from blrec.inspector import (
    compare_recordings,
    inspect_media_file,
    move_files_to_recycle_bin,
    pair_recording_folders,
)


def _find_ffmpeg() -> str:
    env_bin = os.environ.get('BLREC_TEST_FFMPEG', '').strip()
    if env_bin and os.path.isfile(env_bin):
        os.environ['PATH'] = os.path.dirname(env_bin) + os.pathsep + os.environ.get('PATH', '')
        return env_bin
    return shutil.which('ffmpeg') or ''


def _run_ffmpeg(ffmpeg: str, args: list) -> None:
    proc = subprocess.run(
        [ffmpeg, '-y', '-hide_banner', '-loglevel', 'error', *args],
        capture_output=True,
        text=True,
        timeout=30,
    )
    if proc.returncode != 0:
        raise RuntimeError(f'ffmpeg failed: {proc.stderr}')


class TestHistoryHealthMigration(unittest.TestCase):
    def test_legacy_db_auto_migrates_and_computes_health_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / 'legacy_history.db'
            now_ts = time.time()
            # Create a legacy v3.2.0 table WITHOUT the 4 new health columns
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
                ) VALUES (1, 60989, 'OldStreamer', 'Legacy Clean', {now_ts - 3600.0}, {now_ts - 2600.0}, {now_ts - 2600.0}, 1000.0, 50000, 'finished', 1);
                """
            )
            conn.commit()
            conn.close()

            store = HistoryStore(str(db_path))
            try:
                # Old row survives migration and reports healthy + silent summary
                old_res = store.list_sessions()
                self.assertEqual(old_res['total'], 1)
                old_row = old_res['items'][0]
                self.assertEqual(old_row['health_status'], 'healthy')
                self.assertEqual(old_row['health_summary'], '')

                # New session with anomalies reports clear objective summary
                sid = store.start_session(
                    room_id=12345, user_name='Test', title='GapTest', started_at=now_ts - 1200.0
                )
                store.finish_session(
                    sid,
                    status='finished',
                    ended_at=now_ts - 600.0,
                    duration_sec=600.0,
                    total_size=102400,
                    reconnect_count=2,
                    stall_restart_count=1,
                    lost_segments=3,
                    lost_duration_sec=4.5,
                )
                store.flush()

                detail = store.get_session_detail(sid)
                self.assertIsNotNone(detail)
                assert detail is not None
                self.assertEqual(detail['health_status'], 'warning')
                self.assertIn('假死重啟 1 次', detail['health_summary'])
                self.assertIn('斷線重連 2 次', detail['health_summary'])
                self.assertIn('漏片 3 個', detail['health_summary'])

                # Verify live_start_time persistence & migration
                live_sid = store.start_session(
                    room_id=25034104,
                    user_name='TestLive',
                    title='LiveStartTest',
                    started_at=now_ts - 100.0,
                    live_start_time=now_ts - 112.0,
                )
                store.flush()
                live_detail = store.get_session_detail(live_sid)
                self.assertIsNotNone(live_detail)
                assert live_detail is not None
                self.assertAlmostEqual(live_detail['live_start_time'], now_ts - 112.0, places=1)
            finally:
                store.close()


class TestInspectorEngine(unittest.TestCase):
    def test_folder_auto_pairing_bililive_and_blrec(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bili_dir = tmp_path / 'bililive' / '60989-翼侯大人'
            blrec_dir = tmp_path / 'blrec' / '60989 - 翼侯大人'
            bili_dir.mkdir(parents=True)
            blrec_dir.mkdir(parents=True)

            f_left = bili_dir / '录制-60989-20261217-165812-001-歌回.flv'
            f_right = blrec_dir / 'blrec_60989_2026-12-17_16-58-15.mp4'
            f_left.write_bytes(b'L' * 1024)
            f_right.write_bytes(b'R' * 2048)

            res = pair_recording_folders(str(tmp_path / 'bililive'), str(tmp_path / 'blrec'))
            self.assertEqual(res['total_pairs'], 1)
            pair = res['pairs'][0]
            self.assertEqual(pair['room_id'], 60989)
            self.assertEqual(pair['start_diff_sec'], 3.0)
            self.assertEqual(len(pair['left_paths']), 1)
            self.assertEqual(len(pair['right_paths']), 1)

    def test_folder_auto_pairing_chinese_date_and_nested_dirs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bili_dir = tmp_path / 'bililive' / '25034104-明前奶綠'
            blrec_dir = tmp_path / 'blrec' / '25034104 - 明前奶綠'
            bili_dir.mkdir(parents=True)
            blrec_dir.mkdir(parents=True)

            f_left = bili_dir / '录制-25034104-20261217-200215-001-英雄之魂.flv'
            f_right = blrec_dir / '【明前奶綠】2026年12月17日200218 英雄之魂.mp4'
            f_left.write_bytes(b'L' * 2048)
            f_right.write_bytes(b'R' * 4096)

            res = pair_recording_folders(str(tmp_path / 'bililive'), str(tmp_path / 'blrec'))
            self.assertEqual(res['total_pairs'], 1)
            pair = res['pairs'][0]
            self.assertEqual(pair['room_id'], 25034104)
            self.assertEqual(pair['start_diff_sec'], 3.0)

    def test_bitrate_priority_beats_duration_when_both_clean(self) -> None:
        from unittest.mock import patch
        from blrec.inspector.probe import FileInspectionReport

        high_br_shorter = FileInspectionReport(
            path='high.mp4',
            filename='high.mp4',
            file_size=int(8_500_000 * 3590 / 8),
            readable=True,
            duration_sec=3590.0,
            overall_bitrate_bps=8_500_000,
            video_bitrate_bps=8_200_000,
            health='clean',
        )
        low_br_longer = FileInspectionReport(
            path='low.mp4',
            filename='low.mp4',
            file_size=int(4_500_000 * 3600 / 8),
            readable=True,
            duration_sec=3600.0,
            overall_bitrate_bps=4_500_000,
            video_bitrate_bps=4_200_000,
            health='clean',
        )

        def _fake_inspect(path: str, **_kwargs):
            return high_br_shorter if path.endswith('high.mp4') else low_br_longer

        with patch('blrec.inspector.comparator.inspect_media_file', side_effect=_fake_inspect):
            cmp_res = compare_recordings(
                ['low.mp4'], ['high.mp4'], left_label='錄播姬', right_label='blrec'
            )
            self.assertEqual(cmp_res.winner, 'right')
            self.assertEqual(cmp_res.winner_label, 'blrec')
            self.assertGreater(cmp_res.bitrate_diff_bps, 0)
            self.assertIn('碼率', cmp_res.reason)

    def test_midstream_disconnect_segments_group_into_same_session(self) -> None:
        from datetime import datetime
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bili_dir = tmp_path / 'bililive' / '22924075-薇Steria'
            blrec_dir = tmp_path / 'blrec' / '22924075 - 薇Steria'
            bili_dir.mkdir(parents=True)
            blrec_dir.mkdir(parents=True)

            # Segment 1: 20:28:32 -> ~22:51:49 (2h23m), Segment 2: 22:51:53 -> ~00:06:01,
            # Segment 3 (Traditional Chinese prefix): 00:06:30, plus an unrelated next-day stream
            f_seg1 = bili_dir / '【薇Steria】2026年12月18日202832 轻声唱.mp4'
            f_seg2 = bili_dir / '【薇Steria】2026年12月18日225153 轻声唱.mp4'
            f_seg3 = bili_dir / '錄製-22924075-20261219-000630-791-轻声唱.flv'
            f_next_day = bili_dir / '【薇Steria】2026年12月19日202832 轻声唱.mp4'
            f_blrec = blrec_dir / '【薇Steria】2026年12月18日202825 轻声唱.mp4'

            for fp in (f_seg1, f_seg2, f_seg3, f_next_day, f_blrec):
                fp.write_bytes(b'X' * 1024)

            # Set realistic mtimes (simulating remux finishing a few seconds after next segment starts)
            os.utime(f_seg1, (datetime(2026, 12, 18, 22, 52, 9).timestamp(),) * 2)
            os.utime(f_seg2, (datetime(2026, 12, 19, 0, 6, 1).timestamp(),) * 2)
            os.utime(f_seg3, (datetime(2026, 12, 19, 0, 19, 43).timestamp(),) * 2)
            os.utime(f_next_day, (datetime(2026, 12, 19, 23, 0, 0).timestamp(),) * 2)
            os.utime(f_blrec, (datetime(2026, 12, 19, 0, 20, 24).timestamp(),) * 2)

            with patch('blrec.inspector.comparator.probe_media_info', return_value=(None, None)):
                res = pair_recording_folders(str(tmp_path / 'bililive'), str(tmp_path / 'blrec'))

            self.assertEqual(res['total_pairs'], 1)
            self.assertEqual(res['unpaired_left'], 1)  # only the next-day stream stays unpaired
            pair = res['pairs'][0]
            self.assertEqual(len(pair['left_paths']), 3)
            self.assertEqual(len(pair['right_paths']), 1)

    def test_cross_side_absorption_attaches_long_gap_continuation(self) -> None:
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bili_dir = tmp_path / 'bililive' / '972474-法里达'
            blrec_dir = tmp_path / 'blrec' / '972474 - 法里达'
            bili_dir.mkdir(parents=True)
            blrec_dir.mkdir(parents=True)

            # Left disconnected for 40 minutes & changed title while right kept recording 2h continuously
            f_l1 = bili_dir / '【法里达】2026年12月18日200000 上半場.mp4'
            f_l2 = bili_dir / '【法里达】2026年12月18日212000 下半場.mp4'
            f_r1 = blrec_dir / '【法里达】2026年12月18日200000 上半場.mp4'
            for fp in (f_l1, f_l2, f_r1):
                fp.write_bytes(b'X' * 1024)

            def _fake_dur(path: str, **_kw):
                if path.endswith('200000 上半場.mp4') and 'blrec' in path:
                    return 7200.0  # 20:00 -> 22:00 continuous
                if path.endswith('200000 上半場.mp4'):
                    return 2400.0  # 20:00 -> 20:40 (40m gap before 21:20)
                return 2400.0

            def _fake_info(path: str, *_a, **_kw):
                return (_fake_dur(path), None)

            with patch('blrec.inspector.comparator.probe_media_info', side_effect=_fake_info):
                res = pair_recording_folders(str(tmp_path / 'bililive'), str(tmp_path / 'blrec'))

            self.assertEqual(res['total_pairs'], 1)
            self.assertEqual(res['unpaired_left'], 0)
            self.assertEqual(len(res['pairs'][0]['left_paths']), 2)

    def test_large_duration_shortfall_marks_shorter_side_damaged(self) -> None:
        from unittest.mock import patch
        from blrec.inspector.probe import FileInspectionReport

        truncated = FileInspectionReport(
            path='short.mp4',
            filename='short.mp4',
            file_size=int(8_280_000 * 8596.62 / 8),
            readable=True,
            duration_sec=8596.62,
            overall_bitrate_bps=8_280_000,
            health='clean',
        )
        full = FileInspectionReport(
            path='full.mp4',
            filename='full.mp4',
            file_size=int(8_290_000 * 13866.67 / 8),
            readable=True,
            duration_sec=13866.67,
            overall_bitrate_bps=8_290_000,
            health='clean',
        )

        def _fake_inspect(path: str, **_kwargs):
            return truncated if path.endswith('short.mp4') else full

        with patch('blrec.inspector.comparator.inspect_media_file', side_effect=_fake_inspect):
            cmp_res = compare_recordings(
                ['short.mp4'], ['full.mp4'], left_label='來源 A', right_label='blrec'
            )
            self.assertEqual(cmp_res.winner, 'right')
            self.assertEqual(cmp_res.left.health, 'damaged')
            self.assertEqual(cmp_res.right.health, 'clean')
            self.assertNotIn('屬正常頭尾差異', cmp_res.reason)
            self.assertIn('短少', cmp_res.reason)
            self.assertTrue(any(a.kind == 'duration_shortfall' for a in cmp_res.left.anomalies))

    def test_over_20s_duration_diff_is_not_normal_head_tail(self) -> None:
        from unittest.mock import patch
        from blrec.inspector.probe import FileInspectionReport

        short_side = FileInspectionReport(
            path='s25.mp4',
            filename='s25.mp4',
            file_size=int(8_000_000 * 3570.0 / 8),
            readable=True,
            duration_sec=3570.0,
            overall_bitrate_bps=8_000_000,
            health='clean',
        )
        long_side = FileInspectionReport(
            path='l25.mp4',
            filename='l25.mp4',
            file_size=int(8_000_000 * 3600.0 / 8),
            readable=True,
            duration_sec=3600.0,
            overall_bitrate_bps=8_000_000,
            health='clean',
        )

        def _fake_inspect(path: str, **_kwargs):
            return short_side if path.endswith('s25.mp4') else long_side

        with patch('blrec.inspector.comparator.inspect_media_file', side_effect=_fake_inspect):
            cmp_res = compare_recordings(
                ['s25.mp4'], ['l25.mp4'], left_label='來源 A', right_label='blrec'
            )
            self.assertEqual(cmp_res.winner, 'right')
            self.assertEqual(cmp_res.left.health, 'minor')
            self.assertNotIn('屬正常頭尾差異', cmp_res.reason)
            self.assertTrue(any(a.kind == 'duration_shortfall' for a in cmp_res.left.anomalies))

    def test_mpv_preview_creates_temp_chapters_without_video_dir_clutter(self) -> None:
        from unittest.mock import patch
        from blrec.inspector import launch_mpv_preview

        with tempfile.TemporaryDirectory() as tmp:
            vid = Path(tmp) / 'sample.mp4'
            vid.write_bytes(b'0' * 1024)
            captured: dict = {}

            def _fake_popen(cmd, **_kw):
                captured['cmd'] = list(cmd)
                return None

            with (
                patch('blrec.inspector.comparator.find_mpv_binary', return_value='mpv.exe'),
                patch('blrec.inspector.comparator.subprocess.Popen', side_effect=_fake_popen),
            ):
                res = launch_mpv_preview(
                    str(vid),
                    anomalies=[
                        {'at_sec': 2030.0, 'track': '音畫同時', 'kind': 'gap', 'detail': '缺口 3.20 秒'},
                        {'at_sec': 3284.0, 'track': '音畫同時', 'kind': 'gap', 'detail': '缺口 1.02 秒'},
                        {'at_sec': 3600.0, 'track': '時長比對', 'kind': 'duration_shortfall', 'detail': 'ignore'},
                    ],
                    start_sec=2030.0,
                    duration_sec=5000.0,
                )

            self.assertTrue(res['launched'])
            self.assertEqual(res['chapters_count'], 2)
            # Video directory must contain ONLY the original video (no sidecar clutter)
            self.assertEqual([p.name for p in Path(tmp).iterdir()], ['sample.mp4'])
            cmd = captured['cmd']
            ch_arg = next(a for a in cmd if a.startswith('--chapters-file='))
            ch_path = Path(ch_arg.split('=', 1)[1])
            self.assertTrue(ch_path.is_file())
            text = ch_path.read_text(encoding='utf-8')
            self.assertIn('title=開頭', text)
            self.assertIn('斷點 1', text)
            self.assertIn('斷點 2', text)
            self.assertNotIn('duration_shortfall', text)
            self.assertIn('--start=2025.00', cmd)
            ch_path.unlink(missing_ok=True)

    def test_find_mpv_binary_uses_env_then_path_without_hardcoded_default(self) -> None:
        from unittest.mock import patch
        from blrec.inspector import comparator
        self.assertFalse(hasattr(comparator, '_DEFAULT_MPV_CANDIDATES'))
        with tempfile.TemporaryDirectory() as tmp:
            fake = Path(tmp) / 'mpv.exe'
            fake.write_bytes(b'')
            with patch.dict(os.environ, {'BLREC_MPV_PATH': f'"{fake}"'}), \
                 patch('blrec.inspector.comparator.shutil.which', return_value=None):
                self.assertEqual(comparator.find_mpv_binary(), str(fake))
            with patch.dict(os.environ, {'BLREC_MPV_PATH': ''}), \
                 patch('blrec.inspector.comparator.shutil.which', return_value=None):
                self.assertIsNone(comparator.find_mpv_binary())
            with patch.dict(os.environ, {'BLREC_MPV_PATH': ''}), \
                 patch('blrec.inspector.comparator.shutil.which', return_value=r'C:\tools\mpv.exe'):
                self.assertEqual(comparator.find_mpv_binary(), r'C:\tools\mpv.exe')

    def test_recycle_bin_refuses_non_recording_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            code_file = Path(tmp) / 'important.py'
            code_file.write_text('print(1)', encoding='utf-8')
            res = move_files_to_recycle_bin([str(code_file)])
            self.assertEqual(res['recycled'], [])
            self.assertEqual(len(res['skipped']), 1)
            self.assertTrue(code_file.exists())

    def test_ffmpeg_synthetic_clean_vs_longer_and_midstream_gap_detection(self) -> None:
        ffmpeg = _find_ffmpeg()
        if not ffmpeg:
            self.skipTest('ffmpeg not available in PATH or blrec-custom')

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            clean_6s = tmp_path / 'clean_6s.mp4'
            clean_8s = tmp_path / 'clean_8s.mp4'
            gapped_flv = tmp_path / 'gapped_mid.flv'
            av_mismatch = tmp_path / 'av_mismatch.mp4'

            # 1. Clean 6s video
            _run_ffmpeg(
                ffmpeg,
                [
                    '-f', 'lavfi', '-i', 'testsrc=duration=6:size=320x180:rate=30',
                    '-f', 'lavfi', '-i', 'sine=frequency=440:duration=6',
                    '-c:v', 'mpeg4', '-q:v', '5', '-c:a', 'aac',
                    str(clean_6s),
                ],
            )
            # 2. Clean 8.5s video
            _run_ffmpeg(
                ffmpeg,
                [
                    '-f', 'lavfi', '-i', 'testsrc=duration=8.5:size=320x180:rate=30',
                    '-f', 'lavfi', '-i', 'sine=frequency=440:duration=8.5',
                    '-c:v', 'mpeg4', '-q:v', '5', '-c:a', 'aac',
                    str(clean_8s),
                ],
            )
            # 3. Synthesize FLV with a 2.5s mid-stream timestamp gap at t=3.0s!
            # Video & audio jump forward by +2.5s after t=3.0s, mimicking a real FLV dropout.
            _run_ffmpeg(
                ffmpeg,
                [
                    '-f', 'lavfi', '-i', 'testsrc=duration=6:size=320x180:rate=30',
                    '-f', 'lavfi', '-i', 'sine=frequency=440:duration=6',
                    '-vf', "setpts='if(gte(T,3.0),PTS+2.5/TB,PTS)'",
                    '-af', "asetpts='if(gte(T,3.0),PTS+2.5/TB,PTS)'",
                    '-fps_mode', 'passthrough',
                    '-c:v', 'flv', '-q:v', '5', '-c:a', 'aac',
                    '-f', 'flv',
                    str(gapped_flv),
                ],
            )
            # 4. Synthesize A/V duration mismatch (6s video, 2.5s audio)
            _run_ffmpeg(
                ffmpeg,
                [
                    '-f', 'lavfi', '-i', 'testsrc=duration=6:size=320x180:rate=30',
                    '-f', 'lavfi', '-i', 'sine=frequency=440:duration=2.5',
                    '-c:v', 'mpeg4', '-q:v', '5', '-c:a', 'aac',
                    str(av_mismatch),
                ],
            )

            # Case A: Clean 6s vs Clean 8.5s -> both clean, longer wins!
            cmp_clean = compare_recordings([str(clean_6s)], [str(clean_8s)], left_label='錄播姬', right_label='blrec')
            self.assertEqual(cmp_clean.left.health, 'clean')
            self.assertEqual(cmp_clean.right.health, 'clean')
            self.assertEqual(cmp_clean.winner, 'right')
            self.assertIn('總時長多', cmp_clean.reason)

            # Case B: Gapped FLV (span ~8.5s with 2.5s hole at 00:00:03) vs Clean 6s -> clean 6s MUST win!
            rep_gap = inspect_media_file(str(gapped_flv))
            self.assertTrue(rep_gap.readable)
            self.assertGreaterEqual(rep_gap.gap_count, 1)
            self.assertGreaterEqual(rep_gap.total_gap_sec, 2.0)
            self.assertIn(rep_gap.health, ('minor', 'damaged'))

            cmp_gap = compare_recordings([str(gapped_flv)], [str(clean_6s)], left_label='錄播姬', right_label='blrec')
            self.assertEqual(cmp_gap.winner, 'right')
            self.assertIn('缺口', cmp_gap.reason)

            # Case C: A/V mismatch detected accurately
            rep_av = inspect_media_file(str(av_mismatch))
            self.assertTrue(rep_av.readable)
            self.assertGreaterEqual(rep_av.av_diff_sec, 2.5)
            self.assertEqual(rep_av.health, 'damaged')


if __name__ == '__main__':
    unittest.main()
