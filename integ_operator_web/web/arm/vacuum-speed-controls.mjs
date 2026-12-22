// VacuumControls owns the shared read-only poll. Only an explicit Apply sends a command.
export class VacuumSpeedControls {
  constructor(root, send) {
    this.send = send;
    this.panel = root.querySelector('#vacuum-speed-controls');
    this.allowed = false;
    this.pending = null;
    this.rows = {};
    for (const input of root.querySelectorAll('[data-speed]')) {
      const pump = input.dataset.speed;
      const row = this.rows[pump] = {
        input, edited: false, valid: false,
        value: root.querySelector(`[data-speed-value="${pump}"]`),
        confirmed: root.querySelector(`[data-confirmed="${pump}"]`),
        button: root.querySelector(`[data-speed-apply="${pump}"]`),
        result: root.querySelector(`[data-result="${pump}"]`),
      };
      input.addEventListener('input', () => {
        row.edited = true;
        this.renderInput(pump);
      });
      row.button.addEventListener('click', () => this.apply(pump));
      this.renderInput(pump);
    }
    this.render();
  }

  setAccess(status) {
    this.allowed = status?.lease === 'you' && !status.moving && !status.sequence && !status.enable?.busy;
    if (status?.lease !== 'you') {
      for (const row of Object.values(this.rows)) row.edited = false;
    }
    this.render();
  }

  update(state, busy = false) {
    if (state) this.panel.hidden = !state.configured || !state.speeds;
    for (const [pump, row] of Object.entries(this.rows)) {
      const speed = state?.speeds?.[pump];
      const known = speed?.valid && Number.isFinite(speed.voltage);
      row.valid = Boolean(known && state.valid && state.configured && !busy);
      row.confirmed.textContent = known ? `寄存器 ${speed.voltage.toFixed(3)} V` : '寄存器 —';
      if (known && !row.edited && this.pending !== pump) {
        row.input.value = speed.voltage;
        this.renderInput(pump);
      }
    }
    this.render();
  }

  renderInput(pump) {
    const {input, value} = this.rows[pump];
    value.textContent = `${Number(input.value).toFixed(1)} V`;
    input.setAttribute('aria-valuetext', value.textContent);
  }

  async apply(pump) {
    const row = this.rows[pump];
    if (!this.allowed || !row?.valid || this.pending) return;
    const voltage = Number(row.input.value);
    if (!Number.isFinite(voltage) || voltage < 0 || voltage > 5) return;
    this.pending = pump;
    row.edited = true;
    row.result.textContent = '';
    this.render();
    try {
      await this.send({pump, voltage});
      row.result.className = 'hint';
      row.result.textContent = `已确认写入 ${voltage.toFixed(1)} V`;
    } catch (error) {
      row.result.className = 'hint error';
      row.result.textContent = /analog speed readback mismatch/.test(error.message)
        ? '写入后回读不一致，请核对模块输出。'
        : `调速未确认，请核对输出。${error.message}`;
    } finally {
      this.pending = null;
      this.render();
    }
  }

  render() {
    for (const [pump, row] of Object.entries(this.rows)) {
      row.input.disabled = row.button.disabled = !this.allowed || !row.valid || Boolean(this.pending);
      row.button.textContent = this.pending === pump ? '正在确认…' : `应用${pump === 'left' ? '左' : '右'}泵`;
    }
  }
}
