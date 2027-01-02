import asyncio
import json
import os
import random
import struct
import time
import zlib
from contextlib import suppress
from enum import Enum, IntEnum
from typing import Any, Callable, Dict, Final, List, Optional, Set, Tuple, Union, cast

import aiohttp
import brotli
from aiohttp import ClientSession
from loguru import logger
from tenacity import retry, retry_if_exception_type, wait_exponential

from blrec.logging.context import async_task_with_logger_context

from ..event.event_emitter import EventEmitter, EventListener
from ..exception import exception_callback
from ..utils.mixins import AsyncStoppableMixin
from ..utils.string import extract_buvid_from_cookie, extract_uid_from_cookie
from .api import AppApi, WebApi
from .exceptions import ApiRequestError, DanmakuClientAuthError
from .typing import ApiPlatform, Danmaku

__all__ = 'DanmakuClient', 'DanmakuListener', 'Danmaku', 'DanmakuCommand'

_CONNECT_RATE_LOCK: Optional[asyncio.Lock] = None
_CONNECT_RATE_LOOP: Optional[asyncio.AbstractEventLoop] = None
_LAST_CONNECT_TIME: float = 0.0
_DEFAULT_DANMAKU_CONNECT_INTERVAL: Final[float] = 1.0
_CONNECT_JITTER_MAX: Final[float] = 0.3

_PRIORITY_CONNECT_RATE_LOCK: Optional[asyncio.Lock] = None
_PRIORITY_CONNECT_RATE_LOOP: Optional[asyncio.AbstractEventLoop] = None
_LAST_PRIORITY_CONNECT_TIME: float = 0.0
_PRIORITY_CONNECT_INTERVAL: Final[float] = 0.4
_PRIORITY_CONNECT_JITTER_MAX: Final[float] = 0.15

_HOST_COOLDOWN_UNTIL: Dict[str, float] = {}
_HOST_COOLDOWN_SEC: Final[float] = 60.0


def _mark_host_cooldown(host: str) -> None:
    key = host.strip().lower()
    if not key:
        return
    now = time.monotonic()
    for h in [k for k, until in _HOST_COOLDOWN_UNTIL.items() if until <= now]:
        _HOST_COOLDOWN_UNTIL.pop(h, None)
    _HOST_COOLDOWN_UNTIL[key] = now + _HOST_COOLDOWN_SEC


def _clear_host_cooldowns() -> None:
    _HOST_COOLDOWN_UNTIL.clear()


def _prioritize_host_list(hosts: Any) -> List[Dict[str, Any]]:
    if not isinstance(hosts, list):
        return []
    seen: Set[Tuple[str, int]] = set()
    deduped: List[Tuple[str, Dict[str, Any]]] = []
    for h in hosts:
        if not isinstance(h, dict):
            continue
        host_lower = str(h.get('host') or '').strip().lower()
        if not host_lower:
            continue
        raw_port = h.get('wss_port')
        try:
            wss_port = int(raw_port) if raw_port else 443
        except (TypeError, ValueError):
            wss_port = 443
        key = (host_lower, wss_port)
        if key in seen:
            continue
        seen.add(key)
        deduped.append((host_lower, h))

    now = time.monotonic()
    healthy: List[Dict[str, Any]] = []
    cooled: List[Dict[str, Any]] = []
    for host_lower, h in deduped:
        until = _HOST_COOLDOWN_UNTIL.get(host_lower, 0.0)
        if until > now:
            cooled.append(h)
        else:
            if until > 0.0:
                _HOST_COOLDOWN_UNTIL.pop(host_lower, None)
            healthy.append(h)
    return healthy + cooled


def _get_danmaku_connect_interval() -> float:
    raw = os.environ.get('BLREC_DANMAKU_CONNECT_INTERVAL')
    if raw is None or not raw.strip():
        return _DEFAULT_DANMAKU_CONNECT_INTERVAL
    try:
        return float(raw)
    except ValueError:
        logger.warning(
            f'Invalid BLREC_DANMAKU_CONNECT_INTERVAL={raw!r}, using default {_DEFAULT_DANMAKU_CONNECT_INTERVAL}'
        )
        return _DEFAULT_DANMAKU_CONNECT_INTERVAL


async def _throttle_channel(
    attr_prefix: str, interval: float, jitter_max: float
) -> None:
    loop = asyncio.get_running_loop()
    lock_name = f'_{attr_prefix}_RATE_LOCK'
    loop_name = f'_{attr_prefix}_RATE_LOOP'
    time_name = f'_LAST_{attr_prefix}_TIME'
    g = globals()
    if g[lock_name] is None or loop is not g[loop_name]:
        g[lock_name] = asyncio.Lock()
        g[loop_name] = loop
    async with g[lock_name]:
        now = time.monotonic()
        last_time = g[time_name]
        if last_time > 0.0:
            wait_sec = (last_time + interval + random.uniform(0.0, jitter_max)) - now
            if wait_sec > 0.0:
                await asyncio.sleep(wait_sec)
        g[time_name] = time.monotonic()


