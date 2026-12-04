// Explicit finite pose payloads. Blank inputs must never turn into zero targets.
export function numbers(values, limit = Infinity) {
  const result = values.map(value => {
    if (typeof value === 'boolean' || value == null || String(value).trim() === '') throw new Error('请填写完整目标数值，空白不能代替 0');
    const n = Number(value);
    if (!Number.isFinite(n) || Math.abs(n) > limit) throw new Error(limit === 180 ? 'RPY 必须在 ±180° 内' : '请输入有限的目标坐标');
    return n;
  });
  if (result.length !== 3) throw new Error('目标必须包含三个数值');
  return result;
}
export function absoluteRequest(kind, xyz, rpy, frame, speed, angularSpeed) {
  if (!['xyz', 'rpy', 'pose'].includes(kind) || !frame) throw new Error('请等待坐标系就绪');
  return {frame, speed_mm_s: speed, speed_deg_s: angularSpeed,
    ...(kind !== 'rpy' ? {target_xyz_mm: numbers(xyz)} : {}),
    ...(kind !== 'xyz' ? {target_rpy_deg: numbers(rpy, 180)} : {})};
}
export function orientationDifference(a, b) {
  if (!a || !b) return null;
  const length = Math.hypot(...a) * Math.hypot(...b);
  if (!length) return null;
  return 2 * Math.acos(Math.min(1, Math.abs(a.reduce((sum, value, i) => sum + value*b[i], 0)) / length)) * 180 / Math.PI;
}
export class PoseFeedback {
  begin(state, label) { this.start = state; this.label = label; }
  update(state) {
    if (!this.start || this.start.selected_arm !== state.selected_arm || this.start.model_identity !== state.model_identity) return null;
    return {label: this.label, distance: Math.hypot(...state.tcp_mm.map((v, i) => v-this.start.tcp_mm[i])),
      angle: orientationDifference(this.start.tcp_orientation_xyzw, state.tcp_orientation_xyzw)};
  }
}
