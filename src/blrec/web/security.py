from collections import OrderedDict
import secrets
from typing import Any, Optional

from fastapi import Header, WebSocket, WebSocketException, status
from fastapi.exceptions import HTTPException
from starlette.requests import HTTPConnection

api_key = ''

MAX_WHITELIST = 100
MAX_BLACKLIST = 100
MAX_ATTEMPTING_CLIENTS = 100
MAX_ATTEMPTS = 3
whitelist: 'OrderedDict[str, None]' = OrderedDict()
blacklist: 'OrderedDict[str, None]' = OrderedDict()
attempting_clients: 'OrderedDict[str, int]' = OrderedDict()


def _put_bounded(store: 'OrderedDict[str, Any]', key: str, value: Any, max_size: int) -> None:
    if key in store:
        store[key] = value
        return
    while len(store) >= max_size:
        store.popitem(last=False)
    store[key] = value


def _is_websocket_connection(connection: Any) -> bool:
    scope = getattr(connection, 'scope', None)
    return isinstance(scope, dict) and scope.get('type') == 'websocket'


def _extract_api_key(connection: Any, x_api_key: Optional[str]) -> Optional[str]:
    if isinstance(x_api_key, str) and x_api_key:
        return x_api_key
    headers = getattr(connection, 'headers', None)
    if headers is not None:
        header_key = headers.get('x-api-key')
        if header_key:
            return header_key
    if _is_websocket_connection(connection):
        query_params = getattr(connection, 'query_params', None)
        if query_params is not None:
            return query_params.get('api_key')
    return None


def _raise_auth_error(is_ws: bool, status_code: int, detail: str) -> None:
    if is_ws:
        raise WebSocketException(
            code=status.WS_1008_POLICY_VIOLATION,
            reason=detail,
        )
    raise HTTPException(status_code=status_code, detail=detail)


async def authenticate(
    request: HTTPConnection, x_api_key: Optional[str] = Header(None)
) -> None:
    state = getattr(request, 'state', None)
    if state is not None and getattr(state, '_blrec_authenticated', False):
        return

    is_ws = _is_websocket_connection(request)

    if not api_key:
        _raise_auth_error(
            is_ws,
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            'API key is not configured',
        )

    provided_key = _extract_api_key(request, x_api_key)
    if not provided_key:
        _raise_auth_error(is_ws, status.HTTP_401_UNAUTHORIZED, 'No api key')

    if request.client is None or not request.client.host:
        _raise_auth_error(
            is_ws, status.HTTP_403_FORBIDDEN, 'Client IP is unavailable'
        )
    client_ip = request.client.host

    if client_ip in blacklist:
        _raise_auth_error(is_ws, status.HTTP_403_FORBIDDEN, 'Blacklisted')

    if client_ip not in whitelist:
        attempts = attempting_clients.get(client_ip, 0) + 1
        _put_bounded(attempting_clients, client_ip, attempts, MAX_ATTEMPTING_CLIENTS)
        if attempting_clients[client_ip] > MAX_ATTEMPTS:
            attempting_clients.pop(client_ip, None)
            _put_bounded(blacklist, client_ip, None, MAX_BLACKLIST)
            _raise_auth_error(
                is_ws,
                status.HTTP_403_FORBIDDEN,
                'Max api key attempts exceeded',
            )

    if not secrets.compare_digest(provided_key or '', api_key):
        whitelist.pop(client_ip, None)
        _raise_auth_error(is_ws, status.HTTP_401_UNAUTHORIZED, 'API key is invalid')

    attempting_clients.pop(client_ip, None)
    if client_ip not in whitelist:
        _put_bounded(whitelist, client_ip, None, MAX_WHITELIST)
    if state is not None:
        state._blrec_authenticated = True


async def authenticate_websocket(websocket: WebSocket) -> None:
    await authenticate(websocket, x_api_key=None)
