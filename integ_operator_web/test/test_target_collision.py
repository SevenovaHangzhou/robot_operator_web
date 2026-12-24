"""Synthetic two-arm robot: no ROS, external robot files or motor transport."""
import xml.etree.ElementTree as ET

import numpy as np
import pytest
import yaml

from integ_operator_web.arm.target_collision import load_settings

SETTINGS = {'base_frame': 'mount_frame',
            'arms': {'left': 'left_tcp', 'right': 'right_tcp'},
            'collision': {'minimum_distance_m': .03, 'detection_distance_m': .12}}


def test_target_settings_require_explicit_geometry_and_distances(tmp_path):
    path = tmp_path / 'target.yaml'
    path.write_text(yaml.safe_dump(SETTINGS))
    assert load_settings(path) == SETTINGS
    for change in ({'arms': {}}, {'base_frame': ''}, {'collision': None},
                   {'collision': SETTINGS['collision'] | {'minimum_distance_m': float('nan')}},
                   {'collision': SETTINGS['collision'] | {'detection_distance_m': .01}}):
        path.write_text(yaml.safe_dump(SETTINGS | change))
        with pytest.raises(ValueError):
            load_settings(path)


@pytest.fixture
def robot():
    root = ET.Element('robot', name='analytic')
    for name in ('body_frame', 'mount_frame'):
        ET.SubElement(root, 'link', name=name)
    joint = ET.SubElement(root, 'joint', name='mount', type='fixed')
    ET.SubElement(joint, 'parent', link='body_frame')
    ET.SubElement(joint, 'child', link='mount_frame')
    for side, y in (('left', -.07), ('right', .07)):
        axes = ('1 0 0', '0 1 0', '0 0 1', '1 0 0', '0 1 0', '0 0 1', '0 0 1')
        parent = 'mount_frame'
        for i, axis in enumerate(axes, 1):
            name = f'{side}_link{i}'
            link = ET.SubElement(root, 'link', name=name)
            inertia = ET.SubElement(link, 'inertial')
            ET.SubElement(inertia, 'mass', value='1')
            ET.SubElement(inertia, 'inertia', ixx='1', iyy='1', izz='1', ixy='0', ixz='0', iyz='0')
            shape = ET.SubElement(ET.SubElement(link, 'collision'), 'geometry')
            ET.SubElement(shape, 'sphere', radius='.04')
            visual = ET.SubElement(ET.SubElement(link, 'visual'), 'geometry')
            ET.SubElement(visual, 'sphere', radius='.04')
            joint = ET.SubElement(root, 'joint', name=f'{side}_joint{i}',
                                  type='prismatic' if i < 4 else 'revolute')
            ET.SubElement(joint, 'parent', link=parent)
            ET.SubElement(joint, 'child', link=name)
            ET.SubElement(joint, 'axis', xyz=axis)
            ET.SubElement(joint, 'origin', xyz=f'.12 {y if i == 1 else 0} 0')
            ET.SubElement(joint, 'limit', lower='-2', upper='2', velocity='1')
            parent = name
        ET.SubElement(root, 'link', name=side + '_tcp')
        joint = ET.SubElement(root, 'joint', name=side + '_tip', type='fixed')
        ET.SubElement(joint, 'parent', link=parent)
        ET.SubElement(joint, 'child', link=side + '_tcp')
    names = [f'{side}_joint{i}' for side in ('right', 'left') for i in range(1, 8)]
    return ET.tostring(root, encoding='unicode'), {'joints': names}, {n: 0. for n in names}


def test_joint_target_checks_goal_instead_of_feedback_and_rebuilds_on_change(robot):
    from integ_operator_web.arm.model import load_arm_model
    from integ_operator_web.arm.target_collision import TargetCollision
    from integ_operator_web.arm.console_types import ConsoleError
    xml, parameters, positions = robot
    model = load_arm_model(xml, parameters['joints'])
    query = TargetCollision(SETTINGS, lambda _: None)
    assert query.inspect(model, positions, positions)['status'] == 'clear'
    near = query.inspect(model, positions | {'left_joint2': .04}, positions)
    assert near['status'] == 'near' and near['distance_mm'] == pytest.approx(20.)
    target = positions | {'left_joint2': .08}
    report = query.inspect(model, target, positions)
    assert report['status'] == 'collision' and report['distance_mm'] == pytest.approx(-20.)
    assert len(report['links']) == 2 and report['margin_mm'] == 30
    assert query.inspect(model, positions, target)['status'] == 'clear'
    changed = load_arm_model(xml.replace('<collision>', '<ignored>').replace('</collision>', '</ignored>'),
                             parameters['joints'])
    with pytest.raises(ConsoleError, match='缺少碰撞几何'):
        query.inspect(changed, target, positions)


