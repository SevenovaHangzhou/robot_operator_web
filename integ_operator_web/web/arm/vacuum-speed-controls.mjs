// Manual pump speed controls. The server owns the Modbus write and lease checks.
export class VacuumSpeedControls {
  constructor(root, send) {
    this.root = root;
    this.send = send;
    this.panel = root.querySelector('#vacuum-speed-controls');
    this.inputs = Object.fromEntries([...root.querySelectorAll('[data-speed]')]
      .map(input => [input.dataset.speed, input]));
    this.values = Object.fromEntries([...root.querySelectorAll('[data-speed-value]')]
      .map(output => [output.dataset.speedValue, output]));
    this.buttons = [...root.querySelectorAll('[data-speed-apply]')];
    this.pending = new Set();
    this.started = false;
    this.allowed = false;
    for (const input of Object.values(this.inputs)) {
      input.addEventListener('input', () => this.renderInput(input.dataset.speed));
    }
    for (const button of this.buttons) {
      button.addEventListener('click', () => this.apply(button.dataset.speedApply));
    }
    this.render();
  }

  start() {
    if (this.started) return;
    this.started = true;
    void this.poll();
    this.timer = setInterval(() => this.poll(), 1000);
  }

  async poll() {
    try {
      const response = await fetch('/api/arm/vacuum');
      if (!response.ok) return;
      const document = await response.json();
      this.update(document);
    } catch (_) {
      // The main vacuum status keeps the visible error state.
    }
  }
  setAccess(status) {
    this.allowed = status?.lease === 'you';
    this.render();
  }

  update(document) {
    const speeds = document?.speeds || {};
    this.panel.hidden = !document?.configured;
    for (const pump of Object.keys(this.inputs)) {
      const speed = speeds[pump];
      if (speed?.valid && !this.pending.has(pump)) this.inputs[pump].value = speed.voltage;
      this.renderInput(pump);
    }
    this.render();
  }

  renderInput(pump) {
    const input = this.inputs[pump];
    const value = Number(input.value).toFixed(1);
    this.values[pump].textContent = `${value} V`;
    input.setAttribute('aria-valuetext', `${value} V`);
    input.style.setProperty('--control-value', input.value);
  }

  async apply(pump) {
    if (!this.allowed || this.pending.has(pump)) return;
    const voltage = Number(this.inputs[pump].value);
    if (!Number.isFinite(voltage) || voltage < 0 || voltage > 5) return;
    this.pending.add(pump);
    this.render();
    try {
      await this.send({pump, voltage});
    } finally {
      this.pending.delete(pump);
      this.render();
    }
  }

  render() {
    for (const button of this.buttons) {
      const pump = button.dataset.speedApply;
      button.disabled = !this.allowed || this.pending.has(pump);
      button.textContent = this.pending.has(pump) ? '写入中…' : `应用${pump === 'left' ? '左' : '右'}泵`;
    }
    for (const [pump, input] of Object.entries(this.inputs)) {
      input.disabled = !this.allowed || this.pending.has(pump);
    }
  }
}
