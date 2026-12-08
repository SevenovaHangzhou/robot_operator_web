import {reachValid, reachReasons, IdleReachRefresh, updateReachDisplay} from './reach-state.mjs';

export class ReachControls {
  constructor(container, view, active = () => !document.hidden, motion = () => false) {
    this.view = view;
    this.active = active; this.motion = motion; this.automatic = new IdleReachRefresh();
    const heading = document.createElement('div'); heading.className = 'section-head';
    const title = document.createElement('h2'); title.textContent = 'TCP 方向范围';
    this.button = document.createElement('button'); this.button.textContent = '估算 / 刷新范围';
    this.button.type = 'button'; this.button.disabled = true;
    heading.append(title, this.button);
    this.message = document.createElement('p'); this.message.className = 'muted';
    this.message.textContent = '停稳后自动显示 TCP ±XYZ 范围；移动时保留起步范围，松键停稳后重新计算。';
    this.rows = document.createElement('div'); this.rows.className = 'reach-rows';
    const note = document.createElement('p'); note.className = 'muted';
    note.textContent = '红 X · 绿 Y · 蓝 Z；正向实线、反向虚线。保持姿态与其他轴，仅检查已建模的臂间/自碰撞；未包含躯干和环境。';
    container.append(heading, this.message, this.rows, note);
    this.button.addEventListener('click', () => this.refresh());
    setInterval(() => this.update(this.state), 250);
  }
  update(state) {
    this.state = state;
    const motion = Boolean(this.motion());
    this.button.disabled = this.busy || motion || !state?.feedback_fresh || !state?.tcp_mm || state.busy || state.stopping;
    const now = performance.now();
    const next = updateReachDisplay(this.preview, state, now, motion);
    if (next !== this.preview) {
      if (this.preview?.retained && !next) this.automatic.stopped();
      this.preview = next; this.view()?.setReach(next);
      if (!next) {
        this.rows.replaceChildren();
        this.message.textContent = '等待停稳，正在准备重新计算范围。';
      }
    }
    if (next?.retained) this.message.textContent = '运动中保留起步时的范围；松键停稳后清除并重新计算。';
    if (this.automatic.ready(state, now, {active: Boolean(this.view()) && this.active(),
      pending: this.busy, preview: this.preview, motion})) this.refresh();
  }
  async refresh() {
    if (this.button.disabled) return;
    this.busy = true; this.automatic.started(performance.now());
    this.message.textContent = '后台估算中；姿态变化会自动取消，不占用运动控制权。';
    this.update(this.state);
    const abort = new AbortController(), timer = setTimeout(() => abort.abort(), 17000);
    try {
      const response = await fetch('/api/jog/reach', {method: 'POST', credentials: 'same-origin',
        headers: {'Content-Type': 'application/json'}, body: JSON.stringify({arm: this.state.selected_arm}), signal: abort.signal});
      const result = await response.json();
      if (!response.ok) throw new Error(result.message || '范围估计失败');
      const preview = {...result, receivedAt: performance.now()};
      if (!reachValid(preview, this.state, performance.now())) throw new Error('姿态或配置已变化，请重新刷新范围');
      this.preview = preview; this.view()?.setReach(preview);
      this.rows.replaceChildren();
      this.message.textContent = `局部估计 · ${result.direction_frame} 方向 · 搜索上限 ${result.cap_mm} mm · ≈ 为估计，≥ 为仅验证到此处`;
      for (const ray of result.rays) {
        const row = document.createElement('p'); row.className = `reach-ray reach-${ray.axis[0]}`;
        const axis = document.createElement('b'); axis.textContent = ray.axis.toUpperCase();
        const length = document.createElement('span'); length.textContent = `${ray.capped ? '≥' : '≈'} ${ray.length_mm.toFixed(1)} mm`;
        const reason = document.createElement('span'); reason.textContent = reachReasons[ray.reason] || ray.reason;
        row.title = ray.detail; row.append(axis, length, reason); this.rows.append(row);
      }
    } catch (error) { this.message.textContent = `范围未显示：${error.name === 'AbortError' ? '计算超时，稍后自动重试' : error.message}`; }
    finally { clearTimeout(timer); this.busy = false; this.update(this.state); }
  }
}
