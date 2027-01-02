from __future__ import annotations

import asyncio
import email.parser
import hashlib
import importlib.metadata
import json
import os
import platform
import re
import signal
import sys
import threading
import time
import zipfile
from contextlib import suppress
from urllib.parse import urlsplit
from typing import TYPE_CHECKING, Any, Dict, Final, List, Literal, Optional, Set, Tuple

import aiohttp
from loguru import logger

from .. import __file__ as _blrec_init_file
from .. import __version__
from ..memory_monitor import MemoryMonitor, request_process_restart

if TYPE_CHECKING:
    from ..application import Application
    from ..setting.models import UpdateSettings

__all__ = (
    'DEFAULT_UPDATE_REPO',
    'UPDATE_EXIT_CODE',
    'UpdateBusyError',
    'UpdateError',
    'UpdateInProgressError',
    'UpdateManager',
    'UpdateNotAllowedError',
    'compare_versions',
    'is_newer_version',
    'parse_version',
)

UPDATE_EXIT_CODE: Final[int] = 76
DEFAULT_UPDATE_REPO: Final[str] = 'Kerrychencl/blrec-custom'

_STARTUP_CHECK_DELAY_SEC: Final[float] = 30.0
_CHECK_POLL_INTERVAL_SEC: Final[float] = 60.0
_IDLE_POLL_INTERVAL_SEC: Final[float] = 15.0
_IDLE_GRACE_PERIOD_SEC: Final[float] = 10.0
_NOW_EXIT_DELAY_SEC: Final[float] = 1.0
_FORCE_EXIT_TIMEOUT_SEC: Final[float] = 5.0
_HTTP_TIMEOUT_SEC: Final[float] = 20.0
_DOWNLOAD_TIMEOUT_SEC: Final[float] = 600.0
_DOWNLOAD_CHUNK_SIZE: Final[int] = 65536

_REPO_RE = re.compile(r'^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$')
_WHEEL_ASSET_RE = re.compile(r'^blrec-.+-py3-none-any\.whl$')
_SHA256_HEX_RE = re.compile(r'^[0-9a-fA-F]{64}$')
_REQ_NAME_RE = re.compile(r'^([A-Za-z0-9][A-Za-z0-9._-]*)')
_WIN_DRIVE_RE = re.compile(r'^[A-Za-z]:')
_DIST_INFO_META_RE = re.compile(r'^[^/]+\.dist-info/METADATA$')

_VERSION_RE = re.compile(
    r'^\s*v?(?P<release>\d+(?:\.\d+)*)'
    r'(?:[-._]?(?P<pre_l>a|alpha|b|beta|c|rc|pre|preview)[-._]?(?P<pre_n>\d+)?)?'
    r'(?:[-._]?(?P<post_l>post|rev|r)[-._]?(?P<post_n>\d+)?)?'
    r'(?:[-._]?(?P<dev_l>dev)[-._]?(?P<dev_n>\d+)?)?'
    r'(?:\+(?P<local>[a-zA-Z0-9._-]+))?\s*$',
    re.IGNORECASE,
)

_PRE_RANK: Final[Dict[str, int]] = {
    'a': 0,
    'alpha': 0,
    'b': 1,
    'beta': 1,
    'c': 2,
    'rc': 2,
    'pre': 2,
    'preview': 2,
}

_MARKER_TOKEN_RE = re.compile(
    r"""
    \s*(
        \( | \) |
        not\s+in | == | != | <= | >= | < | > |
        \band\b | \bor\b | \bin\b |
        '[^']*' | "[^"]*" |
        [A-Za-z_][A-Za-z0-9_.]*
    )
    """,
    re.VERBOSE,
)

ParsedVersion = Tuple[Tuple[int, ...], int, int, int, int, int, int]


class UpdateError(RuntimeError):
    """Base error for update operations."""


class UpdateNotAllowedError(UpdateError):
    """Raised when an update action is disallowed (maps to HTTP 400)."""


class UpdateBusyError(UpdateError):
    """Raised when an immediate update is requested while tasks are busy (maps to HTTP 409)."""

    def __init__(self, message: str, *, busy_reason: str = '') -> None:
        super().__init__(message)
        self.busy_reason = busy_reason


class UpdateInProgressError(UpdateError):
    """Raised when an update download or restart is already in progress (maps to HTTP 409)."""


