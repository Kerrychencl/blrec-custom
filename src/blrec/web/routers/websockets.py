import asyncio
import json
import logging
from contextlib import suppress
from typing import Any, Callable, Set, Tuple

from fastapi import APIRouter, WebSocket, WebSocketDisconnect, WebSocketException
from loguru import logger
from reactivex import Observable
from websockets.exceptions import ConnectionClosed

from ...application import Application
from ...event import EventCenter
from ...exception import ExceptionCenter, format_exception
from .. import security

logging.getLogger('websockets').setLevel(logging.WARNING)

app: Application = None  # type: ignore  # bypass flake8 F821
router = APIRouter(tags=['websockets'])

_ActiveWsEntry = Tuple[WebSocket, 'asyncio.Future[None]', Any]
_active_websockets: Set[_ActiveWsEntry] = set()


async def _close_ws_safely(websocket: WebSocket, code: int, reason: str) -> None:
    with suppress(Exception):
        await asyncio.wait_for(websocket.close(code=code, reason=reason), timeout=1.0)


async def close_all_websockets(
    code: int = 1001, reason: str = 'Server shutting down'
) -> int:
    entries = list(_active_websockets)
    if not entries:
        return 0
    close_coros = []
    for websocket, future, subscription in entries:
        with suppress(Exception):
            subscription.dispose()
        if not future.done():
            future.set_result(None)
        close_coros.append(_close_ws_safely(websocket, code, reason))
    await asyncio.gather(*close_coros, return_exceptions=True)
    return len(entries)


def request_close_all_websockets(
    code: int = 1001, reason: str = 'Server shutting down'
) -> int:
    entries = list(_active_websockets)
    if not entries:
        return 0
    for _websocket, future, subscription in entries:
        with suppress(Exception):
            subscription.dispose()
        if not future.done():
            with suppress(Exception):
                future.set_result(None)
    with suppress(RuntimeError):
        loop = asyncio.get_running_loop()
        loop.create_task(close_all_websockets(code=code, reason=reason))
    return len(entries)


async def _stream_ws(
    websocket: WebSocket, label: str, observable: Observable[Any], serialize: Callable[[Any], str]
) -> None:
    if security.api_key:
        try:
            await security.authenticate_websocket(websocket)
        except WebSocketException as exc:
            with suppress(Exception):
                await websocket.accept()
            await _close_ws_safely(websocket, exc.code, exc.reason or 'Policy Violation')
            return
    await websocket.accept()
    logger.debug(f'{label} websocket accepted')
    future: asyncio.Future[None] = asyncio.Future()

    async def send(item: Any) -> None:
        try:
            await websocket.send_text(serialize(item))
        except (WebSocketDisconnect, ConnectionClosed) as e:
            logger.debug(f'{label} websocket closed: {repr(e)}')
            subscription.dispose()
            if not future.done():
                future.set_result(None)
        except Exception as e:
            logger.error(f'Error occurred on {label.lower()} websocket: {repr(e)}')
            subscription.dispose()
            if not future.done():
                future.set_exception(e)

    subscription = observable.subscribe(lambda item: asyncio.create_task(send(item)))
    entry: _ActiveWsEntry = (websocket, future, subscription)
    _active_websockets.add(entry)
    try:
        await future
    finally:
        _active_websockets.discard(entry)
        with suppress(Exception):
            subscription.dispose()
        await _close_ws_safely(websocket, 1001, 'Server shutting down')


@router.websocket('/ws/v1/events')
async def receive_events(websocket: WebSocket) -> None:
    await _stream_ws(
        websocket, 'Events', EventCenter.get_instance().events,
        lambda ev: json.dumps(ev.asdict(), ensure_ascii=False),
    )


@router.websocket('/ws/v1/exceptions')
async def receive_exception(websocket: WebSocket) -> None:
    await _stream_ws(websocket, 'Exceptions', ExceptionCenter.get_instance().exceptions, format_exception)
