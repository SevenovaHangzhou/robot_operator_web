"""Head request progress, updated by Action results without taking the console lock."""

from copy import deepcopy
import threading
import uuid

from ..audit import CURRENT_OPERATION


class HeadExecution:
    def __init__(self, clock):
        self.clock, self.lock, self.current = clock, threading.RLock(), None

    def submit(self, publish, positions, target, kind):
        operation = CURRENT_OPERATION.get()
        if operation:
            operation.defer()
        record = {"id": operation.id if operation else uuid.uuid4().hex,
                  "kind": kind, "state": "submitting", "message": "正在提交",
                  "target": dict(target), "started_at": self.clock()}
        with self.lock:
            self.current = record

        def finish(state, message):
            with self.lock:
                record.update(state=state, message=message, ended_at=self.clock())
            if operation:
                operation.finish(state, message)

        try:
            future = publish(positions)
        except Exception as exc:
            code = getattr(exc, "code", "")
            finish("unknown" if not code or any(word in code for word in ("timeout", "unknown", "unconfirmed")) else "failed", str(exc))
            raise
        with self.lock:
            record.update(state="executing", message="请求已接受，等待执行结果")
        if future is None:
            # A backend without a result channel must never claim completion.
            return

        def result(done):
            try:
                outcome = done.result()
                finish(outcome["state"], outcome["message"])
            except Exception as exc:
                finish("unknown", f"执行结果待确认：{exc}")
        future.add_done_callback(result)

    def snapshot(self):
        with self.lock:
            if self.current is None:
                return None
            result = deepcopy(self.current)
        result["elapsed_s"] = max(0.0, result.get("ended_at", self.clock()) - result["started_at"])
        return result
