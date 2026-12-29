from __future__ import annotations

import builtins
import importlib.util
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src'))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from blrec.bili.models import LiveStatus, RoomInfo, UserInfo
from blrec.setting.models import OutputOptions, OutputSettings
from blrec.core import path_provider as path_provider_mod
from blrec.core.path_provider import PathProvider, _convert_to_tw


def _make_live(
    *,
    room_id: int = 12345,
    uname: str = '软件开发主播',
    title: str = '头发护理与软件视频教程',
    area_name: str = '虚拟日常',
    parent_area_name: str = '虚拟主播',
) -> SimpleNamespace:
    user_info = UserInfo(
        name=uname,
        gender='保密',
        face='',
        uid=room_id * 10,
    )
    room_info = RoomInfo(
        uid=room_id * 10,
        room_id=room_id,
        short_room_id=0,
        area_id=1,
        area_name=area_name,
        parent_area_id=1,
        parent_area_name=parent_area_name,
        live_status=LiveStatus.LIVE,
        live_start_time=1700000000,
        online=100,
        title=title,
        cover='',
        tags='',
        description='',
    )
    return SimpleNamespace(
        room_id=room_id,
        user_info=user_info,
        room_info=room_info,
    )


class TestFilenameS2TW(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._orig_converter = path_provider_mod._OPENCC_CONVERTER
        self._orig_unavailable = path_provider_mod._OPENCC_UNAVAILABLE

    def tearDown(self) -> None:
        path_provider_mod._OPENCC_CONVERTER = self._orig_converter
        path_provider_mod._OPENCC_UNAVAILABLE = self._orig_unavailable

    async def test_default_disabled_preserves_original_names(self) -> None:
        live = _make_live()
        template = '{parent_area}/{area}/{roomid} - {uname}/{title}_{year}{month}{day}'
        with tempfile.TemporaryDirectory() as tmpdir:
            provider = PathProvider(live, tmpdir, template)
            self.assertFalse(provider.convert_filename_to_tw)
            out_path = provider._make_path(1700000000)

        self.assertIn('软件开发主播', out_path)
        self.assertIn('头发护理与软件视频教程', out_path)
        self.assertIn('虚拟日常', out_path)
        self.assertIn('虚拟主播', out_path)

    async def test_enabled_converts_with_s2tw_without_mutating_live_info(self) -> None:
        if importlib.util.find_spec('opencc') is None:
            self.skipTest('opencc-python-reimplemented is not installed in this environment')

        path_provider_mod._OPENCC_CONVERTER = None
        path_provider_mod._OPENCC_UNAVAILABLE = False

        live = _make_live(
            uname='软件开发主播',
            title='头发护理与软件视频教程',
            area_name='虚拟日常',
            parent_area_name='虚拟主播',
        )
        template = '{parent_area}/{area}/{roomid} - {uname}/{title}_{year}{month}{day}'
        with tempfile.TemporaryDirectory() as tmpdir:
            provider = PathProvider(live, tmpdir, template, convert_filename_to_tw=True)
            out_path = provider._make_path(1700000000)

        # s2tw converts character forms only (not Taiwan vocabulary like 軟體/影片)
        self.assertIn('軟件開發主播', out_path)
        self.assertIn('頭髮護理與軟件視頻教程', out_path)
        self.assertIn('虛擬日常', out_path)
        self.assertIn('虛擬主播', out_path)
        self.assertNotIn('軟體', out_path)
        self.assertNotIn('影片', out_path)

        # Original attributes on live object must remain untouched
        self.assertEqual(live.user_info.name, '软件开发主播')
        self.assertEqual(live.room_info.title, '头发护理与软件视频教程')
        self.assertEqual(live.room_info.area_name, '虚拟日常')
        self.assertEqual(live.room_info.parent_area_name, '虚拟主播')

    def test_output_settings_and_options_defaults_and_camel_case(self) -> None:
        settings_default = OutputSettings()
        self.assertFalse(settings_default.convert_filename_to_tw)

        settings_camel = OutputSettings(convertFilenameToTw=True)
        self.assertTrue(settings_camel.convert_filename_to_tw)

        options_default = OutputOptions()
        self.assertIsNone(options_default.convert_filename_to_tw)

        options_camel = OutputOptions(convertFilenameToTw=True)
        self.assertTrue(options_camel.convert_filename_to_tw)

    async def test_missing_opencc_falls_back_gracefully(self) -> None:
        path_provider_mod._OPENCC_CONVERTER = None
        path_provider_mod._OPENCC_UNAVAILABLE = False

        real_import = builtins.__import__

        def _fake_import(name, *args, **kwargs):  # type: ignore[no-untyped-def]
            if name == 'opencc' or name.startswith('opencc.'):
                raise ImportError('No module named opencc')
            return real_import(name, *args, **kwargs)

        live = _make_live()
        template = '{parent_area}/{area}/{roomid} - {uname}/{title}'
        with patch.object(builtins, '__import__', side_effect=_fake_import):
            with patch.object(path_provider_mod.logger, 'warning') as mock_warn:
                self.assertEqual(_convert_to_tw('软件视频'), '软件视频')
                self.assertEqual(_convert_to_tw('头发'), '头发')
                # Warning should only be logged once
                self.assertEqual(mock_warn.call_count, 1)

                with tempfile.TemporaryDirectory() as tmpdir:
                    provider = PathProvider(live, tmpdir, template, convert_filename_to_tw=True)
                    out_path = provider._make_path(1700000000)

        self.assertIn('软件开发主播', out_path)
        self.assertIn('头发护理与软件视频教程', out_path)
        self.assertTrue(path_provider_mod._OPENCC_UNAVAILABLE)

    async def test_s2tw_overrides_farida_without_breaking_common_li(self) -> None:
        if importlib.util.find_spec('opencc') is None:
            self.skipTest('opencc-python-reimplemented is not installed in this environment')

        path_provider_mod._OPENCC_CONVERTER = None
        path_provider_mod._OPENCC_UNAVAILABLE = False

        self.assertEqual(_convert_to_tw('法里达'), '法里達')
        self.assertEqual(_convert_to_tw('法里达的歌回'), '法里達的歌回')
        self.assertEqual(_convert_to_tw('家里'), '家裡')

        live = _make_live(
            uname='法里达',
            title='法里达的歌回在家里',
            area_name='虚拟日常',
            parent_area_name='虚拟主播',
        )
        template = '{roomid} - {uname}/{title}'
        with tempfile.TemporaryDirectory() as tmpdir:
            provider = PathProvider(live, tmpdir, template, convert_filename_to_tw=True)
            out_path = provider._make_path(1700000000)

        self.assertIn('法里達', out_path)
        self.assertIn('法里達的歌回在家裡', out_path)
        self.assertNotIn('法裡達', out_path)


if __name__ == '__main__':
    unittest.main()
