// Battery pack Key power-off (ELECTRI-270). Polling is read-only; only a confirmed click sends.
// The PLC node owns the guards; the state shown is its software latch, not measured pack power.
const NAMES = { left: '左电池', right: '右电池' };

export class BatteryKeys {
  // send(body) issues {side, action} over the page WebSocket; reads poll GET /api/arm/battery_keys.
  constructor(root, send, confirm = (text) => window.confirm(text)) {
    this.root = root;
    this.send = send;
    this.confirm = confirm;
    this.chip = root.querySelector('#battery-key-chip');
    this.message = root.querySelector('#battery-key-message');
    this.cards = Object.fromEntries(['left', 'right'].map((side) => [side, {
      state: root.querySelector(`[data-battery-state="${side}"]`),
      off: root.querySelector(`[data-battery-off="${side}"]`),
      replaced: root.querySelector(`[data-battery-replaced="${side}"]`),
    }]));
    this.document = null;
    this.receivedAt = 0;
    this.access = null;
    this.pending = null;
    this.lastMessage = '';
    this.failed = false;
    this.started = false;
    for (const side of ['left', 'right']) {
      this.cards[side].off.addEventListener('click', () => this.powerOff(side));
      this.cards[side].replaced.addEventListener('click', () => this.replaced(side));
    }
  }

  start() {
    if (this.started) return;
    this.started = true;
    this.poll();
    this.timer = setInterval(() => this.poll(), 1000);
  }

  setAccess(status) {
    this.access = status;
    this.render();
  }

  allowed() {
    return this.access?.lease === 'you' && !this.access.moving &&
      !this.access.sequence && !this.access.enable?.busy;
  }

  latched() {
    return this.document?.available && performance.now() - this.receivedAt < 3000
      ? this.document.powered_off : null;
  }

  async poll() {
    if (this.pending) return;
    try {
      const response = await fetch('/api/arm/battery_keys');
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      this.document = await response.json();
      this.receivedAt = performance.now();
    } catch (error) {
      this.document = null;
    }
    this.render();
  }

  async run(side, action, done) {
    this.pending = `${side}:${action}`;
    this.lastMessage = '';
    this.failed = false;
    this.render();
    try {
      const result = await this.send({ side, action });
      this.document = result.battery_keys ?? this.document;
      this.receivedAt = performance.now();
      this.lastMessage = done;
    } catch (error) {
      this.failed = true;
      this.lastMessage = error.message;
    } finally {
      this.pending = null;
      this.render();
      this.poll();
    }
  }

  powerOff(side) {
    const latched = this.latched();
    const other = side === 'left' ? 'right' : 'left';
    if (this.pending || !latched || latched[side] || latched[other] || !this.allowed()) return;
    if (!this.confirm(`断开${NAMES[side]}？\n\nKey 接通 500 ms，${NAMES[side]}将关断供电，整车由${NAMES[other]}单独供电。` +
      `\n在点击“已更换”之前，不能再次操作${NAMES[side]}，也不能断开${NAMES[other]}。`)) return;
    this.run(side, 'power_off', `${NAMES[side]} Key 已发出脉冲；更换电池后点击“已更换”`);
  }

  replaced(side) {
    const latched = this.latched();
    if (this.pending || !latched || !latched[side] || !this.allowed()) return;
    if (!this.confirm(`确认${NAMES[side]}已换上新电池并自动上电？`)) return;
    this.run(side, 'replaced', `${NAMES[side]}已标记为已更换`);
  }

  render() {
    const latched = this.latched();
    const allowed = this.allowed();
    for (const side of ['left', 'right']) {
      const card = this.cards[side];
      const other = side === 'left' ? 'right' : 'left';
      const known = latched !== null;
      const off = known && latched[side];
      const busy = this.pending?.startsWith(side);
      card.state.textContent = busy ? '执行中…' : !known ? '未知' : off ? '已断开，待更换' : '未断开';
      card.state.className = off ? 'warn' : '';
      card.off.hidden = off;
      card.replaced.hidden = !off;
      card.off.disabled = !known || !allowed || Boolean(this.pending) || latched[other];
      card.replaced.disabled = !known || !allowed || Boolean(this.pending);
    }
    const configured = this.document?.configured !== false;
    this.chip.textContent = this.pending ? '执行中' : latched ? '已连接'
      : configured ? '服务不可用' : '未配置';
    this.chip.className = `tag ${latched ? 'ok' : 'warn'}`;
    const accessMessage = !this.access ? '等待操作台连接' : this.access.lease !== 'you'
      ? '获取控制权后可操作' : !allowed ? '等待当前运动、序列或使能操作结束' : '';
    const otherHint = latched && (latched.left || latched.right)
      ? '有电池处于已断开状态：换好后先点“已更换”，才能操作另一块。' : '';
    this.message.textContent = this.pending ? '正在发送 Key 脉冲并确认松开…'
      : this.lastMessage || accessMessage || otherHint || '每次只能断开一块电池；新电池插入后自动上电。';
    this.message.className = this.failed ? 'hint error' : 'hint';
  }
}
