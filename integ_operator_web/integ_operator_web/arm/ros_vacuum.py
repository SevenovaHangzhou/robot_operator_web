"""ROS PLC facade for the operator web. Commands are explicit and never replayed."""

import threading

from .console import ConsoleError


class RosVacuum:
    ENDPOINTS = {'pump': 'pump', 'left': 'left_valve', 'right': 'right_valve'}
    SPEED_ENDPOINTS = {'left': 'left_pump', 'right': 'right_pump'}

    def __init__(self):
        import rclpy
        from rclpy.context import Context
        from rclpy.executors import SingleThreadedExecutor
        from rt_control_interfaces.msg import PlcIoState
        from rt_control_interfaces.srv import SetVacuumSpeed
        from robot_rt_control_interfaces.srv import SetEnabled

        self.context = Context()
        rclpy.init(context=self.context)
        self.node = rclpy.create_node('operator_vacuum_bridge', context=self.context)
        self.lock = threading.Lock()
        self.samples = None
        self.received = 0.0
        self.output_clients = {}
        self.speed_clients = {}
        self.executor = SingleThreadedExecutor(context=self.context)
        self.executor.add_node(self.node)
        self.node.create_subscription(PlcIoState, '/plc/io_state', self._observe, 10)
        for key, endpoint in self.ENDPOINTS.items():
            self.output_clients[key] = self.node.create_client(
                SetEnabled, f'/rt/vacuum/{endpoint}/set_enabled')
        for key, endpoint in self.SPEED_ENDPOINTS.items():
            self.speed_clients[key] = self.node.create_client(
                SetVacuumSpeed, f'/rt/vacuum/{endpoint}/set_speed')
        self.thread = threading.Thread(target=self.executor.spin, name='operator-vacuum', daemon=True)
        self.thread.start()

    def _observe(self, message):
        import time
        with self.lock:
            self.samples = message
            self.received = time.monotonic()

    def close(self):
        self.executor.shutdown()
        self.node.destroy_node()
        self.context.shutdown()
        self.thread.join(timeout=2.0)

    def status(self):
        import time
        from math import isfinite
        with self.lock:
            sample, received = self.samples, self.received
        age = time.monotonic() - received if sample is not None else None
        fresh = sample is not None and age <= 1.0
        valid = fresh and sample.hardware_configured and sample.connected and sample.data_fresh
        outputs = {key: None for key in self.ENDPOINTS}
        speeds = {key: {'valid': False, 'voltage': None, 'raw': None} for key in self.SPEED_ENDPOINTS}
        if fresh and valid:
            outputs = {'pump': sample.vacuum_pump_on, 'left': sample.left_solenoid_on,
                       'right': sample.right_solenoid_on}
        if sample is not None:
            for key, prefix in self.SPEED_ENDPOINTS.items():
                speed_valid = getattr(sample, f'{prefix}_speed_valid', False)
                voltage = getattr(sample, f'{prefix}_pump_speed_voltage', 0.0)
                raw = getattr(sample, f'{prefix}_pump_speed_raw', 0)
                speeds[key] = {
                    'valid': bool(speed_valid),
                    'voltage': float(voltage) if speed_valid and isfinite(voltage) else None,
                    'raw': int(raw) if speed_valid else None,
                }
        return {
            'configured': True, 'valid': valid, 'busy': False, 'outputs': outputs,
            'speeds': speeds, 'sample_age_s': age,
            'message': '' if valid else (sample.error if sample is not None else '等待 /plc/io_state'),
        }

    def _call(self, future):
        done = threading.Event()
        future.add_done_callback(lambda _: done.set())
        if not done.wait(5.0):
            raise ConsoleError('vacuum_timeout', '操作结果未确认，未重发，请核对实际输出')
        response = future.result()
        if response is None or not response.accepted:
            message = response.error.message if response else '无服务结果'
            raise ConsoleError('vacuum_rejected', message)
        return response

    def set_output(self, output, enabled, expected):
        if output not in self.output_clients or type(enabled) is not bool or type(expected) is not bool:
            raise ValueError('invalid output or boolean')
        if enabled == expected:
            raise ValueError('expected must differ from enabled')
        client = self.output_clients[output]
        if not client.service_is_ready():
            raise ConsoleError('vacuum_unavailable', 'PLC 服务未就绪')
        from robot_rt_control_interfaces.srv import SetEnabled
        response = self._call(client.call_async(
            SetEnabled.Request(enabled=enabled, reason='operator_web')))
        return {'vacuum': self.status(), 'message': response.error.message}

    def set_speed(self, pump, voltage):
        if pump not in self.speed_clients:
            raise ValueError('pump must be left or right')
        if not isinstance(voltage, (int, float)) or not 0.0 <= float(voltage) <= 5.0:
            raise ValueError('voltage must be within 0..5')
        client = self.speed_clients[pump]
        if not client.service_is_ready():
            raise ConsoleError('vacuum_speed_unavailable', 'PLC 调速服务未就绪')
        from rt_control_interfaces.srv import SetVacuumSpeed
        response = self._call(client.call_async(SetVacuumSpeed.Request(voltage=float(voltage))))
        return {'vacuum': self.status(), 'message': response.error.message}
