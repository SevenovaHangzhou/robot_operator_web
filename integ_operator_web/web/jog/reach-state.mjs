// Preview identity is independent of control ownership. It never authorizes a move.
function sameReachIdentity(preview, state) {
  return Boolean(preview && state?.feedback_fresh && preview.arm === state.selected_arm &&
    preview.model_hash === state.model_hash && preview.runtime_generation === state.runtime_generation);
}

export function reachValid(preview, state, now) {
  if (!sameReachIdentity(preview, state) || state.busy || state.stopping ||
      now - preview.receivedAt > preview.valid_for_s * 1000) return false;
  const positions = Object.fromEntries((state.model_joint_names || state.joint_names || [])
    .map((n, i) => [n, (state.model_q_rad || state.q_rad || [])[i]]));
  return Object.entries(preview.positions).every(([n, value]) =>
    Number.isFinite(positions[n]) && Number.isFinite(preview.position_tolerances?.[n]) &&
    preview.position_tolerances[n] > 0 && Math.abs(positions[n] - value) <= preview.position_tolerances[n]);
}

// A retained ray is the last idle estimate, fixed at its captured origin. It is
// a visual reference during this movement, never a newly accepted reach result.
export function reachVisible(preview, state, now) {
  return sameReachIdentity(preview, state) && (preview.retained || reachValid(preview, state, now));
}

export function updateReachDisplay(preview, state, now, motion = false) {
  if (!sameReachIdentity(preview, state)) return null;
  if (motion || state.busy || state.stopping) return preview.retained ? preview : {...preview, retained: true};
  return !preview.retained && reachValid(preview, state, now) ? preview : null;
}

export function canSwitch(arm, jog) {
  return arm?.lease !== 'you' && jog?.lease !== 'you' && !arm?.moving && !jog?.busy && !jog?.armed &&
    !arm?.pending && !jog?.pending;
}

export const reachReasons = {
  search_cap: '预览上限', budget: '搜索预算', ik_boundary: '局部求解边界',
  joint_margin: '关节余量', collision_margin: '碰撞余量', real_collision: '模型碰撞',
  collision_uncertain: '碰撞复核不确定', path_resolution: '路径精度',
};

// Schedule read-only work after release and settled feedback, even while armed.
export class IdleReachRefresh {
  constructor() { this.nextAt = 0; }
  ready(state, now, {active, pending, preview, motion} = {}) {
    if (!active || !state?.feedback_fresh || !state.tcp_mm || motion || state.busy || state.stopping) {
      this.anchor = null; return false;
    }
    if (!reachValid(this.anchor, state, now)) {
      const names = state.model_joint_names || state.joint_names || [];
      const values = state.model_q_rad || state.q_rad || [];
      if (!names.length || names.some(n => !Number.isFinite(state.reach_position_tolerances?.[n]))) return false;
      this.anchor = {arm: state.selected_arm, model_hash: state.model_hash,
        runtime_generation: state.runtime_generation, positions: Object.fromEntries(names.map((n, i) => [n, values[i]])),
        position_tolerances: state.reach_position_tolerances,
        receivedAt: now, valid_for_s: Infinity};
      this.settledAt = now;
    }
    const current = reachValid(preview, state, now) && now - preview.receivedAt < (preview.valid_for_s * 1000 - 2500);
    return !pending && !current && now >= this.nextAt && now - this.settledAt >= 750;
  }
  started(now) { this.nextAt = now + 5000; }
  stopped() { this.anchor = null; this.nextAt = 0; }
}
