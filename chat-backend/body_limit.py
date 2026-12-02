"""Reject oversized multipart bodies before the parser spools them to disk."""
from __future__ import annotations

from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send


class UploadBodyTooLarge(ValueError):
    pass


class UploadBodyLimit:
    def __init__(self, app: ASGIApp, maximum: int) -> None:
        self.app, self.maximum = app, maximum

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope['type'] != 'http' or scope.get('method') != 'POST' or not scope.get('path', '').endswith('/attachments'):
            await self.app(scope, receive, send)
            return
        for key, value in scope.get('headers', []):
            if key.lower() == b'content-length':
                try:
                    length = int(value)
                except ValueError:
                    length = self.maximum + 1
                if length > self.maximum or length < 0:
                    await JSONResponse({'detail': 'Upload request exceeds size limit'}, status_code=413)(scope, receive, send)
                    return
        size = 0

        async def bounded_receive() -> Message:
            nonlocal size
            message = await receive()
            size += len(message.get('body', b''))
            if size > self.maximum:
                raise UploadBodyTooLarge('Upload request exceeds size limit')
            return message

        await self.app(scope, bounded_receive, send)
