from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse
from pydantic import ValidationError

_SRC_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'src'))
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from blrec.bili.models import LiveStatus, RoomInfo, UserInfo
from blrec.exception import ExistsError, ForbiddenError, NotFoundError
from blrec.history import HistoryService, HistoryStore


def _import_runtime_classes() -> Dict[str, Any]:
    """Import modules that transitively load blrec.bili.net inside an active event loop."""
    from blrec.setting.models import OutputOptions, OutputSettings, Settings, TaskSettings
    from blrec.application import Application
    from blrec.postprocess import PostprocessQueueStore
    from blrec.task.task import RecordTask

    return {
        'Application': Application,
        'RecordTask': RecordTask,
        'PostprocessQueueStore': PostprocessQueueStore,
        'OutputOptions': OutputOptions,
        'OutputSettings': OutputSettings,
        'Settings': Settings,
        'TaskSettings': TaskSettings,
    }


def _load_router_modules() -> Tuple[Any, Any]:
    """Load real tasks.py and postprocess.py routers without triggering blrec.web.main side effects."""
    pkg_root = '_test_blrec_web_routers_pkg'
    if pkg_root not in sys.modules:
        root_pkg = types.ModuleType(pkg_root)
        root_pkg.__path__ = [os.path.join(_SRC_DIR, 'blrec')]  # type: ignore[attr-defined]
        sys.modules[pkg_root] = root_pkg

        # Map subpackages needed by relative imports inside web/routers/*.py & dependencies.py
        for sub in ('application', 'exception', 'utils', 'utils.ffprobe', 'postprocess', 'task', 'setting'):
            full = f'blrec.{sub}'
            __import__(full)
            sys.modules[f'{pkg_root}.{sub}'] = sys.modules[full]

        web_pkg = types.ModuleType(f'{pkg_root}.web')
        web_pkg.__path__ = [os.path.join(_SRC_DIR, 'blrec', 'web')]  # type: ignore[attr-defined]
        sys.modules[f'{pkg_root}.web'] = web_pkg

        routers_pkg = types.ModuleType(f'{pkg_root}.web.routers')
        routers_pkg.__path__ = [os.path.join(_SRC_DIR, 'blrec', 'web', 'routers')]  # type: ignore[attr-defined]
        sys.modules[f'{pkg_root}.web.routers'] = routers_pkg

        for mod_name, rel_path in (
            (f'{pkg_root}.web.schemas', ('web', 'schemas.py')),
            (f'{pkg_root}.web.responses', ('web', 'responses.py')),
            (f'{pkg_root}.web.dependencies', ('web', 'dependencies.py')),
            (f'{pkg_root}.web.routers.tasks', ('web', 'routers', 'tasks.py')),
            (f'{pkg_root}.web.routers.postprocess', ('web', 'routers', 'postprocess.py')),
        ):
            file_path = os.path.join(_SRC_DIR, 'blrec', *rel_path)
            spec = importlib.util.spec_from_file_location(mod_name, file_path)
            assert spec is not None and spec.loader is not None
            mod = importlib.util.module_from_spec(spec)
            sys.modules[mod_name] = mod
            spec.loader.exec_module(mod)

    return (
        sys.modules[f'{pkg_root}.web.routers.tasks'],
        sys.modules[f'{pkg_root}.web.routers.postprocess'],
    )


def _build_test_fastapi(app_instance: Any) -> FastAPI:
    tasks_mod, postprocess_mod = _load_router_modules()
    schemas_mod = sys.modules['_test_blrec_web_routers_pkg.web.schemas']
    ResponseMessage = schemas_mod.ResponseMessage
    tasks_mod.app = app_instance
    postprocess_mod.app = app_instance

    api = FastAPI()

    def _register(exc_cls: Any, code: int) -> None:
        @api.exception_handler(exc_cls)
        async def _handler(request: Request, exc: Exception) -> JSONResponse:
            return JSONResponse(status_code=code, content=dict(ResponseMessage(code=code, message=str(exc))))

    for exc_cls, code in (
        (NotFoundError, status.HTTP_404_NOT_FOUND),
        (ForbiddenError, status.HTTP_403_FORBIDDEN),
        (ExistsError, status.HTTP_409_CONFLICT),
        (ValidationError, status.HTTP_406_NOT_ACCEPTABLE),
    ):
        _register(exc_cls, code)

    api.include_router(tasks_mod.router)
    api.include_router(postprocess_mod.router)
    return api


async def _asgi_request(
    asgi_app: FastAPI,
    method: str,
    path: str,
    *,
    query_params: Optional[Dict[str, Any]] = None,
    json_body: Optional[Dict[str, Any]] = None,
) -> Tuple[int, Any]:
    qs = urlencode(
        [(k, str(v).lower() if isinstance(v, bool) else str(v)) for k, v in (query_params or {}).items()]
    ).encode('utf-8')
    raw_body = b''
    headers = [(b'host', b'testserver'), (b'accept', b'application/json')]
    if json_body is not None:
        raw_body = json.dumps(json_body).encode('utf-8')
        headers.append((b'content-type', b'application/json'))
        headers.append((b'content-length', str(len(raw_body)).encode('ascii')))

    scope = {
        'type': 'http',
        'asgi': {'version': '3.0'},
        'http_version': '1.1',
        'method': method.upper(),
        'scheme': 'http',
        'path': path,
        'raw_path': path.encode('utf-8'),
        'query_string': qs,
        'headers': headers,
        'client': ('127.0.0.1', 12345),
        'server': ('testserver', 80),
    }

    sent = False

    async def receive() -> Dict[str, Any]:
        nonlocal sent
        if not sent:
            sent = True
            return {'type': 'http.request', 'body': raw_body, 'more_body': False}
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


def _make_room_info(room_id: int, *, live_status: LiveStatus, live_start_time: int) -> RoomInfo:
    return RoomInfo(
        uid=room_id * 10,
        room_id=room_id,
        short_room_id=0,
        area_id=1,
        area_name='測試區',
        parent_area_id=1,
        parent_area_name='大區',
        live_status=live_status,
        live_start_time=live_start_time,
        online=100,
        title=f'房間 {room_id} 測試標題',
        cover='',
        tags='',
        description='',
    )


def _make_user_info(room_id: int) -> UserInfo:
    return UserInfo(
        name=f'主播{room_id}',
        gender='保密',
        face='',
        uid=room_id * 10,
    )


