"""Jog authority entry sharing the arm page's authentication and WebSocket transport.

Acquiring this entry reserves the SAME arm resource as joint moves and sequences.
"""

import asyncio
from dataclasses import dataclass, field
import json
import os
import time

from aiohttp import web

from .console_types import ConsoleError, STATE_STALE_S
from ..runtime.services import bind
from .page import ArmPage


class JogAccess:
    poses = None

    def __init__(self, control):
        self.control, self.authority = control, control.authority

    @property
    def lease_holder(self):
        owner = self.authority.owner()
        return owner.client if owner is not None and owner.entry == "jog" else None

    def touch(self, connection):
        owner = self.authority.owner()
        if owner is not None and owner.entry == "jog" and owner.client == connection:
            try:
                self.authority.renew(owner)
            except ConsoleError:
                pass

    def status(self, connection):
        with self.control._lock:
            self.control._sync_authority()
            permit = self.control._permit_for(connection)
            state = self.authority.poll(permit)
        return {
            "protocol": "shared_arm_authority_v1",
            "mock": bool((self.control.robot.capability or {}).get("mock")),
            "lease": state["lease"],
            "control_authority": {**state, "integrated": True},
            "motion_enabled": self.control.jog_output is not None,
            "motion_ready": self.control.jog_output.ready() if self.control.jog_output else False,
            "control_mode": self.control.modes.status() if self.control.modes else None,
            "positions": dict(self.control.robot.positions),
            "feedback_age_s": self.control._clock() - self.control.robot.feedback_at
            if self.control.robot.positions
            else None,
            "rolling": self.control.jog_output.snapshot() if self.control.jog_output else None,
            "runtime_identity": {
                "domain_id": int(os.environ["ROS_DOMAIN_ID"])
                if os.environ.get("ROS_DOMAIN_ID", "").isdigit()
                else None,
                "model_sha256": self.control.model.source_sha256 if self.control.model else None,
                "joint_names": list(self.control.joint_names),
                "controller": self.control.controller,
                "scope": (self.control.robot.capability or {}).get("scope"),
            },
        }

    def acquire(self, connection):
        with self.control._lock:
            self.control._sync_authority()
            self.authority.acquire("jog", connection)

    def release(self, connection):
        owner = self.authority.owner()
        if owner is not None and owner.entry == "jog" and owner.client == connection:
            if self.control.jog_output is not None:
                self.control.jog_output.stop(connection, release=True)
            else:
                self.authority.release(owner)

    disconnect = release

    def stop(self, connection=None):
        if self.control.jog_output is not None:
            return self.control.jog_output.stop(connection)
        # A read-only entry cannot stop another page.
        return {"motion_enabled": False, "stopping": False}


@dataclass
class PlannerConnection:
    status: dict = field(default_factory=dict)
    received_at: float = -float('inf')
    compatible: bool = False
    last_error: dict | None = None


