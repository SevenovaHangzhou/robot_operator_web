"""Arm console core: admission checks, planning, execution state. No ROS imports.

The console is a FollowJointTrajectory client. It never writes drive words, never
enables on its own. Mode selection uses the shared arm reservation. Every check runs on the server;
the browser only proposes targets.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import threading
import time
from typing import Callable, Mapping, Optional, Sequence

from .console_types import (
    STATE_STALE_S,
    MAX_SEQUENCE,
    ConsoleError,
    Gear,
    ConsoleConfig,
    Driver,
    _Execution,
    Robot,
)
from .lease import ArmLease
from .target_collision import TargetCollision
from .model import ArmModel
from .poses import PoseError, PoseStore
from ..audit import CURRENT_OPERATION
from .trajectory import Limits, plan_move, stopping_points


class ArmConsole(ArmLease):
    def __init__(
        self,
        config: ConsoleConfig,
        controller: str,
        driver: Driver,
        pose_path,
        clock: Callable[[], float] = time.monotonic,
        spawn: Optional[Callable[[Callable[[], None]], None]] = None,
        wait: Callable[[float], None] = time.sleep,
        authority=None,
        robot_id="",
    ) -> None:
        self.config = config
        self.controller = controller
        self._driver = driver
        self._pose_path = pose_path
        self.robot_id = robot_id
        self._clock = clock
        self._wait = wait
        self._lock = threading.RLock()
        self.robot = Robot()
        self.target_collision = TargetCollision()
        self._vacuum_pressure: dict[str, dict] = {}
        self.model: Optional[ArmModel] = None
        self.model_error = "等待机器人模型"
        self.poses: Optional[PoseStore] = None
        self._execution: Optional[_Execution] = None
        self._last_result = ""
        self._init_lease(authority)
        self._enable_busy = False
        # Pose sequence run by the server: {"session", "names", "gear", "index"}.
        self._sequence: Optional[dict] = None
        # The next sequence step starts outside the driver's completion callback.
        self._spawn = spawn or (lambda job: threading.Thread(target=job, daemon=True).start())

    # ------------------------------------------------------------------ inputs
    def set_model(self, model: ArmModel) -> None:
        with self._lock:
            if self.model is not None and self.model.joints != model.joints:
                raise ConsoleError("model_changed", "机器人模型关节已变化，请重启操作台")
            self.model = model
            self.model_error = ""
            if self.poses is None:
                self.poses = PoseStore(self._pose_path, self.joint_names, self.pose_identity())
            else:
                self.poses.identity = self.pose_identity()

    def pose_identity(self):
        return {'robot_id': self.robot_id, 'model_sha256': self.model.source_sha256,
                'joints': [{'name': joint.name, 'kind': 'prismatic' if joint.prismatic else 'revolute',
                            'unit': 'm' if joint.prismatic else 'rad'} for joint in self.model.joints]}

    def review_pose(self, session, name):
        with self._lock:
            self._require_lease(session)
            if self._execution is not None or self._sequence is not None:
                raise ConsoleError('busy', '请等待当前运动或序列结束')
            store = self._pose_store()
            values = store.get(name, allow_unreviewed=True)
            self._check_target(dict(zip(self.joint_names, values)))
            store.review(name)

    def preview_sequence(self, steps):
        import hashlib
        import json
        if not isinstance(steps, list) or not 0 < len(steps) <= MAX_SEQUENCE:
            raise ConsoleError('bad_sequence', f'序列需要 1 至 {MAX_SEQUENCE} 个步骤')
        with self._lock:
            origin = self._measured()
            rows, signature = [], []
            for index, step in enumerate(steps):
                row = {'index': index, 'name': step.get('name', '') if isinstance(step, dict) else '', 'valid': False}
                try:
                    gear = self.config.gear(step['gear'])
                    dwell = step.get('dwell_s', 0)
                    if isinstance(dwell, bool) or not isinstance(dwell, (float, int)) or not math.isfinite(dwell) or dwell < 0:
                        raise ValueError('停留时间必须为非负有限秒数')
                    values = self._pose_store().get(step['name'])
                    target = self._check_target(dict(zip(self.joint_names, values)))
                    plan = plan_move(origin, target, self._limits(gear, origin, target))
                    row.update(valid=True, motion_s=plan.duration, dwell_s=dwell, gear=gear.name)
                    signature.append({'step': step, 'target': target})
                    origin = target
                except (ConsoleError, PoseError, KeyError, TypeError, ValueError) as exc:
                    row['message'] = str(exc)
                rows.append(row)
            valid = all(row['valid'] for row in rows)
            digest = hashlib.sha256(json.dumps({'identity': self.pose_identity(), 'steps': signature},
                                               sort_keys=True).encode()).hexdigest()
            return {'valid': valid, 'steps': rows, 'preview_id': digest,
                    'total_s': sum(row['motion_s'] + row['dwell_s'] for row in rows) if valid else None}

    @property
    def joint_names(self) -> tuple[str, ...]:
        return tuple(limit.name for limit in self.model.joints) if self.model else ()

    def update(self, **values) -> None:
        with self._lock:
            for key, value in values.items():
                setattr(self.robot, key, value)

    def update_vacuum_pressure(
        self, side: str, pressure_kpa: float, valid: bool, error: str = "", unit: str = "kPa"
    ) -> None:
        """Display-only telemetry; conversion and validity belong to the IO node."""
        if side not in ("left", "right"):
            raise ValueError("unknown vacuum sensor side")
        if unit != "kPa":
            valid, error = False, "invalid_unit"
        elif not math.isfinite(pressure_kpa):
            valid, error = False, "non_finite"
        with self._lock:
            self._vacuum_pressure[side] = {
                "pressure_kpa": pressure_kpa if valid else None,
                "valid": bool(valid),
                "error": "" if valid else (error or "invalid"),
                "received_at": self._clock(),
            }

    def _vacuum_pressure_status(self, now: float) -> dict:
        result = {}
        for side in ("left", "right"):
            sample = self._vacuum_pressure.get(side)
            error = "waiting" if sample is None else (
                "stale" if now - sample["received_at"] > 1.0 else sample["error"]
            )
            result[side] = {
                "pressure_kpa": sample["pressure_kpa"] if not error else None,
                "valid": not bool(error),
                "error": error,
                "unit": "kPa",
            }
        return result

    # ------------------------------------------------------------------ checks
    def _fresh(self, at: float, limit: float) -> bool:
        return self._clock() - at <= limit

    def _measured(self) -> tuple[float, ...]:
        if self.model is None:
            raise ConsoleError("model_unavailable", self.model_error)
        if not self._fresh(self.robot.feedback_at, self.config.max_feedback_age):
            raise ConsoleError("feedback_stale", "关节反馈超时")
        try:
            return tuple(self.robot.positions[name] for name in self.joint_names)
        except KeyError as exc:
            raise ConsoleError("feedback_incomplete", f"缺少关节反馈：{exc.args[0]}") from exc

    def _motion_ready(self, *, allow_mode_switch=False) -> Optional[str]:
        robot = self.robot
        if robot.capability is None:
            return "运行栈未声明手臂轨迹能力"
        if not self._fresh(robot.enable_at, STATE_STALE_S) or robot.enable_state != "ENABLED":
            return "手臂未使能"
        if not self._fresh(robot.controller_at, STATE_STALE_S) or not robot.controller_active:
            if not (allow_mode_switch and self.modes is not None and self.modes.can_select("jtc")):
                return f"轨迹控制器 {self.controller} 未激活"
        if self._enable_busy:
            return "正在切换使能"
        return None

    def bounds(self) -> list[tuple[float, float]]:
        bounds = []
        for joint in self.model.joints:
            margin = (
                self.config.prismatic_limit_margin if joint.prismatic else self.config.limit_margin)
            bounds.append((joint.lower + margin, joint.upper - margin))
        return bounds

    def _check_target(self, target: Mapping[str, float]) -> tuple[float, ...]:
        if self.model is None:
            raise ConsoleError("model_unavailable", self.model_error)
        if set(target) != set(self.joint_names):
            raise ConsoleError("bad_target", "目标必须包含全部受控关节")
        values = []
        for (lower, upper), joint in zip(self.bounds(), self.model.joints):
            name = joint.name
            value = target[name]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ConsoleError("bad_target", f"{name} 目标不是数字")
            value = float(value)
            if not math.isfinite(value) or not lower <= value <= upper:
                raise ConsoleError(
                    "target_out_of_range",
                    f"{name} 目标 {_show(joint, value)} 超出允许范围 "
                    f"[{_show(joint, lower)}, {_show(joint, upper)}]",
                )
            values.append(value)
        return tuple(values)

    def _limits(self, gear: Gear, start, target) -> Limits:
        """Gear limits, capped by the Robot Model velocity of every moving joint."""
        moving_revolute = any(
            not joint.prismatic and abs(goal - origin) > 1e-9
            for joint, origin, goal in zip(self.model.joints, start, target)
        )
        moving_prismatic = any(
            joint.prismatic and abs(goal - origin) > 1e-9
            for joint, origin, goal in zip(self.model.joints, start, target)
        )
        velocity = math.inf if moving_prismatic and not moving_revolute else gear.limits.velocity
        acceleration = math.inf if moving_prismatic and not moving_revolute else gear.limits.acceleration
        jerk = gear.limits.jerk
        distance = max(abs(goal-origin) for origin, goal in zip(start, target))
        for joint, origin, goal in zip(self.model.joints, start, target):
            delta = abs(goal-origin)
            if delta <= 1e-9:
                continue
            if joint.prismatic:
                if gear.prismatic_limits is None:
                    raise ConsoleError("missing_prismatic_limits", "移动关节需要配置米制速度和加速度")
                ratio = distance / delta
                metric_velocity = min(joint.velocity, gear.prismatic_limits.velocity)
                if not moving_revolute and moving_prismatic:
                    velocity = min(velocity, metric_velocity)
                else:
                    velocity = min(velocity, metric_velocity * ratio)
                acceleration = min(acceleration, gear.prismatic_limits.acceleration * ratio)
                if gear.prismatic_limits.jerk is not None:
                    jerk = min(jerk, gear.prismatic_limits.jerk * ratio)
            else:
                velocity = min(velocity, joint.velocity)
        return Limits(velocity, acceleration, jerk)

    # ------------------------------------------------------------------ commands
    def preview(self, target: Mapping[str, float], gear_name: str) -> dict:
        with self._lock:
            gear = self.config.gear(gear_name)
            goal = self._check_target(target)
            start = self._measured()
            plan = plan_move(start, goal, self._limits(gear, start, goal))
            return {
                "duration_s": plan.duration,
                "max_delta_deg": max(
                    [math.degrees(abs(g - s)) for j, s, g in zip(self.model.joints, start, goal)
                     if not j.prismatic] or [0.0]),
                "max_delta_mm": max(
                    [1000.0 * abs(g - s) for j, s, g in zip(self.model.joints, start, goal)
                     if j.prismatic] or [0.0]),
                "gear": gear.name,
            }

    def preview_target(self, target, gear_name):
        with self._lock:
            preview = self.preview(target, gear_name)
            model = self.model
            goal = {name: float(target[name]) for name in self.joint_names}
            positions = dict(self.robot.positions)
        # Mesh loading and distance queries must not hold the feedback/lease lock.
        collision = self.target_collision.inspect(model, goal, positions)
        with self._lock:
            if self.model.source_sha256 != model.source_sha256:
                raise ConsoleError("target_changed", "模型已变化，请重新预览目标")
        # Small feedback jitter on a held arm must not invalidate an unchanged warning.
        review = [model.source_sha256, goal, gear_name, collision['status'], collision.get('links')]
        review_id = hashlib.sha256(json.dumps(review, sort_keys=True).encode()).hexdigest()
        return dict(preview, collision=collision, target_review_id=review_id, model_sha256=model.source_sha256)

    def execute(
        self, session: str, target: Mapping[str, float], gear_name: str, label: str = "",
        *, _sequence: Optional[dict] = None, target_review_id=None,
    ) -> dict:
        if target_review_id is not None:
            checked = self.preview_target(target, gear_name)
            if target_review_id != checked["target_review_id"]:
                raise ConsoleError("target_changed", "目标、模型或碰撞结果已变化，请重新预览")
        if self.modes is not None and _sequence is None:
            with self._lock:
                self._require_lease(session)
                if self._execution is not None or self._sequence is not None or self._mode_busy:
                    raise ConsoleError("busy", "上一段运动或切换尚未结束")
                reason = self._motion_ready(allow_mode_switch=True)
                if reason:
                    raise ConsoleError("not_ready", reason)
                if self.preview(target, gear_name)["duration_s"] <= 0:
                    raise ConsoleError("no_motion", "目标与当前位置相同")
        with self._select_mode(session, "jtc", continuation=_sequence is not None):
            with self._lock:
                self._require_lease(session)
                if target_review_id is not None and checked["model_sha256"] != self.model.source_sha256:
                    raise ConsoleError("target_changed", "模型已变化，请重新预览目标")
                if self._execution is not None or self._sequence is not _sequence:
                    raise ConsoleError("busy", "上一段运动或序列尚未结束")
                reason = self._motion_ready()
                if reason:
                    raise ConsoleError("not_ready", reason)
                gear = (self._sequence_gear(gear_name, _sequence["workflow"])
                        if _sequence is not None else self.config.gear(gear_name))
                goal = self._check_target(target)
                start = self._measured()
                if _sequence is not None and _sequence.get("workflow"):
                    _sequence["workflow"].preflight()
                    _sequence["workflow"].fixed_check(start)
                plan = plan_move(start, goal, self._limits(gear, start, goal))
                if plan.duration <= 0.0:
                    raise ConsoleError("no_motion", "目标与当前位置相同")
                started = self._clock() + self.config.start_delay
                execution = _Execution("move", plan, gear, started, 0.0, label)
                if _sequence is None and CURRENT_OPERATION.get():
                    execution.operation = CURRENT_OPERATION.get().defer()
                self._reserve_motion(session, continuation=_sequence is not None)
                self._execution = execution
                self._last_result = ""
            # Preserve each cubic phase, without filling the startup lead with
            # thousands of redundant samples and ROS message conversions.
            self._send(execution, plan.bounded_points(self.config.sample_period, 32))
            return {"duration_s": plan.duration}

    def goto_pose(self, session: str, name: str, gear_name: str) -> dict:
        try:
            values = self._pose_store().get(name)
        except PoseError as exc:
            raise ConsoleError("bad_pose", str(exc)) from exc
        return self.execute(session, dict(zip(self.joint_names, values)), gear_name, name)

    def _sequence_gear(self, name: str, workflow) -> Gear:
        """Only the verified package observer can provide a sequence-local gear."""
        extra = getattr(workflow, "experiment_gears", {})
        if name not in extra:
            return self.config.gear(name)
        gear = extra[name]
        if (not re.fullmatch(r"exp_[a-zA-Z0-9_-]{1,60}", name)
                or not isinstance(gear, Gear) or gear.name != name or gear.prismatic_limits is not None
                or any(g.name == name for g in self.config.gears)):
            raise ConsoleError("bad_gear", "实验专属档位无效，或与现场档位或移动轴限制冲突")
        return gear

    def run_sequence(
        self, session: str, names: Sequence[str], gear_name: str, dwell_s: float = 0.0,
        *, steps: Optional[Sequence[dict]] = None, _workflow=None,
    ) -> dict:
        """Go to saved poses one after another; every step passes the normal checks.

        All poses are validated first. A stop, a failed step, a lost lease or a lost
        enable ends the sequence. Already-reached poses also receive the selected dwell.
        Dwell starts at successful completion and includes the final pose.
        """
        # Normalize legacy uniform sequences and per-step requests before any motion.
        if steps is None:
            if not isinstance(names, (list, tuple)):
                raise ConsoleError("bad_sequence", "序列位姿必须是列表")
            steps = [{"name": name, "gear": gear_name, "dwell_s": dwell_s} for name in names]
        if not isinstance(steps, (list, tuple)) or not steps:
            raise ConsoleError("bad_sequence", "请选择至少一个位姿")
        if len(steps) > MAX_SEQUENCE:
            raise ConsoleError("bad_sequence", f"序列最多 {MAX_SEQUENCE} 个位姿")
        normalized = []
        for index, step in enumerate(steps, start=1):
            if (not isinstance(step, dict) or not isinstance(step.get("name"), str)
                    or not isinstance(step.get("gear"), str)):
                raise ConsoleError("bad_sequence", f"第 {index} 段需要位姿名称和档位")
            dwell = step.get("dwell_s", 0)
            if (isinstance(dwell, bool) or not isinstance(dwell, (int, float))
                    or not math.isfinite(dwell) or dwell < 0):
                raise ConsoleError("bad_dwell", f"第 {index} 段停留时间必须为非负有限秒数")
            gear = self._sequence_gear(step["gear"], _workflow)
            normalized.append({"name": step["name"], "gear": step["gear"], "dwell_s": float(dwell)})
            if _workflow is not None:
                normalized[-1]["target"] = dict(step["target"])
                if gear.name in getattr(_workflow, "experiment_gears", {}):
                    normalized[-1]["experiment_velocity_deg_s"] = math.degrees(gear.limits.velocity)
        names = [step["name"] for step in normalized]
        with self._lock:
            self._require_lease(session)
            if self._execution is not None or self._sequence is not None or self._mode_busy:
                raise ConsoleError("busy", "上一段运动尚未结束")
            reason = self._motion_ready(allow_mode_switch=True)
            if reason:
                raise ConsoleError("not_ready", reason)
            for index, name in enumerate(names, start=1):
                try:
                    values = tuple(normalized[index-1]["target"][j] for j in self.joint_names) if _workflow is not None else self._pose_store().get(name)
                except PoseError as exc:
                    raise ConsoleError("bad_pose", f"第 {index} 个：{exc}") from exc
                try:
                    self._check_target(dict(zip(self.joint_names, values)))
                except ConsoleError as exc:
                    raise ConsoleError(exc.code, f"第 {index} 个「{name}」：{exc.message}") from exc
        with self._select_mode(session, "jtc"):
            with self._lock:
                self._require_lease(session)
                if self._execution is not None or self._sequence is not None:
                    raise ConsoleError("busy", "上一段运动尚未结束")
                reason = self._motion_ready()
                if reason:
                    raise ConsoleError("not_ready", reason)
                if _workflow is not None:
                    _workflow.preflight()
                    actual = self._measured()
                    if not _workflow.check_start(actual):
                        raise ConsoleError("start_changed", "模式切换后起点与审核不一致")
                self._reserve_motion(session)
                self._sequence = {
                    "session": session,
                    "names": tuple(str(name) for name in names),
                    "gear": normalized[0]["gear"],
                    "steps": normalized,
                    "index": 0,
                    "dwell_s": normalized[0]["dwell_s"],
                    "wait_until": None,
                    "workflow": _workflow,
                    "operation": CURRENT_OPERATION.get(),
                }
                if self._sequence["operation"]:
                    self._sequence["operation"].defer()
                self._last_result = ""
                sequence = self._sequence
            self._sequence_step(sequence)
            return {"total": len(names)}

    def _sequence_step(self, sequence: dict) -> None:
        # Keep identity validation and submission atomic with respect to stop/new run.
        with self._lock:
            if self._sequence is not sequence:
                return
            total = len(sequence["names"])
            if sequence["index"] >= total:
                self._sequence = None
                self._last_result = f"序列完成（{total} 个位姿）"
                if sequence.get("operation"):
                    sequence["operation"].finish("succeeded", self._last_result)
                if sequence.get("workflow"):
                    sequence["workflow"].finish(True, self._last_result)
                return
            index, name = sequence["index"], sequence["names"][sequence["index"]]
            step = sequence["steps"][index]
            sequence["gear"] = step["gear"]
            sequence["dwell_s"] = step["dwell_s"]
            label = f"{index + 1}/{total} {name}"
            try:
                if sequence.get("workflow"):
                    sequence["workflow"].step(index)
                    values = tuple(step["target"][j] for j in self.joint_names)
                else:
                    values = self._pose_store().get(name)
                self.execute(
                    sequence["session"], dict(zip(self.joint_names, values)),
                    sequence["gear"], label, _sequence=sequence,
                )
                return
            except (ConsoleError, PoseError, ValueError, OSError) as exc:
                if self._sequence is not sequence:
                    return
                if isinstance(exc, ConsoleError) and exc.code == "no_motion":
                    self._sequence_arrived(sequence)
                    return
                self._sequence = None
                message = exc.message if isinstance(exc, ConsoleError) else str(exc)
                self._last_result = f"序列中止（{label}）：{message}"
                if sequence.get("operation"):
                    sequence["operation"].finish("failed", self._last_result)
                if sequence.get("workflow"):
                    sequence["workflow"].finish(False, self._last_result)

    def _sequence_arrived(self, sequence: dict) -> None:
        # Called with the lock held, only after success or an already-reached pose.
        sequence["wait_until"] = self._clock() + sequence["dwell_s"]
        self._spawn(lambda: self._sequence_continue(sequence))

    def _sequence_continue(self, sequence: dict) -> None:
        while True:
            with self._lock:
                if self._sequence is not sequence:
                    return
                try:
                    self._require_lease(sequence["session"])
                    reason = self._motion_ready()
                    if reason:
                        raise ConsoleError("not_ready", reason)
                    self._measured()
                except ConsoleError as exc:
                    self._sequence = None
                    self._last_result = f"序列中止：{exc.message}"
                    if sequence.get("operation"):
                        sequence["operation"].finish("failed", self._last_result)
                    if sequence.get("workflow"):
                        sequence["workflow"].finish(False, self._last_result)
                    return
                remaining = sequence["wait_until"] - self._clock()
                if remaining <= 0:
                    sequence["index"] += 1
                    sequence["wait_until"] = None
                    self._sequence_step(sequence)
                    return
            # Non-RT worker; no lock held while waiting. Stop invalidates identity.
            self._wait(min(remaining, 0.1))

    def stop(self) -> dict:
        """Smooth stop on the current line; any authenticated client may request it."""
        with self._lock:
            self._stop_authority()
            cancelled = self._sequence is not None
            sequence_operation = self._sequence.get("operation") if cancelled else None
            if cancelled and self._sequence.get("workflow"):
                self._sequence["workflow"].finish(False, "Operator stop or authority loss")
            self._sequence = None
            execution = self._execution
            if execution is None or execution.kind == "stop":
                if sequence_operation:
                    sequence_operation.finish("cancelled", "序列已取消")
                if cancelled and execution is None:
                    self._last_result = "序列已取消"
                return {"stopping": execution is not None}
            period = self.config.sample_period
            now = execution.plan_time(self._clock())
            try:
                stop, cut, points = stopping_points(
                    execution.plan, now, self.config.stop_lead, period,
                    self._limits(execution.gear, execution.plan.origin, execution.plan.target)
                )
                stopping = _Execution(
                    "stop", stop, execution.gear, execution.started, cut, execution.label
                )
                stopping.operation = CURRENT_OPERATION.get()
                if stopping.operation:
                    stopping.operation.defer()
                stopping.interrupted = tuple(op for op in (execution.operation, sequence_operation) if op)
                for op in stopping.interrupted:
                    op.event("cancel_requested", message="等待停止执行结果")
            except ValueError as error:
                self._execution = None
                self._authority_unknown = True
                self._authority_outcome_at = self._clock()
                self._last_result = "停止规划失败；取消/保持及受限停止未确认"
                for op in (execution.operation, sequence_operation):
                    if op:
                        op.finish("unknown", self._last_result)
                try:
                    self._driver.cancel()
                except Exception as cancel_error:
                    raise ConsoleError("stop_cancel_unconfirmed", self._last_result) from cancel_error
                raise ConsoleError("stop_unrepresentable", self._last_result) from error
            self._execution = stopping
        self._send(stopping, points)
        return {"stopping": True, "duration_s": stop.duration}

    def _send(self, execution: _Execution, points) -> None:
        def done(success: bool, message: str) -> None:
            with self._lock:
                if self._execution is not execution:
                    return  # superseded (e.g. by a stop)
                if execution.operation:
                    execution.operation.finish("succeeded" if success else "failed", message)
                for op in execution.interrupted:
                    op.finish("cancelled" if success else "unknown", "已停止" if success else message)
                self._execution = None
                self._authority_outcome_at = self._clock()
                if execution.kind == "stop":
                    self._authority_unknown |= not success
                    self._last_result = "已停止" if success else f"停止失败：{message}"
                else:
                    self._last_result = "已到达" if success else f"运动未完成：{message}"
                    sequence = self._sequence
                    if sequence is not None:
                        if success:
                            self._sequence_arrived(sequence)
                        else:
                            self._sequence = None
                            self._last_result = f"序列中止（{execution.label}）：{message}"
                            if sequence.get("operation"):
                                sequence["operation"].finish("failed", self._last_result)
                            if sequence.get("workflow"):
                                sequence["workflow"].finish(False, self._last_result)
            if not success and execution.kind == "stop":
                self._driver.cancel()  # fall back to the controller's hold

        try:
            with self._lock:
                if self._execution is not execution:
                    return
                if execution.kind == "move":
                    self.authority.require(self._arm_permit)
                trace_options = {}
                if execution.kind == "stop":
                    trace_options["takeover_deadline"] = execution.started + execution.time_offset
                if execution.kind == "move" and self._sequence is not None and self._sequence.get("workflow"):
                    trace_options["trace"] = self._sequence["workflow"].for_submission()
                execution.started = self._driver.send(
                    self.joint_names, points, done, execution.started,
                    start_delay=self.config.start_delay if execution.kind == "move" else 0.0,
                    **trace_options,
                )
        except Exception as exc:  # noqa: BLE001 - report, never leave a phantom execution
            done(False, str(exc))
            raise ConsoleError("send_failed", f"轨迹发送失败：{exc}") from exc

    def save_pose(self, session: str, name: str, overwrite: bool) -> None:
        with self._lock:
            self._require_lease(session)
            if self._execution is not None or self._sequence is not None:
                raise ConsoleError("busy", "运动或序列中不能保存位姿")
            positions = self._measured()
        try:
            self._pose_store().save(name, positions, overwrite=overwrite)
        except PoseError as exc:
            raise ConsoleError("bad_pose", str(exc)) from exc

    def delete_pose(self, session: str, name: str) -> None:
        with self._lock:
            self._require_lease(session)
        try:
            self._pose_store().delete(name)
        except PoseError as exc:
            raise ConsoleError("bad_pose", str(exc)) from exc

    def _pose_store(self) -> PoseStore:
        if self.poses is None:
            raise ConsoleError("model_unavailable", self.model_error)
        return self.poses

    def begin_enable(self, session: str) -> None:
        with self._lock:
            self._require_lease(session)
            if self._mode_busy or self._execution is not None or self._sequence is not None:
                raise ConsoleError("busy", "运动或序列中不能切换使能")
            if self._enable_busy:
                raise ConsoleError("busy", "正在切换使能")
            self._reserve_motion(session)
            self._enable_busy = True

    def end_enable(self, *, confirmed=True) -> None:
        with self._lock:
            self._enable_busy = False
            self._authority_unknown |= not confirmed
            self._authority_outcome_at = self._clock()

    # ------------------------------------------------------------------ status
    def status(self, session: str) -> dict:
        with self._lock:
            self._expire_lease()
            robot, now = self.robot, self._clock()
            feedback_fresh = self._fresh(robot.feedback_at, self.config.max_feedback_age)
            execution = self._execution
            moving = None
            if execution is not None:
                elapsed = execution.plan_time(now)
                moving = {
                    "kind": execution.kind,
                    "label": execution.label,
                    "elapsed_s": elapsed,
                    "duration_s": execution.plan.duration,
                    "target": dict(zip(self.joint_names, execution.plan.target)),
                    "commanded": dict(
                        zip(self.joint_names, execution.plan.state(elapsed).positions)
                    ),
                }
            ready = None if self.model is None else self._motion_ready(allow_mode_switch=True)
            return {
                "lease": self._lease_status(session),
                "scope": (robot.capability or {}).get("scope", ""),
                "control_authority": self.authority.poll(self._permit_for(session)),
                "control_mode": self.modes.status() if self.modes else None,
                "model_error": self.model_error,
                "feedback_fresh": feedback_fresh,
                "vacuum_pressure": self._vacuum_pressure_status(now),
                "positions": {n: robot.positions.get(n) for n in self.joint_names},
                "enable": {
                    "state": robot.enable_state
                    if self._fresh(robot.enable_at, STATE_STALE_S)
                    else "DISCONNECTED",
                    "stage": robot.enable_stage,
                    "busy": self._enable_busy,
                },
                "controller": {
                    "name": self.controller,
                    "active": robot.controller_active
                    and self._fresh(robot.controller_at, STATE_STALE_S),
                },
                "mock": robot.mock,
                "motion_ready": ready is None and feedback_fresh and not self._mode_busy,
                "not_ready_reason": ready or ("" if feedback_fresh else "关节反馈超时"),
                "moving": moving,
                "sequence": None
                if self._sequence is None
                else {
                    "names": list(self._sequence["names"]),
                    "steps": [dict(step) for step in self._sequence["steps"]],
                    "index": self._sequence["index"],
                    "total": len(self._sequence["names"]),
                    "dwell_s": self._sequence["dwell_s"],
                    "dwelling": self._sequence["wait_until"] is not None,
                    "dwell_remaining_s": max(0.0, (self._sequence["wait_until"] or now) - now),
                },
                "last_result": self._last_result,
            }

    def static_info(self) -> dict:
        with self._lock:
            return {
                "controller": self.controller,
                "joints": [
                    {"name": j.name, "lower": lo, "upper": hi, "model_velocity": j.velocity,
                     "kind": j.kind}
                    for j, (lo, hi) in zip(self.model.joints, self.bounds())
                ]
                if self.model
                else [],
                "gears": [
                    {
                        "name": g.name,
                        "label": g.label,
                        "velocity_deg_s": math.degrees(g.limits.velocity),
                        "acceleration_deg_s2": math.degrees(g.limits.acceleration),
                        "jerk_deg_s3": math.degrees(g.limits.jerk),
                    }
                    for g in self.config.gears
                ],
                "poses": self.poses.list() if self.poses else [],
                "arm_links": list(self.model.arm_links) if self.model else [],
            }


def _show(joint, value: float) -> str:
    """A joint value in the page unit: degrees, or millimetres for prismatic joints."""
    return f"{value * 1000.0:.0f} mm" if joint.prismatic else f"{math.degrees(value):.1f}°"
