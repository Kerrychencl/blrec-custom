from typing import Optional

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send


class BaseHrefMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope['type'] != 'http'
            or scope.get('method', '') != 'GET'
            or scope.get('path', '') != '/'
            or scope.get('root_path', '') == ''
        ):
            await self._app(scope, receive, send)
            return

        initial_message: Optional[Message] = None
        pass_through = False

        async def _send(msg: Message) -> None:
            nonlocal initial_message, pass_through
            msg_type = msg['type']
            if msg_type == 'http.response.start':
                headers = Headers(raw=msg.get('headers', []))
                if msg.get('status') != 200 or 'content-encoding' in headers:
                    pass_through = True
                    await send(msg)
                    return
                initial_message = msg
            elif msg_type == 'http.response.body':
                if pass_through or initial_message is None:
                    await send(msg)
                    return

                body = msg.get('body', b'')
                more_body = msg.get('more_body', False)
                if not body or more_body:
                    pass_through = True
                    await send(initial_message)
                    initial_message = None
                    await send(msg)
                    return

                root_path = scope.get('root_path', '') or '/'
                new_body = body.replace(
                    b'<base href="/">', f'<base href="{root_path}">'.encode(), 1
                )
                msg = {**msg, 'body': new_body}
                headers = MutableHeaders(raw=initial_message['headers'])
                headers['Content-Length'] = str(len(new_body))
                await send(initial_message)
                initial_message = None
                await send(msg)
            else:
                await send(msg)

        await self._app(scope, receive, _send)
