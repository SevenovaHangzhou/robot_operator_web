"""Actual ROS message construction and asynchronous request accounting, no ROS node."""

from concurrent.futures import Future
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace as NS

from rclpy.time import Time
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from integ_operator_web.arm.idle import ArmIdleEvidence
from integ_operator_web.arm.ros_bridge import RosBridge
from integ_operator_web.arm.trajectory import TrajectoryPoint


class Action:
    def __init__(self):
        self.future = Future()
        self.goal = None

    def server_is_ready(self):
        return True

    def send_goal_async(self, goal):
        self.goal = goal
        return self.future


def bridge():
    evidence = ArmIdleEvidence(0.2, 2.5)
    action = Action()
    obj = NS(
        _action=action,
        _lock=threading.Lock(),
        _goal=None,
        _readback=NS(evidence=evidence),
        get_clock=lambda: NS(now=lambda: Time(seconds=100)),
    )
    done = []
    RosBridge.send(
        obj,
        ["a"],
        [TrajectoryPoint(0.1, (0.2,), (0.0,), (0.0,))],
        lambda ok, text: done.append((ok, text)),
        time.monotonic(),
    )
    return evidence, action, done


def test_rejected_request_is_resolved_without_unknown_outcome():
    evidence, action, done = bridge()
    assert evidence.pending == 1 and not done
    assert action.goal.trajectory.joint_names == ["a"]
    assert list(action.goal.trajectory.points[0].positions) == [0.2]
    action.future.set_result(NS(accepted=False))
    assert evidence.pending == 0 and not evidence.unknown and not done[0][0]


@pytest.mark.parametrize("start_delay", [0.0, 0.05])
def test_message_preparation_preserves_move_lead_and_stop_timeline(monkeypatch, start_delay):
    now = [100.0]
    monkeypatch.setattr("integ_operator_web.arm.ros_bridge.time.monotonic", lambda: now[0])
    action = Action()
    obj = NS(
        _action=action,
        _lock=threading.Lock(),
        _goal=None,
        _readback=NS(evidence=ArmIdleEvidence(0.2, 2.5)),
        get_clock=lambda: NS(now=lambda: Time(seconds=now[0] + 100.0)),
    )

    def slow_points():
        now[0] += 0.08
        yield TrajectoryPoint(0.0, (0.2,), (0.0,), (0.0,))

    actual_start = RosBridge.send(
        obj,
        ["a"],
        slow_points(),
        lambda *_: None,
        100.05,
        start_delay=start_delay,
    )
    expected = 100.13 if start_delay else 100.05
    assert actual_start == pytest.approx(expected)
    stamp = action.goal.trajectory.header.stamp
    assert stamp.sec + stamp.nanosec / 1e9 == pytest.approx(expected + 100.0, abs=1e-8)
    assert obj._readback.evidence.pending == 1


@pytest.mark.parametrize("stage", ["accept", "result"])
def test_unknown_acceptance_or_result_retains_handover_barrier(stage):
    evidence, action, done = bridge()
    if stage == "accept":
        action.future.set_exception(RuntimeError("connection lost"))
    else:
        result = Future()
        action.future.set_result(NS(accepted=True, get_result_async=lambda: result))
        assert evidence.pending == 1 and not done
        result.set_exception(RuntimeError("connection lost"))
    assert evidence.pending == 0 and evidence.unknown and not done[0][0]


def test_terminal_result_alone_only_resolves_request_not_controller_idle():
    evidence, action, done = bridge()
    result = Future()
    action.future.set_result(NS(accepted=True, get_result_async=lambda: result))
    assert evidence.pending == 1
    result.set_result(NS(status=4, result=NS(error_code=0, error_string="")))
    assert evidence.pending == 0 and not evidence.unknown and done[0][0]
    assert not evidence.idle(["a"], -float("inf"))  # Actual readback is still absent.


def test_only_parsed_scope_absence_can_bypass_arm_resource():
    import json

    updates = []
    obj = NS(
        console=NS(update=lambda **kw: updates.append(kw)),
        _lock=threading.Lock(),
        _action_topic="/jtc",
    )
    RosBridge._capabilities(obj, NS(data=json.dumps({"capabilities": []})))
    assert updates[-1]["scope_has_arms"] is False
    RosBridge._capabilities(obj, NS(data="invalid"))
    assert updates[-1]["scope_has_arms"] is None
    RosBridge._capabilities(
        obj,
        NS(
            data=json.dumps(
                {
                    "capabilities": [
                        {"name": "arm_joint_trajectory", "topic": "/jtc", "controller": "jtc"}
                    ],
                    "use_mock_hardware": True,
                    "control_scope": "bench_dual_arm_head",
                }
            )
        ),
    )
    assert updates[-1]["scope_has_arms"] is True


@pytest.mark.parametrize('axes', [14, 15])
def test_live_rolling_parameters_decode_optional_legacy_and_native_unit_margins(axes):
    from rcl_interfaces.msg import ParameterValue
    from integ_operator_web.arm.ros_bridge import ROLLING_PARAMETERS
    values = []
    for name in ROLLING_PARAMETERS:
        if name == 'joints':
            value = ParameterValue(type=9, string_array_value=[f'axis{i}' for i in range(axes)])
        elif name == 'position_margins':
            value = (ParameterValue(type=0) if axes == 14 else
                     ParameterValue(type=8, double_array_value=[.05]*14 + [.02]))
        elif name == 'queued_source_enabled':
            value = ParameterValue(type=1, bool_value=True)
        elif name == 'queued_source_input_point_capacity':
            value = ParameterValue(type=2, integer_value=65536)
        elif name == 'position_margin':
            value = ParameterValue(type=3, double_value=.05 if axes == 14 else -1.)
        elif name.startswith('joint_'):
            value = ParameterValue(type=8, double_array_value=[1.]*axes)
        else:
            value = ParameterValue(type=2, integer_value=64)
        values.append(value)
    obj = NS(rolling_parameters=None, rolling_parameters_at=-1.)
    RosBridge._received_rolling_parameters(obj, NS(values=values))
    assert len(obj.rolling_parameters['joints']) == axes
    assert obj.rolling_parameters['queued_source_enabled'] is True
    assert obj.rolling_parameters['queued_source_input_point_capacity'] == 65536
    if axes == 15:
        assert obj.rolling_parameters['position_margins'] == [.05]*14 + [.02]
    else:
        assert 'position_margins' not in obj.rolling_parameters
    assert obj.rolling_parameters_at > 0
    previous = obj.rolling_parameters
    values[0] = ParameterValue(type=0)
    RosBridge._received_rolling_parameters(obj, NS(values=values))
    assert obj.rolling_parameters is previous
