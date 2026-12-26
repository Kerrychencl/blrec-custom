from __future__ import annotations

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest
from collections import namedtuple
from unittest import mock

from lxml import etree

_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src'))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from blrec.exception import ExistsError
from blrec.postprocess import (
    ManualMergeJob,
    ManualMergeManager,
    find_companion_danmaku,
    merge_danmaku_xml_files,
    probe_media_segment,
    probe_merge_plan,
    scan_mergeable_files,
)


def _sample_xml(
    *,
    user_name: str = 'TestStreamer',
    d_time: float = 1.25,
    d_text: str = 'hello',
    sc_ts: str = '2.500',
    gift_ts: str = '3.000',
    guard_ts: str = '4.000',
    toast_ts: str = '5.000',
    extra_epoch_sc_ts: str | None = None,
) -> str:
    extra_sc = (
        f'    <sc ts="{extra_epoch_sc_ts}" user="epoch_user" uid="99" price="50" time="60">epoch msg</sc>\n'
        if extra_epoch_sc_ts is not None
        else ''
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<i>\n'
        '    <metadata>\n'
        f'        <user_name>{user_name}</user_name>\n'
        '        <room_id>12345</room_id>\n'
        '        <room_title>Test Title</room_title>\n'
        '        <area>Gaming</area>\n'
        '        <parent_area>Games</parent_area>\n'
        '        <live_start_time>2026-12-26T10:00:00+08:00</live_start_time>\n'
        '        <record_start_time>2026-12-26T10:00:00+08:00</record_start_time>\n'
        '        <recorder>blrec</recorder>\n'
        '    </metadata>\n'
        f'    <d p="{d_time:.3f},1,25,16777215,1700000000,0,abcd1234,1001" uid="10" user="u1">{d_text}</d>\n'
        f'    <sc ts="{sc_ts}" user="u2" uid="20" price="30" time="60">sc text</sc>\n'
        f'{extra_sc}'
        f'    <gift ts="{gift_ts}" user="u3" uid="30" giftname="Flower" giftcount="2" price="1000" />\n'
        f'    <guard ts="{guard_ts}" user="u4" uid="40" level="3" count="1" price="198000" />\n'
        f'    <toast ts="{toast_ts}" user="u5" uid="50" count="1">toast text</toast>\n'
        '</i>\n'
    )


def _fake_segment(
    path: str,
    *,
    duration_sec: float = 10.0,
    video_codec: str = 'h264',
    width: int = 1280,
    height: int = 720,
    pix_fmt: str = 'yuv420p',
    audio_codec: str = 'aac',
    sample_rate: int | None = 48000,
    channels: int | None = 2,
    av_drift_sec: float = 0.0,
    size: int = 1024 * 1024,
    has_xml: bool = True,
    xml_path: str | None = None,
) -> dict:
    ext = os.path.splitext(path)[1].lower()
    return {
        'path': os.path.abspath(path),
        'name': os.path.basename(path),
        'duration_sec': duration_sec,
        'video_codec': video_codec,
        'width': width,
        'height': height,
        'pix_fmt': pix_fmt,
        'fps': 30.0,
        'video_duration_sec': duration_sec,
        'audio_codec': audio_codec,
        'sample_rate': sample_rate,
        'channels': channels,
        'audio_duration_sec': duration_sec - av_drift_sec if audio_codec else None,
        'av_drift_sec': av_drift_sec,
        'size': size,
        'ext': ext,
        'has_xml': has_xml,
        'xml_path': xml_path if has_xml else None,
    }


