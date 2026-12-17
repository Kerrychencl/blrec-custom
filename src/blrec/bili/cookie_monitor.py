from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import socket
import tempfile
import time
from contextlib import suppress
from datetime import datetime
from typing import (
    TYPE_CHECKING,
    Any,
    Awaitable,
    Callable,
    Dict,
    List,
    Literal,
    Optional,
)
from urllib.parse import unquote

import aiohttp
from loguru import logger

if TYPE_CHECKING:
    from ..notification import TelegramNotifier
    from ..setting import SettingsManager

__all__ = ('CookieMonitor', 'parse_sessdata_expiry')

_MIN_VALID_TS = 1577836800  # 2020-01-01 00:00:00 UTC
_MAX_VALID_TS = 4102444800  # 2100-01-01 00:00:00 UTC
_TS_PATTERN = re.compile(r'^\d{10}$')
_STATE_FILENAME = '.cookie_alert_state.json'

NavStatus = Literal['valid', 'invalid', 'error']


def parse_sessdata_expiry(cookie: str) -> Optional[int]:
    """Parse the Unix expiration timestamp from a Bilibili SESSDATA cookie."""
    if not cookie or not cookie.strip():
        return None

    sessdata_raw: Optional[str] = None
    for part in cookie.split(';'):
        part = part.strip()
        if not part or '=' not in part:
            continue
        key, value = part.split('=', 1)
        if key.strip() == 'SESSDATA':
            sessdata_raw = value.strip().strip('"')
            break

    if sessdata_raw is None:
        return None

    if not sessdata_raw:
        logger.debug(
            'Unable to parse SESSDATA expiry timestamp; skipping expiry countdown'
        )
        return None

    decoded = unquote(sessdata_raw)
    segments = decoded.split(',')
    if len(segments) >= 3 and _TS_PATTERN.fullmatch(segments[1].strip()):
        ts = int(segments[1].strip())
        if _MIN_VALID_TS <= ts <= _MAX_VALID_TS:
            return ts

    logger.debug('Unable to parse SESSDATA expiry timestamp; skipping expiry countdown')
    return None