async def _attach_offline_ready_task(
    app: Any,
    room_id: int,
    *,
    live_status: LiveStatus = LiveStatus.PREPARING,
    live_start_time: int = 0,
    enable_recorder_flag: bool = True,
) -> Any:
    """Create a real RecordTask with real Recorder/Postprocessor/LiveMonitor without hitting Bilibili API."""
    RecordTask = _import_runtime_classes()['RecordTask']
    task = RecordTask(
        room_id,
        out_dir=app._settings_manager._settings.output.out_dir,
        path_template=app._settings_manager._settings.output.path_template,
        remux_to_mp4=app._settings_manager._settings.postprocessing.remux_to_mp4,
        postprocess_queue_store=getattr(app, '_postprocess_queue_store', None),
    )
    task._live._room_info = _make_room_info(
        room_id, live_status=live_status, live_start_time=live_start_time
    )
    task._live._user_info = _make_user_info(room_id)
    await task._setup()
    task._ready = True
    task._recorder_enabled = enable_recorder_flag
    app._task_manager._tasks[room_id] = task
    ts = app._settings_manager.find_task_settings(room_id)
    assert ts is not None
    app._settings_manager.apply_task_output_settings(room_id, ts.output)
    app._settings_manager.apply_task_postprocessing_settings(room_id, ts.postprocessing)
    return task


def _make_settings_in_tmpdir(tmpdir: str, *, remux_to_mp4: bool = True) -> Tuple[Any, str, str]:
    Settings = _import_runtime_classes()['Settings']
    global_out = os.path.join(tmpdir, 'global_out')
    log_dir = os.path.join(tmpdir, 'logs')
    os.makedirs(global_out, exist_ok=True)
    os.makedirs(log_dir, exist_ok=True)
    settings_path = os.path.join(tmpdir, 'settings.toml')
    settings = Settings()
    settings._path = settings_path
    settings.output.out_dir = global_out
    settings.logging.log_dir = log_dir
    settings.postprocessing.remux_to_mp4 = remux_to_mp4
    settings.dump()
    return settings, settings_path, global_out


class TestPerRoomCustomOptions(unittest.IsolatedAsyncioTestCase):
    async def test_output_options_validation_and_toml_persistence(self) -> None:
        rt = _import_runtime_classes()
        OutputOptions = rt['OutputOptions']
        OutputSettings = rt['OutputSettings']
        Settings = rt['Settings']
        TaskSettings = rt['TaskSettings']
        with tempfile.TemporaryDirectory() as tmpdir:
            settings, settings_path, global_out = _make_settings_in_tmpdir(tmpdir, remux_to_mp4=True)
            custom_dir = os.path.join(tmpdir, 'custom_room_dir')
            self.assertFalse(os.path.exists(custom_dir))

            # Strips quotes & whitespace and creates missing directory
            opt = OutputOptions(out_dir=f'  "{custom_dir}"  ')
            self.assertEqual(opt.out_dir, os.path.normpath(custom_dir))
            self.assertTrue(os.path.isdir(custom_dir))

            # Empty / whitespace-only string normalizes to None
            self.assertIsNone(OutputOptions(out_dir='   ').out_dir)
            self.assertIsNone(OutputOptions(out_dir='""').out_dir)
            self.assertIsNone(OutputOptions(out_dir=None).out_dir)

            # Rejects path pointing to an existing regular file
            regular_file = os.path.join(tmpdir, 'not_a_dir.txt')
            Path(regular_file).write_text('x', encoding='utf-8')
            with self.assertRaises(ValidationError):
                OutputOptions(out_dir=regular_file)

            # OutputSettings still enforces existing directory (_check_dir not bypassed)
            with self.assertRaises(ValidationError):
                OutputSettings(out_dir=os.path.join(tmpdir, 'must_not_auto_create'))

            # Persist and reload via TOML
            t1 = TaskSettings(room_id=1001)
            t1.output.out_dir = custom_dir
            t1.postprocessing.remux_to_mp4 = False
            t2 = TaskSettings(room_id=1002)
            settings.tasks = [t1, t2]
            settings.dump()

            reloaded = Settings.load(settings_path)
            r1 = next(t for t in reloaded.tasks if t.room_id == 1001)
            r2 = next(t for t in reloaded.tasks if t.room_id == 1002)
            self.assertEqual(r1.output.out_dir, os.path.normpath(custom_dir))
            self.assertIs(r1.postprocessing.remux_to_mp4, False)
            self.assertIsNone(r2.output.out_dir)
            self.assertIsNone(r2.postprocessing.remux_to_mp4)
            self.assertEqual(reloaded.output.out_dir, os.path.normpath(global_out))

    async def test_options_api_live_apply_isolation_and_reset(self) -> None:
        rt = _import_runtime_classes()
        Application = rt['Application']
        Settings = rt['Settings']
        TaskSettings = rt['TaskSettings']
        with tempfile.TemporaryDirectory() as tmpdir:
            settings, settings_path, global_out = _make_settings_in_tmpdir(tmpdir, remux_to_mp4=True)
            settings.tasks = [TaskSettings(room_id=1001), TaskSettings(room_id=1002)]
            settings.dump()

            app = Application(settings)
            t1 = await _attach_offline_ready_task(app, 1001)
            t2 = await _attach_offline_ready_task(app, 1002)
            try:
                api = _build_test_fastapi(app)

                # Initial GET shows null overrides and global effective values
                code, data = await _asgi_request(api, 'GET', '/api/v1/tasks/1001/options')
                self.assertEqual(code, 200)
                self.assertEqual(data['room_id'], 1001)
                self.assertEqual(data['overrides'], {'out_dir': None, 'remux_to_mp4': None})
                self.assertEqual(data['effective'], {'out_dir': global_out, 'remux_to_mp4': True})
                self.assertEqual(data['global_defaults'], {'out_dir': global_out, 'remux_to_mp4': True})

                # PATCH custom out_dir & remux_to_mp4=False for room 1001 only
                custom_dir = os.path.join(tmpdir, 'room_1001_drive')
                code, patched = await _asgi_request(
                    api,
                    'PATCH',
                    '/api/v1/tasks/1001/options',
                    json_body={'out_dir': f' "{custom_dir}" ', 'remux_to_mp4': False},
                )
                self.assertEqual(code, 200)
                self.assertTrue(os.path.isdir(custom_dir))
                self.assertEqual(patched['overrides'], {'out_dir': custom_dir, 'remux_to_mp4': False})
                self.assertEqual(patched['effective'], {'out_dir': custom_dir, 'remux_to_mp4': False})
                self.assertEqual(patched['global_defaults'], {'out_dir': global_out, 'remux_to_mp4': True})

                # Running task 1001 updated immediately; task 1002 untouched
                self.assertEqual(t1.out_dir, custom_dir)
                self.assertIs(t1.remux_to_mp4, False)
                self.assertEqual(t2.out_dir, global_out)
                self.assertIs(t2.remux_to_mp4, True)

                # /param endpoint reflects effective values
                code, param1 = await _asgi_request(api, 'GET', '/api/v1/tasks/1001/param')
                self.assertEqual(code, 200)
                self.assertEqual(param1['out_dir'], custom_dir)
                self.assertIs(param1['remux_to_mp4'], False)

                # Persisted in settings.toml
                reloaded = Settings.load(settings_path)
                s1 = next(t for t in reloaded.tasks if t.room_id == 1001)
                self.assertEqual(s1.output.out_dir, custom_dir)
                self.assertIs(s1.postprocessing.remux_to_mp4, False)

                # Updating global out_dir updates room 1002 but preserves room 1001 custom dir
                new_global_out = os.path.join(tmpdir, 'global_out_v2')
                os.makedirs(new_global_out, exist_ok=True)
                app._settings_manager._settings.output.out_dir = new_global_out
                app._settings_manager.apply_task_output_settings(1001, app._settings_manager.find_task_settings(1001).output)  # type: ignore[union-attr]
                app._settings_manager.apply_task_output_settings(1002, app._settings_manager.find_task_settings(1002).output)  # type: ignore[union-attr]
                self.assertEqual(t1.out_dir, custom_dir)
                self.assertEqual(t2.out_dir, new_global_out)

                # Reset room 1001 back to global defaults (empty string & null)
                code, reset_data = await _asgi_request(
                    api,
                    'PATCH',
                    '/api/v1/tasks/1001/options',
                    json_body={'out_dir': '', 'remux_to_mp4': None},
                )
                self.assertEqual(code, 200)
                self.assertEqual(reset_data['overrides'], {'out_dir': None, 'remux_to_mp4': None})
                self.assertEqual(reset_data['effective'], {'out_dir': new_global_out, 'remux_to_mp4': True})
                self.assertEqual(t1.out_dir, new_global_out)
                self.assertIs(t1.remux_to_mp4, True)

                # Error cases: file path -> 400; unknown room -> 404
                bad_file = os.path.join(tmpdir, 'file_not_dir.bin')
                Path(bad_file).write_bytes(b'123')
                code, _ = await _asgi_request(
                    api, 'PATCH', '/api/v1/tasks/1001/options', json_body={'out_dir': bad_file}
                )
                self.assertEqual(code, 400)

                code, _ = await _asgi_request(api, 'GET', '/api/v1/tasks/999999/options')
                self.assertEqual(code, 404)
            finally:
                await t1._live.deinit()
                await t2._live.deinit()


