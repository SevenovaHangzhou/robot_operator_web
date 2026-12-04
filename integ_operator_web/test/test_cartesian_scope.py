"""The JTC scope can hold a lift while Rolling commands exactly one or two arms."""
from copy import deepcopy
import time
import xml.etree.ElementTree as ET

import numpy as np
import pytest

from integ_operator_web.arm.model import load_arm_model
from integ_operator_web.arm.console_types import ConsoleError
from integ_operator_web.cartesian.errors import JogError
from integ_operator_web.cartesian.real_source import RealRollingSource
from integ_operator_web.cartesian.runtime import Runtime
from test_arm_console import setup as setup
from test_cartesian_runtime import robot as robot, SETTINGS
from test_rolling_output import ready, window


@pytest.fixture
def lift_robot(robot):
    xml, parameters, positions = robot
    root = ET.fromstring(xml)
    mount = root.find("joint[@name='mount']")
    mount.set('type', 'prismatic')
    ET.SubElement(mount, 'axis', xyz='0 0 1')
    ET.SubElement(mount, 'limit', lower='-1', upper='1', velocity='.1')
    inertia = ET.SubElement(root.find("link[@name='mount_frame']"), 'inertial')
    ET.SubElement(inertia, 'mass', value='1')
    ET.SubElement(inertia, 'inertia', ixx='1', iyy='1', izz='1', ixy='0', ixz='0', iyz='0')
    return ET.tostring(root, encoding='unicode'), parameters, positions | {'mount': .2}


@pytest.mark.parametrize('sides', [('left',), ('right',), ('left', 'right')])
def test_single_and_dual_arm_rolling_keep_lift_out_of_commands(lift_robot, sides):
    xml, parameters, positions = lift_robot
    p = deepcopy(parameters)
    indices = [i for i, n in enumerate(parameters['joints']) if n.split('_')[0] in sides]
    for key, value in p.items():
        if isinstance(value, list):
            p[key] = [value[i] for i in indices]
    scope = p['joints'] + ['mount']
    runtime = Runtime(xml, scope, p, SETTINGS, lambda _: None)
    try:
        model = runtime.keyboard.model
        assert model.names == tuple(p['joints'])
        assert model.held_joint_names == ('mount',)
        assert 'mount' in model.required_feedback_names
        source = RealRollingSource(model, positions, sides[0])
        lift = model.qpos['mount']
        assert source.config.q[lift] == .2
        knots = source.rollout(source.anchor, [20_000_000, 40_000_000], np.array([.0005, 0., 0.]))
        assert all(len(k.q) == len(p['joints']) for k in knots)
        assert source.config.q[lift] == .2
        with pytest.raises(JogError, match='mount'):
            model.configuration({n: v for n, v in positions.items() if n != 'mount'})
    finally:
        runtime.close()


@pytest.mark.parametrize('change', ['reordered', 'unknown', 'duplicate', 'missing_arm_joint'])
def test_auxiliary_support_does_not_relax_arm_mapping(lift_robot, change):
    xml, parameters, _ = lift_robot
    names = list(parameters['joints']) + ['mount']
    p = deepcopy(parameters)
    if change == 'reordered':
        p['joints'][0], p['joints'][1] = p['joints'][1], p['joints'][0]
    elif change == 'unknown':
        p['joints'][0] = 'unknown'
    elif change == 'duplicate':
        p['joints'][0] = p['joints'][1]
    else:
        p['joints'].remove('right_joint1')  # Even a prismatic arm joint cannot be treated as a lift.
    with pytest.raises(JogError) as exc:
        Runtime(xml, names, p, SETTINGS, lambda _: None)
    assert exc.value.code == 'real_axes'


def test_rolling_hold_queries_14_axes_but_authority_keeps_all_15(setup, lift_robot):
    console, port, output, access, _ = ready(setup)
    xml, parameters, positions = lift_robot
    names = parameters['joints'] + ['mount']
    console.model = load_arm_model(xml, names)
    console.update(positions=positions)
    output.bridge.rolling_parameters = parameters
    seen = []
    def query(names):
        seen.append(tuple(names))
        return dict.fromkeys(names, 0.)
    output.bridge.rolling_hold.query = query
    identity = {'model_sha256': console.model.source_sha256, 'joint_names': names}
    begin = output.begin('jog', identity)
    assert seen == [tuple(parameters['joints'])]
    assert 'mount' not in begin['hold_reference']['positions']
    assert begin['positions']['mount'] == .2
    output.publish('jog', {'window': window(14)})
    assert len(port.sent) == 1 and len(port.sent[0]['points'][0]['positions']) == 14
    with pytest.raises(ConsoleError):
        console.acquire('arm')
    access.disconnect('jog')
    assert console.authority.poll()['phase'] == 'stopping'


def test_lift_feedback_blocks_takeover_when_missing(lift_robot):
    from types import SimpleNamespace
    xml, parameters, positions = lift_robot
    runtime = Runtime(xml, parameters['joints'] + ['mount'], parameters, SETTINGS, lambda _: None)
    try:
        runtime.observer.ingest({'readonly': True, 'domain_id': None, 'source_valid': True,
            'model_sha256': runtime.observer.planner.chain.model_hash,
            'observed': {'positions': {n: v for n, v in positions.items() if n != 'mount'}},
            'receive_age_s': {'positions': .01}})
        entry = SimpleNamespace(compatible=True, received_at=time.monotonic(), status={
            'lease': 'you', 'motion_enabled': True, 'motion_ready': True,
            'control_authority': {'phase': 'leased'}})
        state = runtime.keyboard.status(entry)
        assert not state['can_arm'] and 'mount' in ';'.join(state['arming_blockers'])
        assert state['held_joint_names'] == ['mount']
    finally:
        runtime.close()
