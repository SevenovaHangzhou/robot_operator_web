"""Web facade for the single vacuum IO service; no device connections in HTTP threads."""

from pathlib import Path
import runpy
import threading
import time

from .console import ConsoleError


class VacuumControl:
    def __init__(self, script: Path, clock=time.monotonic, *, pumps=None):
        self._pumps = pumps
        self._tool = runpy.run_path(str(script))
        if not all(
            name in self._tool for name in ("service_status", "service_set", "ServiceError")
        ):
            raise RuntimeError("vacuum CLI must support the persistent IO service")
        self._lock = threading.Lock()

    @staticmethod
    def unknown(message):
        return {
            "configured": True,
            "valid": False,
            "busy": False,
            "outputs": {k: None for k in ("pump", "left", "right")},
            "sample_age_s": None,
            "message": message,
        }

    def status(self):
        try:
            # Cached daemon state only; the browser does not drive the hardware poll rate.
            status = self._tool["service_status"]()
            if self._pumps is not None and status.get("valid"):
                bits = self._pumps.outputs()
                if bits and any(bits.values()) == status["outputs"].get("pump"):
                    status = {**status, "outputs": {**status["outputs"], **bits}}
            return status
        except (OSError, RuntimeError, ValueError) as exc:
            return self.unknown(str(exc))

    def set_output(self, output, enabled, expected):
        single = output in ("left_pump", "right_pump")
        if not single and output not in ("pump", "left", "right"):
            raise ValueError("invalid vacuum output")
        if single and (enabled is not True or expected is not False):
            raise ValueError("individual pumps only support start")
        if type(enabled) is not bool or type(expected) is not bool:
            raise ValueError("enabled and expected must be booleans")
        if enabled == expected:
            raise ValueError("expected must be the opposite of enabled")
        if not self._lock.acquire(blocking=False):
            raise ConsoleError("vacuum_busy", "真空 IO 正在通信，请稍后重试")
        try:
            if single:
                status = self.status()
                if (self._pumps is None or not status.get("valid") or status.get("busy")
                        or status["outputs"].get(output) is not False):
                    raise ConsoleError("vacuum_unavailable", "请等待有效的泵状态")
                self._pumps.start(output)
                return {"vacuum": self.status(), "message": "PLC 已确认启动输出"}
            result = self._tool["service_set"](output, enabled, expected)
            return {"vacuum": result["vacuum"], "message": result["message"]}
        except self._tool["ServiceError"] as exc:
            raise ConsoleError(exc.code, str(exc)) from exc
        finally:
            self._lock.release()