def parse_version(version_str: str) -> ParsedVersion:
    """Parse a PEP 440-style version string into a comparable tuple without `packaging`."""
    m = _VERSION_RE.match(version_str or '')
    if not m:
        raise ValueError(f'Invalid version string: {version_str!r}')

    release_parts = [int(part) for part in m.group('release').split('.')]
    while len(release_parts) > 1 and release_parts[-1] == 0:
        release_parts.pop()
    release = tuple(release_parts)

    pre_l = m.group('pre_l')
    pre_n = m.group('pre_n')
    post_l = m.group('post_l')
    post_n = m.group('post_n')
    dev_l = m.group('dev_l')
    dev_n = m.group('dev_n')

    if pre_l is None and post_l is None and dev_l is not None:
        # Pure dev release (e.g. 3.6.0.dev1) sorts before pre-releases and final.
        return (release, 0, 0, 0, -1, 0, int(dev_n or 0))
    if pre_l is not None:
        return (
            release,
            1,
            _PRE_RANK[pre_l.lower()],
            int(pre_n or 0),
            int(post_n or 0) if post_l is not None else -1,
            0 if dev_l is not None else 1,
            int(dev_n or 0) if dev_l is not None else 0,
        )
    if post_l is not None:
        return (
            release,
            3,
            0,
            0,
            int(post_n or 0),
            0 if dev_l is not None else 1,
            int(dev_n or 0) if dev_l is not None else 0,
        )
    return (release, 2, 0, 0, -1, 1, 0)


def compare_versions(a: str, b: str) -> int:
    """Compare two version strings. Returns -1 if a < b, 0 if a == b, 1 if a > b."""
    pa = parse_version(a)
    pb = parse_version(b)
    if pa < pb:
        return -1
    if pa > pb:
        return 1
    return 0


def is_newer_version(latest: str, current: str) -> bool:
    """Return True if `latest` is strictly newer than `current`."""
    try:
        return compare_versions(latest, current) > 0
    except ValueError:
        return False


def _strip_v_prefix(tag: str) -> str:
    cleaned = (tag or '').strip()
    if cleaned.lower().startswith('v') and len(cleaned) > 1 and cleaned[1].isdigit():
        return cleaned[1:]
    return cleaned


def _normalize_pkg_name(name: str) -> str:
    return re.sub(r'[-_.]+', '-', (name or '').strip()).lower()


def _get_env_marker_values() -> Dict[str, str]:
    vi = sys.version_info
    return {
        'os_name': os.name,
        'sys_platform': sys.platform,
        'platform_machine': platform.machine(),
        'platform_python_implementation': platform.python_implementation(),
        'platform_release': platform.release(),
        'platform_system': platform.system(),
        'platform_version': platform.version(),
        'python_version': f'{vi.major}.{vi.minor}',
        'python_full_version': f'{vi.major}.{vi.minor}.{vi.micro}',
        'implementation_name': sys.implementation.name,
    }


def _eval_env_marker(marker: str) -> bool:
    """Evaluate a PEP 508 environment marker using stdlib only."""
    text = (marker or '').strip()
    if not text:
        return True
    # Optional extra dependencies are never required for runtime.
    if re.search(r'\bextra\b', text):
        return False

    tokens: List[str] = []
    pos = 0
    while pos < len(text):
        m = _MARKER_TOKEN_RE.match(text, pos)
        if not m:
            # Unrecognized syntax: fail conservatively as applicable.
            return True
        tokens.append(m.group(1))
        pos = m.end()
    if not tokens:
        return True

    env = _get_env_marker_values()
    idx = 0

    def _peek() -> Optional[str]:
        return tokens[idx] if idx < len(tokens) else None

    def _consume() -> str:
        nonlocal idx
        tok = tokens[idx]
        idx += 1
        return tok

    def _resolve_atom(tok: str) -> Tuple[str, bool]:
        if (tok.startswith("'") and tok.endswith("'")) or (tok.startswith('"') and tok.endswith('"')):
            return tok[1:-1], False
        if tok in env:
            return env[tok], tok in ('python_version', 'python_full_version')
        return tok, False

    def _parse_or() -> bool:
        val = _parse_and()
        while _peek() == 'or':
            _consume()
            rhs = _parse_and()
            val = val or rhs
        return val

    def _parse_and() -> bool:
        val = _parse_atom()
        while _peek() == 'and':
            _consume()
            rhs = _parse_atom()
            val = val and rhs
        return val

    def _parse_atom() -> bool:
        tok = _peek()
        if tok == '(':
            _consume()
            val = _parse_or()
            if _peek() == ')':
                _consume()
            return val
        lhs_tok = _consume()
        op_tok = _consume()
        rhs_tok = _consume()
        lhs, lhs_ver = _resolve_atom(lhs_tok)
        rhs, rhs_ver = _resolve_atom(rhs_tok)
        op = re.sub(r'\s+', ' ', op_tok)
        if op == 'in':
            return lhs in rhs
        if op == 'not in':
            return lhs not in rhs
        if lhs_ver or rhs_ver:
            cmp = compare_versions(lhs, rhs)
            if op == '==':
                return cmp == 0
            if op == '!=':
                return cmp != 0
            if op == '<':
                return cmp < 0
            if op == '<=':
                return cmp <= 0
            if op == '>':
                return cmp > 0
            if op == '>=':
                return cmp >= 0
        else:
            if op == '==':
                return lhs == rhs
            if op == '!=':
                return lhs != rhs
            if op == '<':
                return lhs < rhs
            if op == '<=':
                return lhs <= rhs
            if op == '>':
                return lhs > rhs
            if op == '>=':
                return lhs >= rhs
        raise ValueError(f'Unsupported marker operator: {op_tok!r}')

    try:
        return bool(_parse_or())
    except Exception:
        return True