class CookieMonitor:
    """Dual-track background monitor for Bilibili login cookie expiration."""

    def __init__(
        self,
        settings_manager: SettingsManager,
        telegram_notifier: TelegramNotifier,
        *,
        startup_delay: float = 30.0,
        check_interval: float = 8 * 3600.0,
        recheck_delay: float = 60.0,
        invalid_throttle: float = 24 * 3600.0,
        request_timeout: float = 10.0,
        state_path: Optional[str] = None,
        now_fn: Callable[[], float] = time.time,
        sleep_fn: Callable[[float], Awaitable[None]] = asyncio.sleep,
        session_factory: Optional[Callable[[], aiohttp.ClientSession]] = None,
    ) -> None:
        self._settings_manager = settings_manager
        self._telegram_notifier = telegram_notifier
        self._startup_delay = startup_delay
        self._check_interval = check_interval
        self._recheck_delay = recheck_delay
        self._invalid_throttle = invalid_throttle
        self._request_timeout = request_timeout
        self._state_path = state_path
        self._now = now_fn
        self._sleep = sleep_fn
        self._session_factory = session_factory

        self._task: Optional[asyncio.Task[None]] = None
        self._session: Optional[aiohttp.ClientSession] = None
        self._login_status: Literal['unknown', 'valid', 'invalid', 'error'] = 'unknown'
        self._last_checked_ts: Optional[float] = None
        self._last_cookie_fingerprint: Optional[str] = None

    @staticmethod
    def _fingerprint(cookie: str) -> str:
        return hashlib.sha256(cookie.strip().encode('utf-8')).hexdigest()

    def get_status(self) -> Dict[str, Any]:
        settings = self._settings_manager.get_settings({'header'})
        header = settings.header
        cookie = (header.cookie if header else '') or ''
        has_cookie = bool(cookie.strip())

        expiry_ts: Optional[int] = parse_sessdata_expiry(cookie) if has_cookie else None
        expiry_at: Optional[str] = (
            datetime.fromtimestamp(expiry_ts).strftime('%Y-%m-%d %H:%M')
            if expiry_ts is not None
            else None
        )
        remaining_days: Optional[float] = (
            round((expiry_ts - self._now()) / 86400.0, 1)
            if expiry_ts is not None
            else None
        )

        if (
            not has_cookie
            or self._last_cookie_fingerprint is None
            or self._fingerprint(cookie) != self._last_cookie_fingerprint
        ):
            login_status: Literal['unknown', 'valid', 'invalid', 'error'] = 'unknown'
        else:
            login_status = self._login_status

        last_checked_at: Optional[str] = (
            datetime.fromtimestamp(self._last_checked_ts).strftime('%Y-%m-%d %H:%M')
            if self._last_checked_ts is not None
            else None
        )

        return {
            'has_cookie': has_cookie,
            'expiry_ts': expiry_ts,
            'expiry_at': expiry_at,
            'remaining_days': remaining_days,
            'login_status': login_status,
            'last_checked_at': last_checked_at,
        }

    def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._task = asyncio.create_task(self._run())

    async def stop(self) -> None:
        task = self._task
        self._task = None
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

        session = self._session
        self._session = None
        if session is not None and not session.closed:
            await session.close()

    async def run_once(self) -> None:
        settings = self._settings_manager.get_settings({'header'})
        header = settings.header
        cookie = (header.cookie if header else '') or ''
        if not cookie.strip():
            self._login_status = 'unknown'
            self._last_cookie_fingerprint = None
            self._last_checked_ts = self._now()
            return

        await self._check_expiry(cookie, self._now())
        await self._check_login_validity()

    async def _run(self) -> None:
        await self._sleep(self._startup_delay)
        while True:
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(f'Cookie monitor check failed: {type(exc).__name__}')
            await self._sleep(self._check_interval)

    def _resolve_state_path(self) -> str:
        if self._state_path:
            return self._state_path
        settings = self._settings_manager.get_settings({'logging'})
        log_dir = settings.logging.log_dir if settings.logging else '.'
        resolved_dir = os.path.abspath(os.path.expanduser(log_dir))
        return os.path.join(resolved_dir, _STATE_FILENAME)

    @staticmethod
    def _default_state() -> Dict[str, Any]:
        return {
            'expiry_ts': None,
            'sent_thresholds': [],
            'invalid_notified_at': None,
        }

    def _load_state(self) -> Dict[str, Any]:
        state = self._default_state()
        path = self._resolve_state_path()
        try:
            with open(path, 'r', encoding='utf-8') as f:
                raw = json.load(f)
        except FileNotFoundError:
            return state
        except (OSError, ValueError, TypeError):
            logger.debug('Failed to load cookie alert state; resetting to defaults')
            return state

        if not isinstance(raw, dict):
            return state

        expiry_ts = raw.get('expiry_ts')
        if isinstance(expiry_ts, int) and not isinstance(expiry_ts, bool):
            state['expiry_ts'] = expiry_ts

        sent = raw.get('sent_thresholds')
        if isinstance(sent, list):
            state['sent_thresholds'] = [
                item
                for item in sent
                if isinstance(item, int) and not isinstance(item, bool)
            ]

        notified_at = raw.get('invalid_notified_at')
        if isinstance(notified_at, (int, float)) and not isinstance(
            notified_at, bool
        ):
            state['invalid_notified_at'] = float(notified_at)

        return state

    def _save_state(self, state: Dict[str, Any]) -> None:
        path = self._resolve_state_path()
        payload = {
            'expiry_ts': state.get('expiry_ts'),
            'sent_thresholds': list(state.get('sent_thresholds') or []),
            'invalid_notified_at': state.get('invalid_notified_at'),
        }
        tmp_path: Optional[str] = None
        try:
            parent_dir = os.path.dirname(path)
            if parent_dir:
                os.makedirs(parent_dir, exist_ok=True)
            fd, tmp_path = tempfile.mkstemp(
                prefix='.cookie_alert_state_',
                suffix='.tmp',
                dir=parent_dir or '.',
            )
            with os.fdopen(fd, 'w', encoding='utf-8') as f:
                json.dump(payload, f, ensure_ascii=True)
            os.replace(tmp_path, path)
            tmp_path = None
        except OSError as exc:
            logger.warning(f'Failed to save cookie alert state: {type(exc).__name__}')
        finally:
            if tmp_path is not None:
                with suppress(OSError):
                    os.remove(tmp_path)

    async def _check_expiry(self, cookie: str, now: float) -> None:
        expiry_ts = parse_sessdata_expiry(cookie)
        if expiry_ts is None:
            return

        state = self._load_state()
        if state['expiry_ts'] != expiry_ts:
            state['expiry_ts'] = expiry_ts
            state['sent_thresholds'] = []
            self._save_state(state)

        remaining_days = (expiry_ts - now) / 86400.0
        if remaining_days <= 0:
            threshold = 0
        elif remaining_days < 1:
            threshold = 1
        elif remaining_days < 3:
            threshold = 3
        elif remaining_days < 7:
            threshold = 7
        else:
            return

        if threshold in state['sent_thresholds']:
            return

        expiry_dt = datetime.fromtimestamp(expiry_ts).strftime('%Y-%m-%d %H:%M')
        if threshold == 0:
            title = 'B 站登入憑證已過期'
            content = (
                f'目前的 B 站登入憑證已於 {expiry_dt} 過期（剩餘 0 天），'
                '請盡快更新 Cookie 以避免錄影與彈幕連線失敗。'
            )
        else:
            title = 'B 站登入憑證即將過期'
            content = (
                f'目前的 B 站登入憑證剩餘約 {remaining_days:.1f} 天，'
                f'將於 {expiry_dt} 過期，請及早準備更新 Cookie。'
            )

        if await self._send_telegram(title, content):
            state['sent_thresholds'].append(threshold)
            self._save_state(state)

    async def _check_login_validity(self) -> None:
        settings = self._settings_manager.get_settings({'header', 'bili_api'})
        cookie = (settings.header.cookie if settings.header else '') or ''
        if not cookie.strip():
            self._login_status = 'unknown'
            self._last_cookie_fingerprint = None
            self._last_checked_ts = self._now()
            return
        user_agent = (settings.header.user_agent if settings.header else '') or ''
        base_api_urls = (
            list(settings.bili_api.base_api_urls)
            if settings.bili_api and settings.bili_api.base_api_urls
            else ['https://api.bilibili.com']
        )

        status = await self._check_nav(cookie, user_agent, base_api_urls)
        if status == 'error':
            self._login_status = 'error'
            self._last_checked_ts = self._now()
            self._last_cookie_fingerprint = self._fingerprint(cookie)
            return
        if status == 'valid':
            self._login_status = 'valid'
            self._last_checked_ts = self._now()
            self._last_cookie_fingerprint = self._fingerprint(cookie)
            await self._handle_valid_login()
            return

        logger.warning(
            f'Bilibili login check returned unauthenticated; rechecking in {self._recheck_delay:.0f}s'
        )
        await self._sleep(self._recheck_delay)

        recheck_settings = self._settings_manager.get_settings({'header', 'bili_api'})
        recheck_cookie = (
            recheck_settings.header.cookie if recheck_settings.header else ''
        ) or ''
        if not recheck_cookie.strip():
            self._login_status = 'unknown'
            self._last_cookie_fingerprint = None
            self._last_checked_ts = self._now()
            return
        recheck_ua = (
            recheck_settings.header.user_agent if recheck_settings.header else ''
        ) or ''
        recheck_urls = (
            list(recheck_settings.bili_api.base_api_urls)
            if recheck_settings.bili_api and recheck_settings.bili_api.base_api_urls
            else ['https://api.bilibili.com']
        )

        recheck_status = await self._check_nav(recheck_cookie, recheck_ua, recheck_urls)
        now = self._now()
        self._login_status = recheck_status
        self._last_checked_ts = now
        self._last_cookie_fingerprint = self._fingerprint(recheck_cookie)
        if recheck_status == 'valid':
            await self._handle_valid_login()
            return
        if recheck_status == 'error':
            logger.warning(
                'Bilibili login recheck failed due to network error; skipping invalid alert'
            )
            return

        state = self._load_state()
        last_notified = state.get('invalid_notified_at')
        if last_notified is not None and (now - last_notified) < self._invalid_throttle:
            return

        title = 'B 站登入憑證已突然失效'
        content = (
            '連續兩次檢查 B 站登入狀態均顯示未登入，目前的登入憑證可能已提前失效，'
            '請盡快更新 Cookie。'
        )
        if await self._send_telegram(title, content):
            state['invalid_notified_at'] = now
            self._save_state(state)

    async def _handle_valid_login(self) -> None:
        state = self._load_state()
        if state.get('invalid_notified_at') is None:
            return

        title = 'B 站登入憑證已恢復有效'
        content = '已重新確認 B 站帳號處於登入狀態，憑證失效警報已自動解除。'
        await self._send_telegram(title, content)
        state['invalid_notified_at'] = None
        self._save_state(state)

    def _ensure_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            if self._session_factory is not None:
                self._session = self._session_factory()
            else:
                family = socket.AF_INET if os.environ.get('BLREC_IPV4') else 0
                connector = aiohttp.TCPConnector(family=family)
                timeout = aiohttp.ClientTimeout(total=self._request_timeout)
                self._session = aiohttp.ClientSession(
                    connector=connector,
                    trust_env=True,
                    timeout=timeout,
                )
        return self._session

    async def _check_nav(
        self, cookie: str, user_agent: str, base_api_urls: List[str]
    ) -> NavStatus:
        session = self._ensure_session()
        headers = {
            'Accept': 'application/json, text/plain, */*',
            'Origin': 'https://passport.bilibili.com',
            'Referer': 'https://passport.bilibili.com/account/security',
            'Cookie': cookie,
        }
        if user_agent:
            headers['User-Agent'] = user_agent

        for base_url in base_api_urls:
            url = f"{base_url.rstrip('/')}/x/web-interface/nav"
            try:
                async with session.get(url, headers=headers) as res:
                    if res.status != 200:
                        logger.warning(
                            f'Bilibili nav check returned HTTP status {res.status}'
                        )
                        continue
                    payload = await res.json()
            except asyncio.CancelledError:
                raise
            except (
                asyncio.TimeoutError,
                aiohttp.ClientError,
                OSError,
                ValueError,
                TypeError,
            ) as exc:
                logger.warning(f'Bilibili nav check failed: {type(exc).__name__}')
                continue

            if not isinstance(payload, dict):
                logger.debug('Unexpected non-dict payload from Bilibili nav check')
                continue

            code = payload.get('code')
            data = payload.get('data')
            if code == 0 and isinstance(data, dict) and data.get('isLogin') is True:
                return 'valid'
            if code == -101 or (
                isinstance(data, dict) and data.get('isLogin') is False
            ):
                return 'invalid'

            logger.debug(f'Unexpected Bilibili nav response code: {code!r}')

        return 'error'

    async def _send_telegram(self, title: str, content: str) -> bool:
        notifier = self._telegram_notifier
        if not getattr(notifier, 'enabled', False):
            logger.debug('Telegram notifier is disabled; skipping cookie alert')
            return False

        provider = getattr(notifier, 'provider', None)
        if (
            provider is None
            or not getattr(provider, 'token', '')
            or not getattr(provider, 'chatid', '')
        ):
            logger.debug('Telegram provider is not configured; skipping cookie alert')
            return False

        try:
            await provider.send_message(title, content, 'html')
            return True
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            status = getattr(exc, 'status', None)
            logger.warning(
                f'Failed to send Telegram cookie alert: {type(exc).__name__} (status={status})'
            )
            return False
