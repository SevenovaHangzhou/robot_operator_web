"""Admission and release through the production ArmConsole/RollingOutput adapter."""
from copy import deepcopy
import threading
import xml.etree.ElementTree as ET
import time
from types import SimpleNamespace as NS

import pytest

from integ_operator_web.arm.console import ArmConsole
from integ_operator_web.arm.console_types import ConsoleConfig, Gear
from integ_operator_web.arm.model import load_arm_model
from integ_operator_web.arm.rolling_output import RollingOutput
from integ_operator_web.arm.trajectory import Limits as JointLimits
from integ_operator_web.cartesian.errors import JogError
from robot_cartesian_motion.gateway import Gateway
from robot_cartesian_motion.motion import Command, Limits
from test_motion import model, request  # noqa: F401


@pytest.mark.parametrize('axes', [14, 15])
def test_production_gateway_retains_hold_anchor_and_resource_until_terminal(model, tmp_path, axes):
    if axes == 15:
        from integ_operator_web.cartesian.real_model import ArtifactMink
        root = ET.fromstring(model.xml)
        ET.SubElement(root, 'link', name='body')
        joint = ET.SubElement(root, 'joint', name='lift', type='prismatic')
        ET.SubElement(joint, 'parent', link='body')
        ET.SubElement(joint, 'child', link='mount')
        ET.SubElement(joint, 'axis', xyz='0 0 1')
        ET.SubElement(joint, 'limit', lower='-1', upper='1', velocity='.1')
        inertia = ET.SubElement(root.find("link[@name='mount']"), 'inertial')
        ET.SubElement(inertia, 'mass', value='1')
        ET.SubElement(inertia, 'inertia', ixx='1', iyy='1', izz='1', ixy='0', ixz='0', iyz='0')
        p = deepcopy(model.parameters)
        p['joints'].append('lift')
        for key, value in (('joint_position_lower', -1.), ('joint_position_upper', 1.),
                           ('joint_velocity_limits', .1), ('joint_acceleration_limits', .2)):
            p[key].append(value)
        p['position_margin'], p['position_margins'] = -1., [.05]*14 + [.02]
        model = ArtifactMink(ET.tostring(root, encoding='unicode'), p,
            settings={'base_frame': 'mount', 'direction_frame': 'mount',
                      'arms': {'left': 'left_link7', 'right': 'right_link7'}},
            mesh_lookup=lambda _: None, collision_policy=model.collision.policy)
    class Sender:
        Phase = NS(START_TIMED_OUT=6, INTERRUPTED=7, COMPLETED=3, STOPPED=4, REJECTED=5)
        SendResult = NS(SENT=0)
        POINTS_BOUNDED, HOLDING, STATE_MAX_AGE_S = False, 0, .2
        AXIS_COUNT = axes
        phase, sequence = 0, 0

        def status(self):
            return {'phase': self.phase, 'ros_time_ns': time.monotonic_ns(), 'last_sent_sequence': self.sequence}

        def reset(self):
            return self.phase == 0

        def send(self, _):
            self.sequence += 1
            self.phase = 2
            return 0

    config = ConsoleConfig((Gear('low', 'test', JointLimits(1., 2., 3.)),),
        .01, 0., .2, .01, .01, .02, .05)
    console = ArmConsole(config, 'test', NS(), tmp_path / 'unused.json')
    console.set_model(load_arm_model(model.xml, model.names))
    positions = dict.fromkeys(model.names, 0.)
    held = positions | ({'lift': .25} if axes == 15 else {})
    console.update(positions=positions, feedback_at=time.monotonic(), enable_state='ENABLED', enable_at=time.monotonic())
    console.idle_probe = lambda _: True
    state = NS(epoch=2, state=0, last_sequence=0, last_result=0, stop_reason=0)
    evidence = NS(rolling_active=True, jtc_active=False, lock=threading.Lock(), clock=time.monotonic,
                  rolling=state, rolling_at=time.monotonic())
    bridge = NS(_readback=NS(evidence=evidence), rolling_parameters=model.parameters,
        rolling_parameters_at=time.monotonic(), rolling_hold=NS(query=lambda _: held.copy()))
    sender = Sender()
    console.jog_output = RollingOutput(console, bridge, sender)
    count = 1
    gateway = Gateway(console, bridge, {'base_frame': 'mount', 'direction_frame': 'mount',
        'arms': {'left': 'left_link7', 'right': 'right_link7'},
        'collision': {'minimum_distance_m': .03, 'detection_distance_m': .12, 'gain': .05}},
        lambda _: None, lambda: count)
    _, begin = gateway.open(Command.parse(request(), Limits()), threading.Event())
    assert gateway.acquired and not gateway.stopped()
    assert begin['hold_reference']['positions'] == held
    assert gateway.sample()['actual_xyz'] == pytest.approx([.84, -.07, 0.])
    at = time.monotonic_ns() + 120_000_000
    window = {'replace_from': {'sec': at // 10**9, 'nanosec': at % 10**9}, 'final': True,
        'points': [{'time_from_start': {'sec': 0, 'nanosec': t},
                    'positions': list(held.values()), 'velocities': [0.] * axes} for t in (0, 20_000_000)]}
    assert gateway.publish(window)['send_result'] == 0
    count = 2
    with pytest.raises(JogError, match='发布者'):
        gateway.publish(window)
    assert sender.sequence == 1
    gateway.stop()
    assert not gateway.stopped()
    sender.phase = 3
    assert gateway.stopped()
    gateway.release()
    assert not gateway.acquired and console.authority.owner() is None
