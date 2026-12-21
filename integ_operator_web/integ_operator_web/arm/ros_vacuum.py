"""Supervised PLC subscription. Only an explicit command may issue a service request."""

from contextlib import ExitStack
from datetime import datetime, timezone
import logging
import threading
import time

from .console import ConsoleError


LOG = logging.getLogger(__name__)
ENDPOINTS = {'pump': 'pump', 'left': 'left_valve', 'right': 'right_valve'}
MAX_AGE_S = 1.0


def diagnostics(sample):
    pressure = bool(sample.left_pressure_sensor_id or sample.right_pressure_sensor_id)
    outputs = sample.pump_output_valid and sample.left_valve_output_valid and sample.right_valve_output_valid
    digital = 'ok' if outputs else 'fault'
    if not sample.hardware_configured:
        digital = 'disabled'
    if 'DI/DO:' in sample.error:
        digital = 'fault'
    analog = 'disabled'
    if pressure:
        # The driver stamps each completed register read, even for out-of-range values.
        read_both = all(stamp.sec or stamp.nanosec for stamp in (
            sample.left_pressure_stamp, sample.right_pressure_stamp))
        analog = 'ok' if read_both else 'fault'
    return {
        'digital': digital, 'analog': analog,
        'left': ('ok' if sample.left_pressure_valid else 'invalid') if pressure else 'disabled',
        'right': ('ok' if sample.right_pressure_valid else 'invalid') if pressure else 'disabled',
    }