async def _throttle_connect(*, priority: bool = False) -> None:
    interval = _get_danmaku_connect_interval()
    if interval <= 0:
        return
    if priority:
        await _throttle_channel(
            'PRIORITY_CONNECT',
            min(interval, _PRIORITY_CONNECT_INTERVAL),
            _PRIORITY_CONNECT_JITTER_MAX,
        )
    else:
        await _throttle_channel('CONNECT', interval, _CONNECT_JITTER_MAX)


class DanmakuListener(EventListener):
    async def on_client_connected(self) -> None: ...
    async def on_client_disconnected(self) -> None: ...
    async def on_client_reconnected(self) -> None: ...
    async def on_client_host_switched(self, host: str) -> None: ...
    async def on_danmaku_received(self, danmu: Danmaku) -> None: ...
    async def on_error_occurred(self, error: Exception) -> None: ...


class DanmakuClient(EventEmitter[DanmakuListener], AsyncStoppableMixin):
    _HEARTBEAT_INTERVAL: Final[int] = 30
    _RISK_CONTROL_COOLDOWN_SEC: Final[float] = 300.0
    _CONNECT_TIMEOUT_SEC: Final[float] = 5.0
    _FALLBACK_HOST: Final[str] = 'broadcastlv.chat.bilibili.com'
    _FALLBACK_RECOVERY_DELAYS_SEC: Final[Tuple[float, ...]] = (900.0, 1800.0, 3600.0)
    _PRIORITY_FALLBACK_RECOVERY_DELAYS_SEC: Final[Tuple[float, ...]] = (180.0, 600.0, 1800.0)
    _FALLBACK_RECOVERY_JITTER_SEC: Final[float] = 60.0
    _FALLBACK_PROBE_TIMEOUT_SEC: Final[float] = 5.0

    def __init__(
        self,
        session: ClientSession,
        appapi: AppApi,
        webapi: WebApi,
        room_id: int,
        *,
        max_retries: int = 60,
        headers: Optional[Dict[str, str]] = None,
        pinned_host: Optional[str] = None,
        token_provider: Optional[Callable[[], str]] = None,
        silent_errors: bool = False,
        priority: bool = False,
    ) -> None:
        super().__init__()
        self._logger_context = {'room_id': room_id}
        self._logger = logger.bind(**self._logger_context)
        self.session = session
        self.appapi = appapi
        self.webapi = webapi
        self._uid = 0
        self._buvid = ''
        self._room_id = room_id
        self.headers = headers or {}
        self._api_platform: ApiPlatform = 'web'
        self._danmu_info: Dict[str, Any] = COMMON_DANMU_INFO
        self._host_index: int = 0
        self._retry_delay: int = 0
        self._retry_count: int = 0
        self._connected_at: float = 0.0
        self._MAX_RETRIES: Final[int] = max_retries
        self._reconnect_lock: asyncio.Lock = asyncio.Lock()
        self._stop_event: asyncio.Event = asyncio.Event()
        self._risk_control_until: float = 0.0
        self._ws: Optional[aiohttp.ClientWebSocketResponse] = None
        self._heartbeat_task: Optional[asyncio.Task[Any]] = None
        self._message_loop_task: Optional[asyncio.Task[Any]] = None
        self._pinned_host: Optional[str] = pinned_host.strip().lower() if pinned_host else None
        self._token_provider: Optional[Callable[[], str]] = token_provider
        self._silent_errors: bool = silent_errors
        self._priority: bool = priority
        self._connected_host: Optional[str] = None
        self._fallback_recovery_task: Optional[asyncio.Task[Any]] = None
        self._fallback_recovery_attempt: int = 0
        self._failed_auth_token: Optional[str] = None

        self._protover: int = WS.BODY_PROTOCOL_VERSION_BROTLI
        if ver := os.environ.get('BLREC_DANMAKU_PROTOCOL_VERSION'):
            valid = {
                str(WS.BODY_PROTOCOL_VERSION_NORMAL),
                str(WS.BODY_PROTOCOL_VERSION_DEFLATE),
                str(WS.BODY_PROTOCOL_VERSION_BROTLI),
            }
            if ver in valid:
                self._protover = int(ver)
            else:
                self._logger.warning(f'Invalid value of BLREC_DANMAKU_PROTOCOL_VERSION: {ver}')
        self._logger.debug(f'protover: {self._protover}')

    @property
    def is_connected(self) -> bool:
        return self._ws is not None and not self._ws.closed

    @property
    def connected_host(self) -> Optional[str]:
        return self._connected_host

    @property
    def danmu_token(self) -> str:
        return str(self._danmu_info.get('token') or '')

    def set_priority(self, active: bool) -> None:
        new_priority = bool(active)
        was_priority = self._priority
        self._priority = new_priority
        if (
            not was_priority
            and new_priority
            and not self.stopped
            and not self._pinned_host
            and self._connected_host == self._FALLBACK_HOST
        ):
            self._fallback_recovery_attempt = 0
            task = self._fallback_recovery_task
            if task is not None and not task.done():
                task.cancel()
                self._fallback_recovery_task = None
            with suppress(RuntimeError):
                asyncio.get_running_loop()
                self._schedule_fallback_recovery()

    @property
    def headers(self) -> Dict[str, str]:
        return self._headers

    @headers.setter
    def headers(self, value: Dict[str, str]) -> None:
        self._headers = {**value, 'Connection': 'Upgrade'}
        cookie = self._headers.get('Cookie', '')
        self._uid = extract_uid_from_cookie(cookie) or 0
        self._buvid = extract_buvid_from_cookie(cookie) or ''

    async def _do_start(self) -> None:
        self._stop_event.clear()
        self._risk_control_until = 0.0
        self._failed_auth_token = None
        if self._pinned_host:
            if not await self._connect_pinned():
                self._retry_count = 1
        else:
            await self._update_danmu_info(allow_cooldown=False)
            if self._risk_control_until <= time.monotonic():
                await self._connect(allow_cooldown=False)
        self._message_loop_task = asyncio.create_task(self._message_loop())
        self._message_loop_task.add_done_callback(exception_callback)
        self._logger.debug('Created message loop')
        self._logger.debug('Started danmaku client')

    async def _do_stop(self) -> None:
        self._stop_event.set()
        await self._cancel_task('_fallback_recovery_task')
        await self._cancel_task('_message_loop_task')
        self._logger.debug('Terminated message loop')
        await self._disconnect()
        self._logger.debug('Stopped danmaku client')

    @async_task_with_logger_context
    async def restart(self) -> None:
        self._logger.debug('Restarting danmaku client...')
        await self.stop()
        await self.start()
        self._logger.debug('Restarted danmaku client')

    async def reconnect(self) -> None:
        async with self._reconnect_lock:
            if self.stopped:
                return
            self._logger.debug('Reconnecting...')
            failed_host = self._connected_host
            await self._disconnect()
            if self._pinned_host:
                if await self._connect_pinned():
                    await self._emit('client_reconnected')
                return
            if failed_host:
                _mark_host_cooldown(failed_host)
                hosts = self._danmu_info.get('host_list')
                if isinstance(hosts, list) and len(hosts) > 1:
                    prioritized = _prioritize_host_list(hosts)
                    if prioritized:
                        self._danmu_info = {**self._danmu_info, 'host_list': prioritized}
                        self._host_index = 0
            await self._connect()
            await self._emit('client_reconnected')

    def _refresh_pinned_danmu_info(self) -> None:
        token = ''
        if self._token_provider is not None:
            with suppress(Exception):
                token = str(self._token_provider() or '')
        self._danmu_info = {
            'token': token,
            'host_list': [
                {'host': self._pinned_host, 'port': 2243, 'wss_port': 443, 'ws_port': 2244}
            ],
        }
        self._host_index = 0

    async def _connect_once(self, *, allow_cooldown: bool = True) -> None:
        self._logger.debug('Connecting to server...')
        await _throttle_connect(priority=self._priority)
        if self.stopped:
            return
        host_info = self._danmu_info['host_list'][self._host_index]
        host = str(host_info['host']).lower()
        try:
            await self._connect_websocket()
            await self._send_auth()
            await self._handle_auth_reply(await self._recieve_auth_reply())
        except Exception:
            await self._close_websocket()
            self._connected_host = None
            if self.stopped:
                return
            if not self._pinned_host:
                _mark_host_cooldown(host)
                self._host_index += 1
                if self._host_index >= len(self._danmu_info['host_list']):
                    self._host_index = 0
                    await self._update_danmu_info(allow_cooldown=allow_cooldown)
            raise
        else:
            self._connected_at = time.monotonic()
            self._connected_host = host
            if host != self._FALLBACK_HOST:
                self._fallback_recovery_attempt = 0
            self._logger.debug('Connected to server')
            await self._emit('client_connected')
            if not self._pinned_host and self._connected_host == self._FALLBACK_HOST:
                self._schedule_fallback_recovery()

    @retry(
        wait=wait_exponential(multiplier=0.1, max=10),
        retry=retry_if_exception_type((asyncio.TimeoutError, aiohttp.ClientError, ConnectionError)),
    )
    async def _connect(self, *, allow_cooldown: bool = True) -> None:
        if self.stopped:
            return
        await self._connect_once(allow_cooldown=allow_cooldown)

    async def _connect_pinned(self) -> bool:
        if self.stopped:
            return False
        self._refresh_pinned_danmu_info()
        current_token = str(self._danmu_info.get('token') or '')
        if self._failed_auth_token is not None and current_token == self._failed_auth_token:
            return False
        try:
            await self._connect_once(allow_cooldown=False)
        except DanmakuClientAuthError as exc:
            self._failed_auth_token = current_token
            self._logger.debug(
                f'Pinned danmaku client auth failed (waiting for token refresh): {repr(exc)}'
            )
            return False
        except Exception as exc:
            self._logger.debug(f'Pinned danmaku client failed to connect: {repr(exc)}')
            return False
        else:
            self._failed_auth_token = None
            self._reset_retry()
            return True

    async def _connect_websocket(self) -> None:
        host_info = self._danmu_info['host_list'][self._host_index]
        url = f"wss://{host_info['host']}:{host_info['wss_port']}/sub"
        self._logger.debug(f'Connecting WebSocket... {url}')
        ws_timeout_cls = getattr(aiohttp, 'ClientWSTimeout', None)
        ws_timeout: Any = ws_timeout_cls(ws_close=1) if ws_timeout_cls is not None else 5
        try:
            self._ws = await asyncio.wait_for(
                self.session.ws_connect(url, timeout=ws_timeout, headers=self.headers),
                timeout=self._CONNECT_TIMEOUT_SEC,
            )
        except Exception as exc:
            self._logger.debug(f'Failed to connect WebSocket: {repr(exc)}')
            raise
        self._logger.debug('Connected WebSocket')

    def _build_auth_msg(self, token: str) -> str:
        return json.dumps({
            'uid': self._uid,
            'roomid': self._room_id,
            'protover': self._protover,
            'buvid': self._buvid,
            'platform': 'web',
            'type': 2,
            'key': token,
        })

    async def _send_auth(self) -> None:
        auth_msg = self._build_auth_msg(self._danmu_info['token'])
        self._logger.debug('Sending user authentication...')
        try:
            assert self._ws is not None
            await self._ws.send_bytes(Frame.encode(WS.OP_USER_AUTHENTICATION, auth_msg))
        except Exception as exc:
            self._logger.debug(f'Failed to sent user authentication: {repr(exc)}')
            raise
        self._logger.debug('Sent user authentication')

    async def _recieve_auth_reply(self) -> aiohttp.WSMessage:
        self._logger.debug('Receiving user authentication reply...')
        try:
            assert self._ws is not None
            msg = await self._ws.receive(timeout=5)
            if msg.type != aiohttp.WSMsgType.BINARY:
                raise aiohttp.ClientError(msg)
        except Exception as exc:
            self._logger.debug(f'Failed to receive user authentication reply: {repr(exc)}')
            raise
        self._logger.debug('Recieved user authentication reply')
        return msg

    async def _handle_auth_reply(self, reply: aiohttp.WSMessage) -> None:
        op, msg = Frame.decode(reply.data)
        assert op == WS.OP_CONNECT_SUCCESS
        code = cast(int, json.loads(cast(str, msg))['code'])
        if code == WS.AUTH_OK:
            self._logger.debug('Auth OK')
            self._heartbeat_task = asyncio.create_task(self._send_heartbeat())
            self._heartbeat_task.add_done_callback(exception_callback)
        elif code == WS.AUTH_TOKEN_ERROR:
            raise DanmakuClientAuthError(f'Token expired: {code}')
        else:
            raise DanmakuClientAuthError(f'Unexpected code: {code}')

    async def _interruptible_sleep(self, seconds: float) -> None:
        if seconds <= 0 or self.stopped:
            return
        with suppress(asyncio.TimeoutError):
            await asyncio.wait_for(self._stop_event.wait(), timeout=seconds)

    async def _fetch_danmu_info_with_cooldown(
        self, api: Union[WebApi, AppApi], *, allow_cooldown: bool = True
    ) -> Dict[str, Any]:
        for attempt in range(2):
            try:
                return await api.get_danmu_info(self._room_id)
            except ApiRequestError as exc:
                if exc.code == -352 and attempt == 0:
                    cooldown = self._RISK_CONTROL_COOLDOWN_SEC
                    if not allow_cooldown:
                        self._risk_control_until = time.monotonic() + cooldown
                        self._logger.warning(
                            f'Hit Bilibili -352 risk control when updating danmu info; '
                            f'deferring {cooldown:.0f}s cooldown to background reconnect loop...'
                        )
                        return COMMON_DANMU_INFO
                    self._logger.warning(
                        f'Hit Bilibili -352 risk control when updating danmu info; '
                        f'cooling down for {cooldown:.0f}s before refreshing WBI key and retrying...'
                    )
                    await self._interruptible_sleep(cooldown)
                    if self.stopped:
                        return self._danmu_info
                    if isinstance(api, WebApi):
                        with suppress(Exception):
                            await api._update_wbi_key()
                    continue
                raise
        return self._danmu_info

    async def _update_danmu_info(self, *, allow_cooldown: bool = True) -> None:
        self._logger.debug(f'Updating danmu info via {self._api_platform} api...')
        api: Union[WebApi, AppApi] = self.webapi if self._api_platform == 'web' else self.appapi
        try:
            info = await self._fetch_danmu_info_with_cooldown(
                api, allow_cooldown=allow_cooldown
            )
            prioritized = _prioritize_host_list(info.get('host_list'))
            if prioritized:
                info = {**info, 'host_list': prioritized}
            self._danmu_info = info
        except Exception as exc:
            self._logger.warning(f'Failed to update danmu info: {repr(exc)}')
            self._danmu_info = COMMON_DANMU_INFO
        else:
            self._logger.debug('Danmu info updated')

    async def _cancel_task(self, attr_name: str) -> None:
        task: Optional[asyncio.Task[Any]] = getattr(self, attr_name)
        setattr(self, attr_name, None)
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    def _schedule_fallback_recovery(self) -> None:
        if self._pinned_host or self.stopped:
            return
        if self._fallback_recovery_task is not None and not self._fallback_recovery_task.done():
            return
        self._fallback_recovery_task = asyncio.create_task(self._fallback_recovery_loop())
        self._fallback_recovery_task.add_done_callback(exception_callback)

    @async_task_with_logger_context
    async def _fallback_recovery_loop(self) -> None:
        try:
            while not self.stopped and self._connected_host == self._FALLBACK_HOST:
                delays = (
                    self._PRIORITY_FALLBACK_RECOVERY_DELAYS_SEC
                    if self._priority
                    else self._FALLBACK_RECOVERY_DELAYS_SEC
                )
                idx = min(self._fallback_recovery_attempt, len(delays) - 1)
                base_delay = delays[idx]
                jitter = random.uniform(0.0, self._FALLBACK_RECOVERY_JITTER_SEC)
                await self._interruptible_sleep(base_delay + jitter)
                if self.stopped or self._connected_host != self._FALLBACK_HOST:
                    return
                if await self._try_recover_from_fallback():
                    return
                if self._fallback_recovery_attempt < len(delays) - 1:
                    self._fallback_recovery_attempt += 1
        finally:
            if self._fallback_recovery_task is asyncio.current_task():
                self._fallback_recovery_task = None

    async def _probe_primary_connection(
        self, host_info: Dict[str, Any], token: str
    ) -> Optional[aiohttp.ClientWebSocketResponse]:
        url = f"wss://{host_info['host']}:{host_info['wss_port']}/sub"
        ws_timeout_cls = getattr(aiohttp, 'ClientWSTimeout', None)
        ws_timeout: Any = ws_timeout_cls(ws_close=1) if ws_timeout_cls is not None else 5
        probe_ws: Optional[aiohttp.ClientWebSocketResponse] = None
        try:
            probe_ws = await asyncio.wait_for(
                self.session.ws_connect(url, timeout=ws_timeout, headers=self.headers),
                timeout=self._FALLBACK_PROBE_TIMEOUT_SEC,
            )
            auth_msg = self._build_auth_msg(token)
            await probe_ws.send_bytes(Frame.encode(WS.OP_USER_AUTHENTICATION, auth_msg))
            reply = await probe_ws.receive(timeout=self._FALLBACK_PROBE_TIMEOUT_SEC)
            if reply.type != aiohttp.WSMsgType.BINARY:
                raise aiohttp.ClientError(reply)
            op, msg = Frame.decode(reply.data)
            if op != WS.OP_CONNECT_SUCCESS:
                raise DanmakuClientAuthError(f'Unexpected op: {op}')
            code = cast(int, json.loads(cast(str, msg))['code'])
            if code != WS.AUTH_OK:
                raise DanmakuClientAuthError(f'Probe auth failed: {code}')
            return probe_ws
        except BaseException as exc:
            if probe_ws is not None:
                with suppress(BaseException):
                    await probe_ws.close()
            if not isinstance(exc, Exception):
                raise
            self._logger.debug(f'Fallback recovery probe failed for {url}: {repr(exc)}')
            return None

    async def _try_recover_from_fallback(self) -> bool:
        if self.stopped or self._pinned_host or self._connected_host != self._FALLBACK_HOST:
            return False
        if self._risk_control_until > time.monotonic():
            return False

        api: Union[WebApi, AppApi] = self.webapi if self._api_platform == 'web' else self.appapi
        try:
            new_info = await api.get_danmu_info(self._room_id)
        except ApiRequestError as exc:
            if exc.code == -352:
                delays = (
                    self._PRIORITY_FALLBACK_RECOVERY_DELAYS_SEC
                    if self._priority
                    else self._FALLBACK_RECOVERY_DELAYS_SEC
                )
                self._fallback_recovery_attempt = len(delays) - 1
                self._logger.warning(
                    'Hit Bilibili -352 risk control during fallback recovery probe; '
                    f'backing off to {delays[-1] / 60:.0f} minutes without altering active fallback connection'
                )
                return False
            self._logger.debug(f'Fallback recovery get_danmu_info failed: {repr(exc)}')
            return False
        except Exception as exc:
            self._logger.debug(f'Fallback recovery get_danmu_info failed: {repr(exc)}')
            return False

        host_list = _prioritize_host_list(new_info.get('host_list'))
        if host_list:
            new_info = {**new_info, 'host_list': host_list}
        candidates: List[Tuple[int, Dict[str, Any], str]] = []
        for idx, info in enumerate(host_list):
            host_name = str(info.get('host') or '').strip().lower()
            if host_name and host_name != self._FALLBACK_HOST:
                candidates.append((idx, info, host_name))
        if not candidates:
            return False

        token = str(new_info.get('token') or '')
        probe_ws: Optional[aiohttp.ClientWebSocketResponse] = None
        probe_host = ''
        probe_idx = 0
        for idx, host_info, host_name in candidates:
            if self.stopped or self._connected_host != self._FALLBACK_HOST:
                return False
            await _throttle_connect(priority=False)
            if self.stopped or self._connected_host != self._FALLBACK_HOST:
                return False
            ws_candidate = await self._probe_primary_connection(host_info, token)
            if ws_candidate is not None:
                probe_ws = ws_candidate
                probe_host = host_name
                probe_idx = idx
                break

        if probe_ws is None:
            return False

        old_ws: Optional[aiohttp.ClientWebSocketResponse] = None
        old_hb: Optional[asyncio.Task[Any]] = None
        swapped = False
        try:
            async with self._reconnect_lock:
                if self.stopped or self._connected_host != self._FALLBACK_HOST:
                    return False
                old_host = self._connected_host
                old_ws = self._ws
                old_hb = self._heartbeat_task
                self._danmu_info = new_info
                self._host_index = probe_idx
                self._connected_host = probe_host
                self._connected_at = time.monotonic()
                self._ws = probe_ws
                self._fallback_recovery_attempt = 0
                self._reset_retry()
                swapped = True
                if old_hb is not None:
                    old_hb.cancel()
                self._heartbeat_task = asyncio.create_task(self._send_heartbeat())
                self._heartbeat_task.add_done_callback(exception_callback)
                self._logger.info(f'Switched danmaku client back from {old_host} to {probe_host}')
        finally:
            if not swapped:
                with suppress(BaseException):
                    await probe_ws.close()

        if old_ws is not None:
            with suppress(BaseException):
                await old_ws.close()
        if old_hb is not None:
            with suppress(asyncio.CancelledError):
                await old_hb
        if not self.stopped:
            await self._emit('client_host_switched', probe_host)
        return True

    async def _disconnect(self) -> None:
        await self._cancel_task('_fallback_recovery_task')
        await self._cancel_task('_heartbeat_task')
        await self._close_websocket()
        self._connected_host = None
        self._logger.debug('Disconnected from server')
        await self._emit('client_disconnected')

    async def _close_websocket(self) -> None:
        ws = self._ws
        self._ws = None
        if ws is not None:
            with suppress(BaseException):
                await ws.close()

    @async_task_with_logger_context
    async def _send_heartbeat(self) -> None:
        data = Frame.encode(WS.OP_HEARTBEAT, '')
        while True:
            ws = self._ws
            if ws is None or self.stopped:
                break
            try:
                await ws.send_bytes(data)
            except Exception as exc:
                if ws is not self._ws or self.stopped:
                    break
                if self._silent_errors:
                    self._logger.debug(f'Failed to send heartbeat: {repr(exc)}')
                else:
                    self._logger.warning(f'Failed to send heartbeat: {repr(exc)}')
                await self._emit('error_occurred', exc)
                await self._close_websocket()
                if (self._message_loop_task is None or self._message_loop_task.done()) and not self.stopped:
                    asyncio.create_task(self.restart()).add_done_callback(exception_callback)
                break
            await asyncio.sleep(self._HEARTBEAT_INTERVAL)

    @async_task_with_logger_context
    async def _message_loop(self) -> None:
        while not self.stopped:
            try:
                if self._pinned_host and self._ws is None:
                    current_token = ''
                    if self._token_provider is not None:
                        with suppress(Exception):
                            current_token = str(self._token_provider() or '')
                    if self._failed_auth_token is not None and current_token == self._failed_auth_token:
                        await self._interruptible_sleep(60.0)
                        continue
                    delay = min(60.0, float(2 ** min(self._retry_count, 6))) if self._retry_count > 0 else 0.0
                    if delay > 0.0:
                        await self._interruptible_sleep(delay)
                        if self.stopped:
                            return
                    if await self._connect_pinned():
                        continue
                    self._retry_count += 1
                    continue
                if self._risk_control_until > 0.0:
                    remaining = self._risk_control_until - time.monotonic()
                    if remaining > 0.0:
                        self._logger.debug(
                            f'Waiting {remaining:.0f}s for -352 risk control cooldown in background...'
                        )
                        await self._interruptible_sleep(remaining)
                        if self.stopped:
                            return
                    self._risk_control_until = 0.0
                    if self._api_platform == 'web':
                        with suppress(Exception):
                            await self.webapi._update_wbi_key()
                    await self._update_danmu_info(allow_cooldown=False)
                    if self.stopped:
                        return
                    if self._risk_control_until > time.monotonic():
                        continue
                    if self._ws is None:
                        try:
                            await self.reconnect()
                        except Exception as exc:
                            await self._handle_receive_error(exc)
                        continue
                for msg in await self._receive():
                    await self._emit('danmaku_received', msg)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if self.stopped:
                    return
                if self._pinned_host:
                    self._logger.warning(
                        f'Pinned danmaku message loop caught unexpected error, continuing: {repr(exc)}'
                    )
                    self._retry_count += 1
                    await self._interruptible_sleep(min(60.0, float(2 ** min(self._retry_count, 6))))
                    continue
                backoff = min(60.0, float(max(5, self._retry_delay or 5)))
                self._logger.warning(
                    f'Danmaku message loop error ({repr(exc)}); resetting retry state and recovering in {backoff:.0f}s'
                )
                await self._interruptible_sleep(backoff)
                if self.stopped:
                    return
                self._reset_retry()

    async def _receive(self) -> List[Dict[str, Any]]:
        self._reset_retry()
        while True:
            if self.stopped:
                return []
            ws = self._ws
            if ws is None:
                if self._pinned_host:
                    return []
                await self._handle_receive_error(ConnectionError('WebSocket is closed'))
                continue
            try:
                wsmsg = await ws.receive(timeout=self._HEARTBEAT_INTERVAL * 2)
            except Exception as e:
                if ws is not self._ws:
                    continue
                await self._handle_receive_error(e)
            else:
                if self.stopped:
                    return []
                if ws is not self._ws:
                    continue
                if wsmsg.type == aiohttp.WSMsgType.BINARY:
                    if result := await self._handle_data(wsmsg.data):
                        return result
                elif wsmsg.type == aiohttp.WSMsgType.ERROR:
                    await self._handle_receive_error(cast(Exception, wsmsg.data))
                elif wsmsg.type == aiohttp.WSMsgType.CLOSED:
                    await self._handle_receive_error(aiohttp.WebSocketError(ws.close_code or 1006, 'WebSocket Closed'))
                else:
                    await self._handle_receive_error(ValueError(wsmsg))

    async def _handle_data(self, data: bytes) -> Optional[List[Dict[str, Any]]]:
        try:
            op, msg = await asyncio.get_running_loop().run_in_executor(None, Frame.decode, data)
            if op == WS.OP_MESSAGE:
                return [json.loads(m) for m in cast(List[str], msg)]
            if (
                op == WS.OP_HEARTBEAT_REPLY
                and self._retry_count > 0
                and self._connected_at > 0.0
                and (time.monotonic() - self._connected_at) >= self._HEARTBEAT_INTERVAL
            ):
                self._reset_retry()
        except Exception as e:
            self._logger.warning(f'Failed to handle data: {repr(e)}, data: {repr(data)}')
        return None

    async def _handle_receive_error(self, exc: Exception) -> None:
        if self.stopped:
            return
        if self._silent_errors:
            self._logger.debug(f'Failed to receive message: {repr(exc)}')
        else:
            self._logger.warning(f'Failed to receive message: {repr(exc)}')
        await self._emit('error_occurred', exc)
        if self._pinned_host:
            await self._disconnect()
            self._retry_count += 1
            return
        await self._retry()

    def _reset_retry(self) -> None:
        self._retry_count = 0
        self._retry_delay = 0

    async def _retry(self) -> None:
        if self._retry_count < self._MAX_RETRIES:
            if self._retry_delay > 0:
                self._logger.debug(f"Retry after {self._retry_delay} second{'s' if self._retry_delay > 1 else ''}")
                await asyncio.sleep(self._retry_delay)
            await self.reconnect()
            self._retry_count += 1
            self._retry_delay += 1
        else:
            raise aiohttp.WebSocketError(1006, 'Over the maximum of retries')