def _get_installed_packages() -> Set[str]:
    installed: Set[str] = {'blrec'}
    for dist in importlib.metadata.distributions():
        name: Optional[str] = None
        with suppress(Exception):
            name = dist.metadata.get('Name')
        if not name:
            name = getattr(dist, 'name', None)
        if name:
            installed.add(_normalize_pkg_name(name))
    return installed


def _parse_sha256_text(text: str, target_filename: str) -> Optional[str]:
    candidates: List[str] = []
    for raw_line in (text or '').splitlines():
        line = raw_line.strip()
        if not line or line.startswith('#'):
            continue
        parts = line.split()
        if not parts:
            continue
        digest = parts[0].strip()
        if not _SHA256_HEX_RE.fullmatch(digest):
            continue
        if len(parts) >= 2:
            fname = parts[-1].lstrip('*').strip()
            if fname == target_filename or os.path.basename(fname) == target_filename:
                return digest.lower()
        candidates.append(digest.lower())
    if len(candidates) == 1:
        return candidates[0]
    return None


_TRUSTED_DOWNLOAD_HOSTS: Final[Set[str]] = {
    'github.com',
    'api.github.com',
    'objects.githubusercontent.com',
    'release-assets.githubusercontent.com',
}


def _is_trusted_github_url(url: str) -> bool:
    if not url:
        return False
    parsed = urlsplit(url)
    host = (parsed.hostname or '').lower()
    return parsed.scheme == 'https' and (
        host in _TRUSTED_DOWNLOAD_HOSTS or host.endswith('.githubusercontent.com')
    )


def _resolve_repo() -> str:
    env_repo = os.environ.get('BLREC_UPDATE_REPO', '').strip()
    if not env_repo:
        return DEFAULT_UPDATE_REPO
    if _REPO_RE.fullmatch(env_repo):
        return env_repo
    logger.warning(
        f'Invalid BLREC_UPDATE_REPO={env_repo!r}; falling back to {DEFAULT_UPDATE_REPO}'
    )
    return DEFAULT_UPDATE_REPO


def _resolve_staging_dir() -> str:
    env_dir = os.environ.get('BLREC_UPDATE_DIR', '').strip()
    if env_dir:
        return os.path.abspath(os.path.expanduser(env_dir))
    return os.path.abspath(os.path.join(os.getcwd(), '_update_staging'))


def _resolve_target_site_packages() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(_blrec_init_file)))


