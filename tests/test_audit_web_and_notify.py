import asyncio
import configparser
import http.client
import json
import os
import ssl
import sys
import threading
import types
import unittest
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import patch

import aiohttp
from aiohttp import web
from fastapi import Depends, FastAPI

_REPO_ROOT = Path(__file__).resolve().parent.parent
_SRC_DIR = str(_REPO_ROOT / 'src')
if _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from blrec.bili.models import LiveStatus, RoomInfo, UserInfo
from blrec.event import EventCenter, LiveBeganEvent, LiveBeganEventData
from blrec.exception import ExceptionCenter
from blrec.notification import notifiers, providers
from blrec.update import helpers as update_helpers
from blrec.web import security
from blrec.web.middlewares.base_herf import BaseHrefMiddleware
from blrec.web.routers import history as history_router
from blrec.web.routers import websockets as ws_router
from blrec.webhook.models import WebHook
from blrec.webhook.webhook_emitter import WebHookEmitter


async def _call_http_asgi(
    asgi_app: Any,
    method: str,
    path: str,
    *,
    query_string: bytes = b'',
    headers: Optional[List[Tuple[bytes, bytes]]] = None,
    root_path: str = '',
    client: Tuple[str, int] = ('127.0.0.1', 12345),
) -> Tuple[int, Dict[str, str], bytes]:
    scope = {
        'type': 'http',
        'asgi': {'version': '3.0'},
        'http_version': '1.1',
        'method': method,
        'scheme': 'http',
        'path': path,
        'raw_path': path.encode('ascii'),
        'root_path': root_path,
        'query_string': query_string,
        'headers': headers or [],
        'client': client,
        'server': ('127.0.0.1', 2233),
    }
    sent: List[Dict[str, Any]] = []
    request_sent = False

    async def receive() -> Dict[str, Any]:
        nonlocal request_sent
        if not request_sent:
            request_sent = True
            return {'type': 'http.request', 'body': b'', 'more_body': False}
        return {'type': 'http.disconnect'}

    async def send(message: Dict[str, Any]) -> None:
        sent.append(message)

    await asgi_app(scope, receive, send)
    start = next(m for m in sent if m['type'] == 'http.response.start')
    resp_headers = {
        k.decode('latin-1').lower(): v.decode('latin-1')
        for k, v in start.get('headers', [])
    }
    body = b''.join(
        m.get('body', b'') for m in sent if m['type'] == 'http.response.body'
    )
    return int(start['status']), resp_headers, body


def _make_ws_scope(
    path: str,
    *,
    query_string: bytes = b'',
    headers: Optional[List[Tuple[bytes, bytes]]] = None,
    client: Tuple[str, int] = ('127.0.0.1', 12345),
) -> Dict[str, Any]:
    return {
        'type': 'websocket',
        'asgi': {'version': '3.0'},
        'http_version': '1.1',
        'scheme': 'ws',
        'path': path,
        'raw_path': path.encode('ascii'),
        'root_path': '',
        'query_string': query_string,
        'headers': headers or [],
        'client': client,
        'server': ('127.0.0.1', 2233),
    }


def _make_live_began_event(uname: str = '測試主播') -> LiveBeganEvent:
    user_info = UserInfo(name=uname, gender='保密', face='', uid=10001)
    room_info = RoomInfo(
        uid=10001,
        room_id=20002,
        short_room_id=0,
        area_id=1,
        area_name='網遊',
        parent_area_id=2,
        parent_area_name='遊戲',
        live_status=LiveStatus.LIVE,
        live_start_time=1700000000,
        online=1234,
        title='測試開播標題',
        cover='',
        tags='',
        description='',
    )
    return LiveBeganEvent.from_data(LiveBeganEventData(user_info=user_info, room_info=room_info))


