"""Arm console core: admission checks, planning, execution state. No ROS imports.

The console is a FollowJointTrajectory client. It never writes drive words, never
enables on its own. Mode selection uses the shared arm reservation. Every check runs on the server;
the browser only proposes targets.
"""

from __future__ import annotations

import hashlib
import json
import math
import threading
import time
from typing import Callable, Mapping, Optional

from .console_types import (
    STATE_STALE_S,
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
from ..audit import CURRENT_OPERATION
from .trajectory import Limits, plan_move, stopping_points


class ArmConsole(ArmLease):
    def __init__(
        self,
        config: ConsoleConfig,
        controller: str,
        driver: Driver,
        *,
        robot_id="",
        clock: Callable[[], float] = time.monotonic,
        authority=None,
    ) -> None:
        self.robot_id = robot_id
        self.config = config
        self.controller = controller
        self._driver = driver
        self._clock = clock
        self._lock = threading.RLock()
        self.robot = Robot()
        self.target_collision = TargetCollision()
        self._vacuum_pressure: dict[str, dict] = {}
        self.model: Optional[ArmModel] = None
        self.model_error = "等待机器人模型"
        self._execution: Optional[_Execution] = None
        self._last_result = ""
        self._init_lease(authority)
        self._enable_busy = False

    # ------------------------------------------------------------------ inputs
    def set_model(self, model: ArmModel) -> None:
        with self._lock:
            if self.model is not None and self.model.joints != model.joints:
                raise ConsoleError("model_changed", "机器人模型关节已变化，请重启操作台")
            self.model = model
            self.model_error = ""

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
        velocity = gear.limits.velocity
        acceleration, jerk = gear.limits.acceleration, gear.limits.jerk
        distance = max(abs(goal-origin) for origin, goal in zip(start, target))
        for joint, origin, goal in zip(self.model.joints, start, target):
            delta = abs(goal-origin)
            if delta <= 1e-9:
                continue
            if joint.prismatic:
                if gear.prismatic_limits is None:
                    raise ConsoleError("missing_prismatic_limits", "移动关节需要明确配置米制速度、加速度和 jerk")
                # The path uses the largest numerical displacement. Divide by
                # this axis's direction to obtain consistent path-unit bounds.
                ratio = distance / delta
                velocity = min(velocity, min(joint.velocity, gear.prismatic_limits.velocity)*ratio)
                acceleration = min(acceleration, gear.prismatic_limits.acceleration*ratio)
                jerk = min(jerk, gear.prismatic_limits.jerk*ratio)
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
        self, session: str, target: Mapping[str, float], gear_name: str,
        *, target_review_id=None,
    ) -> dict:
        if target_review_id is not None:
            checked = self.preview_target(target, gear_name)
            if target_review_id != checked["target_review_id"]:
                raise ConsoleError("target_changed", "目标、模型或碰撞结果已变化，请重新预览")
        if self.modes is not None:
            with self._lock:
                self._require_lease(session)
                if self._execution is not None or self._mode_busy:
                    raise ConsoleError("busy", "上一段运动或切换尚未结束")
                reason = self._motion_ready(allow_mode_switch=True)
                if reason:
                    raise ConsoleError("not_ready", reason)
                if self.preview(target, gear_name)["duration_s"] <= 0:
                    raise ConsoleError("no_motion", "目标与当前位置相同")
        with self._select_mode(session, "jtc"):
            with self._lock:
                self._require_lease(session)
                if target_review_id is not None and checked["model_sha256"] != self.model.source_sha256:
                    raise ConsoleError("target_changed", "模型已变化，请重新预览目标")
                if self._execution is not None:
                    raise ConsoleError("busy", "上一段运动尚未结束")
                reason = self._motion_ready()
                if reason:
                    raise ConsoleError("not_ready", reason)
                gear = self.config.gear(gear_name)
                goal = self._check_target(target)
                start = self._measured()
                plan = plan_move(start, goal, self._limits(gear, start, goal))
                if plan.duration <= 0.0:
                    raise ConsoleError("no_motion", "目标与当前位置相同")
                started = self._clock() + self.config.start_delay
                execution = _Execution("move", plan, gear, started)
                if CURRENT_OPERATION.get():
                    execution.operation = CURRENT_OPERATION.get().defer()
                self._reserve_motion(session)
                self._execution = execution
                self._last_result = ""
            # Preserve each cubic phase, without filling the startup lead with
            # thousands of redundant samples and ROS message conversions.
            self._send(execution, plan.bounded_points(self.config.sample_period, 32))
            return {"duration_s": plan.duration}

    def stop(self) -> dict:
        """Smooth stop on the current line; any authenticated client may request it."""
        with self._lock:
            self._stop_authority()
            execution = self._execution
            if execution is None or execution.kind == "stop":
                return {"stopping": execution is not None}
            period = self.config.sample_period
            now = execution.plan_time(self._clock())
            try:
                stop, cut, points = stopping_points(
                    execution.plan, now, self.config.stop_lead, period,
                    self._limits(execution.gear, execution.plan.origin, execution.plan.target)
                )
                stopping = _Execution("stop", stop, execution.gear, execution.started, cut)
                stopping.operation = CURRENT_OPERATION.get()
                if stopping.operation:
                    stopping.operation.defer()
                stopping.interrupted = (execution.operation,) if execution.operation else ()
                for op in stopping.interrupted:
                    op.event("cancel_requested", message="等待停止执行结果")
            except ValueError as error:
                self._execution = None
                self._authority_unknown = True
                self._authority_outcome_at = self._clock()
                self._last_result = "停止规划失败；取消/保持及受限停止未确认"
                if execution.operation:
                    execution.operation.finish("unknown", self._last_result)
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
            if not success and execution.kind == "stop":
                self._driver.cancel()  # fall back to the controller's hold

        try:
            with self._lock:
                if self._execution is not execution:
                    return
                if execution.kind == "move":
                    self.authority.require(self._arm_permit)
                send_options = {}
                if execution.kind == "stop":
                    send_options["takeover_deadline"] = execution.started + execution.time_offset
                execution.started = self._driver.send(
                    self.joint_names, points, done, execution.started,
                    start_delay=self.config.start_delay if execution.kind == "move" else 0.0,
                    **send_options,
                )
        except Exception as exc:  # noqa: BLE001 - report, never leave a phantom execution
            done(False, str(exc))
            raise ConsoleError("send_failed", f"轨迹发送失败：{exc}") from exc

    def begin_enable(self, session: str) -> None:
        with self._lock:
            self._require_lease(session)
            if self._mode_busy or self._execution is not None:
                raise ConsoleError("busy", "运动中不能切换使能")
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
                "arm_links": list(self.model.arm_links) if self.model else [],
            }


def _show(joint, value: float) -> str:
    """A joint value in the page unit: degrees, or millimetres for prismatic joints."""
    return f"{value * 1000.0:.0f} mm" if joint.prismatic else f"{math.degrees(value):.1f}°"
