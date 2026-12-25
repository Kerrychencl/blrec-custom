import asyncio
import hashlib
import json
import os
import sys
import tempfile
import unittest
import zipfile
from types import SimpleNamespace
from unittest.mock import patch

_REPO_SRC = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src'))
if _REPO_SRC not in sys.path:
    sys.path.insert(0, _REPO_SRC)


def _make_fake_wheel(
    dest_path: str,
    *,
    version: str = '3.7.0',
    requires_dist: tuple = (),
    include_webapp: bool = True,
    unsafe_member: str = '',
) -> str:
    meta_lines = [
        'Metadata-Version: 2.1',
        'Name: blrec',
        f'Version: {version}',
    ]
    for req in requires_dist:
        meta_lines.append(f'Requires-Dist: {req}')
    meta_text = '\n'.join(meta_lines) + '\n'

    with zipfile.ZipFile(dest_path, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr('blrec/__init__.py', f"__prog__ = 'blrec'\n__version__ = '{version}'\n")
        if include_webapp:
            zf.writestr('blrec/data/webapp/index.html', '<html>ok</html>')
        zf.writestr(f'blrec-{version}.dist-info/METADATA', meta_text)
        if unsafe_member:
            zf.writestr(unsafe_member, 'evil')

    h = hashlib.sha256()
    with open(dest_path, 'rb') as fh:
        h.update(fh.read())
    return h.hexdigest().lower()


class TestUpdater(unittest.TestCase):
    def _import_updater(self):
        async def _load():
            import blrec.setting  # noqa: F401
            from blrec.setting.models import Settings, UpdateSettings
            from blrec.update import manager as mgr
            return Settings, UpdateSettings, mgr

        return asyncio.run(_load())

    def test_version_parsing_and_comparison(self):
        _, _, mgr = self._import_updater()
        self.assertEqual(mgr.compare_versions('v3.6.0', '3.6.0'), 0)
        self.assertEqual(mgr.compare_versions('3.6.1', '3.6.0'), 1)
        self.assertEqual(mgr.compare_versions('3.6.0', '3.6.1'), -1)
        self.assertTrue(mgr.is_newer_version('v3.7.0', '3.6.0'))
        self.assertFalse(mgr.is_newer_version('3.6.0rc1', '3.6.0'))
        self.assertTrue(mgr.is_newer_version('3.6.0', '3.6.0rc1'))
        self.assertTrue(mgr.is_newer_version('3.10.0', '3.9.9'))
        self.assertFalse(mgr.is_newer_version('invalid', '3.6.0'))

    def test_settings_backward_compatibility(self):
        Settings, UpdateSettings, _ = self._import_updater()
        # Old settings.toml without [update] section must still parse with safe defaults
        parsed = Settings.parse_obj({'version': '1.0'})
        self.assertIsInstance(parsed.update, UpdateSettings)
        self.assertTrue(parsed.update.auto_check)
        self.assertEqual(parsed.update.check_interval_hours, 6)
        self.assertFalse(parsed.update.auto_update_on_idle)

    def test_wheel_verification_dependencies_and_path_traversal(self):
        _, _, mgr = self._import_updater()
        with tempfile.TemporaryDirectory() as tmpdir:
            app = SimpleNamespace(_memory_monitor=SimpleNamespace(is_all_idle=lambda: (True, 'all idle')))
            with patch.dict(os.environ, {'BLREC_UPDATE_WATCHDOG': '1', 'BLREC_UPDATE_DIR': tmpdir}):
                um = mgr.UpdateManager(app)

                # Valid wheel with only optional extra dependency
                good_whl = os.path.join(tmpdir, 'good.whl')
                _make_fake_wheel(
                    good_whl,
                    version='3.7.0',
                    requires_dist=('nonexistent-dev-pkg; extra == "dev"',),
                )
                um._verify_wheel_and_dependencies(good_whl)
                self.assertTrue(um.get_status()['compatible'])

                # Missing required third-party dependency must mark incompatible
                incompat_whl = os.path.join(tmpdir, 'incompat.whl')
                _make_fake_wheel(
                    incompat_whl,
                    version='3.7.0',
                    requires_dist=('totally-missing-new-pkg >= 1.0',),
                )
                with self.assertRaises(mgr.UpdateNotAllowedError):
                    um._verify_wheel_and_dependencies(incompat_whl)
                status = um.get_status()
                self.assertFalse(status['compatible'])
                self.assertIn('totally-missing-new-pkg', status['incompatibility_reason'])

                # Path traversal must be rejected
                evil_whl = os.path.join(tmpdir, 'evil.whl')
                _make_fake_wheel(evil_whl, version='3.7.0', unsafe_member='../pwned.txt')
                with self.assertRaises(mgr.UpdateError):
                    um._verify_wheel_and_dependencies(evil_whl)

    def test_idle_gate_blocks_now_and_allows_schedule_and_cancel(self):
        _, _, mgr = self._import_updater()

        async def _scenario():
            with tempfile.TemporaryDirectory() as tmpdir:
                idle_state = {'idle': False, 'reason': 'room 25034104 is recording'}
                exited = []
                app = SimpleNamespace(
                    _memory_monitor=SimpleNamespace(
                        is_all_idle=lambda: (idle_state['idle'], idle_state['reason']),
                    )
                )
                with patch.dict(os.environ, {'BLREC_UPDATE_WATCHDOG': '1', 'BLREC_UPDATE_DIR': tmpdir}):
                    um = mgr.UpdateManager(app)
                    um._update_available = True
                    um._latest_version = '3.7.0'
                    um._asset_name = 'blrec-3.7.0-py3-none-any.whl'
                    um._asset_download_url = 'https://github.com/Kerrychencl/blrec-custom/releases/download/v3.7.0/blrec-3.7.0-py3-none-any.whl'

                    # mode='now' must fail with UpdateBusyError while recording
                    with self.assertRaises(mgr.UpdateBusyError):
                        await um.apply_update(mode='now')

                    # Mock download to produce a valid local wheel
                    async def fake_download(url: str, dest_path: str) -> str:
                        return _make_fake_wheel(dest_path, version='3.7.0')

                    um._download_wheel = fake_download  # type: ignore[method-assign]
                    um._trigger_graceful_exit = lambda: exited.append(mgr.UPDATE_EXIT_CODE)  # type: ignore[method-assign]

                    # mode='on_idle' stages wheel + pending_update.json without exiting
                    st = await um.apply_update(mode='on_idle')
                    self.assertTrue(st['scheduled'])
                    self.assertEqual(st['state'], 'scheduled')
                    self.assertEqual(st['scheduled_version'], '3.7.0')
                    self.assertTrue(os.path.isfile(os.path.join(tmpdir, 'pending_update.json')))
                    self.assertEqual(exited, [])

                    # cancel cleans pending_update.json and staged wheel
                    st2 = await um.cancel_scheduled_update()
                    self.assertFalse(st2['scheduled'])
                    self.assertEqual(st2['state'], 'idle')
                    self.assertFalse(os.path.exists(os.path.join(tmpdir, 'pending_update.json')))

                    # When idle, mode='now' stages and triggers exit 76
                    idle_state['idle'] = True
                    idle_state['reason'] = 'all idle'
                    with patch.object(mgr, '_NOW_EXIT_DELAY_SEC', 0.05):
                        st3 = await um.apply_update(mode='now')
                        self.assertEqual(st3['state'], 'applying')
                        await asyncio.sleep(0.15)
                    self.assertEqual(exited, [mgr.UPDATE_EXIT_CODE])

        asyncio.run(_scenario())

    def test_loads_last_result_and_trusted_url_filter(self):
        _, _, mgr = self._import_updater()
        self.assertTrue(
            mgr._is_trusted_github_url('https://github.com/Kerrychencl/blrec-custom/releases/download/v3.7.0/a.whl')
        )
        self.assertTrue(
            mgr._is_trusted_github_url('https://objects.githubusercontent.com/some/path')
        )
        self.assertFalse(mgr._is_trusted_github_url('https://evil.example.com/a.whl'))
        self.assertFalse(mgr._is_trusted_github_url('http://github.com/a.whl'))

        with tempfile.TemporaryDirectory() as tmpdir:
            with open(os.path.join(tmpdir, 'last_result.json'), 'wt', encoding='utf-8') as fh:
                json.dump(
                    {
                        'status': 'rolled_back',
                        'from_version': '3.6.0',
                        'to_version': '3.7.0',
                        'timestamp': 1700000000,
                        'message': 'rolled back cleanly',
                    },
                    fh,
                )
            app = SimpleNamespace(_memory_monitor=SimpleNamespace(is_all_idle=lambda: (True, 'idle')))
            with patch.dict(os.environ, {'BLREC_UPDATE_WATCHDOG': '0', 'BLREC_UPDATE_DIR': tmpdir}):
                um = mgr.UpdateManager(app)
                st = um.get_status()
                self.assertFalse(st['can_apply'])
                self.assertEqual(st['last_result']['status'], 'rolled_back')
                self.assertEqual(st['last_result']['from_version'], '3.6.0')

    def test_memory_monitor_ignores_empty_recording_path(self):
        async def _check():
            import blrec.setting  # noqa: F401
            from blrec.memory_monitor import MemoryMonitor
            from blrec.task.models import RunningStatus

            fake_recorder = SimpleNamespace(recording=False, get_recording_files=lambda: iter(['']))
            fake_task = SimpleNamespace(
                ready=True,
                _recorder=fake_recorder,
                running_status=RunningStatus.WAITING,
                _postprocessor=None,
            )
            app = SimpleNamespace(_exiting=False, _loading_task=None)
            tm = SimpleNamespace(_tasks={5224688: fake_task})
            mm = MemoryMonitor(app, tm)
            return mm.is_all_idle()

        idle, reason = asyncio.run(_check())
        self.assertTrue(idle, reason)


if __name__ == '__main__':
    unittest.main(verbosity=2)
