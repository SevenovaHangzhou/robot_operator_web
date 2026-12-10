"""Battery pack Key power-off through plc_io_modbus (ELECTRI-270); blocking calls from worker threads.

The PLC node owns the Key outputs and enforces the guards (one pulse per pack until `replaced`,
never both packs, release verified). This facade only reports its latched state and forwards
explicit operator requests; it never retries a power-off.
"""

from __future__ import annotations

import json
import threading
import time

from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
from std_msgs.msg import String
from std_srvs.srv import Trigger

NODE = "/plc_io_modbus"
SIDES = ("left", "right")
ACTIONS = ("power_off", "replaced")
# 500 ms pulse plus up to five verified releases and the Modbus timeout.
CALL_TIMEOUT_S = 8.0


class BatteryKeys:
    def __init__(self, node, callback_group, error) -> None:
        self._error = error
        self._lock = threading.Lock()
        self._state = None
        self._received_at = None
        self._clients = {
            (side, action): node.create_client(
                Trigger, f"{NODE}/battery/{side}/{action}", callback_group=callback_group
            )
            for side in SIDES
            for action in ACTIONS
        }
        latched = QoSProfile(
            depth=1,
            reliability=ReliabilityPolicy.RELIABLE,
            durability=DurabilityPolicy.TRANSIENT_LOCAL,
        )
        node.create_subscription(
            String,
            f"{NODE}/battery/power_off_state",
            self._on_state,
            latched,
            callback_group=callback_group,
        )

    def _on_state(self, message: String) -> None:
        try:
            state = json.loads(message.data)
        except ValueError:
            return
        with self._lock:
            self._state = {side: bool(state.get(f"{side}_powered_off")) for side in SIDES}
            self._received_at = time.monotonic()

    def status(self) -> dict:
        with self._lock:
            state = dict(self._state) if self._state is not None else None
        available = all(client.service_is_ready() for client in self._clients.values())
        return {
            "configured": state is not None or available,
            "available": available and state is not None,
            "powered_off": state,
        }

    def request(self, side: str, action: str) -> dict:
        if side not in SIDES or action not in ACTIONS:
            raise ValueError("side must be left/right and action power_off/replaced")
        client = self._clients[(side, action)]
        if not client.service_is_ready():
            raise self._error(
                "battery_key_unavailable", "电池 Key 服务不可用（PLC 节点未运行或未配置）"
            )
        event = threading.Event()
        future = client.call_async(Trigger.Request())
        future.add_done_callback(lambda _: event.set())
        if not event.wait(CALL_TIMEOUT_S):
            client.remove_pending_request(future)
            raise self._error(
                "battery_key_timeout", "电池 Key 服务响应超时，请查看实际状态；没有自动重发"
            )
        result = future.result()
        if not result.success:
            raise self._error("battery_key_rejected", result.message)
        return {"message": result.message, "battery_keys": self.status()}
