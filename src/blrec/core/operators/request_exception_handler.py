from __future__ import annotations

import asyncio
import time
from typing import Optional, TypeVar

import aiohttp
import requests
import urllib3
from loguru import logger
from reactivex import Observable, abc
from reactivex import operators as ops

from blrec.core import operators as core_ops
from blrec.utils import operators as utils_ops
from blrec.utils.url import compact_exc

__all__ = ('RequestExceptionHandler',)

_T = TypeVar('_T')
_CLIENT_ERROR_BACKOFF_STEPS = (1.0, 2.0, 3.0, 5.0)
_THROTTLED_CLIENT_STATUSES = (400, 404)
_HEVC_404_FALLBACK_THRESHOLD = 4
_RETRYABLE_REQUEST_ERRORS = (
    requests.exceptions.RequestException,
    urllib3.exceptions.HTTPError,
    asyncio.exceptions.TimeoutError,
    aiohttp.ClientError,
)


def _http_status_and_path(exc: Exception) -> tuple[Optional[int], str]:
    if isinstance(exc, requests.HTTPError) and exc.response is not None:
        return exc.response.status_code, (exc.response.url or '').split('?', 1)[0]
    return None, ''


class RequestExceptionHandler:
    def __init__(self, stream_url_resolver: core_ops.StreamURLResolver) -> None:
        self._stream_url_resolver = stream_url_resolver
        self._last_retry_time = time.monotonic()
        self._consecutive_client_err: int = 0
        self._last_client_err_key: tuple[Optional[int], str] = (None, '')

    def __call__(self, source: Observable[_T]) -> Observable[_T]:
        return self._handle(source).pipe(
            ops.do_action(on_error=self._before_retry),
            utils_ops.retry(should_retry=self._should_retry),
        )

    def _handle(self, source: Observable[_T]) -> Observable[_T]:
        def on_next(observer: abc.ObserverBase[_T], item: _T) -> None:
            self._consecutive_client_err = 0
            self._last_client_err_key = (None, '')
            observer.on_next(item)

        def on_error(observer: abc.ObserverBase[_T], exc: Exception) -> None:
            now = time.monotonic()
            status, path = _http_status_and_path(exc)
            stream_key = path.rsplit('/', 2)[-2] if path.count('/') >= 2 else path

            if status in _THROTTLED_CLIENT_STATUSES:
                err_key = (status, stream_key)
                if now - self._last_retry_time > 30.0 or err_key != self._last_client_err_key:
                    self._consecutive_client_err = 1
                    self._last_client_err_key = err_key
                else:
                    self._consecutive_client_err += 1
                path_lower = path.lower()
                if (
                    status == 404
                    and self._consecutive_client_err >= _HEVC_404_FALLBACK_THRESHOLD
                    and ('_prohevc' in path_lower or 'hevc' in path_lower)
                ):
                    self._stream_url_resolver.mark_hevc_404(900.0, stream_key=path)
                log = (
                    logger.warning
                    if self._consecutive_client_err == 5 or self._consecutive_client_err % 10 == 0
                    else logger.debug
                )
                log(f'{compact_exc(exc)} (x{self._consecutive_client_err})')
            else:
                self._consecutive_client_err = 0
                self._last_client_err_key = (None, '')
                if isinstance(exc, _RETRYABLE_REQUEST_ERRORS):
                    logger.warning(compact_exc(exc))

            if self._should_retry(exc):
                target_delay = (
                    _CLIENT_ERROR_BACKOFF_STEPS[
                        min(self._consecutive_client_err - 1, len(_CLIENT_ERROR_BACKOFF_STEPS) - 1)
                    ]
                    if status in _THROTTLED_CLIENT_STATUSES and self._consecutive_client_err > 0
                    else 1.0
                )
                if (elapsed := now - self._last_retry_time) < target_delay:
                    time.sleep(target_delay - elapsed)
                self._last_retry_time = time.monotonic()

            observer.on_error(exc)

        return utils_ops.pipe_operator(source, on_next, on_error=on_error)

    def _should_retry(self, exc: Exception) -> bool:
        return isinstance(exc, _RETRYABLE_REQUEST_ERRORS)

    def _before_retry(self, exc: Exception) -> None:
        if (
            isinstance(exc, requests.exceptions.HTTPError)
            and exc.response is not None
            and exc.response.status_code in (400, 403, 404)
        ):
            self._stream_url_resolver.reset()
            self._stream_url_resolver.rotate_routes()
