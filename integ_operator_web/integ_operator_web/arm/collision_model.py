"""Import the artifact's arm collision geometry; never derive it from visuals."""
import math
import xml.etree.ElementTree as ET

import mujoco


def _arm_joints(root, base, tip):
    links = {link.get('name') for link in root.findall('link')}
    if base not in links or tip not in links:
        raise ValueError('参考系或工具 frame 不在模型中')
    parents = {j.find('child').get('link'): j for j in root.findall('joint')}
    if len(parents) != len(root.findall('joint')):
        raise ValueError('模型存在多个父关节')
    chain, seen = [], set()
    while tip != base:
        if tip in seen or tip not in parents:
            raise ValueError('工具 frame 不在参考系下游')
        seen.add(tip)
        joint = parents[tip]
        tip = joint.find('parent').get('link')
        kind = joint.get('type')
        if kind not in ('fixed', 'prismatic', 'revolute') or joint.find('mimic') is not None:
            raise ValueError('链中包含未支持的关节类型或 mimic')
        origin = joint.find('origin')
        if origin is not None:
            for key in ('xyz', 'rpy'):
                vec = [float(v) for v in origin.get(key, '0 0 0').split()]
                if len(vec) != 3 or not all(map(math.isfinite, vec)):
                    raise ValueError('URDF 三维向量无效')
        if kind == 'fixed':
            continue
        axis, limit = joint.find('axis'), joint.find('limit')
        if axis is not None:
            vec = [float(v) for v in axis.get('xyz', '1 0 0').split()]
            if len(vec) != 3 or not all(map(math.isfinite, vec)) or math.hypot(*vec) < 1e-12:
                raise ValueError('关节轴无效')
        if limit is None:
            raise ValueError('关节限位缺失')
        lo, hi, vel = (float(limit.get(k, 'nan')) for k in ('lower', 'upper', 'velocity'))
        if not all(map(math.isfinite, (lo, hi, vel))) or lo >= hi or vel <= 0:
            raise ValueError('关节限位无效')
        chain.append(joint)
    return chain


def arm_collision_links(root, settings, model, names):
    children = {}
    for joint in root.findall('joint'):
        children.setdefault(joint.find('parent').get('link'), []).append(joint.find('child').get('link'))
    result = {}
    covered = set()
    for side, tip in settings['arms'].items():
        arm = _arm_joints(root, settings['base_frame'], tip)
        joints = {joint.get('name') for joint in arm}
        if joints.issubset(names):
            covered.update(joints)
        if len(arm) != 7:
            raise ValueError('碰撞模型需要每臂完整的 7 个受控关节')
        descendants = {j.find('child').get('link') for j in arm}
        pending = list(descendants)
        while pending:
            for link in children.get(pending.pop(), []):
                if link not in descendants:
                    descendants.add(link)
                    pending.append(link)
        result[side] = descendants
    if result.get('left', set()) & result.get('right', set()):
        raise ValueError('双臂碰撞链不能共享下游连杆')
    if not covered or any(not j.prismatic and j.name not in covered for j in model.joints):
        raise ValueError('配置未覆盖全部受控机械臂关节')
    return result


def _body_stl(raw):
    # MuJoCo uses convex hulls for mesh collisions but rejects STL files above
    # 200k faces before computing them. Keep all extreme vertices, never sample.
    count = int.from_bytes(raw[80:84], 'little')
    if count <= 200_000:
        return raw
    if len(raw) != 84 + 50 * count:
        raise ValueError('机身碰撞 STL 长度错误')
    import numpy as np
    from scipy.spatial import ConvexHull, QhullError

    triangle = np.dtype([('normal', '<f4', 3), ('points', '<f4', (3, 3)), ('attr', '<u2')])
    points = np.frombuffer(raw, triangle, offset=84)['points'].reshape(-1, 3)
    try:
        hull = ConvexHull(points)
    except QhullError as exc:
        raise ValueError('无法计算机身碰撞凸包') from exc
    faces = np.zeros(len(hull.simplices), dtype=triangle)
    faces['normal'] = hull.equations[:, :3]
    vertices = points[hull.simplices]
    a, b, c = vertices.transpose(1, 0, 2)
    flip = (np.cross(b - a, c - a) * faces['normal']).sum(axis=1) < 0
    vertices[flip] = vertices[flip, ::-1]
    faces['points'] = vertices
    return bytes(80) + len(faces).to_bytes(4, 'little') + faces.tobytes()


def _body_links(root, base, names, arm_links):
    """Only include structures whose transform to the mount is known at the target."""
    graph = {}
    for joint in root.findall('joint'):
        if joint.get('type') != 'fixed' and joint.get('name') not in names:
            continue
        parent, child = joint.find('parent').get('link'), joint.find('child').get('link')
        if parent in arm_links or child in arm_links:
            continue
        graph.setdefault(parent, set()).add(child)
        graph.setdefault(child, set()).add(parent)
    found, pending = {base}, [base]
    while pending:
        for link in graph.get(pending.pop(), ()):
            if link not in found:
                found.add(link)
                pending.append(link)
    return found


def artifact_model(model, names, settings, mesh_lookup):
    root = ET.fromstring(model.source_xml)
    groups = arm_collision_links(root, settings, model, names)
    arm_links = set().union(*groups.values())
    keep = arm_links | _body_links(root, settings['base_frame'], names, arm_links)
    assets = {}
    for tag in ('ros2_control', 'mujoco', 'gazebo', 'transmission'):
        for element in root.findall(tag):
            root.remove(element)
    for link in root.findall('link'):
        for visual in link.findall('visual'):
            link.remove(visual)
        for i, collision in enumerate(link.findall('collision')):
            if link.get('name') not in keep:
                link.remove(collision)
                continue
            collision.set('name', f'target_collision_{link.get("name")}_{i}')
            geometry = collision.find('geometry')
            if geometry is None or len(geometry) != 1:
                raise ValueError('URDF 碰撞体必须包含一个明确的几何形状')
            mesh = geometry.find('mesh')
            if mesh is not None:
                uri = mesh.get('filename', '')
                source = mesh_lookup(uri[len('package://'):]) if uri.startswith('package://') else None
                if source is None or source.suffix.lower() != '.stl':
                    raise ValueError('碰撞 STL 缺失、不受支持或路径越界')
                raw = source.read_bytes()
                key = f'target_collision_mesh_{len(assets)}.stl'
                assets[key] = raw if link.get('name') in arm_links else _body_stl(raw)
                mesh.set('filename', key)
            elif geometry[0].tag not in ('box', 'sphere', 'cylinder'):
                raise ValueError('不支持的 URDF 碰撞几何')
    controlled = {j.find('child').get('link') for j in root.findall('joint') if j.get('name') in names}
    for link in root.findall('link'):
        name = link.get('name')
        physical = name in controlled or link.find('inertial') is not None
        if name in arm_links and physical and not link.findall('collision'):
            raise ValueError(f'受控连杆或末端工具 {name} 缺少碰撞几何')
    extension = ET.SubElement(root, 'mujoco')
    ET.SubElement(extension, 'compiler', fusestatic='false', discardvisual='true', inertiafromgeom='false')
    try:
        model = mujoco.MjModel.from_xml_string(ET.tostring(root, encoding='unicode'), assets)
    except ValueError as exc:
        raise ValueError(f'运行 URDF 碰撞模型加载失败：{exc}') from exc
    return model, groups
