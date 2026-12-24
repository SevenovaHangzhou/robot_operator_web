"""Arm page: model/mesh GETs and one WebSocket for status and commands.

Every command is audited. A disconnected moving owner retains the arm resource until
requests have resolved and fresh controller feedback confirms idle.
"""

from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from typing import Callable, Optional
import uuid

from aiohttp import WSMsgType, web

from ..runtime.services import bind
from ..runtime.transport import command_reply
from ..audit import AuditLog
from ..operators import Operators
from ..session import PAGE_WS_HEARTBEAT_S, Sessions, same_origin
from .console import ArmConsole, ConsoleError
from .commands import ArmCommands
from . import received_batches
from .model import MESH_URL_PREFIX, ModelError, load_arm_model, resolve_mesh, without_visuals

PAGE = "arm"
STATUS_PERIOD_S = 0.05
MAX_MESSAGE_BYTES = 16 * 1024
CLOSE_LOGIN_REQUIRED = 4401
# Whole-vehicle meshes are tens of MB; let the browser keep them for an hour.
MESH_CACHE = {"Cache-Control": "private, max-age=3600"}


class ArmPage:
    entry = 'arm'

    def __init__(
        self,
        console: ArmConsole,
        sessions: Sessions,
        operators: Operators,
        web_dir: Path,
        share_lookup: Callable[[str], str],
        set_enabled: Callable[[bool], dict],
        reset_fault: Optional[Callable[[], dict]] = None,
        audit: Optional[AuditLog] = None,
        view_model_share: Optional[Path] = None,
        view_model_file: Optional[Path] = None,
        vacuum=None,
        view_meshes=None,
        battery_keys=None,
        status_period: float = STATUS_PERIOD_S,
    ) -> None:
        if not (web_dir / "index.html").is_file():
            raise ValueError(f"missing web asset: {web_dir / 'index.html'}")
        self.console = console
        self._sessions = sessions
        self._operators = operators
        self._web_dir = web_dir
        self._share_lookup = share_lookup
        self._audit = audit or AuditLog(None)
        self._view_meshes = view_meshes
        self._vacuum = vacuum
        self._battery_keys = battery_keys
        self.experiment_receiver = None
        self._commands = ArmCommands(console, operators, set_enabled, reset_fault, vacuum,
                                     lambda: self.experiment_receiver, entry=self.entry,
                                     battery_keys=battery_keys)
        self._status_period = status_period
        self._sockets: set[web.WebSocketResponse] = set()
        self._disconnect_tasks = set()
        self._view_share = view_model_share.resolve() if view_model_share is not None else None
        self._view_text = self._view_prefix = self._view_metadata = None
        # Geometry for the browser: the model text of the running artifact, meshes from the share.
        if self._view_share is not None and view_model_file is not None:
            entry = view_model_file
            self._view_text = entry.read_text(encoding="utf-8")
            # Cache key for the immutable mesh URLs: changes whenever the installed model does.
            stats = [entry.stat()]
            manifest = self._view_share / "config/mesh_assets.json"
            if manifest.is_file():
                stats.append(manifest.stat())
            version = "-".join(f"{item.st_mtime_ns:x}{item.st_size:x}" for item in stats)
            if view_meshes is not None:
                version += "-" + view_meshes.version
            self._view_prefix = view_meshes.prefix if view_meshes else f"/view-mesh/{version}/"
            self._view_metadata = {"entry": entry.name, "assets_version": version}
        operators.register_page(PAGE, lambda: console.lease_holder)

    def add_routes(self, app: web.Application) -> None:
        self._endpoint = bind(app, "/OperatorArm", command=self._commands.command,
                              snapshot=self.console.status)
        app.router.add_get("/arm", self._index)
        # Receiver 1.4/1.5 pins and rewrites /static/arm/sequence-library.mjs.
        # Serve the same unmodified file here so only the native inbox is mounted.
        app.router.add_get("/arm/sequence-library.mjs", self._sequence_library)
        app.router.add_get("/api/arm/info", self._info)
        app.router.add_get("/api/arm/vacuum", self._vacuum_status)
        app.router.add_get("/api/arm/battery_keys", self._battery_keys_status)
        app.router.add_get(MESH_URL_PREFIX + "{path:.+}", self._mesh)
        if self._view_meshes is not None:
            self._view_meshes.add_routes(app, self._sessions)
        elif self._view_prefix:
            app.router.add_get(self._view_prefix + "{path:.+}", self._view_mesh)
        app.router.add_get("/ws/arm", self._websocket)
        import os
        self.experiment_receiver = None
        if os.environ.get("ROBOT_EXPERIMENT_RECEIVER_CONFIG"):
            from remote_execution.receiver import configured
            self.experiment_receiver = configured(self)
            self.experiment_receiver.attach(app)
            if self.entry == "arm" and received_batches.enabled(self.experiment_receiver):
                app.router.add_get("/api/arm/received-batches", self._received_batches)
        app.on_shutdown.append(self._on_shutdown)
        app.on_cleanup.append(self._wait_disconnects)
        app.cleanup_ctx.append(self._authority_worker)

    async def _authority_worker(self, _app):
        async def watch():
            while True:
                await asyncio.get_running_loop().run_in_executor(None, self.console.poll_authority)
                await asyncio.sleep(self._status_period)
        task = asyncio.create_task(watch())
        yield
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    # ------------------------------------------------------------------ GET
    async def _index(self, _request: web.Request) -> web.FileResponse:
        return web.FileResponse(self._web_dir / "index.html")

    def _require_login(self, request: web.Request) -> None:
        if self._sessions.session_of(request) is None:
            raise web.HTTPUnauthorized(
                text=json.dumps({"error": "login_required"}), content_type="application/json"
            )

    def _view_lookup(self, package: str) -> str:
        if package == "robot_description" and self._view_share is not None:
            return str(self._view_share)
        return self._share_lookup(package)

    async def _mesh(self, request: web.Request) -> web.StreamResponse:
        self._require_login(request)
        path = resolve_mesh(request.match_info["path"], self._share_lookup)
        if path is None:
            raise web.HTTPNotFound()
        return web.FileResponse(path, headers=MESH_CACHE)

    async def _view_mesh(self, request: web.Request) -> web.StreamResponse:
        self._require_login(request)
        path = resolve_mesh(request.match_info["path"], self._view_lookup)
        if path is None:
            raise web.HTTPNotFound()
        if self._view_meshes is not None:
            path = self._view_meshes.resolve(path)
        return web.FileResponse(path, headers=MESH_CACHE)

    async def _sequence_library(self, request: web.Request) -> web.Response:
        return web.FileResponse(self._web_dir / "sequence-library.mjs",
                                headers={"Content-Type": "text/javascript", "Cache-Control": "no-store"})

    async def _received_batches(self, request: web.Request) -> web.Response:
        self._require_login(request)
        result = await asyncio.to_thread(received_batches.catalog, self.experiment_receiver)
        return web.json_response(result, headers={"Cache-Control": "no-store"})

    async def _info(self, request: web.Request) -> web.Response:
        from hashlib import sha256
        self._require_login(request)
        model = self.console.model
        if self._view_text is not None:
            try:
                model = load_arm_model(
                    self._view_text, self.console.joint_names, mesh_prefix=self._view_prefix
                )
            except (ModelError, ValueError, AttributeError, IndexError) as exc:
                return web.json_response(
                    {"error": "view_model_unavailable", "message": str(exc)}, status=503
                )
        urdf = None
        if model:
            try:
                urdf = without_visuals(model.browser_urdf, self.console.config.hidden_view_links)
            except ModelError as exc:
                return web.json_response(
                    {"error": "view_model_unavailable", "message": str(exc)}, status=503
                )
        return web.json_response(
            {
                **self.console.static_info(),
                "urdf": urdf,
                "received_batches": self.entry == "arm" and received_batches.enabled(self.experiment_receiver),
                "arm_links": list(model.arm_links) if model else [],
                "view_model": self._view_metadata,
                "pose_identity": self.console.pose_identity() if self.console.model else None,
                "view_model_key": sha256((self._view_text or self.console.model.source_xml).encode()).hexdigest()
                if self.console.model else None,
            }
        )

    async def _vacuum_status(self, request: web.Request) -> web.Response:
        self._require_login(request)
        if self._vacuum is None:
            state = {
                "configured": False,
                "valid": False,
                "busy": False,
                "outputs": {},
                "message": "未启用 ROS 真空控制",
            }
        else:
            state = await asyncio.get_running_loop().run_in_executor(None, self._vacuum.status)
        return web.json_response(state)

    async def _battery_keys_status(self, request: web.Request) -> web.Response:
        self._require_login(request)
        if self._battery_keys is None:
            return web.json_response({"configured": False, "available": False, "powered_off": None})
        return web.json_response(self._battery_keys.status())

    # ------------------------------------------------------------------ WebSocket
    async def _on_shutdown(self, _app: web.Application) -> None:
        self.console.stop()
        if hasattr(self._vacuum, 'close'):
            await asyncio.get_running_loop().run_in_executor(None, self._vacuum.close)
        for ws in list(self._sockets):
            await ws.close(code=1001, message=b"server shutdown")

    async def _websocket(self, request: web.Request) -> web.StreamResponse:
        if not same_origin(request):
            raise web.HTTPForbidden(text="cross-origin WebSocket rejected")
        ws = web.WebSocketResponse(heartbeat=PAGE_WS_HEARTBEAT_S, max_msg_size=getattr(self, "max_message_bytes", MAX_MESSAGE_BYTES))
        await ws.prepare(request)
        login = self._sessions.session_of(request)
        if login is None:
            await ws.close(code=CLOSE_LOGIN_REQUIRED, message=b"login required")
            return ws
        client = request.remote or ""
        # One lease identity per connection: closing this socket stops what it commanded.
        connection = uuid.uuid4().hex
        self._operators.connect(connection, login, request.remote or "")
        self._sockets.add(ws)
        await ws.send_json({'type': 'auth_ok', 'entry': self.entry,
                            'protocol': 'shared_arm_authority_v1'})
        pusher = asyncio.ensure_future(self._push_status(ws, connection, login))
        operation = None
        try:
            async for message in ws:
                if message.type != WSMsgType.TEXT:
                    break
                if not self._sessions.active(login):
                    await ws.close(code=CLOSE_LOGIN_REQUIRED, message=b'login expired')
                    break
                if operation is not None and operation.done():
                    await operation
                    operation = None
                try:
                    body = json.loads(message.data)
                    kind = body.get("type") if isinstance(body, dict) else None
                except ValueError:
                    body, kind = {}, None
                if operation is not None and kind not in ("stop", "release", *getattr(self, 'interrupt_commands', ())):
                    await ws.send_json({"type": "result", "id": body.get("id") if isinstance(body, dict) else None,
                                        "ok": False, "error": "busy", "message": "上一条运动请求尚未结束"})
                elif kind in ("execute", "goto_pose", "run_sequence", "run_experiment_package", "begin_motion", "set_control_mode", *getattr(self, 'concurrent_commands', ())):
                    # One in-flight execution. Stop/release must reach the shared
                    # authority while its worker waits for the mode service.
                    operation = asyncio.create_task(self._handle(ws, connection, message.data, login, client))
                else:
                    await self._handle(ws, connection, message.data, login, client)
        finally:
            # aiohttp 3.8 cancels request handlers when a peer closes the transport.
            # Keep cleanup alive even if its worker has not started yet.
            cleanup = asyncio.create_task(self._disconnect(ws, connection, login, pusher, operation))
            self._disconnect_tasks.add(cleanup)
            cleanup.add_done_callback(self._disconnect_done)
            await asyncio.shield(cleanup)
        return ws

    def _disconnect_done(self, task):
        self._disconnect_tasks.discard(task)
        if not task.cancelled() and task.exception() is not None:
            error = task.exception()
            logging.getLogger(__name__).error("WebSocket disconnect cleanup failed",
                                               exc_info=(type(error), error, error.__traceback__))

    async def _wait_disconnects(self, _app):
        if self._disconnect_tasks:
            await asyncio.gather(*tuple(self._disconnect_tasks), return_exceptions=True)

    async def _disconnect(self, ws, connection, login, pusher, operation):
        # Preserve the login-expired close code while preventing further lease touches.
        if self._sessions.active(login):
            pusher.cancel()
        try:
            # Fence the owner before waiting for network closure or command results.
            await asyncio.get_running_loop().run_in_executor(None, self.console.disconnect, connection)
        finally:
            try:
                try:
                    await pusher
                except (asyncio.CancelledError, ConnectionResetError):
                    pass
                if operation is not None:
                    try:
                        await operation
                    except (ConnectionError, RuntimeError):
                        pass  # The connection is fenced before its worker can finish.
            finally:
                self._operators.disconnect(connection)
                self._sockets.discard(ws)

    async def _push_status(self, ws: web.WebSocketResponse, connection: str, login=None) -> None:
        poses_version = None
        while not ws.closed:
            if login is not None and not self._sessions.active(login):
                await ws.close(code=4401, message=b'login expired')
                return
            self.console.touch(connection)
            status = self._endpoint.snapshot(connection)
            status["control_holders"] = self._operators.holders()
            poses = self.console.poses.list() if self.console.poses else []
            version = json.dumps(poses, sort_keys=True)
            if version != poses_version:
                status["poses"], poses_version = poses, version
            await ws.send_json({"type": "status", **status})
            await asyncio.sleep(self._status_period)

    async def _handle(self, ws, connection, raw, login, client) -> None:
        await command_reply(ws, self._endpoint, raw, connection, login, client,
                            self._audit, "" if self.entry == "arm" else self.entry + "_", (ConsoleError,))
