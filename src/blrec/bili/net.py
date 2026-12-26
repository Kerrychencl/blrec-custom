from __future__ import annotations

import asyncio
import os
import socket
import weakref
from typing import Any, Optional

import aiohttp
import requests

__all__ = ('connector', 'get_connector', 'close_connector', 'timeout')

USE_IPV4_ONLY = bool(os.environ.get('BLREC_IPV4'))

if not USE_IPV4_ONLY:
    family = 0
else:
    requests.packages.urllib3.util.connection.HAS_IPV6 = False  # type: ignore
    family = socket.AF_INET

timeout = aiohttp.ClientTimeout(total=10)

_connectors: 'weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, aiohttp.TCPConnector]' = (
    weakref.WeakKeyDictionary()
)
_last_connector: Optional[aiohttp.TCPConnector] = None


def get_connector() -> aiohttp.TCPConnector:
    """Return a shared TCPConnector bound to the current running event loop (created lazily)."""
    global _last_connector
    loop = asyncio.get_running_loop()
    conn = _connectors.get(loop)
    if conn is None or conn.closed:
        conn = aiohttp.TCPConnector(family=family, limit=200)
        _connectors[loop] = conn
    _last_connector = conn
    return conn


async def close_connector() -> None:
    """Close the shared TCPConnector for the current running event loop if one exists."""
    global _last_connector
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    conn = _connectors.pop(loop, None)
    if conn is not None:
        if _last_connector is conn:
            _last_connector = None
        if not conn.closed:
            await conn.close()


class _LazyConnector:
    """Backward-compatible proxy for `from blrec.bili.net import connector`.

    Safe to import outside an event loop (aiohttp >= 3.10). Resolves to the
    running loop's shared TCPConnector on use.
    """

    @staticmethod
    def _current_or_none() -> Optional[aiohttp.TCPConnector]:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            if _last_connector is not None and not _last_connector.closed:
                return _last_connector
            return None
        conn = _connectors.get(loop)
        if conn is not None and not conn.closed:
            return conn
        return None

    def __getattr__(self, name: str) -> Any:
        if name in ('_acquired', '_conns'):
            conn = self._current_or_none()
            return getattr(conn, name, None) if conn is not None else None
        if name == 'closed':
            conn = self._current_or_none()
            return True if conn is None else conn.closed
        if name == 'close':
            return close_connector
        return getattr(get_connector(), name)


connector = _LazyConnector()