class RosVacuum:
    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.lock = threading.Lock()
        self.command = threading.Lock()
        self.stop = threading.Event()
        self.worker = threading.Thread(target=self._run, name='operator-vacuum', daemon=True)
        self.clients = {}
        self.sample = None
        self.last_valid = None
        self.failure = ''
        self.timed_out = False
        self.worker.start()

    def close(self):
        self.stop.set()
        self.worker.join(timeout=2.0)

    def _run(self):
        delay = 1
        while not self.stop.is_set():
            try:
                self._listen()
                if not self.stop.is_set():
                    raise RuntimeError('订阅线程退出')
            except Exception as exc:
                with self.lock:
                    if self.sample is not None:
                        delay = 1
                    self.sample = None
                    self.failure = str(exc) or type(exc).__name__
                LOG.exception('/plc/io_state subscriber stopped, restarting in %ds', delay)
                self.stop.wait(delay)
                delay = min(30, delay * 2)

    def _listen(self):
        import rclpy
        from rclpy.executors import SingleThreadedExecutor
        from robot_rt_control_interfaces.srv import SetEnabled
        from rt_control_interfaces.msg import PlcIoState

        # Use the web process context. Never stop or restart any other executor.
        with ExitStack() as cleanup:
            node = rclpy.create_node('operator_vacuum_bridge')
            cleanup.callback(node.destroy_node)
            executor = SingleThreadedExecutor()
            cleanup.callback(executor.shutdown)
            executor.add_node(node)
            node.create_subscription(PlcIoState, '/plc/io_state', self.observe, 1)
            clients = {key: node.create_client(SetEnabled, f'/rt/vacuum/{name}/set_enabled')
                       for key, name in ENDPOINTS.items()}
            with self.lock:
                self.clients = clients
            try:
                while not self.stop.is_set() and rclpy.ok():
                    executor.spin_once(timeout_sec=0.25)
                    with self.lock:
                        if (self.sample is not None and not self.timed_out
                                and self.clock() - self.received > MAX_AGE_S):
                            self.timed_out = True
                            LOG.warning('/plc/io_state stale last_valid=%s', self.last_valid)
            finally:
                with self.lock:
                    self.clients = {}

    def observe(self, sample):
        with self.lock:
            if self.failure or self.timed_out:
                LOG.info('/plc/io_state subscription recovered')
            self.timed_out = False
            self.failure = ''
            self.sample = sample
            self.received = self.clock()
            if self._valid(sample):
                self.last_valid = datetime.now(timezone.utc).isoformat(timespec='seconds')

    @staticmethod
    def _valid(sample):
        return (sample.hardware_configured and sample.connected and sample.data_fresh
                and sample.pump_output_valid and sample.left_valve_output_valid
                and sample.right_valve_output_valid and not sample.error)

    def status(self):
        with self.lock:
            return self._snapshot()

    def _snapshot(self):
        sample = self.sample
        age = self.clock() - self.received if sample is not None else None
        if self.stop.is_set() or not self.worker.is_alive():
            subscription, message = 'stopped', 'ROS 2 订阅已停止'
        elif self.failure or (sample is not None and not self.clients):
            subscription, message = 'restarting', 'ROS 2 订阅恢复中 ' + self.failure
        elif sample is None:
            subscription, message = 'waiting', '等待首条 /plc/io_state'
        elif age > MAX_AGE_S:
            subscription, message = 'stale', '超过 1 秒未收到 /plc/io_state'
        else:
            subscription, message = 'ok', ''
        outputs = dict.fromkeys(ENDPOINTS)
        details = {}
        valid = subscription == 'ok' and self._valid(sample)
        if subscription == 'ok':
            details = diagnostics(sample)
            if valid:
                outputs = {'pump': sample.vacuum_pump_on, 'left': sample.left_solenoid_on,
                           'right': sample.right_solenoid_on}
            elif not sample.hardware_configured:
                message = '未配置真空 IO'
            else:
                message = sample.error or 'PLC 回读无效，请检查下方各项状态'
        return {'configured': True, 'valid': valid, 'busy': self.command.locked(),
                'outputs': outputs, 'sample_age_s': age, 'last_valid_at': self.last_valid,
                'diagnostics': {'subscription': subscription, **details}, 'message': message}

    def set_output(self, output, enabled, expected):
        from robot_rt_control_interfaces.srv import SetEnabled

        if output not in ENDPOINTS or type(enabled) is not bool or type(expected) is not bool or enabled == expected:
            raise ValueError('invalid vacuum command')
        if not self.command.acquire(blocking=False):
            raise ConsoleError('vacuum_busy', '真空 IO 正在通信')
        try:
            with self.lock:
                state = self._snapshot()
                if not state['valid']:
                    raise ConsoleError('vacuum_unavailable', state['message'])
                if state['outputs'][output] != expected:
                    raise ConsoleError('vacuum_changed', '输出状态已变化，请刷新后操作')
                client = self.clients[output]
                if not client.service_is_ready():
                    raise ConsoleError('vacuum_unavailable', 'PLC 服务未就绪')
                future = client.call_async(SetEnabled.Request(enabled=enabled, reason='operator_web'))
            done = threading.Event()
            future.add_done_callback(lambda _: done.set())
            if not done.wait(5.0):
                client.remove_pending_request(future)
                raise ConsoleError('vacuum_timeout', '操作结果未确认，未重发，请核对实际输出')
            response = future.result()
            if not response or not response.accepted or response.enabled != enabled:
                raise ConsoleError('vacuum_rejected', response.error.message if response else '无服务结果')
            return {'vacuum': self.status(), 'message': 'PLC 已确认输出'}
        except ConsoleError:
            raise
        except Exception as exc:
            # Executor loss can invalidate a pending future. Never replay a command.
            LOG.exception('Vacuum service result unavailable')
            raise ConsoleError('vacuum_unconfirmed', '操作结果未确认，未重发，请核对实际输出') from exc
        finally:
            self.command.release()

    def set_speed(self, pump, voltage):
        from rt_control_interfaces.srv import SetVacuumSpeed

        if pump not in ('left', 'right') or not isinstance(voltage, (int, float)):
            raise ValueError('invalid pump speed request')
        if not 0.0 <= float(voltage) <= 5.0:
            raise ValueError('voltage must be within 0..5')
        client = self.node.create_client(
            SetVacuumSpeed, f'/rt/vacuum/{pump}_pump/set_speed')
        if not client.service_is_ready():
            raise ConsoleError('vacuum_speed_unavailable', 'PLC 调速服务未就绪')
        response = client.call(SetVacuumSpeed.Request(voltage=float(voltage)))
        if response is None or not response.accepted:
            raise ConsoleError(
                'vacuum_speed_rejected', response.error.message if response else '无服务结果')
        return {'vacuum': self.status(), 'message': response.error.message}
