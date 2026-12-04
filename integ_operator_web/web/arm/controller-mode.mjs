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
  else if (!status.feedback_fresh) reason = '等待新鲜关节反馈';
  else if (status.enable?.state !== 'ENABLED') reason = '请先使能机械臂';
  else if (!mode.service_available) reason = '控制模式切换服务不可用';
  else if (!['jtc', 'rolling'].includes(current)) reason = '当前控制器模式待确认';
  return {current, disabled: Boolean(reason), reason, target: current === 'jtc' ? 'rolling' : 'jtc'};
}

export class ControllerMode {
  constructor(root, send) {
    this.send = send;
    this.button = root.querySelector('[data-controller="switch"]');
    this.label = root.querySelector('[data-controller="current"]');
    this.note = root.querySelector('[data-controller="note"]');
    this.pending = false;
    this.notice = '';
    this.button.addEventListener('click', () => this.toggle());
    this.update(null);
  }
  update(status, {cartesian = null} = {}) {
    this.status = status; this.cartesian = cartesian;
    const view = modeSwitchState(status, {pending: this.pending, cartesian});
    this.button.disabled = view.disabled;
    this.button.setAttribute('aria-checked', String(view.current === 'rolling'));
    this.button.classList.toggle('on', view.current === 'rolling');
    this.button.title = view.reason || `切换到 ${view.target === 'jtc' ? 'JTC' : 'Rolling'} 保持`;
    this.label.textContent = status?.control_mode?.switching || this.pending ? '切换确认中…'
      : view.current === 'jtc' ? '当前 JTC' : view.current === 'rolling' ? '当前 Rolling' : '模式待确认';
    this.note.textContent = this.notice || view.reason || '切换后释放网页控制权，再交给外部模块；网页自动选模保留。';
  }
  async toggle() {
    const view = modeSwitchState(this.status, {pending: this.pending, cartesian: this.cartesian});
    if (view.disabled) return;
    this.pending = true; this.notice = ''; this.update(this.status, {cartesian: this.cartesian});
    try {
      await this.send({mode: view.target});
      this.notice = '模式切换已确认；释放网页控制权后可交给外部模块。';
    } catch (error) {
      this.notice = `模式切换未完成：${error.message}。没有自动重试。`;
    } finally {
      this.pending = false; this.update(this.status, {cartesian: this.cartesian});
    }
  }
}
