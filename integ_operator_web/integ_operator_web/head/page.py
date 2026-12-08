"""Head page: one WebSocket for status and commands; absolute targets on the declared topic.

Closing the socket that holds the lease holds the head at its measured position and frees
the lease. Enable and fault reset go through the public services and need the lease.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Callable, Optional
import uuid

from aiohttp import WSMsgType, web

from ..runtime.services import bind
from ..runtime.transport import command_reply
from ..audit import AuditLog
from ..operators import Operators
from ..session import PAGE_WS_HEARTBEAT_S, Sessions, same_origin
from .console import HeadConsole, HeadError
from .commands import HeadCommands

PAGE = "head"
STATUS_PERIOD_S = 0.05
MAX_MESSAGE_BYTES = 4 * 1024
CLOSE_LOGIN_REQUIRED = 4401


class HeadPage:
    def __init__(
        self,
        console: HeadConsole,
        sessions: Sessions,
        operators: Operators,
        web_dir: Path,
        set_enabled: Callable[[bool], dict],
        reset_fault: Callable[[], dict],
        audit: Optional[AuditLog] = None,
        status_period: float = STATUS_PERIOD_S,
        arm_control=None,
    ) -> None:
        # The former /head entry now opens the shared arm/head page.
        if not (web_dir.parent / "arm/index.html").is_file():
            raise ValueError(f"missing web asset: {web_dir.parent / 'arm/index.html'}")
        self.console = console
        self._sessions = sessions
        self._operators = operators
        self._web_dir = web_dir
        self._audit = audit or AuditLog(None)
        self._sockets = set()
        self._status_period = status_period
        self._commands = HeadCommands(console, operators, set_enabled, reset_fault, arm_control)
        operators.register_page(PAGE, lambda: console.lease_holder)

    def add_routes(self, app: web.Application) -> None:
        self._endpoint = bind(app, "/OperatorHead", command=self._commands.command,
                              snapshot=self.console.status)
        app.on_shutdown.append(self._on_shutdown)
        app.router.add_get("/head", self._index)
        app.router.add_get("/ws/head", self._websocket)

    async def _on_shutdown(self, _app):
        for ws in list(self._sockets):
            await ws.close(code=1001, message=b"server shutdown")

    async def _index(self, _request: web.Request) -> web.StreamResponse:
        raise web.HTTPFound("/arm#head-controls")

    async def _websocket(self, request: web.Request) -> web.StreamResponse:
        if not same_origin(request):
            raise web.HTTPForbidden(text="cross-origin WebSocket rejected")
        ws = web.WebSocketResponse(heartbeat=PAGE_WS_HEARTBEAT_S, max_msg_size=MAX_MESSAGE_BYTES)
        await ws.prepare(request)
        login = self._sessions.session_of(request)
        if login is None:
            await ws.close(code=CLOSE_LOGIN_REQUIRED, message=b"login required")
            return ws
        self._sockets.add(ws)
        client = request.remote or ""
        # One lease identity per connection: closing this socket holds the head.
        connection = uuid.uuid4().hex
        self._operators.connect(connection, login, request.remote or "")
        pusher = asyncio.ensure_future(self._push_status(ws, connection))
        try:
            async for message in ws:
                if message.type != WSMsgType.TEXT:
                    break
                await self._handle(ws, connection, message.data, login, client)
        finally:
            pusher.cancel()
            try:
                await pusher
            except (asyncio.CancelledError, ConnectionResetError):
                pass
            try:
                self.console.disconnect(connection)
            except HeadError:
                pass  # no publisher yet: nothing was commanded
            self._operators.disconnect(connection)
            self._sockets.discard(ws)
        return ws

    async def _push_status(self, ws: web.WebSocketResponse, connection: str) -> None:
        while not ws.closed:
            status = self._endpoint.snapshot(connection)
            status["control_holders"] = self._operators.holders()
            status["busy"] = self._commands.busy
            await ws.send_json({"type": "status", **status})
            await asyncio.sleep(self._status_period)

    async def _handle(self, ws, connection, raw, login, client) -> None:
        await command_reply(ws, self._endpoint, raw, connection, login, client,
                            self._audit, "head_", (HeadError,))
