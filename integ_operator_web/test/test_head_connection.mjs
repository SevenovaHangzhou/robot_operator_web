import test, {afterEach} from 'node:test';
import assert from 'node:assert/strict';
import {headControls} from '../web/head/app.js';

class Socket {
  static OPEN = 1;
  static CLOSING = 2;
  static instances = [];
  constructor() { this.readyState = 0; this.sent = []; Socket.instances.push(this); }
  close() { this.readyState = Socket.CLOSING; }
  send(raw) { this.sent.push(JSON.parse(raw)); }
  closed(code) { this.readyState = 3; this.onclose?.({code}); }
  message(value) { this.onmessage?.({data: JSON.stringify(value)}); }
}
const intervals = [];
const nativeInterval = globalThis.setInterval;
globalThis.setInterval = (...args) => {
  const timer = nativeInterval(...args); intervals.push(timer); return timer;
};
afterEach(() => { intervals.splice(0).forEach(clearInterval); });
globalThis.WebSocket = Socket;
globalThis.location = {protocol: 'http:', host: 'localhost:18110'};
function setup() {
  Socket.instances = [];
  const nodes = new Map();
  const node = name => {
    if (!nodes.has(name)) nodes.set(name, {addEventListener(type, fn) { this[type] = fn; }});
    return nodes.get(name);
  };
  const root = {querySelector: name => node(name.match(/"(.+)"/)[1]), querySelectorAll: () => [...nodes.values()]};
  const logins = [], positions = [];
  return {controls: headControls(root, () => logins.push(true), value => positions.push(value)), logins, positions, node};
}
const status = {type: 'status', lease: 'none', capability: null, enable: {}, feedback_fresh: false, joints: []};

test('login replaces a pending head handshake and ignores its late authentication failure', () => {
  const {controls, logins, positions, node} = setup();
  controls.connect();
  const old = Socket.instances[0];
  controls.connect({replace: true});
  const current = Socket.instances[1];
  assert.equal(old.readyState, Socket.CLOSING);
  old.closed(4401);
  old.message(status);
  assert.deepEqual(logins, []);
  assert.deepEqual(positions, []);
  current.message(status);
  assert.equal(node('conn').textContent, '已连接');
  assert.deepEqual(positions, [{}]);
  assert.deepEqual(current.sent, []);
  current.closed(4401);
  assert.deepEqual(logins, [true]);
});

test('reconnection rejects old requests without replaying commands or resolving them from stale replies', async () => {
  const {controls, node} = setup();
  controls.connect();
  const old = Socket.instances[0]; old.readyState = Socket.OPEN;
  node('lease-op').click();
  assert.equal(old.sent[0].type, 'acquire');
  controls.connect({replace: true});
  old.message({type: 'result', id: old.sent[0].id, ok: true});
  await new Promise(resolve => setImmediate(resolve));
  assert.match(node('result').textContent, /连接中断.*没有自动重试/);
  assert.deepEqual(Socket.instances[1].sent, []);
});