def test_joint_target_requires_held_arm_feedback(robot):
    from integ_operator_web.arm.model import load_arm_model
    from integ_operator_web.arm.target_collision import TargetCollision
    from integ_operator_web.arm.console_types import ConsoleError
    xml, parameters, positions = robot
    model = load_arm_model(xml, parameters['joints'][:7])
    target = {name: 0. for name in parameters['joints'][:7]}
    query = TargetCollision(SETTINGS, lambda _: None)
    assert query.inspect(model, target, positions | {'left_joint2': .08})['status'] == 'collision'
    for feedback in (target, positions | {'left_joint2': float('nan')}):
        with pytest.raises(ConsoleError, match='缺少有效'):
            query.inspect(model, target, feedback)


def test_joint_target_body_collision_uses_only_known_mount_geometry(robot):
    from integ_operator_web.arm.model import load_arm_model
    from integ_operator_web.arm.target_collision import TargetCollision

    xml, parameters, positions = robot
    root = ET.fromstring(xml)
    body = root.find("link[@name='body_frame']")
    obstacle = ET.SubElement(body, 'collision')
    ET.SubElement(obstacle, 'origin', xyz='.48 -.22 0')
    ET.SubElement(ET.SubElement(obstacle, 'geometry'), 'sphere', radius='.04')
    # An independent axis without feedback must not be assumed at zero.
    sensor = ET.SubElement(root, 'link', name='sensor')
    inertia = ET.SubElement(sensor, 'inertial')
    ET.SubElement(inertia, 'mass', value='1')
    ET.SubElement(inertia, 'inertia', ixx='1', iyy='1', izz='1', ixy='0', ixz='0', iyz='0')
    shape = ET.SubElement(sensor, 'collision')
    ET.SubElement(shape, 'origin', xyz='.48 -.07 0')
    ET.SubElement(ET.SubElement(shape, 'geometry'), 'sphere', radius='.04')
    joint = ET.SubElement(root, 'joint', name='sensor_axis', type='continuous')
    ET.SubElement(joint, 'parent', link='body_frame')
    ET.SubElement(joint, 'child', link='sensor')
    xml = ET.tostring(root, encoding='unicode')
    model = load_arm_model(xml, parameters['joints'])
    query = TargetCollision(SETTINGS, lambda _: None)
    assert query.inspect(model, positions, positions)['status'] == 'clear'
    report = query.inspect(model, positions | {'left_joint2': -.14}, positions)
    assert report['status'] == 'collision' and 'arm_vs_body' in report['scope']
    assert set(report['links']) == {'body_frame', 'left_link4'}


def test_joint_target_large_body_stl_preserves_extreme_vertices():
    from integ_operator_web.arm.collision_model import _body_stl
    count = 200_001
    triangles = np.zeros(count, dtype=[('normal', '<f4', 3), ('points', '<f4', (3, 3)), ('attr', '<u2')])
    triangles['points'][0] = np.eye(3)
    triangles['points'][-1, 0] = (-2, 0, 0)
    raw = bytes(80) + count.to_bytes(4, 'little') + triangles.tobytes()
    compact = _body_stl(raw)
    assert int.from_bytes(compact[80:84], 'little') == 4
    vertices = np.frombuffer(compact, triangles.dtype, offset=84)['points'].reshape(-1, 3)
    assert set(map(tuple, vertices)) == {(1, 0, 0), (0, 1, 0), (0, 0, 1), (-2, 0, 0)}
    with pytest.raises(ValueError, match='长度错误'):
        _body_stl(raw[:-1])
