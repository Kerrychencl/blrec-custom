import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src'))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from blrec.history.service import HistoryService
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

    def test_residual_bluray_url_without_written_segments_does_not_mark_transcoded(self) -> None:
        import asyncio
        from types import SimpleNamespace
        import m3u8

        async def _import_impl() -> object:
            import blrec.setting  # noqa: F401
            from blrec.core.hls_stream_recorder_impl import HLSStreamRecorderImpl
            from blrec.hls.operators.segment_fetcher import SegmentData
            return HLSStreamRecorderImpl, SegmentData

        HLSStreamRecorderImpl, SegmentData = asyncio.run(_import_impl())  # type: ignore[misc]

        # Verify HLS segment-level tracking: origin written -> stays False even if resolver
        # later switches to a residual _bluray URL that never writes any segments.
        fake_impl = object.__new__(HLSStreamRecorderImpl)
        fake_impl._is_transcoded = False

        origin_url = 'https://d1--ov-gotcha207.bilivideo.com/live-bvc/396786/live_76last_SaV5ngs_d5uxh/index.m3u8?suffix=origin'
        origin_pl = m3u8.loads('#EXTM3U\n#EXTINF:1.0,\n530423503.m4s\n', uri=origin_url)
        setattr(origin_pl, 'source_url', origin_url)
        origin_seg = origin_pl.segments[0]
        origin_seg.custom_parser_values['playlist'] = origin_pl
        fake_impl._on_segment_written(SegmentData(segment=origin_seg, payload=b'1234'))
        self.assertFalse(fake_impl.is_transcoded)

        # Now simulate a real transcoded segment (both path _bluray and query ?suffix=bluray)
        bluray_url = 'https://d1--ov-gotcha207.bilivideo.com/live-bvc/464920/live_76last_SaV5ngs_d5uxh_bluray/index.m3u8?suffix=bluray'
        bluray_pl = m3u8.loads('#EXTM3U\n#EXTINF:1.0,\n530423600.m4s\n', uri=bluray_url)
        setattr(bluray_pl, 'source_url', bluray_url)
        bluray_seg = bluray_pl.segments[0]
        bluray_seg.custom_parser_values['playlist'] = bluray_pl
        fake_impl._on_segment_written(SegmentData(segment=bluray_seg, payload=b'5678'))
        self.assertTrue(fake_impl.is_transcoded)

        # Query-only suffix=bluray playlist must also be detected via playlist.source_url
        fake_impl._is_transcoded = False
        q_url = 'https://d1--ov-gotcha207.bilivideo.com/live-bvc/464920/live_76last_SaV5ngs/index.m3u8?suffix=bluray'
        q_pl = m3u8.loads('#EXTM3U\n#EXTINF:1.0,\n530423601.m4s\n', uri=q_url)
        setattr(q_pl, 'source_url', q_url)
        q_seg = q_pl.segments[0]
        q_seg.custom_parser_values['playlist'] = q_pl
        fake_impl._on_segment_written(SegmentData(segment=q_seg, payload=b'9999'))
        self.assertTrue(fake_impl.is_transcoded)

        # Empty payload does not alter state
        fake_impl._is_transcoded = False
        fake_impl._on_segment_written(SegmentData(segment=bluray_seg, payload=b''))
        self.assertFalse(fake_impl.is_transcoded)

        # HistoryService must trust task_status.is_transcoded=False even if stream_url is dead _bluray
        ts_dead_bluray = SimpleNamespace(
            running_status='recording',
            dl_rate=0.0,
            rec_rate=0.0,
            rec_total=10_000_000,
            real_quality_number=10000,
            stream_url=bluray_url,
            is_transcoded=False,
            real_stream_format='fmp4',
        )
        self.assertFalse(HistoryService._resolve_task_is_transcoded(ts_dead_bluray))

        ts_real_bluray = SimpleNamespace(
            running_status='recording',
            dl_rate=200_000.0,
            rec_rate=200_000.0,
            rec_total=10_000_000,
            real_quality_number=10000,
            stream_url=bluray_url,
            is_transcoded=True,
            real_stream_format='fmp4',
        )
        self.assertTrue(HistoryService._resolve_task_is_transcoded(ts_real_bluray))


if __name__ == '__main__':
    unittest.main()