class TestManualRemuxAndRouter(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def _create_real_flv(path: str) -> None:
        ffmpeg = shutil.which('ffmpeg')
        if not ffmpeg:
            raise unittest.SkipTest('ffmpeg not found in PATH')
        cmd = [
            ffmpeg,
            '-hide_banner',
            '-loglevel',
            'error',
            '-f',
            'lavfi',
            '-i',
            'color=c=blue:s=64x64:d=0.5',
            '-f',
            'lavfi',
            '-i',
            'anullsrc=r=44100:cl=mono',
            '-t',
            '0.5',
            '-c:v',
            'libx264',
            '-pix_fmt',
            'yuv420p',
            '-c:a',
            'aac',
            '-y',
            path,
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode != 0:
            raise AssertionError(f'Failed to generate test flv: {res.stderr}')

    @staticmethod
    def _create_real_hls_m4s(directory: str, stem: str) -> Tuple[str, str, str]:
        ffmpeg = shutil.which('ffmpeg')
        if not ffmpeg:
            raise unittest.SkipTest('ffmpeg not found in PATH')
        m3u8_path = os.path.join(directory, f'{stem}.m3u8')
        m4s_path = os.path.join(directory, f'{stem}.m4s')
        meta_path = os.path.join(directory, f'{stem}.meta.json')
        cmd = [
            ffmpeg,
            '-hide_banner',
            '-loglevel',
            'error',
            '-f',
            'lavfi',
            '-i',
            'color=c=green:s=64x64:d=0.6',
            '-f',
            'lavfi',
            '-i',
            'anullsrc=r=44100:cl=mono',
            '-t',
            '0.6',
            '-c:v',
            'libx264',
            '-pix_fmt',
            'yuv420p',
            '-c:a',
            'aac',
            '-f',
            'hls',
            '-hls_segment_type',
            'fmp4',
            '-hls_flags',
            'single_file',
            '-hls_fmp4_init_filename',
            f'{stem}.m4s',
            '-hls_segment_filename',
            m4s_path,
            '-y',
            m3u8_path,
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode != 0:
            raise AssertionError(f'Failed to generate test m4s/m3u8: {res.stderr}')
        Path(meta_path).write_text(
            json.dumps(
                {
                    'Title': '測試標題',
                    'Artist': '測試主播',
                    'Date': '2026-12-26',
                    'description': {'room_id': 1001},
                    'Comment': 'test',
                },
                ensure_ascii=False,
            ),
            encoding='utf-8',
        )
        return m4s_path, m3u8_path, meta_path

    async def _wait_for_job(self, api: FastAPI, job_id: str, timeout: float = 20.0) -> Dict[str, Any]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            code, resp = await _asgi_request(api, 'GET', '/api/v1/postprocess/remux/jobs')
            self.assertEqual(code, 200)
            for item in resp['items']:
                if item['job_id'] == job_id and item['status'] in ('completed', 'failed'):
                    return item
            await asyncio.sleep(0.05)
        raise AssertionError(f'Timed out waiting for manual remux job {job_id}')

    async def test_scan_remuxable_files_levels_and_has_mp4(self) -> None:
        Application = _import_runtime_classes()['Application']
        with tempfile.TemporaryDirectory() as tmpdir:
            settings, _, _ = _make_settings_in_tmpdir(tmpdir)
            app = Application(settings)
            api = _build_test_fastapi(app)

            scan_root = os.path.join(tmpdir, 'scan_root')
            sub1 = os.path.join(scan_root, 'roomA')
            sub2 = os.path.join(sub1, 'nested')
            os.makedirs(sub2, exist_ok=True)

            f_root_flv = os.path.join(scan_root, 'rec_root.flv')
            f_root_m4s = os.path.join(scan_root, 'rec_root.m4s')
            f_root_mp4 = os.path.join(scan_root, 'rec_root.mp4')
            f_root_txt = os.path.join(scan_root, 'notes.txt')
            f_sub1_flv = os.path.join(sub1, 'rec_sub1.flv')
            f_sub2_flv = os.path.join(sub2, 'rec_deep.flv')

            for p in (f_root_flv, f_root_m4s, f_root_mp4, f_root_txt, f_sub1_flv, f_sub2_flv):
                Path(p).write_bytes(b'dummy')

            # Default (recursive=False): direct files + 1 level subdir
            code, res = await _asgi_request(
                api, 'GET', '/api/v1/postprocess/remux/scan', query_params={'dir': scan_root}
            )
            self.assertEqual(code, 200)
            self.assertEqual(res['total'], 3)
            self.assertFalse(res['truncated'])
            by_name = {item['name']: item for item in res['items']}
            self.assertEqual(set(by_name.keys()), {'rec_root.flv', 'rec_root.m4s', 'rec_sub1.flv'})
            self.assertTrue(by_name['rec_root.m4s']['has_mp4'])
            self.assertTrue(by_name['rec_root.flv']['has_mp4'])
            self.assertFalse(by_name['rec_sub1.flv']['has_mp4'])

            # Recursive=True includes nested level-2
            code, res_rec = await _asgi_request(
                api,
                'GET',
                '/api/v1/postprocess/remux/scan',
                query_params={'dir': scan_root, 'recursive': True},
            )
            self.assertEqual(code, 200)
            self.assertEqual(res_rec['total'], 4)
            self.assertIn('rec_deep.flv', {item['name'] for item in res_rec['items']})

            # Invalid directory -> 400
            code, _ = await _asgi_request(
                api,
                'GET',
                '/api/v1/postprocess/remux/scan',
                query_params={'dir': os.path.join(tmpdir, 'does_not_exist')},
            )
            self.assertEqual(code, 400)

    async def test_manual_remux_real_flv_output_dir_conflict_delete_and_history_sync(self) -> None:
        Application = _import_runtime_classes()['Application']
        with tempfile.TemporaryDirectory() as tmpdir:
            settings, _, _ = _make_settings_in_tmpdir(tmpdir)
            app = Application(settings)
            history_store = HistoryStore(os.path.join(tmpdir, 'history.db'))
            app._history_store = history_store

            try:
                api = _build_test_fastapi(app)
                src_dir = os.path.join(tmpdir, 'external_rec')
                out_dir = os.path.join(tmpdir, 'converted_out')
                os.makedirs(src_dir, exist_ok=True)
                flv_path = os.path.join(src_dir, 'bililive_sample.flv')
                self._create_real_flv(flv_path)

                # Seed history.db with this source file
                sid = history_store.start_session(room_id=2001, user_name='Tester', title='Live')
                history_store.record_file(sid, 2001, flv_path, file_size=os.path.getsize(flv_path))
                history_store.flush()

                # 1. Enqueue remux into a different output_dir, keeping source
                code, job = await _asgi_request(
                    api,
                    'POST',
                    '/api/v1/postprocess/remux',
                    json_body={
                        'source_path': flv_path,
                        'output_dir': out_dir,
                        'delete_source': False,
                        'overwrite': False,
                    },
                )
                self.assertEqual(code, 202)
                expected_mp4 = os.path.join(out_dir, 'bililive_sample.mp4')
                self.assertEqual(job['output_path'], expected_mp4)

                finished = await self._wait_for_job(api, job['job_id'])
                self.assertEqual(finished['status'], 'completed', msg=finished.get('error'))
                self.assertEqual(finished['progress'], 1.0)
                self.assertTrue(os.path.isfile(expected_mp4))
                self.assertGreater(os.path.getsize(expected_mp4), 0)
                # MP4 header contains 'ftyp' box
                with open(expected_mp4, 'rb') as fp:
                    self.assertIn(b'ftyp', fp.read(64))
                # Source still exists
                self.assertTrue(os.path.isfile(flv_path))

                # History DB updated with result_path & postprocess_status='completed'
                history_store.flush()
                detail = history_store.get_session_detail(sid)
                assert detail is not None
                self.assertEqual(detail['files'][0]['postprocess_status'], 'completed')
                self.assertEqual(detail['files'][0]['result_path'], expected_mp4)

                # 2. Re-submitting with overwrite=False returns 409 Conflict
                code, _ = await _asgi_request(
                    api,
                    'POST',
                    '/api/v1/postprocess/remux',
                    json_body={
                        'source_path': flv_path,
                        'output_dir': out_dir,
                        'delete_source': False,
                        'overwrite': False,
                    },
                )
                self.assertEqual(code, 409)

                # 3. Re-submitting with overwrite=True and delete_source=True overwrites and removes source
                code, job2 = await _asgi_request(
                    api,
                    'POST',
                    '/api/v1/postprocess/remux',
                    json_body={
                        'source_path': flv_path,
                        'output_dir': out_dir,
                        'delete_source': True,
                        'overwrite': True,
                    },
                )
                self.assertEqual(code, 202)
                finished2 = await self._wait_for_job(api, job2['job_id'])
                self.assertEqual(finished2['status'], 'completed', msg=finished2.get('error'))
                self.assertTrue(os.path.isfile(expected_mp4))
                self.assertFalse(os.path.exists(flv_path))
            finally:
                app._manual_remux_manager.stop()
                history_store.close()

    async def test_manual_remux_real_m4s_cleans_sidecars_and_handles_invalid_inputs(self) -> None:
        Application = _import_runtime_classes()['Application']
        with tempfile.TemporaryDirectory() as tmpdir:
            settings, _, _ = _make_settings_in_tmpdir(tmpdir)
            app = Application(settings)
            api = _build_test_fastapi(app)

            try:
                m4s_dir = os.path.join(tmpdir, 'hls_room')
                os.makedirs(m4s_dir, exist_ok=True)
                m4s_path, m3u8_path, meta_path = self._create_real_hls_m4s(m4s_dir, 'blive_1001_test')

                code, job = await _asgi_request(
                    api,
                    'POST',
                    '/api/v1/postprocess/remux',
                    json_body={
                        'source_path': m4s_path,
                        'output_dir': '',
                        'delete_source': True,
                        'overwrite': False,
                    },
                )
                self.assertEqual(code, 202)
                finished = await self._wait_for_job(api, job['job_id'])
                self.assertEqual(finished['status'], 'completed', msg=finished.get('error'))
                out_mp4 = os.path.join(m4s_dir, 'blive_1001_test.mp4')
                self.assertTrue(os.path.isfile(out_mp4))
                self.assertGreater(os.path.getsize(out_mp4), 0)
                # Source m4s + sidecar m3u8 + meta.json all cleaned up
                self.assertFalse(os.path.exists(m4s_path))
                self.assertFalse(os.path.exists(m3u8_path))
                self.assertFalse(os.path.exists(meta_path))

                # Validation errors
                code, _ = await _asgi_request(
                    api,
                    'POST',
                    '/api/v1/postprocess/remux',
                    json_body={'source_path': os.path.join(tmpdir, 'missing.flv')},
                )
                self.assertEqual(code, 400)

                txt_path = os.path.join(tmpdir, 'note.txt')
                Path(txt_path).write_text('hello', encoding='utf-8')
                code, _ = await _asgi_request(
                    api,
                    'POST',
                    '/api/v1/postprocess/remux',
                    json_body={'source_path': txt_path},
                )
                self.assertEqual(code, 400)

                # Corrupt flv -> job fails cleanly without leaving mp4/part files
                corrupt_flv = os.path.join(tmpdir, 'corrupt.flv')
                Path(corrupt_flv).write_bytes(b'NOT_A_VALID_FLV_STREAM')
                code, bad_job = await _asgi_request(
                    api,
                    'POST',
                    '/api/v1/postprocess/remux',
                    json_body={'source_path': corrupt_flv},
                )
                self.assertEqual(code, 202)
                bad_done = await self._wait_for_job(api, bad_job['job_id'])
                self.assertEqual(bad_done['status'], 'failed')
                self.assertTrue(bool(bad_done['error']))
                self.assertFalse(os.path.exists(os.path.join(tmpdir, 'corrupt.mp4')))
            finally:
                app._manual_remux_manager.stop()


class TestSkipCurrentLiveAndAutoResume(unittest.IsolatedAsyncioTestCase):
    async def _make_app_with_live_task(
        self,
        tmpdir: str,
        *,
        room_id: int = 3001,
        live_status: LiveStatus = LiveStatus.LIVE,
        live_start_time: int = 1700001000,
    ) -> Tuple[Any, Any, HistoryStore, Any]:
        rt = _import_runtime_classes()
        Application = rt['Application']
        PostprocessQueueStore = rt['PostprocessQueueStore']
        TaskSettings = rt['TaskSettings']
        settings, _, _ = _make_settings_in_tmpdir(tmpdir, remux_to_mp4=True)
        settings.tasks = [TaskSettings(room_id=room_id)]
        settings.dump()
        app = Application(settings)
        history_store = HistoryStore(os.path.join(tmpdir, 'history.db'))
        history_service = HistoryService(history_store, app._task_manager, enabled=True)
        pp_store = PostprocessQueueStore(os.path.join(tmpdir, 'pp_queue.json'))
        app._history_store = history_store
        app._history_service = history_service
        app._postprocess_queue_store = pp_store
        app._task_manager.postprocess_queue_store = pp_store

        task = await _attach_offline_ready_task(
            app,
            room_id,
            live_status=live_status,
            live_start_time=live_start_time,
            enable_recorder_flag=True,
        )
        # Keep LiveMonitor initialized with live state without starting network danmaku client
        task._live_monitor._init_status()
        task._live_monitor.add_listener(task._recorder)
        # Mark Recorder itself as running (not stopped) so cancel_skip_current_live can resume
        task._recorder._stopped = False

        # Stub network methods on live / stream_recorder so tests run 100% offline & deterministic
        async def _noop_update_user_info(force: bool = False) -> None:
            return None

        async def _noop_update_room_info() -> None:
            return None

        async def _fake_get_timestamp() -> int:
            return int(time.time())

        task._live.update_user_info = _noop_update_user_info  # type: ignore[method-assign]
        task._live.update_room_info = _noop_update_room_info  # type: ignore[method-assign]
        task._live.get_timestamp = _fake_get_timestamp  # type: ignore[method-assign]
        task._recorder.danmaku_archive_dir = history_store.danmaku_archive_dir
        return app, task, history_store, pp_store

    async def test_skip_current_live_deletes_artifacts_skips_postprocess_and_cleans_history(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app, task, history_store, pp_store = await self._make_app_with_live_task(tmpdir)

            try:
                api = _build_test_fastapi(app)
                rec_dir = os.path.join(tmpdir, 'global_out', '3001')
                os.makedirs(rec_dir, exist_ok=True)
                stem = os.path.join(rec_dir, 'blive_3001_2026-12-26-010000')
                m4s_path = f'{stem}.m4s'
                artifacts = [
                    m4s_path,
                    f'{stem}.m3u8',
                    f'{stem}.xml',
                    f'{stem}.raw.xml',
                    f'{stem}.jsonl',
                    f'{stem}.meta.json',
                    f'{m4s_path}.meta',
                    f'{stem}.ffmpeg.meta',
                    f'{stem}.jpg',
                ]
                for p in artifacts:
                    Path(p).write_bytes(b'partial-recording-data')

                # Simulate an active recording session with tracked files and history row
                task._recorder._recording = True
                task._recorder._stream_recorder._impl._files.append(m4s_path)
                task._recorder._danmaku_dumper._files.append(f'{stem}.xml')
                task._recorder._session_cover_files.append(f'{stem}.jpg')

                # Track whether Postprocessor would receive video_file_completed
                postprocess_enqueued: List[str] = []

                async def _capture_pp(recorder: Any, path: str) -> None:
                    postprocess_enqueued.append(path)

                class _PPWatcher:
                    async def on_video_file_completed(self, recorder: Any, path: str) -> None:
                        await _capture_pp(recorder, path)

                task._recorder.add_listener(_PPWatcher())  # type: ignore[arg-type]

                # When stream_recorder.stop() runs, simulate emitting video_file_completed like real recorder
                async def _fake_stream_stop() -> None:
                    await task._recorder.on_video_file_completed(m4s_path)

                task._recorder._stream_recorder.stop = _fake_stream_stop  # type: ignore[method-assign]

                # Seed active session in HistoryService + HistoryStore
                state = app._history_service._start_active_session_locked(
                    3001,
                    user_name='主播3001',
                    title='測試開播',
                    live_start_time=1700001000,
                )
                history_store.record_file(state.session_id, 3001, m4s_path, file_size=22)
                history_store.flush()

                # Trigger POST /api/v1/tasks/3001/skip-current-live
                code, resp = await _asgi_request(
                    api, 'POST', '/api/v1/tasks/3001/skip-current-live', json_body={'delete_files': True}
                )
                self.assertEqual(code, 200)
                data = resp['data']
                self.assertTrue(data['skipping_current_live'])
                self.assertEqual(data['skipped_live_start_time'], 1700001000)
                self.assertTrue(data['recorder_enabled'])  # NOT permanently disabled!
                self.assertEqual(data['failed_deletes'], [])
                self.assertFalse(task._recorder.recording)

                # Every single partial artifact is deleted
                for p in artifacts:
                    self.assertFalse(os.path.exists(p), msg=f'Artifact was not deleted: {p}')

                # Postprocess was NOT triggered for the skipped file
                self.assertEqual(postprocess_enqueued, [])

                # TaskStatus exposes skip fields cleanly
                code, task_data = await _asgi_request(api, 'GET', '/api/v1/tasks/3001/data')
                self.assertEqual(code, 200)
                self.assertTrue(task_data['task_status']['skipping_current_live'])
                self.assertEqual(task_data['task_status']['skipped_live_start_time'], 1700001000)
                self.assertTrue(task_data['task_status']['recorder_enabled'])

                # History DB preserves the skipped session as danmaku_only with 0 size and no video files
                history_store.flush()
                sessions = history_store.list_sessions(room_id=3001)
                self.assertEqual(sessions['total'], 1)
                self.assertEqual(sessions['items'][0]['status'], 'danmaku_only')
                self.assertEqual(sessions['items'][0]['total_size'], 0)
                self.assertEqual(sessions['summary']['total_sessions'], 0)
                self.assertEqual(sessions['summary']['danmaku_only_count'], 1)
                detail = history_store.get_session_detail(sessions['items'][0]['id'])
                self.assertIsNotNone(detail)
                self.assertEqual(detail['files'], [])
            finally:
                if task._recorder.danmaku_only_active:
                    await task._recorder._danmaku_dumper.stop_internal_dump()
                await task._live.deinit()
                history_store.close()

    async def test_skip_stays_active_for_same_live_and_auto_resumes_on_new_live_start_time_or_end(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app, task, history_store, _ = await self._make_app_with_live_task(
                tmpdir, live_status=LiveStatus.LIVE, live_start_time=1700001000
            )

            try:
                api = _build_test_fastapi(app)
                started_count = 0

                async def _fake_stream_start() -> None:
                    nonlocal started_count
                    started_count += 1

                async def _fake_stream_stop() -> None:
                    return None

                task._recorder._stream_recorder.start = _fake_stream_start  # type: ignore[method-assign]
                task._recorder._stream_recorder.stop = _fake_stream_stop  # type: ignore[method-assign]

                # Skip current live (1700001000)
                code, _ = await _asgi_request(api, 'POST', '/api/v1/tasks/3001/skip-current-live')
                self.assertEqual(code, 200)
                self.assertTrue(task.skipping_current_live)
                self.assertEqual(task.skipped_live_start_time, 1700001000)

                # 1. Reconnect / stream_reset / polling with SAME live_start_time -> MUST remain skipped
                await task._live_monitor.on_client_reconnected()
                await task._live_monitor.check_live_status()
                await task._live_monitor.on_danmaku_received({'cmd': 'LIVE'})
                self.assertTrue(task.skipping_current_live)
                self.assertFalse(task._recorder.recording)
                self.assertEqual(started_count, 0)

                # 2. Direct re-push (live_status stays LIVE, live_start_time changes to 1700002000)
                task._live._room_info = _make_room_info(
                    3001, live_status=LiveStatus.LIVE, live_start_time=1700002000
                )
                await task._live_monitor.check_live_status()
                self.assertFalse(task.skipping_current_live)
                self.assertIsNone(task.skipped_live_start_time)
                self.assertTrue(task._recorder.recording)
                self.assertEqual(started_count, 1)

                # 3. Skip again on 1700002000, then streamer goes offline (PREPARING) -> auto-clears skip
                code, _ = await _asgi_request(api, 'POST', '/api/v1/tasks/3001/skip-current-live')
                self.assertEqual(code, 200)
                self.assertTrue(task.skipping_current_live)

                # Patch asyncio.sleep in on_live_ended? Actually let's set room PREPARING and call on_danmaku_received
                orig_sleep = asyncio.sleep

                async def _fast_sleep(_sec: float) -> None:
                    await orig_sleep(0)

                asyncio.sleep = _fast_sleep  # type: ignore[assignment]
                try:
                    task._live._room_info = _make_room_info(
                        3001, live_status=LiveStatus.PREPARING, live_start_time=0
                    )
                    await task._live_monitor.on_danmaku_received({'cmd': 'PREPARING'})
                finally:
                    asyncio.sleep = orig_sleep  # type: ignore[assignment]

                self.assertFalse(task.skipping_current_live)
                self.assertIsNone(task.skipped_live_start_time)

                # 4. Offline room rejects POST /skip-current-live with 400
                code, _ = await _asgi_request(api, 'POST', '/api/v1/tasks/3001/skip-current-live')
                self.assertEqual(code, 400)

                # 5. Manual cancel (DELETE /skip-current-live) while LIVE resumes recording immediately
                task._live._room_info = _make_room_info(
                    3001, live_status=LiveStatus.LIVE, live_start_time=1700003000
                )
                code, _ = await _asgi_request(api, 'POST', '/api/v1/tasks/3001/skip-current-live')
                self.assertEqual(code, 200)
                self.assertTrue(task.skipping_current_live)
                self.assertFalse(task._recorder.recording)

                code, cancel_resp = await _asgi_request(api, 'DELETE', '/api/v1/tasks/3001/skip-current-live')
                self.assertEqual(code, 200)
                self.assertFalse(cancel_resp['data']['skipping_current_live'])
                self.assertIsNone(cancel_resp['data']['skipped_live_start_time'])
                self.assertTrue(cancel_resp['data']['resumed_recording'])
                self.assertTrue(task._recorder.recording)
                self.assertEqual(started_count, 2)
            finally:
                await task._live.deinit()
                history_store.close()


class TestWebMainRouteRegistration(unittest.TestCase):
    def test_web_main_registers_all_new_routes_in_isolated_env(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = os.path.join(tmpdir, 'out')
            log_dir = os.path.join(tmpdir, 'logs')
            os.makedirs(out_dir, exist_ok=True)
            os.makedirs(log_dir, exist_ok=True)
            cfg_path = os.path.join(tmpdir, 'settings.toml')
            env = dict(os.environ)
            env['PYTHONPATH'] = _SRC_DIR
            env['BLREC_CONFIG'] = cfg_path
            env['BLREC_OUT_DIR'] = out_dir
            env['BLREC_LOG_DIR'] = log_dir
            code = (
                f'import asyncio, json, sys\n'
                f'sys.path.insert(0, {_SRC_DIR!r})\n'
                'async def main():\n'
                '    from blrec.web.main import api\n'
                '    routes = sorted({(r.path, tuple(sorted(r.methods))) for r in api.routes if hasattr(r, "methods")})\n'
                '    print(json.dumps(routes))\n'
                'asyncio.run(main())\n'
            )
            proc = subprocess.run(
                [sys.executable, '-c', code],
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            routes = {(path, tuple(methods)) for path, methods in json.loads(proc.stdout)}
            self.assertIn(('/api/v1/tasks/{room_id}/options', ('GET',)), routes)
            self.assertIn(('/api/v1/tasks/{room_id}/options', ('PATCH',)), routes)
            self.assertIn(('/api/v1/tasks/{room_id}/skip-current-live', ('POST',)), routes)
            self.assertIn(('/api/v1/tasks/{room_id}/skip-current-live', ('DELETE',)), routes)
            self.assertIn(('/api/v1/postprocess/remux/scan', ('GET',)), routes)
            self.assertIn(('/api/v1/postprocess/remux', ('POST',)), routes)
            self.assertIn(('/api/v1/postprocess/remux/jobs', ('GET',)), routes)


class TestBackendAuditFixes(unittest.IsolatedAsyncioTestCase):
    async def test_manual_remux_rejects_active_recording_file_with_409(self) -> None:
        rt = _import_runtime_classes()
        Application = rt['Application']
        TaskSettings = rt['TaskSettings']
        from blrec.postprocess import ManualRemuxManager

        with tempfile.TemporaryDirectory() as tmpdir:
            settings, _, global_out = _make_settings_in_tmpdir(tmpdir, remux_to_mp4=False)
            settings.tasks = [TaskSettings(room_id=4001)]
            settings.dump()
            app = Application(settings)
            task = await _attach_offline_ready_task(app, 4001)
            try:
                active_m4s = os.path.join(global_out, 'live_recording.m4s')
                Path(active_m4s).write_bytes(b'in-progress')

                # Direct manager check raises ExistsError
                mgr = ManualRemuxManager(active_recording_paths_provider=lambda: [active_m4s])
                with self.assertRaises(ExistsError) as ctx:
                    mgr.enqueue(active_m4s)
                self.assertIn('正在錄製中', str(ctx.exception))

                # End-to-end API check via Application + FastAPI returns HTTP 409
                impl = task._recorder._stream_recorder._impl
                if hasattr(impl, '_segment_dumper'):
                    impl._segment_dumper._path = active_m4s
                elif hasattr(impl, '_dumper'):
                    impl._dumper._path = active_m4s
                api = _build_test_fastapi(app)
                code, body = await _asgi_request(
                    api,
                    'POST',
                    '/api/v1/postprocess/remux',
                    json_body={'source_path': active_m4s},
                )
                self.assertEqual(code, 409)
                self.assertIn('正在錄製中', str(body))
            finally:
                app._manual_remux_manager.stop()
                await task._live.deinit()

    async def test_memory_monitor_blocks_idle_when_manual_remux_active_and_stop_cleans_part(self) -> None:
        import threading
        from reactivex import create as rx_create
        from reactivex.disposable import Disposable
        from blrec.memory_monitor import MemoryMonitor
        from blrec.postprocess import ManualRemuxManager
        from blrec.postprocess import manual_remux as manual_remux_mod

        with tempfile.TemporaryDirectory() as tmpdir:
            src_flv = os.path.join(tmpdir, 'sample.flv')
            Path(src_flv).write_bytes(b'FLV\x01\x05\x00\x00\x00\x09')

            started = threading.Event()
            disposed_flag = threading.Event()
            part_holder: List[str] = []

            def _fake_remux_video(in_path: str, out_path: str, *_args: Any, **_kwargs: Any) -> Any:
                def _subscribe(observer: Any, scheduler: Any = None) -> Any:
                    def _run(_sched: Any = None, _state: Any = None) -> None:
                        Path(out_path).write_bytes(b'partial-mp4')
                        part_holder.append(out_path)
                        started.set()
                        disposed_flag.wait(timeout=5.0)

                    if scheduler is not None:
                        scheduler.schedule(_run)
                    else:
                        threading.Thread(target=_run, daemon=True).start()
                    return Disposable(lambda: disposed_flag.set())

                return rx_create(_subscribe)

            mgr = ManualRemuxManager()
            dummy_app = types.SimpleNamespace(_exiting=False, _loading_task=None, _manual_remux_manager=mgr)
            dummy_tm = types.SimpleNamespace(_tasks={})
            monitor = MemoryMonitor(dummy_app, dummy_tm, [])

            orig_remux = manual_remux_mod.remux_video
            manual_remux_mod.remux_video = _fake_remux_video  # type: ignore[assignment]
            try:
                self.assertEqual(monitor.is_all_idle()[0], True)
                mgr.enqueue(src_flv)
                self.assertTrue(started.wait(timeout=3.0))
                self.assertTrue(mgr.has_active_jobs())
                idle, reason = monitor.is_all_idle()
                self.assertFalse(idle)
                self.assertEqual(reason, 'manual remux job is active')

                mgr.stop(timeout=3.0)
                self.assertTrue(disposed_flag.is_set())
                self.assertTrue(part_holder)
                self.assertFalse(os.path.exists(part_holder[0]))
            finally:
                manual_remux_mod.remux_video = orig_remux  # type: ignore[assignment]
                mgr.stop()

    def test_inspector_rejects_disallowed_extensions_and_system_paths(self) -> None:
        from blrec.inspector import launch_mpv_preview, move_files_to_recycle_bin

        with tempfile.TemporaryDirectory() as tmpdir:
            txt_file = Path(tmpdir) / 'notes.txt'
            exe_file = Path(tmpdir) / 'tool.exe'
            txt_file.write_text('hello', encoding='utf-8')
            exe_file.write_bytes(b'MZ')

            for bad in (str(txt_file), str(exe_file), tmpdir):
                with self.assertRaises(ValueError):
                    move_files_to_recycle_bin([bad])
                with self.assertRaises(ValueError):
                    launch_mpv_preview(bad)

            # System paths & drive roots
            sys_targets = [
                r'C:\\',
                r'C:\Windows\System32\cmd.exe',
                r'C:\Windows\fake.mp4',
                r'C:\Program Files\app\video.mp4',
            ]
            for sys_path in sys_targets:
                with self.assertRaises(ValueError):
                    move_files_to_recycle_bin([sys_path])
                with self.assertRaises(ValueError):
                    launch_mpv_preview(sys_path)

    def test_delete_session_removes_danmaku_archive_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = os.path.join(tmpdir, 'history.db')
            store = HistoryStore(db_path)
            try:
                sid = store.start_session(
                    room_id=5001, user_name='主播5001', title='測試', started_at=1700000000.0
                )
                store.flush()

                room_dir = os.path.join(store.danmaku_archive_dir, '5001')
                os.makedirs(room_dir, exist_ok=True)
                target_gz = os.path.join(room_dir, f'session_{sid}_0.xml.gz')
                other_gz = os.path.join(room_dir, f'session_{sid + 999}_0.xml.gz')
                Path(target_gz).write_bytes(b'gz-data')
                Path(other_gz).write_bytes(b'keep-me')

                store.delete_session(sid)
                store.flush()

                self.assertFalse(os.path.exists(target_gz))
                self.assertTrue(os.path.exists(other_gz))
            finally:
                store.close()

    async def test_security_authenticate_evicts_oldest_whitelist_beyond_max(self) -> None:
        from fastapi.exceptions import HTTPException
        from blrec.web import security

        orig_key = security.api_key
        orig_wl = security.whitelist.copy()
        orig_bl = security.blacklist.copy()
        orig_att = security.attempting_clients.copy()
        try:
            security.whitelist.clear()
            security.blacklist.clear()
            security.attempting_clients.clear()

            # Missing api_key raises HTTPException(500), not AssertionError
            security.api_key = ''
            req_ok = types.SimpleNamespace(client=types.SimpleNamespace(host='10.0.0.1'))
            with self.assertRaises(HTTPException) as ctx_500:
                await security.authenticate(req_ok, x_api_key='secret')
            self.assertEqual(ctx_500.exception.status_code, 500)

            security.api_key = 'super-secret-key'
            # Missing client raises HTTPException(403), not AssertionError
            req_no_client = types.SimpleNamespace(client=None)
            with self.assertRaises(HTTPException) as ctx_403:
                await security.authenticate(req_no_client, x_api_key='super-secret-key')
            self.assertEqual(ctx_403.exception.status_code, 403)

            # Authenticate 105 distinct IPs -> evicts oldest without locking out
            for i in range(1, 106):
                ip = f'10.0.0.{i}'
                req = types.SimpleNamespace(client=types.SimpleNamespace(host=ip))
                await security.authenticate(req, x_api_key='super-secret-key')

            self.assertEqual(len(security.whitelist), security.MAX_WHITELIST)
            self.assertNotIn('10.0.0.1', security.whitelist)
            self.assertNotIn('10.0.0.5', security.whitelist)
            self.assertIn('10.0.0.6', security.whitelist)
            self.assertIn('10.0.0.105', security.whitelist)
        finally:
            security.api_key = orig_key
            security.whitelist.clear()
            security.whitelist.update(orig_wl)
            security.blacklist.clear()
            security.blacklist.update(orig_bl)
            security.attempting_clients.clear()
            security.attempting_clients.update(orig_att)

    def test_scan_remuxable_files_recursive_skips_system_dirs(self) -> None:
        from blrec.postprocess import scan_remuxable_files

        with tempfile.TemporaryDirectory() as tmpdir:
            good_dir = os.path.join(tmpdir, 'room_1001')
            os.makedirs(good_dir, exist_ok=True)
            good_file = os.path.join(good_dir, 'valid.m4s')
            Path(good_file).write_bytes(b'ok')

            for skipped_dir in ('$RECYCLE.BIN', 'System Volume Information', '.git', 'node_modules', '__pycache__'):
                dpath = os.path.join(tmpdir, skipped_dir)
                os.makedirs(dpath, exist_ok=True)
                Path(os.path.join(dpath, 'ignored.flv')).write_bytes(b'ignore')

            res = scan_remuxable_files(tmpdir, recursive=True)
            paths = [item['path'] for item in res['items']]
            self.assertEqual(paths, [os.path.abspath(good_file)])

    async def test_skip_current_live_removes_postprocess_queue_store_entries(self) -> None:
        rt = _import_runtime_classes()
        Application = rt['Application']
        PostprocessQueueStore = rt['PostprocessQueueStore']
        TaskSettings = rt['TaskSettings']

        with tempfile.TemporaryDirectory() as tmpdir:
            settings, _, global_out = _make_settings_in_tmpdir(tmpdir, remux_to_mp4=True)
            settings.tasks = [TaskSettings(room_id=6001)]
            settings.dump()
            app = Application(settings)
            pp_store = PostprocessQueueStore(os.path.join(tmpdir, 'pp_queue.json'))
            app._postprocess_queue_store = pp_store
            app._task_manager.postprocess_queue_store = pp_store
            task = await _attach_offline_ready_task(
                app, 6001, live_status=LiveStatus.LIVE, live_start_time=1700005000
            )
            try:
                m4s_path = os.path.join(global_out, 'skip_me.m4s')
                Path(m4s_path).write_bytes(b'data')
                pp_store.enqueue(6001, m4s_path)
                pp_store.mark_failed(m4s_path, 'earlier failure')
                self.assertIsNotNone(pp_store.get_item(m4s_path))

                task._recorder._recording = True
                task._recorder._stream_recorder._impl._files.append(m4s_path)

                async def _noop_stop() -> None:
                    return None

                task._recorder._stream_recorder.stop = _noop_stop  # type: ignore[method-assign]
                await app.skip_current_live(6001, delete_files=True)
                self.assertIsNone(pp_store.get_item(m4s_path))
                self.assertFalse(os.path.exists(m4s_path))
            finally:
                app._manual_remux_manager.stop()
                await task._live.deinit()


if __name__ == '__main__':
    unittest.main()
