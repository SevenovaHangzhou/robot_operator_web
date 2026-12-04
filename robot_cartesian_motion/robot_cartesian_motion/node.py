"""ROS 2 Action front end. No HTTP server and no automatic enable/reset."""
import json
import math
from pathlib import Path
import threading

from ament_index_python.packages import get_package_share_directory
import rclpy
from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node
from robot_cartesian_interfaces.action import MoveCartesian
from std_msgs.msg import String
from std_srvs.srv import Trigger
import yaml

from integ_operator_web.arm.console import ArmConsole
from integ_operator_web.arm.console_types import config_from_mapping
from integ_operator_web.arm.model import resolve_mesh
from integ_operator_web.arm.rolling_output import RollingOutput
from integ_operator_web.arm.ros_bridge import RosBridge
from integ_operator_web.cartesian.runtime import load_settings

from .gateway import Gateway
from .motion import Command, Limits, MotionRunner


class CartesianMotionNode(Node):
    def __init__(self, *, runner=None, **kwargs):
        super().__init__('cartesian_motion', **kwargs)
        defaults = vars(Limits())
        self.limits = Limits(**{key: self.declare_parameter(key, value).value for key, value in defaults.items()})
        self._busy = False
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self._group = ReentrantCallbackGroup()
        self.bridge = None
        if runner is None:
            arm_path = self.declare_parameter('arm_config', '').value
            settings_path = self.declare_parameter('jog_config', '').value
            joints = self.declare_parameter('joint_state_topic', '/joint_states').value
            if not arm_path or not settings_path:
                raise ValueError('Set arm_config and jog_config to explicit deployment files')
            config = config_from_mapping(yaml.safe_load(Path(arm_path).read_text()))
            settings = load_settings(settings_path)
            self.bridge = RosBridge(joints, node_name='cartesian_motion_feedback')
            console = ArmConsole(config, '', self.bridge,
                Path.home() / '.local/state/rt-control/cartesian-node-unused-poses.json')
            self.bridge.attach_console(console)
            from integ_operator_web._rolling_sender import Sender
            console.jog_output = RollingOutput(console, self.bridge, Sender(100))
            gateway = Gateway(console, self.bridge, settings,
                lambda path: resolve_mesh(path, get_package_share_directory),
                lambda: self.count_publishers('/rt/arms/rolling/target_batch'))
            runner = MotionRunner(gateway, self.limits)
        self.runner = runner
        self._status = self.create_publisher(String, '~/status', 10)
        self._action = ActionServer(self, MoveCartesian, '~/move', self._execute,
            goal_callback=self._goal, cancel_callback=self._cancel_goal, callback_group=self._group)
        self._stop = self.create_service(Trigger, '~/stop', self._stop_request, callback_group=self._group)
        # The webpage normally polls this state. A standalone node must also
        # reconcile fresh idle/terminal evidence when no Action is executing.
        self._authority_timer = self.create_timer(.1, self._poll_authority,
            callback_group=self._group) if self.bridge else None
        self.get_logger().info('Ready: ~/move (XYZ metres, RPY degrees, default 0.01 m/s and 3 deg/s); no startup motion')

    def _poll_authority(self):
        self.bridge.console.poll_authority()

    def _goal(self, request):
        try:
            Command.parse(request, self.limits)
        except (ValueError, TypeError) as exc:
            self.get_logger().warning(str(exc))
            return GoalResponse.REJECT
        except Exception as exc:
            self.get_logger().warning(str(exc))
            return GoalResponse.REJECT
        with self._lock:
            if self._busy or self.runner.blocked:
                return GoalResponse.REJECT
            self._busy = True
            self._cancel.clear()
        return GoalResponse.ACCEPT

    def _cancel_goal(self, _handle):
        self._cancel.set()
        return CancelResponse.ACCEPT

    def _stop_request(self, _request, response):
        with self._lock:
            response.success = self._busy
            if self._busy:
                self._cancel.set()
        response.message = '已请求减速停止，结果以 Action 终态及 stopped 为准' if response.success else '当前没有运动目标'
        return response

    def _execute(self, handle):
        def feedback(state):
            handle.publish_feedback(MoveCartesian.Feedback(**state))
        try:
            command = Command.parse(handle.request, self.limits)
            outcome = self.runner.execute(command, self._cancel, feedback)
            result = MoveCartesian.Result(**vars(outcome))
            report = {k: None if isinstance(v, float) and not math.isfinite(v) else v
                      for k, v in vars(outcome).items()}
            self._status.publish(String(data=json.dumps(report, ensure_ascii=False, allow_nan=False)))
            # rclpy Humble caches severity per call site. Keep success and
            # failure on separate lines so a later failure retains its result.
            message = json.dumps(report, ensure_ascii=False, allow_nan=False)
            if outcome.success:
                self.get_logger().info(message)
            else:
                self.get_logger().warning(message)
            if outcome.success:
                handle.succeed()
            elif handle.is_cancel_requested and outcome.stopped:
                handle.canceled()
            else:
                handle.abort()
            return result
        finally:
            with self._lock:
                self._busy = False

    def close(self):
        self._cancel.set()
        if self._authority_timer:
            self.destroy_timer(self._authority_timer)
        self._action.destroy()
        if self.bridge:
            self.bridge.console.jog_output.close()
            self.bridge.destroy_node()


def main(args=None):
    rclpy.init(args=args)
    node = None
    executor = MultiThreadedExecutor(num_threads=4)
    try:
        node = CartesianMotionNode()
        executor.add_node(node)
        if node.bridge:
            executor.add_node(node.bridge)
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        if node:
            node._cancel.set()
        executor.shutdown()
        if node:
            node.close()
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
