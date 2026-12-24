"""Arm operations, independent of HTTP and WebSocket transport."""

from typing import Optional
from .console_types import ConsoleError
from . import received_batches

RESET_OK_STAGES = {"success", "already_clear"}
RESET_HINTS = {
    "restart_required": "控制器状态无法确认，需要重启控制栈（工控机上 arm restart）",
    "operation_in_progress": "另一项操作进行中，稍后再试",
    "fault_reset_timeout": "复位后仍有轴未回到禁止合闸，检查首故障轴和实体安全链",
    "preempted_by_disable": "被失能请求打断，稍后再试",
}


class ArmCommands:
    def __init__(self, console, operators, set_enabled, reset_fault, vacuum, receiver, entry="arm",
                 battery_keys=None):
        self.entry = entry
        self.console, self._operators = console, operators
        self._set_enabled, self._reset_fault = set_enabled, reset_fault
        self._vacuum, self.receiver = vacuum, receiver
        self._battery_keys = battery_keys

    def _batch_receiver(self):
        if self.entry != "arm":
            raise ValueError("请在关节控制页核对接收批次")
        return self.receiver()

    def _preview_sequence(self, body):
        if "received_id" in body:
            return received_batches.preview(self._batch_receiver(), body["steps"], body["received_id"])
        return self.console.preview_sequence(body.get("steps"))

    def command(self, kind: str, connection: str, body: dict) -> Optional[dict]:
        console = self.console
        if kind == "vacuum":
            if self._vacuum is None:
                raise ConsoleError("vacuum_unavailable", "未启用 ROS 真空控制")
            status = console.status(connection)
            if status["lease"] != "you":
                raise ConsoleError("lease_required", "请先获取控制权")
            if status["moving"] or status["sequence"] or status["enable"]["busy"]:
                raise ConsoleError("busy", "请等待当前运动、序列或使能操作结束")
            return self._vacuum.set_output(body["output"], body["enabled"], body["expected"])
        if kind == "vacuum_speed":
            if self._vacuum is None or not hasattr(self._vacuum, "set_speed"):
                raise ConsoleError("vacuum_speed_unavailable", "未配置真空泵调速接口")
            status = console.status(connection)
            if status["lease"] != "you":
                raise ConsoleError("lease_required", "请先获取控制权")
            if status['moving'] or status['sequence'] or status['enable']['busy']:
                raise ConsoleError('busy', '请等待当前运动、序列或使能操作结束')
            return self._vacuum.set_speed(body["pump"], body["voltage"])
        if kind == "battery_key":
            # ELECTRI-270: power-off for a pack swap is allowed while enabled; the PLC node guards it.
            if self._battery_keys is None:
                raise ConsoleError("battery_key_unavailable", "未配置电池 Key 控制")
            status = console.status(connection)
            if status["lease"] != "you":
                raise ConsoleError("lease_required", "请先获取控制权")
            if status["moving"] or status["sequence"] or status["enable"]["busy"]:
                raise ConsoleError("busy", "请等待当前运动、序列或使能操作结束")
            return self._battery_keys.request(body["side"], body["action"])
        if kind == "acquire":
            if not self._operators.may_acquire("arm", connection):
                raise ConsoleError("lease_busy", "另一位操作员正在操作其他页面")
            console.acquire(connection)
        elif kind == "release":
            console.release(connection)
        elif kind == "set_control_mode":
            if self.entry != 'arm':
                raise ConsoleError("mode_entry", "请在关节控制页切换控制器模式")
            if console.modes is None:
                raise ConsoleError("mode_unavailable", "未提供控制模式切换服务")
            return console.modes.switch_manual(connection, body["mode"])
        elif kind == "preview":
            if self.entry == "arm" and body.get("check_collision") is True:
                return console.preview_target(body["target"], body["gear"])
            return console.preview(body["target"], body["gear"])
        elif kind == "preview_sequence":
            return self._preview_sequence(body)
        elif kind == "review_received_poses":
            return received_batches.review(self._batch_receiver(), connection, body)
        elif kind == "review_pose":
            return console.review_pose(connection, body['name'])
        elif kind == "execute":
            if self.entry == "arm" and console.target_collision.configured and not body.get("target_review_id"):
                raise ConsoleError("target_review_required", "未收到碰撞检查结果，请刷新关节目标页后重新预览")
            if self.entry == "arm" and "target_review_id" in body:
                return console.execute(connection, body["target"], body["gear"],
                                       target_review_id=body["target_review_id"])
            return console.execute(connection, body["target"], body["gear"])
        elif kind == "stop":
            return console.stop()
        elif kind == "goto_pose":
            return console.goto_pose(connection, body["name"], body["gear"])
        elif kind == "run_experiment_package":
            receiver = self.receiver()
            if receiver is None:
                raise ValueError("实验包接收未配置")
            if set(body) != {"package_id", "request_id"}:
                raise ValueError("只接受已接收包编号与幂等请求编号")
            return receiver.start(connection, body["package_id"], body["request_id"])
        elif kind == "run_sequence":
            if 'received_id' in body and not body.get('preview_id'):
                raise ValueError("请先预览接收批次")
            if body.get('preview_id') is not None:
                current = self._preview_sequence(body)
                if not current['valid'] or current['preview_id'] != body['preview_id']:
                    raise ConsoleError('sequence_changed', '序列或位姿已变化，请重新预览')
            return console.run_sequence(
                connection,
                body.get("names", []),
                body.get("gear", ""),
                body.get("dwell_s", 0),
                steps=body.get("steps"),
            )
        elif kind == "save_pose":
            console.save_pose(connection, body["name"], bool(body.get("overwrite", False)))
        elif kind == "delete_pose":
            console.delete_pose(connection, body["name"])
        elif kind == "enable":
            enabled = body["enabled"]
            if not isinstance(enabled, bool):
                raise TypeError("enabled must be a boolean")
            console.begin_enable(connection)
            confirmed = False
            try:
                result = self._set_enabled(enabled)
                confirmed = True
            finally:
                console.end_enable(confirmed=confirmed)
            if not result["accepted"]:
                raise ConsoleError("enable_rejected", result["message"] or "使能请求被拒绝")
            return result
        elif kind == "reset_fault":
            if self._reset_fault is None:
                raise ConsoleError("reset_unavailable", "故障复位不可用")
            console.begin_enable(connection)
            confirmed = False
            try:
                result = self._reset_fault()
                confirmed = True
            finally:
                console.end_enable(confirmed=confirmed)
            if not result["ok"] or result["stage"] not in RESET_OK_STAGES:
                hint = RESET_HINTS.get(result["stage"], "")
                joint = f"，关节 {result['failed_joint']}" if result.get("failed_joint") else ""
                raise ConsoleError(
                    "reset_rejected",
                    f"故障复位未完成：{result['stage']}{joint}。{hint}".rstrip("。") + "。",
                )
            return result
        else:
            raise ConsoleError("not_found", "未知操作")
        return None
