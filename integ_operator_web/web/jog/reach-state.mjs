// Preview identity is independent of control ownership. It never authorizes a move.
export function reachValid(preview, state, now) {
  if (!preview || !state?.feedback_fresh || state.busy || state.stopping ||
      preview.arm !== state.selected_arm || preview.model_hash !== state.model_hash ||
      preview.runtime_generation !== state.runtime_generation ||
      now - preview.receivedAt > preview.valid_for_s * 1000) return false;
  const positions = Object.fromEntries((state.model_joint_names || state.joint_names || [])
    .map((n, i) => [n, (state.model_q_rad || state.q_rad || [])[i]]));
  return Object.entries(preview.positions).every(([n, value]) =>
    Number.isFinite(positions[n]) && Math.abs(positions[n] - value) <= 1e-5);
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
