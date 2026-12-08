export class MeasuredVelocity {
  constructor(render) {
    this.render = render; this.socket = null; this.timer = null; this.lastAt = 0;
    setInterval(() => { if (performance.now() - this.lastAt > 3000) render(null); }, 1000);
  }
  connect() {
    if (this.socket && this.socket.readyState < WebSocket.CLOSING) return;
    clearTimeout(this.timer);
    const socket = this.socket = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}/ws/status`);
    socket.onmessage = event => {
      if (socket !== this.socket) return;
      const value = JSON.parse(event.data); this.lastAt = performance.now(); this.render(value.chassis);
    };
    socket.onclose = event => {
      if (socket !== this.socket) return;
      this.render(null);
      if (event.code !== 4401) this.timer = setTimeout(() => this.connect(), 1500);
    };
  }
}
