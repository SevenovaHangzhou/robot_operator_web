"""Append-only operator audit log (JSON lines) for run timelines (Runtime-LOG reads it).

One line per command event: wall time, ROS domain, action, sanitised arguments, outcome and a
short random alias per browser session. The token and the session value are never written. Failures to
write never affect the command.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import threading
import time
import uuid
from collections import deque
from contextvars import ContextVar
from copy import deepcopy
from typing import Optional

DEFAULT_AUDIT = Path.home() / ".ros/log/integ_operator_web/audit.jsonl"
# Arguments worth keeping per action; anything else in the request body is dropped.
KEPT = {
    "target",
    "gear",
    "name",
    "names",
    "enabled",
    "overwrite",
    "op",
    "modules",
    "slew_deg_s",
    "accel_deg_s2",
    "jerk_deg_s3",
    "alignment_deg",
    "release_deg",
    "mode", "output", "expected", "dwell_s", "steps", "package_id", "request_id",
    "pump", "voltage",
    "model_sha256", "scope", "joint_names",
}

CURRENT_OPERATION = ContextVar("operator_operation", default=None)


class Operation:
    """One request and its later outcome; safe to retain in an Action callback."""

    def __init__(self, audit, action, body, **identity):
        self.audit, self.action, self.body, self.identity = audit, action, deepcopy(body), identity
        self.id = uuid.uuid4().hex
        self.deferred = self.finished = False
        self.lock = threading.RLock()
        self.event("requested")

    def event(self, phase, *, ok=True, message="", error=""):
        self.audit.record(self.action, self.body, ok=ok, message=message, error=error,
                          operation_id=self.id, phase=phase, **self.identity)

    def defer(self):
        with self.lock:
            self.deferred = True
        return self

    def finish(self, phase, message="", error=""):
        with self.lock:
            if self.finished:
                return
            self.finished = True
            self.event(phase, ok=phase == "succeeded", message=message, error=error)

    def reply(self, reply):
        with self.lock:
            if self.finished:
                return
            if not reply["ok"]:
                code = reply.get("error", "")
                self.finish("unknown" if any(s in code for s in ("timeout", "unknown", "unconfirmed"))
                            else "failed", reply.get("message", ""), code)
            elif self.deferred:
                self.event("accepted")
            else:
                self.finish("succeeded", reply.get("message", ""))


class AuditLog:
    def __init__(self, path: Optional[Path]):
        self.path = path
        self.lock = threading.Lock()
        self.domain = os.environ.get("ROS_DOMAIN_ID", "0")
        self._aliases: dict[str, str] = {}
        self._recent = deque(maxlen=200)
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)

    def record(
        self,
        action: str,
        body: dict,
        *,
        ok: bool,
        error: str = "",
        message: str = "",
        session: Optional[str] = None,
        client: str = "",
        request_id=None,
        operation_id: str = "",
        phase: str = "",
    ) -> None:
        entry = {
            "ts": round(time.time(), 6),
            "domain": self.domain,
            "pid": os.getpid(),
            "action": action,
            "args": {key: body[key] for key in KEPT if key in body},
            "ok": ok,
        }
        if error:
            entry["error"] = error
        if message:
            entry["message"] = message[:200]
        if session:
            entry["session"] = self._aliases.setdefault(session, uuid.uuid4().hex[:8])
        if client:
            entry["client"] = client
        if request_id is not None:
            entry["request_id"] = request_id
        if operation_id:
            entry["operation_id"] = operation_id
        if phase:
            entry["phase"] = phase
        line = json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n"
        with self.lock:
            self._recent.append(json.loads(line))
        if self.path is None:
            return
        try:
            with self.lock, self.path.open("a", encoding="utf-8") as stream:
                stream.write(line)
        except OSError:
            pass

    def recent(self):
        with self.lock:
            return deepcopy(list(self._recent))
