"""Read the PLC's confirmed pump bits and dispatch explicit start-only requests."""

import threading
import time

from std_msgs.msg import UInt8
from std_srvs.srv import Trigger

from .console_types import ConsoleError


class PumpStarts:
    def __init__(self, node, group):
        self._sample = None
        self._clients = {
            f"{side}_pump": node.create_client(
                Trigger, f"/plc_io_modbus/pump/{side}/start", callback_group=group
            )
            for side in ("left", "right")
        }
        node.create_subscription(
            UInt8, "/plc_io_modbus/pump/state", self._observe, 1, callback_group=group
        )

    def _observe(self, message):
        self._sample = (message.data, time.monotonic())

    def outputs(self):
        sample = self._sample
        if sample is None or sample[0] not in range(4) or time.monotonic() - sample[1] > 1.0:
            return {}
        return {"left_pump": bool(sample[0] & 1), "right_pump": bool(sample[0] & 2)}

    def start(self, output):
        client = self._clients[output]
        if not client.service_is_ready() or self.outputs().get(output) is not False:
            raise ConsoleError("vacuum_unavailable", "泵状态已变化或服务未就绪，请刷新")
        future = client.call_async(Trigger.Request())
        done = threading.Event()
        future.add_done_callback(lambda _: done.set())
        if not done.wait(5.0):
            client.remove_pending_request(future)
            raise ConsoleError("vacuum_timeout", "启动结果未确认，未重发，请核对泵状态")
        response = future.result()
        if not response or not response.success:
            raise ConsoleError("vacuum_rejected", response.message if response else "未收到泵回执")