class TestWebSecurityAndWebSocket(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._orig_key = security.api_key
        self._orig_wl = security.whitelist.copy()
        self._orig_bl = security.blacklist.copy()
        self._orig_att = security.attempting_clients.copy()
        security.whitelist.clear()
        security.blacklist.clear()
        security.attempting_clients.clear()

    def tearDown(self) -> None:
        security.api_key = self._orig_key
        security.whitelist.clear()
        security.whitelist.update(self._orig_wl)
        security.blacklist.clear()
        security.blacklist.update(self._orig_bl)
        security.attempting_clients.clear()
        security.attempting_clients.update(self._orig_att)

    def _build_app(self) -> FastAPI:
        app = FastAPI(dependencies=[Depends(security.authenticate)])

        @app.get('/api/v1/ping')
        async def ping() -> Dict[str, bool]:
            return {'ok': True}

        app.include_router(ws_router.router)
        return app

    async def test_http_and_websocket_auth_with_api_key(self) -> None:
        security.api_key = 'test-audit-key-2026'
        app = self._build_app()

        # HTTP without key -> 401
        status_code, _, _ = await _call_http_asgi(app, 'GET', '/api/v1/ping')
        self.assertEqual(status_code, 401)

        # HTTP with valid X-API-KEY -> 200
        status_code, _, body = await _call_http_asgi(
            app,
            'GET',
            '/api/v1/ping',
            headers=[(b'x-api-key', b'test-audit-key-2026')],
            client=('10.1.0.1', 5000),
        )
        self.assertEqual(status_code, 200)
        self.assertEqual(json.loads(body.decode('utf-8')), {'ok': True})
        self.assertIn('10.1.0.1', security.whitelist)

        # WebSocket without key -> closed with 1008 and no events sent
        sent_no_key: List[Dict[str, Any]] = []
        queue_no_key: asyncio.Queue[Dict[str, Any]] = asyncio.Queue()
        await queue_no_key.put({'type': 'websocket.connect'})

        await app(
            _make_ws_scope('/ws/v1/events', client=('10.1.0.2', 5001)),
            queue_no_key.get,
            lambda msg: asyncio.sleep(0, result=sent_no_key.append(msg)),
        )
        closes = [m for m in sent_no_key if m['type'] == 'websocket.close']
        self.assertEqual(len(closes), 1)
        self.assertEqual(closes[0]['code'], 1008)
        self.assertEqual(closes[0]['reason'], 'No api key')
        self.assertFalse(any(m['type'] == 'websocket.send' for m in sent_no_key))

        # WebSocket with valid ?api_key= -> streams real EventCenter events
        sent_ok: List[Dict[str, Any]] = []
        accepted = asyncio.Event()
        got_event = asyncio.Event()
        queue_ok: asyncio.Queue[Dict[str, Any]] = asyncio.Queue()
        await queue_ok.put({'type': 'websocket.connect'})

        async def send_ok(msg: Dict[str, Any]) -> None:
            sent_ok.append(msg)
            if msg['type'] == 'websocket.accept':
                accepted.set()
            elif msg['type'] == 'websocket.send':
                got_event.set()

        ws_task = asyncio.create_task(
            app(
                _make_ws_scope(
                    '/ws/v1/events',
                    query_string=b'api_key=test-audit-key-2026',
                    client=('10.1.0.3', 5002),
                ),
                queue_ok.get,
                send_ok,
            )
        )
        await asyncio.wait_for(accepted.wait(), timeout=2.0)
        EventCenter.get_instance().submit(_make_live_began_event('驗證主播'))
        await asyncio.wait_for(got_event.wait(), timeout=2.0)
        await ws_router.close_all_websockets(code=1000, reason='done')
        await asyncio.wait_for(ws_task, timeout=2.0)

        self.assertIn('10.1.0.3', security.whitelist)
        self.assertNotIn('10.1.0.3', security.blacklist)
        text_msgs = [m['text'] for m in sent_ok if m['type'] == 'websocket.send']
        self.assertTrue(any('驗證主播' in txt for txt in text_msgs))

    async def test_websocket_wrong_key_triggers_1008_and_blacklist(self) -> None:
        security.api_key = 'test-audit-key-2026'
        app = self._build_app()
        attacker_ip = '10.2.0.99'

        for attempt in range(1, security.MAX_ATTEMPTS + 2):
            sent: List[Dict[str, Any]] = []
            q: asyncio.Queue[Dict[str, Any]] = asyncio.Queue()
            await q.put({'type': 'websocket.connect'})
            await app(
                _make_ws_scope(
                    '/ws/v1/exceptions',
                    query_string=b'api_key=wrong-key',
                    client=(attacker_ip, 6000 + attempt),
                ),
                q.get,
                lambda msg, bucket=sent: asyncio.sleep(0, result=bucket.append(msg)),
            )
            closes = [m for m in sent if m['type'] == 'websocket.close']
            self.assertEqual(len(closes), 1)
            self.assertEqual(closes[0]['code'], 1008)
            if attempt <= security.MAX_ATTEMPTS:
                self.assertEqual(closes[0]['reason'], 'API key is invalid')
            else:
                self.assertEqual(closes[0]['reason'], 'Max api key attempts exceeded')

        self.assertIn(attacker_ip, security.blacklist)
        # Blacklisted IP is also rejected on HTTP with 403
        status_code, _, _ = await _call_http_asgi(
            app,
            'GET',
            '/api/v1/ping',
            headers=[(b'x-api-key', b'test-audit-key-2026')],
            client=(attacker_ip, 7000),
        )
        self.assertEqual(status_code, 403)

    async def test_websocket_header_auth_and_unauthenticated_mode(self) -> None:
        # 1) Header auth on /ws/v1/exceptions when api_key is enabled
        security.api_key = 'test-audit-key-2026'
        app = self._build_app()
        sent_exc: List[Dict[str, Any]] = []
        accepted = asyncio.Event()
        got_exc = asyncio.Event()
        q: asyncio.Queue[Dict[str, Any]] = asyncio.Queue()
        await q.put({'type': 'websocket.connect'})

        async def send_exc(msg: Dict[str, Any]) -> None:
            sent_exc.append(msg)
            if msg['type'] == 'websocket.accept':
                accepted.set()
            elif msg['type'] == 'websocket.send':
                got_exc.set()

        ws_task = asyncio.create_task(
            app(
                _make_ws_scope(
                    '/ws/v1/exceptions',
                    headers=[(b'x-api-key', b'test-audit-key-2026')],
                    client=('10.3.0.1', 7100),
                ),
                q.get,
                send_exc,
            )
        )
        await asyncio.wait_for(accepted.wait(), timeout=2.0)
        ExceptionCenter.get_instance().submit(RuntimeError('ws-header-ok'))
        await asyncio.wait_for(got_exc.wait(), timeout=2.0)
        await ws_router.close_all_websockets(code=1000, reason='done')
        await asyncio.wait_for(ws_task, timeout=2.0)
        self.assertTrue(
            any('ws-header-ok' in m.get('text', '') for m in sent_exc if m['type'] == 'websocket.send')
        )

        # 2) When api_key is disabled (''), WebSocket connects without key
        security.api_key = ''
        app_open = FastAPI()
        app_open.include_router(ws_router.router)
        accepted_open = asyncio.Event()
        q_open: asyncio.Queue[Dict[str, Any]] = asyncio.Queue()
        await q_open.put({'type': 'websocket.connect'})

        async def send_open(msg: Dict[str, Any]) -> None:
            if msg['type'] == 'websocket.accept':
                accepted_open.set()

        ws_open = asyncio.create_task(
            app_open(_make_ws_scope('/ws/v1/events', client=('10.3.0.2', 7101)), q_open.get, send_open)
        )
        await asyncio.wait_for(accepted_open.wait(), timeout=2.0)
        await ws_router.close_all_websockets(code=1000, reason='done')
        await asyncio.wait_for(ws_open, timeout=2.0)


class TestHistoryRouterAsyncOffload(unittest.IsolatedAsyncioTestCase):
    async def test_history_routes_run_off_event_loop_thread(self) -> None:
        loop_tid = threading.get_ident()
        observed_tids: Dict[str, int] = {}

        class FakeApp:
            def get_history_sessions(self, **kwargs: Any) -> Dict[str, Any]:
                observed_tids['sessions'] = threading.get_ident()
                return {'items': [], 'total': 0, 'filters': kwargs}

            def get_history_session_detail(self, session_id: int, *, max_points: int) -> Dict[str, Any]:
                observed_tids['detail'] = threading.get_ident()
                return {'session_id': session_id, 'max_points': max_points}

            def get_history_metrics(self, **kwargs: Any) -> Dict[str, Any]:
                observed_tids['metrics'] = threading.get_ident()
                return {'points': [], 'params': kwargs}

        orig_app = history_router.app
        history_router.app = FakeApp()  # type: ignore[assignment]
        try:
            app = FastAPI()
            app.include_router(history_router.router)

            st1, _, b1 = await _call_http_asgi(
                app, 'GET', '/api/v1/history/sessions', query_string=b'room_id=100&limit=10'
            )
            st2, _, b2 = await _call_http_asgi(
                app, 'GET', '/api/v1/history/sessions/42', query_string=b'max_points=100'
            )
            st3, _, b3 = await _call_http_asgi(
                app, 'GET', '/api/v1/history/metrics', query_string=b'room_id=100&hours=12'
            )

            self.assertEqual(st1, 200)
            self.assertEqual(json.loads(b1.decode('utf-8'))['filters']['room_id'], 100)
            self.assertEqual(st2, 200)
            self.assertEqual(json.loads(b2.decode('utf-8'))['session_id'], 42)
            self.assertEqual(st3, 200)
            self.assertEqual(json.loads(b3.decode('utf-8'))['params']['hours'], 12.0)

            for name in ('sessions', 'detail', 'metrics'):
                self.assertIn(name, observed_tids)
                self.assertNotEqual(
                    observed_tids[name],
                    loop_tid,
                    f'{name} must execute in background worker thread via asyncio.to_thread',
                )
        finally:
            history_router.app = orig_app


class TestNotificationAndWebhookFixes(unittest.IsolatedAsyncioTestCase):
    async def test_telegram_error_response_pushplus_https_and_webhook_post(self) -> None:
        received_webhooks: List[Tuple[str, Dict[str, Any]]] = []

        async def handle_tg_err(request: web.Request) -> web.Response:
            return web.json_response(
                {'ok': False, 'error_code': 400, 'description': 'Bad Request: chat not found'}
            )

        async def handle_webhook(request: web.Request) -> web.Response:
            payload = await request.json()
            received_webhooks.append((request.headers.get('User-Agent', ''), payload))
            return web.json_response({'received': True})

        web_app = web.Application()
        web_app.router.add_post('/bottok123/sendMessage', handle_tg_err)
        web_app.router.add_post('/hook', handle_webhook)

        runner = web.AppRunner(web_app)
        await runner.setup()
        site = web.TCPSite(runner, '127.0.0.1', 0)
        await site.start()
        try:
            port = site._server.sockets[0].getsockname()[1]  # type: ignore[union-attr]
            base_url = f'http://127.0.0.1:{port}'

            # Telegram failure response must raise HTTPException with error_code/description, not KeyError
            tg = providers.Telegram.get_instance()
            orig_tg = (tg.token, tg.chatid, tg.server)
            try:
                tg.token = 'tok123'
                tg.chatid = '99999'
                tg.server = base_url
                with self.assertRaises(http.client.HTTPException) as ctx:
                    await tg.send_message('title', 'body', 'text')
                self.assertEqual(ctx.exception.args, (400, 'Bad Request: chat not found'))
            finally:
                tg.token, tg.chatid, tg.server = orig_tg

            # Pushplus must use HTTPS
            self.assertTrue(providers.Pushplus.url.startswith('https://'))
            self.assertEqual(providers.Pushplus.url, 'https://www.pushplus.plus/send')

            # Explicit HTTP/SMTP timeouts configured
            self.assertEqual(providers._HTTP_TIMEOUT.total, 15)
            self.assertEqual(providers._SMTP_TIMEOUT, 15.0)

            # WebHookEmitter must not share mutable default list across instances
            emitter1 = WebHookEmitter()
            emitter2 = WebHookEmitter()
            self.assertIsNot(emitter1.webhooks, emitter2.webhooks)
            emitter1.webhooks.append(
                WebHook(url=f'{base_url}/hook', event_types=(), receive_exception=False)
            )
            self.assertEqual(emitter2.webhooks, [])

            # WebHookEmitter._post works against local HTTP server with User-Agent
            await emitter1._post(f'{base_url}/hook', {'type': 'TestEvent', 'ok': True})
            self.assertEqual(len(received_webhooks), 1)
            self.assertTrue(received_webhooks[0][0].startswith('blrec/'))
            self.assertEqual(received_webhooks[0][1], {'type': 'TestEvent', 'ok': True})
        finally:
            await runner.cleanup()

    def test_email_smtp_passes_explicit_timeout(self) -> None:
        calls: List[Tuple[str, Any, Any, Any]] = []

        class FakeSMTP:
            def __init__(self, host: str, port: int, timeout: Any = None) -> None:
                calls.append(('SMTP', host, port, timeout))

            def __enter__(self) -> 'FakeSMTP':
                return self

            def __exit__(self, *args: Any) -> None:
                return None

            def starttls(self, context: Any = None) -> None:
                return None

            def login(self, user: str, pwd: str) -> None:
                return None

            def send_message(self, msg: Any, from_addr: str, to_addr: str) -> None:
                return None

        def fake_smtp_ssl(host: str, port: int, timeout: Any = None) -> Any:
            calls.append(('SMTP_SSL', host, port, timeout))
            raise ssl.SSLError('force starttls fallback')

        svc = providers.EmailService.get_instance()
        orig = (svc.src_addr, svc.dst_addr, svc.auth_code, svc.smtp_host, svc.smtp_port)
        try:
            svc.src_addr = 'a@example.com'
            svc.dst_addr = 'b@example.com'
            svc.auth_code = 'code'
            svc.smtp_host = 'smtp.example.com'
            svc.smtp_port = 465
            with patch.object(providers.smtplib, 'SMTP_SSL', side_effect=fake_smtp_ssl), patch.object(
                providers.smtplib, 'SMTP', FakeSMTP
            ):
                svc._send_email('sub', 'body', 'plain')
            self.assertEqual(
                calls,
                [
                    ('SMTP_SSL', 'smtp.example.com', 465, 15.0),
                    ('SMTP', 'smtp.example.com', 465, 15.0),
                ],
            )
        finally:
            svc.src_addr, svc.dst_addr, svc.auth_code, svc.smtp_host, svc.smtp_port = orig

    def test_notifier_templates_load_without_pkg_resources_and_hide_env_secrets(self) -> None:
        notifier = notifiers.EmailNotifier()
        # All built-in templates across kinds and formats load cleanly via pathlib
        for kind in ('began', 'ended', 'space', 'error'):
            for msg_type in ('text', 'markdown', 'html'):
                content = notifier._get_message_content(kind, msg_type)  # type: ignore[arg-type]
                self.assertTrue(len(content.strip()) > 0, f'empty template for {kind}/{msg_type}')

        # Verify pkg_resources is completely removed from notifiers.py
        notifiers_src = Path(notifiers.__file__).read_text(encoding='utf-8')
        self.assertNotIn('pkg_resources', notifiers_src)

        # Verify os.environ secrets are NOT leaked into Liquid templates
        notifier.began_message_title = '{{ event.data.user_info.name }}|{{ env.BLREC_AUDIT_SECRET }}'
        notifier.began_message_content = 'secret={{ env.BLREC_AUDIT_SECRET }};room={{ event.data.room_info.room_id }}'
        event = _make_live_began_event('隱私測試主播')
        with patch.dict(os.environ, {'BLREC_AUDIT_SECRET': 'TOP_SECRET_COOKIE_999'}):
            title, content = notifier._make_began_message(event)
        self.assertNotIn('TOP_SECRET_COOKIE_999', title)
        self.assertNotIn('TOP_SECRET_COOKIE_999', content)
        self.assertIn('隱私測試主播', title)
        self.assertIn('20002', content)


class TestBaseHrefAndCleanup(unittest.IsolatedAsyncioTestCase):
    async def test_base_href_middleware_handles_304_empty_and_200(self) -> None:
        async def app_304(scope: Any, receive: Any, send: Any) -> None:
            await send({'type': 'http.response.start', 'status': 304, 'headers': [(b'etag', b'"abc"')]})
            await send({'type': 'http.response.body', 'body': b'', 'more_body': False})

        async def app_200_empty(scope: Any, receive: Any, send: Any) -> None:
            await send({'type': 'http.response.start', 'status': 200, 'headers': []})
            await send({'type': 'http.response.body', 'body': b'', 'more_body': False})

        async def app_200_html(scope: Any, receive: Any, send: Any) -> None:
            html = b'<!doctype html><html><head><base href="/"></head><body>ok</body></html>'
            await send(
                {
                    'type': 'http.response.start',
                    'status': 200,
                    'headers': [(b'content-type', b'text/html'), (b'content-length', str(len(html)).encode())],
                }
            )
            await send({'type': 'http.response.body', 'body': html, 'more_body': False})

        async def app_200_compressed(scope: Any, receive: Any, send: Any) -> None:
            await send(
                {
                    'type': 'http.response.start',
                    'status': 200,
                    'headers': [(b'content-encoding', b'br')],
                }
            )
            await send({'type': 'http.response.body', 'body': b'raw-br', 'more_body': False})

        # 304 Not Modified must not crash with AssertionError / 500
        st, hdrs, body = await _call_http_asgi(
            BaseHrefMiddleware(app_304), 'GET', '/', root_path='/blrec'
        )
        self.assertEqual(st, 304)
        self.assertEqual(body, b'')
        self.assertEqual(hdrs.get('etag'), '"abc"')

        # 200 with empty body must pass through safely
        st, _, body = await _call_http_asgi(
            BaseHrefMiddleware(app_200_empty), 'GET', '/', root_path='/blrec'
        )
        self.assertEqual(st, 200)
        self.assertEqual(body, b'')

        # 200 with HTML rewrites base href and updates Content-Length
        st, hdrs, body = await _call_http_asgi(
            BaseHrefMiddleware(app_200_html), 'GET', '/', root_path='/blrec'
        )
        self.assertEqual(st, 200)
        self.assertIn(b'<base href="/blrec">', body)
        self.assertEqual(hdrs.get('content-length'), str(len(body)))

        # Compressed response passes through safely
        st, hdrs, body = await _call_http_asgi(
            BaseHrefMiddleware(app_200_compressed), 'GET', '/', root_path='/blrec'
        )
        self.assertEqual(st, 200)
        self.assertEqual(hdrs.get('content-encoding'), 'br')
        self.assertEqual(body, b'raw-br')

    def test_packaging_and_dead_update_code_cleaned(self) -> None:
        cfg = configparser.ConfigParser()
        cfg.read(_REPO_ROOT / 'setup.cfg', encoding='utf-8')
        install_requires = cfg.get('options', 'install_requires')
        self.assertNotIn('ordered-set', install_requires)

        self.assertFalse((_REPO_ROOT / 'src' / 'blrec' / 'update' / 'api.py').exists())
        self.assertTrue(callable(update_helpers.get_github_latest_version_string))
        self.assertTrue(callable(update_helpers.get_latest_version_string))


if __name__ == '__main__':
    unittest.main(verbosity=2)
