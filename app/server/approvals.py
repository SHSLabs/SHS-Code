from __future__ import annotations

import asyncio
from uuid import uuid4

from fastapi import WebSocket


class SocketPrompts:
    def __init__(self, socket: WebSocket):
        self.socket = socket
        self.pending: dict[str, tuple[str, asyncio.Future]] = {}
        self.closed = False

    def close(self):
        self.closed = True
        for _, future in self.pending.values():
            if not future.done():
                future.set_result(None)

    def resolve(self, frame: dict):
        item = self.pending.get(str(frame.get('id')))
        if not item:
            return
        kind, future = item
        answer = frame.get('answer')
        if not isinstance(answer, str) or (kind == 'approval' and answer not in ('allow', 'deny')):
            answer = None
        if not future.done():
            future.set_result(answer)

    async def ask(self, kind: str, text: str, timeout: int) -> str | None:
        if self.closed:
            return None
        key = uuid4().hex
        future = asyncio.get_running_loop().create_future()
        self.pending[key] = kind, future
        try:
            await self.socket.send_json({'type': 'permission_request', 'kind': kind,
                                         'id': key, 'text': text})
            return await asyncio.wait_for(future, timeout or None)
        except asyncio.TimeoutError:
            return None
        finally:
            self.pending.pop(key, None)
            if not self.closed:
                await self.socket.send_json({'type': 'permission_closed', 'id': key})
