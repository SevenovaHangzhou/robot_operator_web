const names = { pump: '真空泵总控', left: '左臂阀', right: '右臂阀', left_pump: '左泵', right_pump: '右泵' };
const startOnly = output => output === 'left_pump' || output === 'right_pump';

// Manual IO controls. Polling is read-only; only a click sends an explicit target.
const labels = {ok: '正常', disabled: '未启用', invalid: '无效', fault: '异常',
  waiting: '等待首帧', stale: '超时', restarting: '恢复中', stopped: '已停止'};

export class VacuumControls {
  // send(body) issues the write over the page WebSocket; reads poll GET /api/arm/vacuum.
  constructor(root, send, speed = null) {
    this.speed = speed;
    this.root = root;
    this.send = send;
    this.buttons = [...root.querySelectorAll('[data-vacuum]')];
    this.chip = root.querySelector('#vacuum-chip');
    this.message = root.querySelector('#vacuum-message');
    this.health = root.querySelector('#vacuum-health');
    this.lastValid = null;
    this.document = null;
    this.access = null;
    this.receivedAt = 0;
    this.revision = 0;
    this.pending = null;
    this.polling = false;
    this.started = false;
    this.lastMessage = '';
    this.failed = false;
    for (const button of this.buttons) {
      button.addEventListener('click', () => this.toggle(button.dataset.vacuum));
    }
  }

  start() {
    if (this.started) return;
    this.started = true;
    this.poll();
    this.timer = setInterval(() => this.poll(), 500);
    this.expiryTimer = setInterval(() => this.render(), 500);
  }

  setAccess(status) {
    this.access = status;
    this.speed?.setAccess(status);
    this.render();
  }

  fresh() {
    return this.document?.valid === true && performance.now() - this.receivedAt < 1500;
  }

  allowed() {
    return this.access?.lease === 'you' && !this.access.moving &&
      !this.access.sequence && !this.access.enable?.busy;
  }

  async request(method, body) {
    let timer;
    const timeout = new Promise((_, reject) => {
      timer = setTimeout(() => reject(new Error('请求超时')), 10000);
    });
    try {
      if (method !== 'GET') return await Promise.race([this.send(body), timeout]);
      const response = await Promise.race([fetch('/api/arm/vacuum'), timeout]);
      const data = await response.json();
      if (!response.ok || data.ok === false) {
        throw new Error(data.message || data.error || `HTTP ${response.status}`);
      }
      return data;
    } finally {
      clearTimeout(timer);
    }
  }

  async poll() {
    if (this.polling) return;
    this.polling = true;
    const revision = this.revision;
    try {
      const data = await this.request('GET');
      // An older GET must not overwrite the outcome of a newer button click.
      if (revision === this.revision) {
        this.document = data;
        if (this.lastMessage.startsWith('无法读取开关状态')) {
          this.lastMessage = '';
          this.failed = false;
        }
        this.receivedAt = performance.now();
      }
    } catch (error) {
      if (revision === this.revision) {
        this.document = null;
        this.lastMessage = `无法读取开关状态：${error.message}`;
        this.failed = true;
      }
    } finally {
      this.polling = false;
      this.render();
    }
  }

  async toggle(output) {
    if (this.pending || this.speed?.pending || !this.fresh() || !this.allowed() || this.document.busy) return;
    const expected = this.document.outputs[output];
    if (typeof expected !== 'boolean' || (startOnly(output) && expected)) return;
    this.pending = output;
    this.revision += 1;
    this.lastMessage = '';
    this.failed = false;
    this.render();
    try {
      const result = await this.request('POST', { output, enabled: !expected, expected });
      this.document = result.vacuum;
      this.receivedAt = performance.now();
      this.lastMessage = `${names[output]}${expected ? '已关闭' : '已开启'}，已读回确认`;
    } catch (error) {
      this.document = null;
      this.failed = true;
      this.lastMessage = error.name === 'AbortError'
        ? '操作结果未确认，正在重新读取状态；没有自动重发'
        : error.message;
    } finally {
      this.revision += 1;
      this.pending = null;
      this.render();
      this.poll();
    }
  }

  render() {
    const fresh = this.fresh();
    const busy = Boolean(this.pending || this.document?.busy);
    const configured = this.document?.configured !== false;
    for (const button of this.buttons) {
      const output = button.dataset.vacuum;
      const enabled = fresh ? this.document.outputs?.[output] : null;
      const known = typeof enabled === 'boolean';
      const single = startOnly(output);
      button.disabled = !known || !this.allowed() || busy || Boolean(this.speed?.pending) || (single && enabled);
      button.classList.toggle('on', known && enabled);
      button.setAttribute('aria-busy', String(this.pending === output));
      if (known && !single) button.setAttribute('aria-pressed', String(enabled));
      else button.removeAttribute('aria-pressed');
      const outputs = this.document?.outputs;
      const partial = output === 'pump' && known && enabled &&
        typeof outputs.left_pump === 'boolean' && typeof outputs.right_pump === 'boolean' &&
        outputs.left_pump !== outputs.right_pump;
      button.querySelector('strong').textContent = this.pending === output
        ? '执行中…' : partial ? '单泵开启' : known ? (enabled ? '已开启' : '已关闭') : '未知';
      button.querySelector('small').textContent = this.pending === output
        ? '等待读回' : !known ? '等待有效状态' : single ? (enabled ? '已启动' : '点击启动')
        : output === 'pump' ? (enabled ? '全部关闭' : '全部开启') : (enabled ? '点击关闭' : '点击开启');
    }
    this.chip.textContent = busy ? '通信中' : fresh ? '已连接' : configured ? '状态不可用' : '未配置';
    this.chip.className = `tag ${fresh ? 'ok' : 'warn'}`;
    const accessMessage = !this.access ? '等待操作台连接' : this.access.lease !== 'you'
      ? '获取控制权后可操作' : !this.allowed() ? '等待当前运动、序列或使能操作结束' : '';
    const expired = this.document && performance.now() - this.receivedAt >= 1500;
    this.speed?.update(expired ? null : this.document, busy);
    if (this.health && (this.document?.diagnostics || !this.health.hidden)) {
      this.health.hidden = false;
      const states = !expired && this.document?.diagnostics;
      for (const value of this.health.querySelectorAll('[data-channel]')) {
        const state = states?.[value.dataset.channel];
        value.textContent = labels[state] || '未知';
        value.classList.toggle('warn', ['fault', 'invalid', 'stale', 'restarting', 'stopped'].includes(state));
      }
      if (this.document?.diagnostics) this.lastValid = this.document.last_valid_at;
      this.health.querySelector('#vacuum-last-valid').textContent = this.lastValid
        ? new Date(this.lastValid).toLocaleString('zh-CN', {hour12: false}) : '尚无记录';
    }
    const message = this.pending ? '正在切换开关并读取确认…'
      : expired ? '网页状态更新超时，请检查操作台连接'
      : this.document?.message || this.lastMessage || accessMessage || '';
    if (this.message.textContent !== message) this.message.textContent = message;
    this.message.className = this.failed || expired || (this.document?.diagnostics && !fresh)
      ? 'hint error' : 'hint';
  }
}
