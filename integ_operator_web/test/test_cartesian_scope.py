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
    port.AXIS_COUNT = 14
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


@pytest.mark.parametrize('robot_fixture', ['lift_robot', 'rolling15_robot'])
def test_lift_feedback_blocks_takeover_when_missing(request, robot_fixture):
    from types import SimpleNamespace
    xml, parameters, positions = request.getfixturevalue(robot_fixture)
    scope = list(dict.fromkeys([*parameters['joints'], 'mount']))
    runtime = Runtime(xml, scope, parameters, SETTINGS, lambda _: None)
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


@pytest.fixture
def rolling15_robot(lift_robot):
    xml, parameters, positions = lift_robot
    p = deepcopy(parameters)
    p['joints'].append('mount')
    for key, value in (('joint_position_lower', -1.), ('joint_position_upper', 1.),
                       ('joint_velocity_limits', .1), ('joint_acceleration_limits', .2)):
        p[key].append(value)
    p['position_margin'] = -1.
    p['position_margins'] = [.05] * 14 + [.02]
    return xml, p, positions


@pytest.mark.parametrize('queued', [False, True])
@pytest.mark.parametrize('side', ['left', 'right'])
@pytest.mark.parametrize('speed', [.01, .05])
def test_15_axis_continuous_replacements_and_stop_keep_commanded_lift(rolling15_robot, side, speed, queued):
    from integ_operator_web.cartesian.current_stream import CurrentStream
    from test_cartesian_runtime import snapshot
    xml, parameters, positions = rolling15_robot
    if queued:
        parameters.update(buffer_capacity=0, queued_source_enabled=True, queued_source_input_point_capacity=65536)
    runtime = Runtime(xml, parameters['joints'], parameters, SETTINGS, lambda _: None)
    try:
        model = runtime.keyboard.model
        assert model.layout.auxiliary_names == ('mount',)
        assert model.bounds[:2, -1] == pytest.approx([-.98, .98])
        held = positions | {'mount': .25}
        source = RealRollingSource(model, positions, side, held_positions=held)
        stream = CurrentStream(source, parameters, 10**9)
        stream.acknowledge(snapshot())
        now, total = 880_000_000, 0
        for seq in range(1, 17):
            window = stream.propose(now, np.array([speed, 0., 0.]))
            total += len(window['points'])
            for point in window['points']:
                assert len(point['positions']) == len(point['velocities']) == 15
                assert point['positions'][-1] == .25
                assert point['velocities'][-1] == 0.
            stream.sent({'send_result': 0, 'rolling': snapshot(seq)})
            stream.acknowledge(snapshot(seq))
            now += 40_000_000
        assert total > 256 and stream.replacements == 15
        frozen = [i for i, n in enumerate(model.names) if n not in model.chains[side].names]
        knots = source.stop_rollout(stream.committed[-1],
            [stream.committed[-1].time_ns + i * 20_000_000 for i in range(1, 100)])
        for k in [*stream.committed, *knots]:
            assert np.array_equal(k.q[frozen], source.initial[frozen])
            assert np.array_equal(k.v[frozen], np.zeros(len(frozen)))
        assert np.array_equal(knots[-1].v, np.zeros(15))
    finally:
        runtime.close()


@pytest.mark.parametrize('kind', ['move_pose', 'move_rpy'])
def test_15_axis_numeric_pose_and_rotation_hold_lift(rolling15_robot, kind):
    import threading
    from integ_operator_web.cartesian.pose_input import pose_command
    from integ_operator_web.cartesian.real_distance import RealDistanceSource
    xml, parameters, positions = rolling15_robot
    runtime = Runtime(xml, parameters['joints'], parameters, SETTINGS, lambda _: None)
    try:
        model = runtime.keyboard.model
        source = RealDistanceSource(model, positions, 'left', held_positions=positions | {'mount': .25})
        if kind == 'move_pose':
            pose = model.chains['left'].fk([positions[n] for n in model.chains['left'].names])
            body = {'frame': SETTINGS['base_frame'], 'target_xyz_mm': (pose[:3, 3]*1000 + [1, 0, 0]).tolist(),
                    'speed_mm_s': 10.}
        else:
            body = {'frame': 'j7', 'relative_rpy_deg': [.5, 0, 0], 'speed_deg_s': 5.}
        source.prepare_pose(pose_command(kind, body, SETTINGS['base_frame']), threading.Event())
        for at in (0, source.end_ns // 2, source.end_ns):
            k = source.at(at)
            assert len(k.q) == len(k.v) == 15 and k.q[-1] == .25 and k.v[-1] == 0.
        assert np.array_equal(source.at(source.end_ns).v, np.zeros(15))
    finally:
        runtime.close()


@pytest.mark.parametrize('margins', [None, [], [.02]*14, [.02]*16, .02, 'bad', [.02]*14 + [-.1],
                                    [.02]*14 + [float('nan')]])
def test_15_axis_requires_complete_native_unit_margins(rolling15_robot, margins):
    xml, p, _ = rolling15_robot
    p['position_margins'] = margins
    with pytest.raises(JogError) as exc:
        Runtime(xml, p['joints'], p, SETTINGS, lambda _: None)
    assert exc.value.code == 'real_limits'


def test_15_axis_auxiliary_limits_must_match_urdf(rolling15_robot):
    xml, p, _ = rolling15_robot
    p['joint_velocity_limits'][-1] = 1.
    with pytest.raises(JogError, match='辅助轴限值'):
        Runtime(xml, p['joints'], p, SETTINGS, lambda _: None)


@pytest.mark.parametrize('count', [None, 14, 15])
def test_wire_axis_count_checked_before_mode_selection_or_hold_query(setup, rolling15_robot, count):
    console, port, output, _, _ = ready(setup)
    xml, p, positions = rolling15_robot
    console.model = load_arm_model(xml, p['joints'])
    console.update(positions=positions)
    if count is None:
        del port.AXIS_COUNT
    else:
        port.AXIS_COUNT = count
    output.bridge.rolling_parameters = p
    seen = []
    def query(names):
        seen.append(tuple(names))
        return positions | {'mount': .25}
    output.bridge.rolling_hold.query = query
    identity = {'model_sha256': console.model.source_sha256, 'joint_names': p['joints']}
    if count != 15:
        with pytest.raises(ConsoleError) as exc:
            output.begin('jog', identity)
        assert exc.value.code == 'jog_wire_mismatch'
        assert not seen and not port.sent and not console._jog_busy
        return
    begin = output.begin('jog', identity)
    assert seen == [tuple(p['joints'])]
    assert begin['hold_reference']['positions']['mount'] == .25
    assert begin['positions']['mount'] == .2
    valid = window(15)
    for point in valid['points']:
        point['positions'][-1] = .25
    output.publish('jog', {'window': valid})
    assert len(port.sent) == 1
    with pytest.raises(ValueError):
        output.publish('jog', {'window': window(14)})
    assert len(port.sent) == 1
