// Manual mode selection uses the same server authority as automatic selection.
export function modeSwitchState(status, {pending = false, cartesian = null} = {}) {
  const mode = status?.control_mode;
  const current = mode?.current;
  let reason = '';
  if (!mode?.manual_supported) reason = '当前服务未提供手动模式切换';
  else if (pending || mode.switching) reason = '正在切换控制器，请等待实时确认';
  else if (status.lease !== 'you') reason = '请先在关节页获取机械臂控制权';
  else if (status.moving || status.sequence || status.enable?.busy ||
      cartesian?.armed || cartesian?.busy || cartesian?.pending) reason = '请先结束运动、序列或末端接管';
  else if (status.control_authority?.phase !== 'leased') reason = '等待控制器确认停稳';
  else if (!mode.service_available) reason = '控制模式切换服务不可用';
  return {current, disabled: Boolean(reason), reason};
}

export class ControllerMode {
  constructor(root, send) {
    this.send = send;
    this.buttons = [...root.querySelectorAll('[data-controller-mode]')];
    this.label = root.querySelector('[data-controller="current"]');
    this.note = root.querySelector('[data-controller="note"]');
    this.pending = false;
    this.notice = '';
    for (const button of this.buttons) {
      button.addEventListener('click', () => this.select(button.dataset.controllerMode));
    }
    this.update(null);
  }
  update(status, {cartesian = null} = {}) {
    this.status = status; this.cartesian = cartesian;
    const view = modeSwitchState(status, {pending: this.pending, cartesian});
    for (const button of this.buttons) {
      const selected = button.dataset.controllerMode === view.current;
      button.disabled = view.disabled || selected;
      button.setAttribute('aria-pressed', String(selected));
      button.classList.toggle('on', selected);
      button.title = view.reason || (selected ? '当前控制器' : `切换到 ${button.textContent.trim()}`);
    }
    this.label.textContent = status?.control_mode?.switching || this.pending ? '切换确认中…'
      : view.current === 'jtc' ? '当前 JTC' : view.current === 'rolling' ? '当前 Rolling' : '模式待确认';
    this.note.textContent = this.notice || view.reason || '已持有控制权，可直接选择控制器；切换结果由运行栈确认。';
  }
  async select(target) {
    const view = modeSwitchState(this.status, {pending: this.pending, cartesian: this.cartesian});
    if (view.disabled || target === view.current || !['jtc', 'rolling'].includes(target)) return;
    this.pending = true; this.notice = ''; this.update(this.status, {cartesian: this.cartesian});
    try {
      await this.send({mode: target});
      this.notice = `已确认 ${target === 'jtc' ? 'JTC' : 'Rolling'}；未发送运动目标。`;
    } catch (error) {
      this.notice = `模式切换未完成：${error.message}。没有自动重试。`;
    } finally {
      this.pending = false; this.update(this.status, {cartesian: this.cartesian});
    }
  }
}