class Frame:
    HEADER_FORMAT = '>IHHII'

    @staticmethod
    def encode(op: int, msg: str) -> bytes:
        body = msg.encode()
        hlen = WS.PACKAGE_HEADER_TOTAL_LENGTH
        header = struct.pack(
            Frame.HEADER_FORMAT, hlen + len(body), hlen, WS.HEADER_DEFAULT_VERSION, op, WS.HEADER_DEFAULT_SEQUENCE
        )
        return header + body

    @staticmethod
    def decode(data: bytes) -> Tuple[int, Union[int, str, List[str]]]:
        plen, hlen, ver, op, _ = struct.unpack_from(Frame.HEADER_FORMAT, data, 0)
        body = data[hlen:]
        if op == WS.OP_MESSAGE:
            if ver == WS.BODY_PROTOCOL_VERSION_BROTLI:
                data = brotli.decompress(body)
            elif ver == WS.BODY_PROTOCOL_VERSION_DEFLATE:
                data = zlib.decompress(body)
            elif ver != WS.BODY_PROTOCOL_VERSION_NORMAL:
                raise NotImplementedError(f'Unsupported protocol version: {ver}')
            msg_list, offset = [], 0
            while offset < len(data):
                plen, hlen, ver, op, _ = struct.unpack_from(Frame.HEADER_FORMAT, data, offset)
                msg_list.append(data[hlen + offset : plen + offset].decode('utf8'))
                offset += plen
            return op, msg_list
        if op == WS.OP_HEARTBEAT_REPLY:
            return op, cast(int, struct.unpack('>I', body)[0])
        if op == WS.OP_CONNECT_SUCCESS:
            return op, body.decode()
        raise ValueError(f'Unexpected Operation: {op}')