class UpdateManager:
    """Manages remote GitHub Release update checks, wheel verification, and idle-safe restarts."""

    def __init__(self, app: Application) -> None:
        self._app = app
        self._repo: str = _resolve_repo()
        self._can_apply: bool = os.environ.get('BLREC_UPDATE_WATCHDOG', '').strip() == '1'
        self._watchdog_note: str = (
            ''
            if self._can_apply
            else '目前非由更新守護腳本啟動，僅支援檢查新版本；請改用支援自動更新的啟動腳本啟動後再執行套用。'
        )
        self._staging_dir: str = _resolve_staging_dir()

        # Settings (synchronized via apply_settings)
        self._auto_check: bool = True
        self._check_interval_hours: int = 6
        self._auto_update_on_idle: bool = False

        # Runtime state
        self._state: str = 'idle'
        self._checking: bool = False
        self._last_checked_at: Optional[float] = None
        self._check_error: Optional[str] = None
        self._update_available: bool = False
        self._latest_version: Optional[str] = None
        self._release_name: Optional[str] = None
        self._release_notes: Optional[str] = None
        self._release_url: Optional[str] = None
        self._published_at: Optional[str] = None
        self._asset_name: Optional[str] = None
        self._asset_size: Optional[int] = None
        self._asset_download_url: Optional[str] = None
        self._expected_sha256: Optional[str] = None
        self._remote_checksum_provided: bool = False
        self._local_sha256: Optional[str] = None
        self._compatible: bool = True
        self._incompatibility_reason: Optional[str] = None
        self._scheduled: bool = False
        self._scheduled_version: Optional[str] = None
        self._scheduled_at: Optional[float] = None
        self._progress_percent: int = 0
        self._error_message: Optional[str] = None
        self._last_result: Optional[Dict[str, Any]] = self._load_last_result()

        self._check_lock = asyncio.Lock()
        self._apply_lock = asyncio.Lock()
        self._settings_changed_event = asyncio.Event()
        self._check_task: Optional[asyncio.Task[None]] = None
        self._idle_task: Optional[asyncio.Task[None]] = None
        self._exit_task: Optional[asyncio.Task[None]] = None
        self._exit_triggered: bool = False

    @property
    def repo(self) -> str:
        return self._repo

    @property
    def latest_version(self) -> Optional[str]:
        return self._latest_version

    @property
    def can_apply(self) -> bool:
        return self._can_apply

    def apply_settings(self, settings: UpdateSettings) -> None:
        self._auto_check = bool(settings.auto_check)
        self._check_interval_hours = int(settings.check_interval_hours)
        self._auto_update_on_idle = bool(settings.auto_update_on_idle)
        self._settings_changed_event.set()

    def _load_last_result(self) -> Optional[Dict[str, Any]]:
        path = os.path.join(self._staging_dir, 'last_result.json')
        if not os.path.isfile(path):
            return None
        try:
            with open(path, 'rt', encoding='utf-8') as fh:
                data = json.load(fh)
            if not isinstance(data, dict):
                return None
            status = data.get('status')
            if status not in ('applied', 'rolled_back', 'failed'):
                return None
            return {
                'status': status,
                'from_version': data.get('from_version'),
                'to_version': data.get('to_version'),
                'timestamp': data.get('timestamp'),
                'message': data.get('message'),
            }
        except Exception as exc:
            logger.warning(f'Failed to load update last_result.json: {type(exc).__name__}: {exc}')
            return None

    def _check_idle(self) -> Tuple[bool, str]:
        monitor = getattr(self._app, '_memory_monitor', None)
        is_idle_fn = getattr(monitor, 'is_all_idle', None)
        if not callable(is_idle_fn):
            return False, 'memory monitor unavailable'
        try:
            idle, reason = is_idle_fn()
            return bool(idle), str(reason or '')
        except Exception as exc:
            return False, f'idle check failed: {type(exc).__name__}'

    def _github_headers(self) -> Dict[str, str]:
        return {
            'Accept': 'application/vnd.github+json',
            'User-Agent': f'blrec/{__version__}',
        }

    def get_status(self) -> Dict[str, Any]:
        all_idle, raw_reason = self._check_idle()
        busy_reason = '' if all_idle else raw_reason
        return {
            'current_version': __version__,
            'repo': self._repo,
            'can_apply': self._can_apply,
            'watchdog_note': self._watchdog_note,
            'state': self._state,
            'checking': self._checking,
            'last_checked_at': self._last_checked_at,
            'check_error': self._check_error,
            'update_available': self._update_available,
            'latest_version': self._latest_version,
            'release_name': self._release_name,
            'release_notes': self._release_notes,
            'release_url': self._release_url,
            'published_at': self._published_at,
            'asset_name': self._asset_name,
            'asset_size': self._asset_size,
            'compatible': self._compatible,
            'incompatibility_reason': self._incompatibility_reason,
            'all_idle': all_idle,
            'busy_reason': busy_reason,
            'scheduled': self._scheduled,
            'scheduled_version': self._scheduled_version,
            'scheduled_at': self._scheduled_at,
            'progress_percent': self._progress_percent,
            'error_message': self._error_message,
            'last_result': self._last_result,
            'settings': {
                'auto_check': self._auto_check,
                'check_interval_hours': self._check_interval_hours,
                'auto_update_on_idle': self._auto_update_on_idle,
            },
        }

    async def _fetch_expected_sha256(
        self,
        session: aiohttp.ClientSession,
        wheel_asset: Dict[str, Any],
        assets: List[Dict[str, Any]],
    ) -> Optional[str]:
        raw_digest = wheel_asset.get('digest')
        if isinstance(raw_digest, str):
            digest_str = raw_digest.strip()
            if digest_str.lower().startswith('sha256:'):
                hex_part = digest_str.split(':', 1)[1].strip()
                if _SHA256_HEX_RE.fullmatch(hex_part):
                    return hex_part.lower()

        wheel_name = str(wheel_asset.get('name') or '')
        checksum_asset: Optional[Dict[str, Any]] = None
        for asset in assets:
            name = str(asset.get('name') or '')
            if name == f'{wheel_name}.sha256':
                checksum_asset = asset
                break
        if checksum_asset is None:
            for asset in assets:
                name = str(asset.get('name') or '')
                lower = name.lower()
                if lower.endswith('.sha256') or lower in ('sha256sums.txt', 'sha256sums'):
                    checksum_asset = asset
                    break
        if checksum_asset is None:
            return None

        url = str(checksum_asset.get('browser_download_url') or '').strip()
        if not _is_trusted_github_url(url):
            return None
        try:
            async with session.get(
                url,
                headers=self._github_headers(),
                timeout=aiohttp.ClientTimeout(total=_HTTP_TIMEOUT_SEC),
            ) as resp:
                resp.raise_for_status()
                text = await resp.text(encoding='utf-8', errors='replace')
            return _parse_sha256_text(text, wheel_name)
        except Exception as exc:
            logger.warning(f'Failed to fetch checksum asset {checksum_asset.get("name")}: {exc}')
            return None

    async def check_for_updates(self) -> Dict[str, Any]:
        should_auto_schedule = False
        async with self._check_lock:
            self._checking = True
            prev_state = self._state
            if prev_state in ('idle', 'error'):
                self._state = 'checking'
            url = f'https://api.github.com/repos/{self._repo}/releases/latest'
            try:
                async with aiohttp.ClientSession() as session:
                    async with session.get(
                        url,
                        headers=self._github_headers(),
                        timeout=aiohttp.ClientTimeout(total=_HTTP_TIMEOUT_SEC),
                    ) as resp:
                        resp.raise_for_status()
                        release = await resp.json()

                    if not isinstance(release, dict):
                        raise UpdateError('GitHub Releases API returned unexpected payload')

                    tag_name = str(release.get('tag_name') or '').strip()
                    latest_ver = _strip_v_prefix(tag_name)
                    if not latest_ver:
                        raise UpdateError('GitHub release is missing tag_name')

                    assets = release.get('assets')
                    if not isinstance(assets, list):
                        assets = []

                    wheel_asset: Optional[Dict[str, Any]] = None
                    for item in assets:
                        if not isinstance(item, dict):
                            continue
                        name = str(item.get('name') or '')
                        if _WHEEL_ASSET_RE.fullmatch(name):
                            wheel_asset = item
                            break

                    expected_sha256: Optional[str] = None
                    asset_name: Optional[str] = None
                    asset_size: Optional[int] = None
                    asset_download_url: Optional[str] = None
                    if wheel_asset is not None:
                        asset_name = str(wheel_asset.get('name') or '')
                        raw_size = wheel_asset.get('size')
                        asset_size = int(raw_size) if isinstance(raw_size, int) else None
                        dl_url = str(wheel_asset.get('browser_download_url') or '').strip()
                        if _is_trusted_github_url(dl_url):
                            asset_download_url = dl_url
                        expected_sha256 = await self._fetch_expected_sha256(
                            session, wheel_asset, assets
                        )

                version_changed = latest_ver != self._latest_version
                self._latest_version = latest_ver
                self._release_name = str(release.get('name') or tag_name)
                self._release_notes = str(release.get('body') or '')
                raw_release_url = str(release.get('html_url') or '').strip()
                self._release_url = (
                    raw_release_url if _is_trusted_github_url(raw_release_url) else None
                )
                self._published_at = str(release.get('published_at') or '') or None
                self._asset_name = asset_name
                self._asset_size = asset_size
                self._asset_download_url = asset_download_url
                self._expected_sha256 = expected_sha256
                self._remote_checksum_provided = expected_sha256 is not None
                self._update_available = is_newer_version(latest_ver, __version__)
                self._last_checked_at = time.time()
                self._check_error = None
                if version_changed:
                    self._compatible = True
                    self._incompatibility_reason = None

                if self._state == 'checking':
                    self._state = 'scheduled' if self._scheduled else 'idle'
                if self._state != 'error':
                    self._error_message = None

                if (
                    self._auto_update_on_idle
                    and self._can_apply
                    and self._update_available
                    and self._compatible
                    and not self._scheduled
                    and self._asset_download_url is not None
                    and self._state not in ('downloading', 'applying')
                ):
                    if self._expected_sha256 is not None:
                        should_auto_schedule = True
                    else:
                        logger.warning(
                            f'Skipping auto_update_on_idle for {latest_ver}: '
                            'remote release did not provide a SHA256 checksum'
                        )
            except asyncio.CancelledError:
                if self._state == 'checking':
                    self._state = 'scheduled' if self._scheduled else 'idle'
                raise
            except Exception as exc:
                self._last_checked_at = time.time()
                self._check_error = str(exc) or type(exc).__name__
                logger.warning(f'Update check failed for {self._repo}: {self._check_error}')
                if self._state == 'checking':
                    self._state = 'scheduled' if self._scheduled else 'idle'
            finally:
                self._checking = False

        if should_auto_schedule:
            try:
                await self.apply_update(mode='on_idle')
            except Exception as exc:
                logger.warning(f'Auto-schedule update on idle failed: {exc}')

        return self.get_status()

    async def _download_wheel(self, url: str, dest_path: str) -> str:
        os.makedirs(self._staging_dir, exist_ok=True)
        part_path = f'{dest_path}.part'
        hasher = hashlib.sha256()
        downloaded = 0
        self._progress_percent = 0

        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    url,
                    headers=self._github_headers(),
                    timeout=aiohttp.ClientTimeout(total=_DOWNLOAD_TIMEOUT_SEC),
                ) as resp:
                    resp.raise_for_status()
                    final_url = str(resp.url)
                    if not _is_trusted_github_url(final_url):
                        raise UpdateError(f'更新檔下載跳轉至不受信任的網域：{final_url}')
                    total = resp.content_length or self._asset_size or 0
                    with open(part_path, 'wb') as fh:
                        async for chunk in resp.content.iter_chunked(_DOWNLOAD_CHUNK_SIZE):
                            if not chunk:
                                continue
                            fh.write(chunk)
                            hasher.update(chunk)
                            downloaded += len(chunk)
                            if total > 0:
                                pct = int(min(100, (downloaded * 100) // total))
                                self._progress_percent = pct

            actual_sha256 = hasher.hexdigest().lower()
            self._local_sha256 = actual_sha256
            if self._expected_sha256 is not None:
                if actual_sha256 != self._expected_sha256.lower():
                    raise UpdateError(
                        '下載檔 SHA256 校驗失敗，已中止更新並刪除暫存檔'
                    )
            else:
                logger.info(
                    f'Release did not provide remote SHA256; recorded local SHA256={actual_sha256}'
                )

            os.replace(part_path, dest_path)
            self._progress_percent = 100
            return actual_sha256
        except Exception:
            with suppress(OSError):
                if os.path.exists(part_path):
                    os.remove(part_path)
            raise

    def _verify_wheel_and_dependencies(self, wheel_path: str) -> None:
        try:
            with zipfile.ZipFile(wheel_path, 'r') as zf:
                bad_member = zf.testzip()
                if bad_member is not None:
                    raise UpdateError(f'更新套件 ZIP 損毀：{bad_member}')

                norm_names: Set[str] = set()
                metadata_entry: Optional[str] = None
                for info in zf.infolist():
                    raw_name = info.filename
                    norm_name = raw_name.replace('\\', '/')
                    if (
                        norm_name.startswith('/')
                        or _WIN_DRIVE_RE.match(norm_name)
                        or '..' in norm_name.split('/')
                    ):
                        raise UpdateError(f'更新套件包含不安全的路徑成員：{raw_name}')
                    norm_names.add(norm_name)
                    if _DIST_INFO_META_RE.fullmatch(norm_name):
                        if metadata_entry is None or norm_name.startswith('blrec-'):
                            metadata_entry = norm_name

                if 'blrec/__init__.py' not in norm_names:
                    raise UpdateError('更新套件缺少核心檔案 blrec/__init__.py')
                if 'blrec/data/webapp/index.html' not in norm_names:
                    raise UpdateError('更新套件缺少前端檔案 blrec/data/webapp/index.html')

                if metadata_entry is not None:
                    raw_meta = zf.read(metadata_entry).decode('utf-8', errors='replace')
                    self._check_wheel_dependencies(raw_meta)
        except zipfile.BadZipFile as exc:
            raise UpdateError(f'下載的更新套件不是有效的 ZIP/wheel 檔案：{exc}') from exc

    def _check_wheel_dependencies(self, metadata_text: str) -> None:
        msg = email.parser.Parser().parsestr(metadata_text)
        req_lines = msg.get_all('Requires-Dist') or []
        installed = _get_installed_packages()
        missing: List[str] = []
        seen_missing: Set[str] = set()

        for line in req_lines:
            spec_part = line
            if ';' in line:
                spec_part, marker_part = line.split(';', 1)
                if not _eval_env_marker(marker_part):
                    continue
            m = _REQ_NAME_RE.match(spec_part.strip())
            if not m:
                continue
            raw_pkg = m.group(1)
            norm_pkg = _normalize_pkg_name(raw_pkg)
            if norm_pkg not in installed and norm_pkg not in seen_missing:
                seen_missing.add(norm_pkg)
                missing.append(raw_pkg)

        if missing:
            missing_sorted = sorted(missing, key=str.lower)
            reason = (
                f'此版本新增了本機未安裝的相依套件（{", ".join(missing_sorted)}），'
                '請下載完整壓縮包手動更新'
            )
            self._compatible = False
            self._incompatibility_reason = reason
            raise UpdateNotAllowedError(reason)

        self._compatible = True
        self._incompatibility_reason = None

    def _write_pending_update(self, wheel_path: str, sha256_hex: str) -> str:
        os.makedirs(self._staging_dir, exist_ok=True)
        payload = {
            'version': self._latest_version,
            'from_version': __version__,
            'wheel_path': os.path.abspath(wheel_path),
            'sha256': sha256_hex,
            'remote_sha256': self._expected_sha256,
            'remote_checksum_provided': self._remote_checksum_provided,
            'staged_at': time.time(),
            'release_url': self._release_url,
            'target_site_packages': _resolve_target_site_packages(),
        }
        final_path = os.path.join(self._staging_dir, 'pending_update.json')
        tmp_path = f'{final_path}.tmp'
        with open(tmp_path, 'wt', encoding='utf-8') as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
            fh.flush()
            with suppress(OSError):
                os.fsync(fh.fileno())
        os.replace(tmp_path, final_path)
        return final_path

    def _cleanup_staged_files(self) -> None:
        if not os.path.isdir(self._staging_dir):
            return
        for name in ('pending_update.json', 'pending_update.json.tmp'):
            path = os.path.join(self._staging_dir, name)
            with suppress(OSError):
                if os.path.exists(path):
                    os.remove(path)
        with suppress(OSError):
            for entry in os.listdir(self._staging_dir):
                if entry.endswith('.whl') or entry.endswith('.whl.part'):
                    with suppress(OSError):
                        os.remove(os.path.join(self._staging_dir, entry))

    async def _send_update_notification(self, title: str, content: str) -> None:
        monitor = getattr(self._app, '_memory_monitor', None)
        send_fn = getattr(monitor, '_send_to_notifiers', None)
        if callable(send_fn):
            with suppress(Exception):
                await send_fn(title, content)

    def _trigger_graceful_exit(self) -> None:
        request_process_restart(UPDATE_EXIT_CODE)

        monitor = getattr(self._app, '_memory_monitor', None)
        flush_fn = getattr(monitor, '_flush_background_stores', None)
        if callable(flush_fn):
            with suppress(Exception):
                flush_fn(timeout=2.0)
        else:
            history_store = getattr(self._app, '_history_store', None)
            if history_store is not None and callable(getattr(history_store, 'flush', None)):
                with suppress(Exception):
                    history_store.flush(timeout=2.0)

        closed_ws = MemoryMonitor._close_active_websockets()
        if closed_ws > 0:
            logger.info(f'Closing {closed_ws} active WebSocket connection(s) for update restart')

        interrupt_event = getattr(self._app, '_interrupt_event', None)
        if interrupt_event is not None and callable(getattr(interrupt_event, 'set', None)):
            interrupt_event.set()

        start_watchdog = getattr(monitor, '_start_force_exit_watchdog', None)
        if callable(start_watchdog):
            start_watchdog(_FORCE_EXIT_TIMEOUT_SEC, UPDATE_EXIT_CODE)
        else:
            def _force_exit() -> None:
                logger.warning(
                    f'Graceful update exit timed out after {_FORCE_EXIT_TIMEOUT_SEC:.1f}s; '
                    f'forcing exit with code {UPDATE_EXIT_CODE}'
                )
                with suppress(Exception):
                    sys.stdout.flush()
                    sys.stderr.flush()
                os._exit(UPDATE_EXIT_CODE)

            timer = threading.Timer(_FORCE_EXIT_TIMEOUT_SEC, _force_exit)
            timer.name = 'blrec-update-exit-watchdog'
            timer.daemon = True
            timer.start()

        signal.raise_signal(signal.SIGINT)

    async def _execute_exit_for_update(self, target_version: str, *, delay_sec: float = 0.0) -> None:
        if delay_sec > 0:
            await asyncio.sleep(delay_sec)
        if self._exit_triggered:
            return
        self._exit_triggered = True
        self._state = 'applying'
        self._scheduled = False
        logger.warning(
            f'Triggering graceful exit for update {__version__} -> {target_version} '
            f'(exit_code={UPDATE_EXIT_CODE})'
        )
        await self._send_update_notification(
            'blrec 準備套用版本更新',
            f'已確認目前所有房間皆無錄影與後處理任務，即將由 v{__version__} 更新至 v{target_version} 並由守護腳本自動重啟。',
        )
        self._trigger_graceful_exit()

    async def apply_update(self, mode: Literal['now', 'on_idle']) -> Dict[str, Any]:
        if mode not in ('now', 'on_idle'):
            raise UpdateNotAllowedError(f'不支援的更新模式：{mode!r}')

        if not self._can_apply:
            raise UpdateNotAllowedError(
                self._watchdog_note or '目前非由更新守護腳本啟動，無法自動套用更新'
            )

        if self._state in ('downloading', 'applying') or self._exit_triggered:
            raise UpdateInProgressError('更新正在下載或套用中，請稍候')

        if not self._update_available or not self._asset_download_url:
            await self.check_for_updates()
            if not self._update_available:
                raise UpdateNotAllowedError('目前已是最新版本，無需更新')
            if not self._asset_download_url or not self._asset_name:
                raise UpdateNotAllowedError('最新發行版未提供可用的 wheel (.whl) 安裝檔')

        if not self._compatible:
            raise UpdateNotAllowedError(
                self._incompatibility_reason or '此版本與目前執行環境不相容'
            )

        if mode == 'now':
            idle, busy_reason = self._check_idle()
            if not idle:
                raise UpdateBusyError(
                    f'目前仍有錄製或後處理任務進行中，無法立即套用更新：{busy_reason}',
                    busy_reason=busy_reason,
                )

        async with self._apply_lock:
            if self._state in ('downloading', 'applying') or self._exit_triggered:
                raise UpdateInProgressError('更新正在下載或套用中，請稍候')

            if mode == 'now':
                idle, busy_reason = self._check_idle()
                if not idle:
                    raise UpdateBusyError(
                        f'目前仍有錄製或後處理任務進行中，無法立即套用更新：{busy_reason}',
                        busy_reason=busy_reason,
                    )

            assert self._asset_download_url is not None
            assert self._asset_name is not None
            wheel_path = os.path.join(self._staging_dir, self._asset_name)
            self._state = 'downloading'
            self._error_message = None
            self._progress_percent = 0

            try:
                sha256_hex = await self._download_wheel(self._asset_download_url, wheel_path)
                await asyncio.get_running_loop().run_in_executor(
                    None, self._verify_wheel_and_dependencies, wheel_path
                )
                self._write_pending_update(wheel_path, sha256_hex)
            except Exception as exc:
                with suppress(OSError):
                    if os.path.exists(wheel_path):
                        os.remove(wheel_path)
                self._state = 'error'
                self._error_message = str(exc) or type(exc).__name__
                self._scheduled = False
                self._scheduled_version = None
                self._scheduled_at = None
                raise

            target_version = self._latest_version or ''
            if mode == 'now':
                idle, busy_reason = self._check_idle()
                if not idle:
                    self._cleanup_staged_files()
                    self._state = 'idle'
                    self._progress_percent = 0
                    raise UpdateBusyError(
                        f'下載完成後偵測到任務開始執行，已中止立即重啟：{busy_reason}',
                        busy_reason=busy_reason,
                    )
                self._scheduled = False
                self._scheduled_version = None
                self._scheduled_at = None
                self._state = 'applying'
                self._exit_task = asyncio.create_task(
                    self._execute_exit_for_update(target_version, delay_sec=_NOW_EXIT_DELAY_SEC)
                )
            else:
                self._scheduled = True
                self._scheduled_version = target_version
                self._scheduled_at = time.time()
                self._state = 'scheduled'
                self._error_message = None

        return self.get_status()

    async def cancel_scheduled_update(self) -> Dict[str, Any]:
        if self._state == 'applying' or self._exit_triggered:
            raise UpdateInProgressError('更新已進入套用重啟階段，無法取消')
        async with self._apply_lock:
            self._scheduled = False
            self._scheduled_version = None
            self._scheduled_at = None
            self._progress_percent = 0
            self._error_message = None
            self._cleanup_staged_files()
            self._state = 'idle'
        return self.get_status()

    def start(self) -> None:
        if self._check_task is None or self._check_task.done():
            self._check_task = asyncio.create_task(self._check_loop())
        if self._idle_task is None or self._idle_task.done():
            self._idle_task = asyncio.create_task(self._idle_apply_loop())

    async def stop(self) -> None:
        tasks = [self._check_task, self._idle_task, self._exit_task]
        self._check_task = None
        self._idle_task = None
        self._exit_task = None
        for task in tasks:
            if task is not None and not task.done():
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task

    async def _check_loop(self) -> None:
        await asyncio.sleep(_STARTUP_CHECK_DELAY_SEC)
        while not self._exit_triggered:
            try:
                if self._auto_check:
                    interval_sec = max(1, self._check_interval_hours) * 3600.0
                    now = time.time()
                    if (
                        self._last_checked_at is None
                        or (now - self._last_checked_at) >= interval_sec
                    ):
                        await self.check_for_updates()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(f'Scheduled update check failed: {type(exc).__name__}: {exc}')

            self._settings_changed_event.clear()
            try:
                await asyncio.wait_for(
                    self._settings_changed_event.wait(),
                    timeout=_CHECK_POLL_INTERVAL_SEC,
                )
            except asyncio.TimeoutError:
                pass

    async def _idle_apply_loop(self) -> None:
        while not self._exit_triggered:
            await asyncio.sleep(_IDLE_POLL_INTERVAL_SEC)
            if not (self._scheduled and self._state == 'scheduled' and self._can_apply):
                continue
            try:
                idle, reason = self._check_idle()
                if not idle:
                    logger.debug(f'Scheduled update deferred: {reason}')
                    continue

                logger.info(
                    f'All rooms idle for scheduled update v{self._scheduled_version}; '
                    f'waiting {_IDLE_GRACE_PERIOD_SEC:.0f}s grace period'
                )
                await asyncio.sleep(_IDLE_GRACE_PERIOD_SEC)
                if not (self._scheduled and self._state == 'scheduled' and not self._exit_triggered):
                    continue

                idle, reason = self._check_idle()
                if not idle:
                    logger.info(f'Scheduled update aborted during grace period: {reason}')
                    continue

                await self._execute_exit_for_update(
                    self._scheduled_version or self._latest_version or '',
                    delay_sec=0.0,
                )
                return
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(f'Scheduled idle update check failed: {type(exc).__name__}: {exc}')