def _generate_test_mp4(path: str, duration_sec: float = 1.0) -> None:
    cmd = [
        'ffmpeg',
        '-hide_banner',
        '-loglevel',
        'error',
        '-y',
        '-f',
        'lavfi',
        '-i',
        f'color=c=blue:s=320x240:r=25:d={duration_sec}',
        '-f',
        'lavfi',
        '-i',
        f'sine=frequency=440:sample_rate=44100:duration={duration_sec}',
        '-c:v',
        'mpeg4',
        '-pix_fmt',
        'yuv420p',
        '-c:a',
        'aac',
        '-ac',
        '2',
        '-ar',
        '44100',
        '-shortest',
        path,
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


class TestDanmakuXmlMerge(unittest.TestCase):
    def test_merge_three_segments_with_middle_missing_xml(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            xml1 = os.path.join(tmpdir, 'seg1.xml')
            xml3 = os.path.join(tmpdir, 'seg3.xml')
            out_xml = os.path.join(tmpdir, 'merged.xml')

            with open(xml1, 'wt', encoding='utf8') as f:
                f.write(
                    _sample_xml(
                        user_name='StreamerOne',
                        d_time=1.5,
                        d_text='first',
                        sc_ts='2.000',
                        gift_ts='3.000',
                        guard_ts='4.000',
                        toast_ts='5.000',
                    )
                )
            with open(xml3, 'wt', encoding='utf8') as f:
                f.write(
                    _sample_xml(
                        user_name='StreamerThree',
                        d_time=2.25,
                        d_text='third',
                        sc_ts='1.500',
                        gift_ts='2.500',
                        guard_ts='3.500',
                        toast_ts='4.500',
                        extra_epoch_sc_ts='1700001234',
                    )
                )

            dur1, dur2, dur3 = 12.5, 8.25, 10.0
            expected_offset = dur1 + dur2  # 20.75

            res = merge_danmaku_xml_files(
                [(xml1, dur1), (None, dur2), (xml3, dur3)],
                out_xml,
            )

            self.assertTrue(res['merged'])
            self.assertEqual(res['xml_path'], os.path.abspath(out_xml))
            self.assertEqual(res['counts']['d'], 2)
            self.assertEqual(res['counts']['sc'], 3)
            self.assertEqual(res['counts']['gift'], 2)
            self.assertEqual(res['counts']['guard'], 2)
            self.assertEqual(res['counts']['toast'], 2)
            self.assertEqual(res['counts']['total'], 11)

            with open(out_xml, 'rt', encoding='utf8') as f:
                raw_text = f.read()
            self.assertIn('<BlrecXmlStyle>', raw_text)

            tree = etree.parse(out_xml)
            root = tree.getroot()

            # Metadata written only once, from first available XML
            metas = root.xpath('/i/metadata')
            self.assertEqual(len(metas), 1)
            self.assertEqual(metas[0].findtext('user_name'), 'StreamerOne')

            # Check shifted <d>
            d_nodes = root.xpath('/i/d')
            self.assertEqual(len(d_nodes), 2)
            self.assertEqual(float(d_nodes[0].get('p').split(',')[0]), 1.5)
            self.assertAlmostEqual(
                float(d_nodes[1].get('p').split(',')[0]),
                2.25 + expected_offset,
                places=3,
            )
            self.assertEqual(d_nodes[1].text, 'third')

            # Check shifted <sc> and untouched Unix epoch timestamp
            sc_nodes = root.xpath('/i/sc')
            self.assertEqual(len(sc_nodes), 3)
            self.assertAlmostEqual(float(sc_nodes[0].get('ts')), 2.0, places=3)
            self.assertAlmostEqual(float(sc_nodes[1].get('ts')), 1.5 + expected_offset, places=3)
            self.assertEqual(sc_nodes[2].get('ts'), '1700001234')

            # Check shifted <gift>, <guard>, <toast>
            gift_nodes = root.xpath('/i/gift')
            self.assertAlmostEqual(float(gift_nodes[1].get('ts')), 2.5 + expected_offset, places=3)

            guard_nodes = root.xpath('/i/guard')
            self.assertAlmostEqual(float(guard_nodes[1].get('ts')), 3.5 + expected_offset, places=3)

            toast_nodes = root.xpath('/i/toast')
            self.assertAlmostEqual(float(toast_nodes[1].get('ts')), 4.5 + expected_offset, places=3)

    def test_no_xml_creates_no_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_xml = os.path.join(tmpdir, 'should_not_exist.xml')
            res = merge_danmaku_xml_files([(None, 5.0), (None, 10.0)], out_xml)
            self.assertFalse(res['merged'])
            self.assertIsNone(res['xml_path'])
            self.assertEqual(res['counts']['total'], 0)
            self.assertFalse(os.path.exists(out_xml))


class TestProbeMergePlan(unittest.TestCase):
    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmpdir = self._tmpdir.name

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def _touch(self, name: str) -> str:
        p = os.path.join(self.tmpdir, name)
        with open(p, 'wb') as f:
            f.write(b'fake')
        return p

    def test_compatible_plan_passes_and_excludes_temp_files_in_scan(self) -> None:
        p1 = self._touch('a.mp4')
        p2 = self._touch('b.mp4')
        self._touch('a.xml')
        self._touch('b.xml')
        self._touch('ignore.part.mp4')
        self._touch('ignore.tmp.mp4')
        self._touch('ignore.merged.tmp.mp4')

        scan = scan_mergeable_files(self.tmpdir)
        scanned_names = {item['name'] for item in scan['items']}
        self.assertEqual(scanned_names, {'a.mp4', 'b.mp4'})
        self.assertTrue(all(item['has_xml'] for item in scan['items']))

        with mock.patch(
            'blrec.postprocess.manual_merge.probe_media_segment',
            side_effect=[
                _fake_segment(p1, xml_path=find_companion_danmaku(p1)),
                _fake_segment(p2, xml_path=find_companion_danmaku(p2)),
            ],
        ):
            plan = probe_merge_plan([f'"{p1}"', f"'{p2}'"])

        self.assertTrue(plan['compatible'])
        self.assertEqual(plan['errors'], [])
        self.assertEqual(plan['warnings'], [])
        self.assertTrue(plan['suggested_output_path'].endswith('a_merged.mp4'))
        self.assertTrue(plan['suggested_xml_path'].endswith('a_merged.xml'))

    def test_codec_resolution_and_audio_mismatch_blocked(self) -> None:
        p1 = self._touch('s1.mp4')
        p2 = self._touch('s2.mp4')

        with mock.patch(
            'blrec.postprocess.manual_merge.probe_media_segment',
            side_effect=[
                _fake_segment(p1, video_codec='h264', width=1920, height=1080, audio_codec='aac', sample_rate=48000, channels=2),
                _fake_segment(p2, video_codec='hevc', width=1280, height=720, audio_codec='opus', sample_rate=44100, channels=1),
            ],
        ):
            plan = probe_merge_plan([p1, p2])

        self.assertFalse(plan['compatible'])
        joined = '\n'.join(plan['errors'])
        self.assertIn('影像編碼', joined)
        self.assertIn('解析度', joined)
        self.assertIn('音訊編碼', joined)
        self.assertIn('採樣率', joined)
        self.assertIn('聲道數', joined)

    def test_m4s_and_mixed_extensions_blocked(self) -> None:
        p1 = self._touch('seg1.m4s')
        p2 = self._touch('seg2.mp4')

        with mock.patch(
            'blrec.postprocess.manual_merge.probe_media_segment',
            side_effect=[_fake_segment(p1), _fake_segment(p2)],
        ):
            plan = probe_merge_plan([p1, p2])

        self.assertFalse(plan['compatible'])
        joined = '\n'.join(plan['errors'])
        self.assertIn('.m4s', joined)
        self.assertIn('副檔名', joined)

    def test_active_recording_file_blocked(self) -> None:
        p1 = self._touch('rec1.mp4')
        p2 = self._touch('rec2.mp4')

        with mock.patch(
            'blrec.postprocess.manual_merge.probe_media_segment',
            side_effect=[_fake_segment(p1), _fake_segment(p2)],
        ):
            plan = probe_merge_plan([p1, p2], active_recording_paths=[p2])

        self.assertFalse(plan['compatible'])
        self.assertTrue(any('正在錄製中' in e for e in plan['errors']))

    def test_insufficient_disk_space_blocked(self) -> None:
        p1 = self._touch('d1.mp4')
        p2 = self._touch('d2.mp4')
        DiskUsage = namedtuple('DiskUsage', ('total', 'used', 'free'))

        with (
            mock.patch(
                'blrec.postprocess.manual_merge.probe_media_segment',
                side_effect=[
                    _fake_segment(p1, size=100 * 1024 * 1024),
                    _fake_segment(p2, size=100 * 1024 * 1024),
                ],
            ),
            mock.patch(
                'blrec.postprocess.manual_merge.shutil.disk_usage',
                return_value=DiskUsage(total=1000, used=900, free=1024),
            ),
        ):
            plan = probe_merge_plan([p1, p2])

        self.assertFalse(plan['compatible'])
        self.assertTrue(any('剩餘空間不足' in e for e in plan['errors']))

    def test_av_drift_and_partial_xml_warnings(self) -> None:
        p1 = self._touch('w1.mp4')
        p2 = self._touch('w2.mp4')
        xml1 = self._touch('w1.xml')

        with mock.patch(
            'blrec.postprocess.manual_merge.probe_media_segment',
            side_effect=[
                _fake_segment(p1, av_drift_sec=0.75, has_xml=True, xml_path=xml1),
                _fake_segment(p2, av_drift_sec=0.1, has_xml=False, xml_path=None),
            ],
        ):
            plan = probe_merge_plan([p1, p2])

        self.assertTrue(plan['compatible'])
        joined = '\n'.join(plan['warnings'])
        self.assertIn('音畫長度差', joined)
        self.assertIn('部分分段缺少同名 .xml', joined)


@unittest.skipUnless(
    shutil.which('ffmpeg') and shutil.which('ffprobe'),
    'ffmpeg/ffprobe required for end-to-end merge test',
)
class TestManualMergeManagerEndToEnd(unittest.TestCase):
    def test_lossless_merge_end_to_end_preserves_originals(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            seg1 = os.path.join(tmpdir, 'part1.mp4')
            seg2 = os.path.join(tmpdir, 'part2.mp4')
            xml1 = os.path.join(tmpdir, 'part1.xml')
            xml2 = os.path.join(tmpdir, 'part2.xml')

            _generate_test_mp4(seg1, duration_sec=1.0)
            _generate_test_mp4(seg2, duration_sec=1.0)
            with open(xml1, 'wt', encoding='utf8') as f:
                f.write(_sample_xml(d_time=0.25, d_text='dm1', sc_ts='0.500'))
            with open(xml2, 'wt', encoding='utf8') as f:
                f.write(_sample_xml(d_time=0.40, d_text='dm2', sc_ts='0.600'))

            seg1_orig_size = os.path.getsize(seg1)
            seg2_orig_size = os.path.getsize(seg2)
            probe1 = probe_media_segment(seg1)

            manager = ManualMergeManager()
            manager.start()
            try:
                job = manager.enqueue([seg1, seg2], merge_danmaku=True, overwrite=False)
                job_id = job['job_id']

                deadline = time.time() + 30.0
                final_job = None
                while time.time() < deadline:
                    cur = manager.get_job(job_id)
                    if cur and cur['status'] in ('completed', 'failed'):
                        final_job = cur
                        break
                    time.sleep(0.1)

                self.assertIsNotNone(final_job)
                assert final_job is not None
                self.assertEqual(final_job['status'], 'completed', final_job.get('error'))
                self.assertEqual(final_job['progress'], 1.0)

                out_mp4 = final_job['output_path']
                out_xml = final_job['output_xml_path']
                self.assertTrue(os.path.isfile(out_mp4))
                self.assertIsNotNone(out_xml)
                assert out_xml is not None
                self.assertTrue(os.path.isfile(out_xml))

                merged_probe = probe_media_segment(out_mp4)
                self.assertGreaterEqual(merged_probe['duration_sec'], 1.8)
                self.assertLessEqual(merged_probe['duration_sec'], 2.4)

                tree = etree.parse(out_xml)
                d_nodes = tree.xpath('/i/d')
                self.assertEqual(len(d_nodes), 2)
                t2 = float(d_nodes[1].get('p').split(',')[0])
                self.assertAlmostEqual(t2, 0.40 + probe1['duration_sec'], places=2)

                # Originals completely untouched
                self.assertTrue(os.path.isfile(seg1))
                self.assertTrue(os.path.isfile(seg2))
                self.assertTrue(os.path.isfile(xml1))
                self.assertTrue(os.path.isfile(xml2))
                self.assertEqual(os.path.getsize(seg1), seg1_orig_size)
                self.assertEqual(os.path.getsize(seg2), seg2_orig_size)

                # Re-enqueuing without overwrite must raise ExistsError
                with self.assertRaises(ExistsError):
                    manager.enqueue([seg1, seg2], merge_danmaku=True, overwrite=False)
            finally:
                manager.stop()

    def test_enqueue_blocks_existing_target_xml_without_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            seg1 = os.path.join(tmpdir, 'part1.mp4')
            seg2 = os.path.join(tmpdir, 'part2.mp4')
            xml1 = os.path.join(tmpdir, 'part1.xml')
            xml2 = os.path.join(tmpdir, 'part2.xml')
            existing_xml = os.path.join(tmpdir, 'part1_merged.xml')

            _generate_test_mp4(seg1, duration_sec=1.0)
            _generate_test_mp4(seg2, duration_sec=1.0)
            with open(xml1, 'wt', encoding='utf8') as f:
                f.write(_sample_xml(d_time=0.25, d_text='dm1'))
            with open(xml2, 'wt', encoding='utf8') as f:
                f.write(_sample_xml(d_time=0.40, d_text='dm2'))

            sentinel_content = '<?xml version="1.0" encoding="UTF-8"?><i><d p="0,1,25,16777215,0,0,0,1">KEEP</d></i>\n'
            with open(existing_xml, 'wt', encoding='utf8') as f:
                f.write(sentinel_content)

            manager = ManualMergeManager()
            try:
                with self.assertRaises(ExistsError):
                    manager.enqueue([seg1, seg2], merge_danmaku=True, overwrite=False)

                # Existing XML must remain untouched and no mp4 should be created
                self.assertFalse(os.path.exists(os.path.join(tmpdir, 'part1_merged.mp4')))
                with open(existing_xml, 'rt', encoding='utf8') as f:
                    self.assertEqual(f.read(), sentinel_content)
            finally:
                manager.stop()


class TestPostprocessMergeRouter(unittest.TestCase):
    def test_merge_routes_registered(self) -> None:
        pkg_root = '_test_blrec_merge_router_pkg'
        if pkg_root not in sys.modules:
            root_pkg = types.ModuleType(pkg_root)
            root_pkg.__path__ = [os.path.join(_SRC_DIR, 'blrec')]  # type: ignore[attr-defined]
            sys.modules[pkg_root] = root_pkg

            for sub in ('exception', 'postprocess'):
                full = f'blrec.{sub}'
                __import__(full)
                sys.modules[f'{pkg_root}.{sub}'] = sys.modules[full]

            web_pkg = types.ModuleType(f'{pkg_root}.web')
            web_pkg.__path__ = [os.path.join(_SRC_DIR, 'blrec', 'web')]  # type: ignore[attr-defined]
            sys.modules[f'{pkg_root}.web'] = web_pkg

            routers_pkg = types.ModuleType(f'{pkg_root}.web.routers')
            routers_pkg.__path__ = [os.path.join(_SRC_DIR, 'blrec', 'web', 'routers')]  # type: ignore[attr-defined]
            sys.modules[f'{pkg_root}.web.routers'] = routers_pkg

            file_path = os.path.join(_SRC_DIR, 'blrec', 'web', 'routers', 'postprocess.py')
            spec = importlib.util.spec_from_file_location(
                f'{pkg_root}.web.routers.postprocess',
                file_path,
            )
            assert spec is not None and spec.loader is not None
            mod = importlib.util.module_from_spec(spec)
            sys.modules[f'{pkg_root}.web.routers.postprocess'] = mod
            spec.loader.exec_module(mod)

        postprocess_mod = sys.modules[f'{pkg_root}.web.routers.postprocess']
        routes = {
            (tuple(sorted(r.methods)), r.path)
            for r in postprocess_mod.router.routes
            if hasattr(r, 'methods') and hasattr(r, 'path')
        }
        self.assertIn((('GET',), '/api/v1/postprocess/merge/scan'), routes)
        self.assertIn((('POST',), '/api/v1/postprocess/merge/probe'), routes)
        self.assertIn((('POST',), '/api/v1/postprocess/merge'), routes)
        self.assertIn((('GET',), '/api/v1/postprocess/merge/jobs'), routes)


if __name__ == '__main__':
    unittest.main()
