import json
import os
import sys
import tempfile
import time
import unittest

_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src'))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from blrec.hls.recovery import recover_incomplete_hls_recordings


def _create_recording_files(
    directory: str,
    stem: str,
    *,
    room_id: int = 12345,
    m3u8_content: str = '#EXTM3U\n#EXT-X-VERSION:7\n#EXTINF:1.0,\nseg0.m4s',
    m4s_bytes: bytes = b'fake-m4s-data',
    create_m4s: bool = True,
    create_meta: bool = True,
    create_mp4: bool = False,
    create_part_mp4: bool = False,
    mtime: float = None,
) -> dict:
    m3u8_path = os.path.join(directory, f'{stem}.m3u8')
    m4s_path = os.path.join(directory, f'{stem}.m4s')
    meta_path = os.path.join(directory, f'{stem}.meta.json')
    mp4_path = os.path.join(directory, f'{stem}.mp4')
    part_mp4_path = os.path.join(directory, f'{stem}.part.mp4')

    with open(m3u8_path, 'w', encoding='utf-8') as f:
        f.write(m3u8_content)

    if create_m4s:
        with open(m4s_path, 'wb') as f:
            f.write(m4s_bytes)

    if create_meta:
        with open(meta_path, 'w', encoding='utf-8') as f:
            json.dump({'description': {'RoomId': str(room_id)}}, f)

    if create_mp4:
        with open(mp4_path, 'wb') as f:
            f.write(b'completed-mp4')

    if create_part_mp4:
        with open(part_mp4_path, 'wb') as f:
            f.write(b'partial-mp4')

    if mtime is not None:
        os.utime(m3u8_path, (mtime, mtime))

    return {
        'm3u8': m3u8_path,
        'm4s': m4s_path,
        'meta': meta_path,
        'mp4': mp4_path,
        'part_mp4': part_mp4_path,
    }


class TestHlsRecovery(unittest.TestCase):
    def test_recovers_incomplete_m3u8_appends_endlist_and_removes_part_mp4(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            files = _create_recording_files(
                tmpdir,
                'live_001',
                room_id=12345,
                create_part_mp4=True,
            )

            recovered = recover_incomplete_hls_recordings(tmpdir, room_id=12345)
            self.assertEqual(recovered, [files['m4s']])
            self.assertFalse(os.path.exists(files['part_mp4']))

            with open(files['m3u8'], 'r', encoding='utf-8') as f:
                content = f.read()
            self.assertTrue(content.endswith('\n#EXT-X-ENDLIST\n'))

    def test_skips_completed_mp4_and_already_ended_m3u8(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            _create_recording_files(tmpdir, 'done_mp4', room_id=12345, create_mp4=True)
            _create_recording_files(
                tmpdir,
                'ended_m3u8',
                room_id=12345,
                m3u8_content='#EXTM3U\n#EXTINF:1.0,\nseg0.m4s\n#EXT-X-ENDLIST\n',
            )

            recovered = recover_incomplete_hls_recordings(tmpdir, room_id=12345)
            self.assertEqual(recovered, [])

    def test_skips_mismatched_room_id_and_empty_or_missing_m4s(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            _create_recording_files(tmpdir, 'other_room', room_id=99999)
            _create_recording_files(tmpdir, 'missing_m4s', room_id=12345, create_m4s=False)
            _create_recording_files(tmpdir, 'empty_m4s', room_id=12345, m4s_bytes=b'')
            _create_recording_files(tmpdir, 'no_meta', room_id=12345, create_meta=False)

            recovered = recover_incomplete_hls_recordings(tmpdir, room_id=12345)
            self.assertEqual(recovered, [])

    def test_skips_old_recordings_beyond_max_age_days(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            old_ts = time.time() - 10 * 86400
            files = _create_recording_files(
                tmpdir, 'old_rec', room_id=12345, mtime=old_ts
            )

            self.assertEqual(
                recover_incomplete_hls_recordings(tmpdir, room_id=12345, max_age_days=7),
                [],
            )
            # With max_age_days=0 (age check disabled), it is recovered
            self.assertEqual(
                recover_incomplete_hls_recordings(tmpdir, room_id=12345, max_age_days=0),
                [files['m4s']],
            )

    def test_returns_recovered_paths_sorted_by_mtime(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            now = time.time()
            newer = _create_recording_files(
                tmpdir, 'b_newer', room_id=12345, mtime=now - 60
            )
            older = _create_recording_files(
                tmpdir, 'a_older', room_id=12345, mtime=now - 3600
            )

            recovered = recover_incomplete_hls_recordings(tmpdir, room_id=12345)
            self.assertEqual(recovered, [older['m4s'], newer['m4s']])


if __name__ == '__main__':
    unittest.main()
