"""Read-only geometry check for a single joint goal. Never plans or sends motion."""

from itertools import combinations
import math
from threading import Lock

import yaml

from .console_types import ConsoleError


def load_settings(path):
    settings = yaml.safe_load(path.read_text(encoding='utf-8'))
    if not isinstance(settings, dict) or set(settings) != {'base_frame', 'arms', 'collision'}:
        raise ValueError('target collision config requires base_frame, arms and collision')
    base, arms = settings['base_frame'], settings['arms']
    if (not isinstance(base, str) or not base.strip() or not isinstance(arms, dict)
            or not arms or not set(arms) <= {'left', 'right'}
            or any(not isinstance(tip, str) or not tip.strip() for tip in arms.values())
            or len(set(arms.values())) != len(arms)):
        raise ValueError('Specify a base frame and distinct arm tip links')
    policy = settings['collision']
    if (not isinstance(policy, dict) or set(policy) != {'minimum_distance_m', 'detection_distance_m'}
            or any(type(v) not in (int, float) or not math.isfinite(v) for v in policy.values())
            or not 0 < policy['minimum_distance_m'] < policy['detection_distance_m']):
        raise ValueError('Invalid target collision distances')
    return settings


def _pairs(model, groups):
    """Exclude only rigid, adjacent or mask-incompatible pairs; skip body vs body."""
    side = {g: name for name, links in groups.items() for g in range(model.ngeom)
            if model.body(int(model.geom_bodyid[g])).name in links}
    weld = model.body_weldid[model.geom_bodyid]
    parent = model.body_weldid[model.body_parentid[weld]]
    pairs, scope = [], set()
    for a, b in combinations(range(model.ngeom), 2):
        if a not in side and b not in side:
            continue
        if weld[a] == weld[b] or weld[a] == parent[b] or weld[b] == parent[a]:
            continue
        if not (model.geom_contype[a] & model.geom_conaffinity[b]
                or model.geom_contype[b] & model.geom_conaffinity[a]):
            continue
        pairs.append((a, b))
        if a not in side or b not in side:
            scope.add('arm_vs_body')
        elif side[a] == side[b]:
            scope.add(side[a] + '_self')
        else:
            scope.add('between_arms')
    required = (['between_arms'] if len(groups) == 2 else []) + [s + '_self' for s in groups]
    if not set(required) <= scope:
        raise ValueError('双臂互碰或单臂自碰撞检查对缺失')
    return pairs, required + (['arm_vs_body'] if 'arm_vs_body' in scope else [])


def _feedback(model, pairs):
    # Shared ancestors move both shapes together. Only relative axes affect distance.
    ancestors = {}
    for g in {g for pair in pairs for g in pair}:
        joints, body = set(), int(model.geom_bodyid[g])
        while body:
            start = model.body_jntadr[body]
            joints.update(model.joint(j).name for j in range(start, start + model.body_jntnum[body]))
            body = int(model.body_parentid[body])
        ancestors[g] = joints
    return set().union(*(ancestors[a] ^ ancestors[b] for a, b in pairs))


class TargetCollision:
    def __init__(self, settings=None, mesh_lookup=None):
        self.settings = settings
        self.mesh_lookup = mesh_lookup
        self._lock = Lock()
        self._key = self._checker = None

    @property
    def configured(self):
        return self.settings is not None

    def _build(self, model, names):
        from .collision_model import artifact_model

        mj, groups = artifact_model(model, names, self.settings, self.mesh_lookup)
        if mj.nq != mj.njnt or mj.nv != mj.njnt:
            raise ValueError('碰撞检查仅支持标量关节')
        pairs, scope = _pairs(mj, groups)
        return mj, pairs, scope, _feedback(mj, pairs).union(names)

    def inspect(self, model, target, positions):
        if not self.configured:
            return {'status': 'unconfigured'}
        try:
            import mujoco

            names = tuple(target)
            key = model.source_sha256, names
            with self._lock:
                if self._key != key:
                    self._checker = self._build(model, names)
                    self._key = key
                mj, pairs, scope, required = self._checker
            data = mujoco.MjData(mj)
            for name in required:
                value = target[name] if name in target else positions.get(name)
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                    raise ValueError(f'缺少有效的关节值 {name}')
                data.qpos[mj.jnt_qposadr[mj.joint(name).id]] = value
            mujoco.mj_forward(mj, data)
            policy = self.settings['collision']
            cap, margin = policy['detection_distance_m'], policy['minimum_distance_m']
            # A first pair inside the policy margin can hide actual contact elsewhere.
            nearest = None
            for a, b in pairs:
                distance = float(mujoco.mj_geomDistance(mj, data, a, b, cap, None))
                if not math.isfinite(distance):
                    raise ValueError('碰撞距离计算失败')
                if distance < margin and (nearest is None or distance < nearest[0]):
                    nearest = distance, a, b
            result = {'status': 'clear', 'scope': scope}
            if nearest:
                distance, a, b = nearest
                result.update(status='collision' if distance <= 0 else 'near',
                              links=[mj.body(int(mj.geom_bodyid[g])).name for g in (a, b)],
                              distance_mm=distance * 1000, margin_mm=margin * 1000)
            return result
        except (ImportError, OSError, ValueError, KeyError, RuntimeError) as exc:
            raise ConsoleError('collision_unavailable', f'目标姿态碰撞检查失败，未发送。{exc}') from exc
