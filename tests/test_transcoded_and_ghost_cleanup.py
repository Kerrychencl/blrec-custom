import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src'))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from blrec.history.store import HistoryStore
from blrec.utils.url import is_transcoded_stream_url


class TestTranscodedDetectionAndGhostCleanup(unittest.TestCase):
    def test_is_transcoded_stream_url_detects_bluray_and_hevc_suffixes(self) -> None:
        self.assertTrue(
            is_transcoded_stream_url(
                'https://cn-sh.bilivideo.com/live-bvc/123/live_12345_bluray/index.m3u8?suffix=bluray'
            )
        )
        self.assertTrue(
            is_transcoded_stream_url(
                'https://example.com/live-bvc/live_12345_prohevc.flv'
            )
        )
        self.assertTrue(
            is_transcoded_stream_url(
                'https://example.com/live-bvc/live_12345.m3u8?suffix=minihevc'
            )
        )
        self.assertFalse(
            is_transcoded_stream_url(
                'https://cn-sh.bilivideo.com/live-bvc/123/live_12345/index.m3u8'
            )
        )
        self.assertFalse(is_transcoded_stream_url(''))

    def test_store_persists_transcoded_flag_and_cleans_empty_ghost_m4s(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / 'history.db'
            real_mp4 = Path(tmp) / 'real_recording.mp4'
            real_mp4.write_bytes(b'X' * 50000)
            ghost_m4s = Path(tmp) / 'ghost_empty.m4s'  # deleted from disk

            store = HistoryStore(str(db_path))
            try:
                now = time.time()
                sid = store.start_session(
                    room_id=25034104,
                    user_name='明前奶綠',
                    title='測試場次',
                    started_at=now - 1800,
                    quality_number=10000,
                    is_transcoded=True,
                    stream_format='fmp4',
                )
                store.record_file(
                    sid,
                    25034104,
                    str(ghost_m4s),
                    file_size=1585,
                    updated_at=now - 1799,
                )
                store.record_file(
                    sid,
                    25034104,
                    str(real_mp4),
                    file_size=50000,
                    updated_at=now - 1700,
                )
                store.update_file_postprocess(
                    str(real_mp4),
                    postprocess_status='completed',
                    result_path=str(real_mp4),
                    file_size=50000,
                    updated_at=now - 1690,
                )
                store.finish_session(
                    sid,
                    status='finished',
                    ended_at=now,
                    duration_sec=1800.0,
                    total_size=51585,
                    quality_number=10000,
                    is_transcoded=True,
                    stream_format='fmp4',
                )
                store.flush()

                cleaned = store.cleanup_empty_ghost_files()
                self.assertEqual(cleaned, 1)

                detail = store.get_session_detail(sid)
                self.assertIsNotNone(detail)
                assert detail is not None
                self.assertEqual(detail['quality_number'], 10000)
                self.assertTrue(detail['is_transcoded'])
                self.assertEqual(detail['stream_format'], 'fmp4')
                self.assertEqual(detail['file_count'], 1)
                self.assertEqual(detail['total_size'], 50000)
                self.assertEqual(len(detail['files']), 1)
                self.assertEqual(detail['files'][0]['source_path'], str(real_mp4))
            finally:
                store.close()


if __name__ == '__main__':
    unittest.main()
