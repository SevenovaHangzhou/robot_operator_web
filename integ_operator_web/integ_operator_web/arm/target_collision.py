"""Read-only collision query at the joint target, independent of Rolling output."""

import math
from threading import Lock

from .console_types import ConsoleError


class TargetCollision:
    def __init__(self, settings=None, mesh_lookup=None):
        self.settings = settings
        self.mesh_lookup = mesh_lookup
        self._lock = Lock()
        self._key = self._checker = None

    @property
    def configured(self):
        return bool(self.settings and self.settings['collision'] is not None)

    def _build(self, model, names):
        import mink
        from ..cartesian.arm_layout import ArmLayout
        from ..cartesian.collision_model import artifact_model
        from ..cartesian.real_collision import ArmCollision, CollisionPolicy

        layout = ArmLayout(model.source_xml, names, self.settings, observation_only=True)
        covered = {name for chain in layout.chains.values() for name in chain.names}
        if any(not joint.prismatic and joint.name not in covered for joint in model.joints):
            raise ValueError("配置未覆盖全部受控机械臂关节")
        mj, groups, sources = artifact_model(model.source_xml, names, settings=self.settings,
                                             mesh_lookup=self.mesh_lookup, collisions=True, include_body=True)
        if mj.nq != mj.njnt or mj.nv != mj.njnt:
            raise ValueError("碰撞检查仅支持标量关节")
        policy = CollisionPolicy(**self.settings['collision'])
        arms = ArmCollision(mj, names, groups, policy, sources)
        # Keep Cartesian motion constraints unchanged. For this endpoint query only,
        # add arm vs mount/body pairs using the same weld and adjacency exclusions.
        links = set().union(*groups.values())
        arm_geoms = [g for g in range(mj.ngeom) if mj.body(int(mj.geom_bodyid[g])).name in links]
        body_geoms = sorted(set(range(mj.ngeom)) - set(arm_geoms))
        extra = []
        if body_geoms:
            limit = mink.CollisionAvoidanceLimit(
                mj, [(arm_geoms, body_geoms)], gain=policy.gain,
                minimum_distance_from_collisions=policy.minimum_distance_m,
                collision_detection_distance=policy.detection_distance_m)
            extra = sorted(limit.geom_id_pairs)
        return arms, extra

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
                checker, body_pairs = self._checker
            # Only immutable geometry is shared. Each request owns its configuration.
            mj = checker.model
            data = mujoco.MjData(mj)
            for name in set(names).union(checker.feedback_names):
                value = target[name] if name in target else positions.get(name)
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                    raise ValueError(f"缺少有效的关节值 {name}")
                data.qpos[mj.jnt_qposadr[mj.joint(name).id]] = value
            mujoco.mj_forward(mj, data)
            # A first pair inside the policy margin can hide actual contact elsewhere.
            distance, a, b = min((checker._distance(data, a, b, checker.policy.detection_distance_m), a, b)
                                 for a, b in checker.pairs + body_pairs)
            scope = checker.scope + (['arm_vs_body'] if body_pairs else [])
            result = {'status': 'clear', 'scope': scope}
            if distance < checker.policy.minimum_distance_m:
                result.update(status='collision' if distance <= 0 else 'near',
                              links=[mj.body(int(mj.geom_bodyid[g])).name for g in (a, b)],
                              distance_mm=distance * 1000, margin_mm=checker.policy.minimum_distance_m * 1000)
            return result
        except (ImportError, OSError, ValueError, KeyError, RuntimeError) as exc:
            raise ConsoleError("collision_unavailable", f"目标姿态碰撞检查失败，未发送。{exc}") from exc
