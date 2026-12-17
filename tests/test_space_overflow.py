from __future__ import annotations

import asyncio
import os
import shutil
import sys
import tempfile
import time
import unittest
from collections import namedtuple
from pathlib import Path
from typing import List
from unittest.mock import patch

_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src'))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)


def _preload_blrec_net() -> None:
    if 'blrec.bili.net' in sys.modules:
        return

    async def _load() -> None:
        import blrec.bili.net as _net

        await _net.connector.close()

    asyncio.run(_load())


_preload_blrec_net()

from blrec.disk_space import helpers as ds_helpers
from blrec.disk_space import space_reclaimer as ds_reclaimer
from blrec.disk_space.space_monitor import SpaceMonitor
from blrec.disk_space.space_reclaimer import SpaceReclaimer
from blrec.setting.models import SpaceSettings

_Usage = namedtuple('usage', ['total', 'used', 'free'])


def _touch_old(path: Path, content: bytes, age_sec: float) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    ts = time.time() - age_sec
    os.utime(path, (ts, ts))
    return path


class TestSpaceOverflow(unittest.TestCase):
    def test_space_settings_backward_compatible_and_new_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            old = SpaceSettings(check_interval=60, space_threshold=10 * 1024**3, recycle_records=False)
            self.assertEqual(old.overflow_dir, '')
            self.assertEqual(old.overflow_reserve, 20 * 1024**3)
            self.assertFalse(old.overflow_fallback_delete)
            self.assertTrue(old.early_remux_headroom)

            future_dir = tmp_path / 'does_not_exist_yet' / 'blrec-overflow'
            new = SpaceSettings(
                check_interval=30,
                space_threshold=50 * 1024**3,
                recycle_records=False,
                overflow_dir=str(future_dir),
                overflow_reserve=30 * 1024**3,
                overflow_fallback_delete=False,
                early_remux_headroom=True,
            )
            self.assertEqual(new.space_threshold, 50 * 1024**3)
            self.assertEqual(new.overflow_dir, os.path.normpath(str(future_dir)))
            self.assertFalse(future_dir.exists())

    def test_space_monitor_early_remux_headroom(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = 20 * 1024**3
            active_extra = 12 * 1024**3
            monitor = SpaceMonitor(
                tmp,
                space_threshold=base,
                early_remux_headroom=True,
                extra_reserve_provider=lambda: active_extra,
            )
            self.assertEqual(monitor.effective_threshold(), base + active_extra)

            monitor.early_remux_headroom = False
            self.assertEqual(monitor.effective_threshold(), base)

    def test_overflow_move_creates_dir_preserves_structure_and_protects_active(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src_root = tmp_path / 'primary'
            dst_root = tmp_path / 'secondary_new' / 'blrec-overflow'
            self.assertFalse(dst_root.exists())

            old_vid = _touch_old(src_root / 'room_100' / 'old_stream.mp4', b'A' * 4096, age_sec=90000)
            old_xml = _touch_old(src_root / 'room_100' / 'old_stream.xml', b'<i/>', age_sec=90000)
            active_vid = _touch_old(src_root / 'room_200' / 'live_now.flv', b'B' * 4096, age_sec=90000)

            primary_free = [500]

            def fake_disk_usage(path: str):
                norm = os.path.normcase(os.path.abspath(path))
                if norm.startswith(os.path.normcase(os.path.abspath(str(src_root)))):
                    return _Usage(10_000, 10_000 - primary_free[0], primary_free[0])
                return _Usage(100_000, 10_000, 90_000)

            orig_move = ds_helpers._move_file_safe_sync

            def tracked_move(src_path: str, dst_path: str, *, min_target_free: int = 0):
                size = os.path.getsize(src_path) if os.path.isfile(src_path) else 0
                ok, reason, final_dst = orig_move(src_path, dst_path, min_target_free=min_target_free)
                if ok:
                    primary_free[0] += size
                return ok, reason, final_dst

            alerts: List[str] = []

            async def on_alert(msg: str) -> None:
                alerts.append(msg)

            with (
                patch.object(shutil, 'disk_usage', side_effect=fake_disk_usage),
                patch.object(ds_helpers, '_move_file_safe_sync', side_effect=tracked_move),
                patch.object(ds_reclaimer, 'is_same_volume', return_value=False),
            ):
                monitor = SpaceMonitor(str(src_root), space_threshold=2000)
                reclaimer = SpaceReclaimer(
                    monitor,
                    str(src_root),
                    recycle_records=False,
                    overflow_dir=str(dst_root),
                    overflow_reserve=1000,
                    overflow_fallback_delete=False,
                    protected_paths_provider=lambda: [str(active_vid)],
                    on_overflow_alert=on_alert,
                )
                ok = asyncio.run(reclaimer.free_space_for(2000))

            self.assertTrue(ok)
            self.assertEqual(alerts, [])
            self.assertEqual((dst_root / 'room_100' / 'old_stream.mp4').read_bytes(), b'A' * 4096)
            self.assertEqual((dst_root / 'room_100' / 'old_stream.xml').read_bytes(), b'<i/>')
            self.assertFalse(old_vid.exists())
            self.assertFalse(old_xml.exists())
            self.assertTrue(active_vid.exists())

    def test_overflow_target_full_alerts_and_never_silently_deletes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src_root = tmp_path / 'primary'
            dst_root = tmp_path / 'secondary_full' / 'overflow'
            old_vid = _touch_old(src_root / 'room_1' / 'keep_me.mp4', b'X' * 2048, age_sec=90000)

            def fake_disk_usage(path: str):
                norm = os.path.normcase(os.path.abspath(path))
                if norm.startswith(os.path.normcase(os.path.abspath(str(src_root)))):
                    return _Usage(10_000, 9_500, 500)
                return _Usage(100_000, 99_500, 500)

            alerts: List[str] = []

            async def on_alert(msg: str) -> None:
                alerts.append(msg)

            with (
                patch.object(shutil, 'disk_usage', side_effect=fake_disk_usage),
                patch.object(ds_reclaimer, 'is_same_volume', return_value=False),
            ):
                monitor = SpaceMonitor(str(src_root), space_threshold=2000)
                reclaimer = SpaceReclaimer(
                    monitor,
                    str(src_root),
                    recycle_records=True,
                    overflow_dir=str(dst_root),
                    overflow_reserve=10_000,
                    overflow_fallback_delete=False,
                    on_overflow_alert=on_alert,
                )
                ok = asyncio.run(reclaimer.free_space_for(2000))

            self.assertFalse(ok)
            self.assertTrue(old_vid.exists())
            self.assertEqual(len(alerts), 1)
            self.assertIn('空間不足', alerts[0])

    def test_overflow_same_volume_refuses_and_alerts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src_root = tmp_path / 'primary'
            dst_root = tmp_path / 'same_disk_overflow'
            old_vid = _touch_old(src_root / 'room_1' / 'keep_me.mp4', b'Y' * 2048, age_sec=90000)

            alerts: List[str] = []

            async def on_alert(msg: str) -> None:
                alerts.append(msg)

            with (
                patch.object(shutil, 'disk_usage', return_value=_Usage(10_000, 9_500, 500)),
                patch.object(ds_reclaimer, 'is_same_volume', return_value=True),
            ):
                monitor = SpaceMonitor(str(src_root), space_threshold=2000)
                reclaimer = SpaceReclaimer(
                    monitor,
                    str(src_root),
                    recycle_records=False,
                    overflow_dir=str(dst_root),
                    overflow_reserve=100,
                    overflow_fallback_delete=False,
                    on_overflow_alert=on_alert,
                )
                ok = asyncio.run(reclaimer.free_space_for(2000))

            self.assertFalse(ok)
            self.assertTrue(old_vid.exists())
            self.assertEqual(len(alerts), 1)
            self.assertIn('同一磁碟分區', alerts[0])

    def test_move_file_safe_cleans_temp_on_copy_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            src = _touch_old(tmp_path / 'src' / 'video.mp4', b'Z' * 1024, age_sec=100)
            dst = tmp_path / 'dst' / 'video.mp4'

            def failing_copy(_src: str, tmp_dst: str):
                Path(tmp_dst).write_bytes(b'partial')
                raise OSError('simulated disk disconnect')

            with (
                patch.object(shutil, 'copy2', side_effect=failing_copy),
                patch.object(shutil, 'disk_usage', return_value=_Usage(100_000, 10_000, 90_000)),
            ):
                ok, reason, _final = ds_helpers._move_file_safe_sync(
                    str(src), str(dst), min_target_free=100
                )

            self.assertFalse(ok)
            self.assertIn('simulated disk disconnect', reason)
            self.assertTrue(src.exists())
            self.assertEqual(src.read_bytes(), b'Z' * 1024)
            self.assertFalse(dst.exists())
            self.assertFalse(Path(str(dst) + '.moving').exists())


if __name__ == '__main__':
    unittest.main()
