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