class JogPage(ArmPage):
    entry = "jog"
    concurrent_commands = ('velocity', 'move', 'move_rpy', 'move_pose')
    interrupt_commands = ('halt', 'heartbeat')

    @property
    def max_message_bytes(self):
        output = self.console.control.jog_output
        from ..cartesian.rolling_capacity import point_capacity
        parameters = output.bridge.rolling_parameters if output else None
        capacity = point_capacity(parameters) if parameters else None
        # Unbounded direct-mode admission does not mean an unbounded browser upload.
        # Normal browser requests contain directions/poses; internal planning bypasses WS.
        return capacity * len(self.console.control.joint_names) * 2 * 32 + 8192 if capacity else 8192

    def __init__(self, arm_page, *, settings=None, exit_log=None):
        self.arm_page = arm_page
        self.console = JogAccess(arm_page.console)
        self._sessions, self._operators = arm_page._sessions, arm_page._operators
        self._audit, self._status_period = arm_page._audit, arm_page._status_period
        self._sockets = set()
        self._disconnect_tasks = set()
        self._web_dir = arm_page._web_dir.parent / 'jog'
        self.settings, self.exit_log = settings, exit_log
        self.runtime, self._runtime_key, self._failed_key = None, None, None
        self._loading = None
        self._connections = {}
        self._runtime_error = '未配置末端运动；请在部署时提供 --jog-config' if settings is None else '等待运行模型与 Rolling 参数'
        self._generation = 0
        self._planner_error = None
        self._reach_task = None
        self._operators.register_page("jog", lambda: self.console.lease_holder)

    def add_routes(self, app):
        self._endpoint = bind(app, "/OperatorJog", command=self._command,
                              snapshot=self.console.status)
        app.router.add_get('/jog', self._index)
        app.router.add_get('/arm/cartesian', self._embedded_index)
        app.router.add_get('/api/jog/config', self._config)
        app.router.add_get('/api/jog/model', self._model)
        app.router.add_get('/api/jog/exits', self._exits)
        app.router.add_post('/api/jog/reach', self._reach)
        app.router.add_get('/jog-mesh/{path:.+}', self.arm_page._view_mesh)
        app.router.add_get("/ws/jog", self._websocket)
        app.on_shutdown.append(self._on_shutdown)
        app.on_cleanup.append(self._wait_disconnects)

    async def _on_shutdown(self, _app):
        if self._reach_task:
            self._reach_task.cancel()
            await asyncio.gather(self._reach_task, return_exceptions=True)
        for ws in list(self._sockets):
            await ws.close(code=1001, message=b"server shutdown")
        if self._loading:
            await self._loading
        if self.runtime:
            self.runtime.close()

    async def _config(self, _request):
        return web.json_response({'authority_gateway': True, 'integrated': True,
                                  'keyboard_configured': self.settings is not None,
                                  'follow_primary': False, 'primary_console': '/arm'})

    async def _embedded_index(self, _request):
        from ..server import security_headers
        headers = security_headers()
        headers['Content-Security-Policy'] = headers['Content-Security-Policy'].replace(
            "frame-ancestors 'none'", "frame-ancestors 'self'")
        headers['X-Frame-Options'] = 'SAMEORIGIN'
        return web.FileResponse(self._web_dir / 'index.html', headers=headers)

    async def _model(self, request):
        self._require_login(request)
        if not self.runtime or self._runtime_error:
            return web.json_response({'message': self._runtime_error}, status=503)
        # Use the live model, not a separately selected visual-only model.
        model = self.console.control.model
        chain = self.runtime.observer.planner.chain
        from .model import load_arm_model
        shared = request.query.get('shared') == '1'
        cache = self.arm_page._view_meshes
        view = None if shared else load_arm_model(model.source_xml, self.console.control.joint_names,
                                                  mesh_prefix=cache.prefix if cache else '/jog-mesh/')
        from hashlib import sha256
        display_xml = self.arm_page._view_text or model.source_xml
        compatible = self._shared_kinematics(display_xml)
        return web.json_response({'urdf': None if shared else view.browser_urdf,
                                  'shared_view_compatible': compatible,
                                  'view_model_key': sha256(display_xml.encode()).hexdigest(),
                                  'model_hash': model.source_sha256,
                                  'frame': chain.base, 'tip': chain.tip,
                                  'tcp_xyz_m': chain.tcp[:3, 3].tolist()})

    def _shared_kinematics(self, xml):
        import numpy as np
        from ..cartesian.errors import JogError
        from ..cartesian.model import Chain
        try:
            for actual in self.runtime.observer.chains.values():
                base = self.settings['direction_frame'] if self.settings else actual.base
                control = Chain(actual.source_xml, base, actual.tip, margin=0)
                view = Chain(xml, base, actual.tip, margin=0)
                if len(view.path) != len(control.path):
                    return False
                for a, b in zip(view.path, control.path):
                    if ((a.name, a.kind) != (b.name, b.kind) or
                            not np.allclose(a.origin, b.origin, atol=1e-10, rtol=0) or
                            not np.allclose(a.axis, b.axis, atol=1e-10, rtol=0)):
                        return False
            return True
        except (JogError, ValueError):
            return False

    async def _exits(self, request):
        self._require_login(request)
        keyboard = self.runtime.keyboard if self.runtime else None
        return web.json_response(keyboard.monitor.snapshot() if keyboard else {'events': []})

    async def _reach(self, request):
        self._require_login(request)
        from ..session import same_origin
        if not same_origin(request):
            raise web.HTTPForbidden(text='cross-origin preview rejected')
        from ..cartesian.errors import JogError
        from ..cartesian.reach_preview import run, same_positions
        from ..cartesian.runtime import identity
        if self._reach_task:
            return web.json_response({'message': '已有范围估计进行中，请稍后重试'}, status=409)
        try:
            body = await request.json()
            runtime, c, generation = self.runtime, self.console.control, self._generation
            if (not runtime or self._runtime_error or not runtime.reach_spec or
                    not runtime.keyboard or self._execution_error()):
                raise JogError('preview_unavailable', '范围估计需要当前模型、Rolling 限值和碰撞配置就绪')
            if not isinstance(body, dict) or set(body) != {'arm'} or body['arm'] not in runtime.observer.chains:
                raise JogError('bad_arm', '请指定已配置的机械臂')
            side = body['arm']
            key, positions = identity(c), dict(c.robot.positions)
            required = runtime.keyboard.model.required_feedback_names
            if any(n not in positions for n in required):
                raise JogError('feedback_incomplete', '范围估计需要完整关节反馈')
            captured = {n: positions[n] for n in required}
            tolerances = {n: runtime.reach_tolerances[n] for n in required}

            def valid():
                keyboard = runtime.keyboard
                return (self.runtime is runtime and generation == self._generation and key == identity(c)
                    and runtime.observer.selected_arm == side and not self._runtime_error
                    and c.authority.phase in ('idle', 'leased') and c._execution is None
                    and keyboard.task is None and not keyboard.starting
                    and c._clock()-c.robot.feedback_at <= .75
                    and same_positions(c.robot.positions, captured, tolerances))

            if not valid():
                raise JogError('preview_not_stationary', '请等待机械臂停稳且反馈有效后刷新范围')
            self._reach_task = asyncio.current_task()
            result = await run(runtime.reach_spec, captured, side, valid)
            return web.json_response({**result, 'model_hash': c.model.source_sha256,
                'runtime_generation': generation, 'arm': side, 'positions': captured,
                'position_tolerances': tolerances,
                'valid_for_s': 10.})
        except (JogError, ValueError, TypeError) as exc:
            return web.json_response({'error': getattr(exc, 'code', 'bad_request'), 'message': str(exc)}, status=409)
        finally:
            if self._reach_task is asyncio.current_task():
                self._reach_task = None

    async def _refresh_runtime(self):
        if self.settings is None:
            return
        from ..cartesian.runtime import Runtime, identity
        c = self.console.control
        key = identity(c)
        if key == self._runtime_key:
            self._runtime_error = ''
            return
        if key == self._failed_key or self._loading:
            return
        self._runtime_error = '运行配置变化，等待释放控制权并确认停稳'
        for connection, entry in list(self._connections.items()):
            entry.compatible = False
            await self._stop_keyboard(connection, entry, '运行模型或 Rolling 参数已变化')
        output = c.jog_output
        parameters = output.bridge.rolling_parameters if output else None
        needs_idle = parameters is not None or (self.runtime is not None and self.runtime.keyboard is not None)
        if c.model is None or (needs_idle and (
                c.authority.owner() is not None or c.authority.poll()['phase'] != 'idle')):
            return
        xml, names = c.model.source_xml, list(c.joint_names)

        async def build():
            candidate = None
            try:
                from .model import resolve_mesh
                candidate = await asyncio.to_thread(Runtime, xml, names, None, self.settings,
                    lambda path: resolve_mesh(path, self.arm_page._view_lookup), self.exit_log)
                planner_error = None
                if parameters is not None:
                    try:
                        candidate = await asyncio.to_thread(Runtime, xml, names, parameters, self.settings,
                            lambda path: resolve_mesh(path, self.arm_page._view_lookup), self.exit_log)
                    except Exception as exc:
                        planner_error = {'code': getattr(exc, 'code', 'planner_unavailable'),
                                         'message': '末端执行准备失败：' + str(exc)}
                        self._audit.record('jog_planner', {}, ok=False, error=str(exc))
                if identity(c) != key or (needs_idle and c.authority.owner() is not None):
                    return
                if self.runtime:
                    self.runtime.close()
                self.runtime, candidate = candidate, None
                self._runtime_key, self._runtime_error = key, ''
                self._planner_error = planner_error
                self._generation += 1
            except Exception as exc:
                self._failed_key, self._runtime_error = key, '末端配置加载失败：' + str(exc)
                self._audit.record('jog_configuration', {}, ok=False, error=str(exc))
            finally:
                if candidate:
                    candidate.close()
                self._loading = None
        self._loading = asyncio.create_task(build())

    def _execution_error(self):
        output = self.console.control.jog_output
        if output is None:
            return {'code': 'jog_motion_disabled', 'message': '末端运动接口未在主操作台启用（Rolling 输出关闭）'}
        if output.bridge.rolling_parameters is None:
            return {'code': 'rolling_unavailable',
                    'message': '未发现可用的 Rolling 控制器及参数，末端命令未发送；请检查 Rolling 接收端'}
        if self.console.control._clock() - output.bridge.rolling_parameters_at > STATE_STALE_S:
            return {'code': 'rolling_unavailable', 'message': 'Rolling 参数反馈已超时，末端命令未发送'}
        return self._planner_error

    def _cartesian_status(self, entry):
        if self.runtime and not self._runtime_error:
            self.runtime.ingest(entry.status)
            keyboard = self.runtime.keyboard
            state = (keyboard.status(entry) if keyboard else self.runtime.observer.state('', ''))
            if not keyboard:
                error = self._execution_error()
                reason = error['message'] if error else 'Mink 执行器正在准备，请稍后重试'
                state['blockers'] = [reason] + [b for b in state['blockers'] if '无反馈' in b or '超时' in b]
                state['result'] = (entry.last_error or {}).get('message', reason)
                if entry.status['motion_enabled']:
                    state.update(mode='real-rolling', readonly=False, input_mode='continuous',
                        distance_supported=True, pose_supported=True, rotation_supported=True,
                        pose_frame=state['frame'], execution_error=error,
                        can_check_execution=bool(error and entry.compatible and state['feedback_fresh']
                                                 and entry.status['lease'] == 'you'
                                                 and entry.status['control_authority']['phase'] == 'leased'),
                        arming_blockers=[reason],
                        publication={'mode': 'rolling', 'backend': 'real_mink_rolling',
                                     'continuous': True, 'motion_enabled': True, 'ready': False})
                else:
                    state['motion_disabled_reason'] = reason
        else:
            state = {'mode': 'unavailable', 'readonly': True, 'can_arm': False,
                     'arms': [], 'armed': False, 'epoch': '', 'busy': False,
                     'feedback_fresh': False, 'blockers': [self._runtime_error],
                     'result': self._runtime_error, 'arming_blockers': [self._runtime_error],
                     'motion_disabled_reason': self._runtime_error}
        state.update(lease=entry.status['lease'], authority_gateway=True,
                     mock=entry.status.get('mock', False),
                     authority_available=entry.status['control_authority']['phase'] != 'unverified',
                     control_authority=entry.status['control_authority'],
                     runtime_generation=self._generation)
        if self.runtime and not self._runtime_error:
            state['reach_position_tolerances'] = self.runtime.reach_tolerances
        return state

    async def _push_status(self, ws, connection, login=None):
        entry = self._connections[connection] = PlannerConnection()
        try:
            while not ws.closed:
                if login is not None and not self._sessions.active(login):
                    await ws.close(code=4401, message=b'login expired')
                    return
                self.console.touch(connection)
                await self._refresh_runtime()
                entry.status, entry.received_at = self._endpoint.snapshot(connection), time.monotonic()
                entry.compatible = self.runtime is not None and not self._runtime_error
                state = self._cartesian_status(entry)
                await ws.send_json({'type': 'status', **entry.status, 'cartesian': state})
                await asyncio.sleep(self._status_period)
        finally:
            try:
                await self._stop_keyboard(connection, entry, '末端页面连接已关闭')
            except Exception as exc:
                # ArmPage must still fence this connection and release through standstill.
                self._audit.record('jog_disconnect_stop', {}, ok=False, error=str(exc))
            finally:
                self._connections.pop(connection, None)

    async def _rpc(self, connection, kind, body):
        try:
            return await asyncio.to_thread(self._endpoint.command, kind, connection, body) or {}
        except ConsoleError as exc:
            from ..cartesian.errors import JogError
            raise JogError(exc.code, exc.message) from exc

    async def _stop_keyboard(self, connection, entry, reason):
        keyboard = self.runtime.keyboard if self.runtime else None
        if (keyboard and keyboard.entry is entry
                and (keyboard.epoch or keyboard.task is not None or keyboard.starting)):
            await keyboard.stop(lambda kind, body: self._rpc(connection, kind, body), reason)

    async def _handle(self, ws, connection, raw, login, client):
        try:
            message = json.loads(raw)
        except ValueError:
            return await super()._handle(ws, connection, raw, login, client)
        kind = message.get('type') if isinstance(message, dict) else None
        if kind in ('release', 'stop'):
            entry = self._connections.get(connection)
            if entry:
                await self._stop_keyboard(connection, entry, message.get('reason', '退出末端接管'))
        actions = {'arm', 'velocity', 'heartbeat', 'halt', 'move', 'move_rpy', 'move_pose', 'select_arm'}
        if kind not in actions:
            return await super()._handle(ws, connection, raw, login, client)
        entry = self._connections.get(connection)
        from ..cartesian.errors import JogError
        try:
            if self.console.control.jog_output is not None and kind not in ('select_arm', 'halt', 'heartbeat'):
                if self.console.lease_holder != connection:
                    raise JogError('lease_required', '请先获取本页共享控制权')
                error = self._execution_error()
                if error:
                    raise JogError(error['code'], error['message'])
            if entry is None or not self.runtime or self._runtime_error:
                raise JogError('jog_motion_disabled', self._runtime_error)
            if kind == 'select_arm' and entry.status.get('lease') != 'you':
                raise JogError('lease_required', '切换机械臂需要本页控制权')
            keyboard = self.runtime.keyboard
            if keyboard is None:
                if kind == 'select_arm':
                    result = self.runtime.observer.dispatch(kind, '', message)
                else:
                    raise JogError('jog_motion_disabled', '末端执行器尚未准备完成')
            else:
                # Process begin_motion in a worker; keep halt/heartbeat responsive on this socket.
                result = await keyboard.command(kind, entry, message,
                    lambda op, body: self._rpc(connection, op, body))
            reply = {'ok': True, **result}
        except (JogError, ValueError, TypeError, KeyError) as exc:
            reply = {'ok': False, 'error': getattr(exc, 'code', 'bad_request'),
                     'message': str(exc), 'details': getattr(exc, 'details', None)}
        if entry is not None:
            entry.last_error = None if reply['ok'] else {'code': reply['error'], 'message': reply['message']}
        self._audit.record('jog_' + kind, message, ok=reply['ok'], session=login, client=client)
        await ws.send_json({'type': 'result', 'id': message.get('id'), **reply})

    def _command(self, kind, connection, body):
        if kind == "acquire":
            if not self._operators.may_acquire("jog", connection):
                raise ConsoleError("lease_busy", "另一位操作员正在操作其他页面")
            self.console.acquire(connection)
        elif kind == "release":
            self.console.release(connection)
        elif kind == "stop":
            return self.console.stop(connection)
        elif kind in ("begin_motion", "window") and self.console.control.jog_output is not None:
            if kind == 'begin_motion':
                error = self._execution_error()
                if error:
                    raise ConsoleError(error['code'], error['message'])
            output = self.console.control.jog_output
            return (output.begin if kind == "begin_motion" else output.publish)(connection, body)
        else:
            raise ConsoleError("jog_motion_disabled", "末端运动接口未在主操作台启用")
        return {"motion_enabled": self.console.control.jog_output is not None}
