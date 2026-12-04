import {reachValid, reachReasons} from './reach-state.mjs';

export class ReachControls {
  constructor(container, view) {
    this.view = view;
    const heading = document.createElement('div'); heading.className = 'section-head';
    const title = document.createElement('h2'); title.textContent = 'TCP 方向范围';
    this.button = document.createElement('button'); this.button.textContent = '估算 / 刷新范围';
    this.button.type = 'button'; this.button.disabled = true;
    heading.append(title, this.button);
    this.message = document.createElement('p'); this.message.className = 'muted';
    this.message.textContent = '停稳后可估算当前姿态沿机器人本体 ±XYZ 的连续范围。';
    this.rows = document.createElement('div'); this.rows.className = 'reach-rows';
    const note = document.createElement('p'); note.className = 'muted';
    note.textContent = '红 X · 绿 Y · 蓝 Z；正向实线、反向虚线。保持姿态与其他轴，仅检查已建模的臂间/自碰撞；未包含躯干和环境。';
    container.append(heading, this.message, this.rows, note);
    this.button.addEventListener('click', () => this.refresh());
    setInterval(() => this.update(this.state), 250);
  }
  update(state) {
    this.state = state;
    this.button.disabled = this.busy || !state?.feedback_fresh || !state?.tcp_mm || state.busy || state.stopping;
    if (this.preview && !reachValid(this.preview, state, performance.now())) {
      this.preview = null; this.view()?.setReach(null); this.rows.replaceChildren();
      this.message.textContent = '范围已失效：姿态变化、反馈失效或超过 10 秒，请停稳后刷新。';
    }
  }
  async refresh() {
    if (this.button.disabled) return;
    this.busy = true; this.preview = null; this.view()?.setReach(null); this.rows.replaceChildren();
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
      this.message.textContent = `局部估计 · ${result.direction_frame} 方向 · 搜索上限 ${result.cap_mm} mm · ≈ 为估计，≥ 为仅验证到此处`;
      for (const ray of result.rays) {
        const row = document.createElement('p'); row.className = `reach-ray reach-${ray.axis[0]}`;
        const axis = document.createElement('b'); axis.textContent = ray.axis.toUpperCase();
        const length = document.createElement('span'); length.textContent = `${ray.capped ? '≥' : '≈'} ${ray.length_mm.toFixed(1)} mm`;
        const reason = document.createElement('span'); reason.textContent = reachReasons[ray.reason] || ray.reason;
        row.title = ray.detail; row.append(axis, length, reason); this.rows.append(row);
      }
    } catch (error) { this.message.textContent = `范围未显示：${error.message}`; }
    finally { clearTimeout(timer); this.busy = false; this.update(this.state); }
  }
}
