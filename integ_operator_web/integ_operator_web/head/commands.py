"""Head operations and shared-scope exclusion, independent of the web transport."""

import threading
from typing import Optional
from .console import HeadError

RESET_OK_STAGES = {"success", "already_clear"}


class HeadCommands:
    def __init__(self, console, operators, set_enabled, reset_fault, arm_control):
        self.console, self._operators = console, operators
        self._set_enabled, self._reset_fault = set_enabled, reset_fault
        self._arm_control = arm_control
        self._operation = threading.Lock()

    @property
    def busy(self):
        return self._operation.locked()

    def _require_lease(self, connection: str) -> None:
        if self.console.lease_holder != connection:
            raise HeadError("lease_required", "未持有头部控制权")

    def _exclusive(self, call):
        if not self._operation.acquire(blocking=False):
            raise HeadError("busy", "上一项使能/复位操作尚未完成")
        try:
            return call()
        finally:
            self._operation.release()

    def _scope_call(self, connection, call):
        permit, confirmed = None, False
        try:
            if self._arm_control is not None:
                permit = self._arm_control.begin_scope_operation('head', connection)
            result = self._exclusive(call)
            confirmed = True
            return result
        except Exception as exc:
            if hasattr(exc, 'code') and not isinstance(exc, HeadError):
                raise HeadError(exc.code, str(exc)) from exc
            raise
        finally:
            if permit is not None:
                self._arm_control.end_scope_operation(permit, confirmed=confirmed)

    def command(self, kind: str, connection: str, body: dict) -> Optional[dict]:
        console = self.console
        if kind == "acquire":
            if not self._operators.may_acquire("head", connection):
                raise HeadError("lease_busy", "另一位操作员正在操作其他页面")
            console.acquire(connection)
        elif kind == "release":
            console.release(connection)
        elif kind == "move":
            if self._operation.locked():
                raise HeadError("busy", "正在切换使能")
            return console.move(connection, body["target"])
        elif kind == "hold":
            return console.hold()
        elif kind == "enable":
            enabled = body["enabled"]
            if not isinstance(enabled, bool):
                raise TypeError("enabled must be a boolean")
            self._require_lease(connection)
            result = self._scope_call(connection, lambda: self._set_enabled(enabled))
            if not result["accepted"]:
                raise HeadError("enable_rejected", result["message"] or "使能请求被拒绝")
            return result
        elif kind == "reset_fault":
            self._require_lease(connection)
            result = self._scope_call(connection, self._reset_fault)
            if not result["ok"] or result["stage"] not in RESET_OK_STAGES:
                raise HeadError("reset_rejected", f"故障复位未完成：{result['stage']}")
            return result
        else:
            raise HeadError("not_found", "未知操作")
        return None