class WS(IntEnum):
    OP_HEARTBEAT = 2
    OP_HEARTBEAT_REPLY = 3
    OP_MESSAGE = 5
    OP_USER_AUTHENTICATION = 7
    OP_CONNECT_SUCCESS = 8
    PACKAGE_HEADER_TOTAL_LENGTH = 16
    PACKAGE_OFFSET = 0
    HEADER_OFFSET = 4
    VERSION_OFFSET = 6
    OPERATION_OFFSET = 8
    SEQUENCE_OFFSET = 12
    BODY_PROTOCOL_VERSION_NORMAL = 0
    BODY_PROTOCOL_VERSION_DEFLATE = 2
    BODY_PROTOCOL_VERSION_BROTLI = 3
    HEADER_DEFAULT_VERSION = 1
    HEADER_DEFAULT_OPERATION = 1
    HEADER_DEFAULT_SEQUENCE = 1
    AUTH_OK = 0
    AUTH_TOKEN_ERROR = -101


_DANMAKU_COMMANDS = (
    'ACTIVITY_MATCH_GIFT', 'ANCHOR_LOT_AWARD', 'ANCHOR_LOT_CHECKSTATUS', 'ANCHOR_LOT_END',
    'ANCHOR_LOT_START', 'ANIMATION', 'BOX_ACTIVITY_START', 'CHANGE_ROOM_INFO', 'CHASE_FRAME_SWITCH',
    'COMBO_SEND', 'CUT_OFF', 'DANMU_GIFT_LOTTERY_AWARD', 'DANMU_GIFT_LOTTERY_END',
    'DANMU_GIFT_LOTTERY_START', 'DANMU_MSG', 'ENTRY_EFFECT', 'GUARD_ACHIEVEMENT_ROOM',
    'GUARD_LOTTERY_START', 'HOUR_RANK_AWARDS', 'LITTLE_TIPS', 'LIVE', 'LOL_ACTIVITY',
    'LUCK_GIFT_AWARD_USER', 'MATCH_TEAM_GIFT_RANK', 'MESSAGEBOX_USER_GAIN_MEDAL', 'NOTICE_MSG',
    'PK_AGAIN', 'PK_BATTLE_CRIT', 'PK_BATTLE_END', 'PK_BATTLE_GIFT', 'PK_BATTLE_PRE',
    'PK_BATTLE_PRO_TYPE', 'PK_BATTLE_PROCESS', 'PK_BATTLE_RANK_CHANGE', 'PK_BATTLE_SETTLE_USER',
    'PK_BATTLE_SPECIAL_GIFT', 'PK_BATTLE_START', 'PK_BATTLE_VOTES_ADD', 'PK_END',
    'PK_LOTTERY_START', 'PK_MATCH', 'PK_MIC_END', 'PK_PRE', 'PK_PROCESS', 'PK_SETTLE', 'PK_START',
    'POPULARITY_RED_POCKET_NEW', 'PREPARING', 'RAFFLE_END', 'RAFFLE_START', 'ROOM_BLOCK_INTO', 'ROOM_BLOCK_MSG', 'ROOM_BOX_USER',
    'ROOM_CHANGE', 'ROOM_KICKOUT', 'ROOM_LIMIT', 'ROOM_LOCK', 'ROOM_RANK',
    'ROOM_REAL_TIME_MESSAGE_UPDATE', 'ROOM_REFRESH', 'ROOM_SILENT_OFF', 'ROOM_SILENT_ON',
    'ROOM_SKIN_MSG', 'SCORE_CARD', 'SEND_GIFT', 'SEND_GIFT_V2', 'SEND_TOP', 'SPECIAL_GIFT', 'SUPER_CHAT_ENTRANCE',
    'SUPER_CHAT_MESSAGE', 'SUPER_CHAT_MESSAGE_DELETE', 'TV_END', 'TV_START', 'USER_TOAST_MSG', 'USER_TOAST_MSG_V2',
    'VOICE_JOIN_STATUS', 'WARNING', 'WATCH_LPL_EXPIRED', 'WEEK_STAR_CLOCK', 'WELCOME',
    'WELCOME_GUARD', 'WIN_ACTIVITY', 'WIN_ACTIVITY_USER', 'WISH_BOTTLE', 'GUARD_BUY',
)
DanmakuCommand = Enum('DanmakuCommand', {cmd: cmd for cmd in _DANMAKU_COMMANDS})  # type: ignore[misc]

COMMON_DANMU_INFO: Final[Dict[str, Any]] = {
    'token': '',
    'host_list': [{'host': 'broadcastlv.chat.bilibili.com', 'port': 2243, 'wss_port': 443, 'ws_port': 2244}],
}
