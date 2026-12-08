import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import vm from 'node:vm';
import test from 'node:test';

const source = readFileSync(new URL('../web/app.js', import.meta.url), 'utf8').replace(/^import[^\n]*\n/gm, '');

function fixture() {
  class Target {
    listeners = new Map();
    style = {};
    dataset = {};
    classList = {add() {}, remove() {}, toggle() {}};
    textContent = '';
    clientWidth = 200;
    addEventListener(name, callback) {
      if (!this.listeners.has(name)) this.listeners.set(name, []);
      this.listeners.get(name).push(callback);
    }
    fire(name, event = {}) { for (const fn of this.listeners.get(name) || []) fn(event); }
    replaceChildren() {}
    appendChild() {}
    setAttribute() {}
  }
  const elements = new Map();
  const element = id => { if (!elements.has(id)) elements.set(id, new Target()); return elements.get(id); };
  const window = new Target(), document = new Target();
  Object.assign(document, {hidden:false, body:new Target(), getElementById:element,
    querySelectorAll:()=>[], querySelector:()=>new Target(), createElement:()=>new Target()});
  let socket;
  class WebSocket extends Target {
    static OPEN = 1;
    readyState = 1;
    sent = [];
    constructor() { super(); socket = this; }
    send(raw) { this.sent.push(JSON.parse(raw)); }
    close() {}
    receive(data) { this.fire('message', {data:JSON.stringify(data)}); }
  }
  const intervals = [];
  let now=0;
  vm.runInNewContext(source, {window, document, WebSocket, HTMLInputElement:class {},
    MeasuredVelocity:class {connect() {}}, operationHistory() {}, controlHoldersText:()=>'',
    location:{protocol:'http:',host:'127.0.0.1:18122'},
    performance:{now:()=>now},
    setInterval:fn=>intervals.push(fn), setTimeout:()=>0, clearTimeout() {}, console});
  const status = lease => socket.receive({type:'status', lease, gear:'sport', moving:false,
    target:{vx:0,vy:0,wz:0},command:{vx:0,vy:0,wz:0},
    robot:{drive_available:true,chassis:{connected:true,enabled:true,busy:false,can_enable:false,state:'ENABLED'}}});
  socket.receive({type:'auth_ok',command_timeout_ms:200,gears:{sport:{linear:.3,angular:.3}}});
  status('you');
  return {window,document,element,socket,status,advance:ms=>{now+=ms;},heartbeat:()=>intervals.forEach(fn=>fn())};
}

for (const trigger of ['release', 'pagehide', 'visibilitychange']) {
  test(`${trigger} fences heartbeats before a release acknowledgement`, () => {
    const f = fixture();
    f.heartbeat();
    assert.equal(f.socket.sent.at(-1).type,'drive');
    if(trigger==='release')f.element('lease-op').fire('click');
    else if(trigger==='pagehide')f.window.fire('pagehide');
    else { f.document.hidden=true;f.document.fire('visibilitychange'); }
    assert.equal(f.socket.sent.at(-1).type,'release');
    const count=f.socket.sent.length;
    f.document.hidden=false; // Returning to a tab must not revive an old input.
    f.status('you'); // A status already queued before release.
    f.heartbeat();
    assert.equal(f.socket.sent.length,count);
    f.status('none');
    f.window.fire('pageshow');
    f.heartbeat();
    assert.equal(f.socket.sent.length,count);
    f.window.fire('keydown',{code:'KeyW',target:{},preventDefault(){}});
    assert.equal(f.socket.sent.at(-2).type,'acquire');
    assert.deepEqual(f.socket.sent.at(-1),{type:'drive',x:1,y:0,yaw:0});
  });
}

test('scope operation pauses drive until fresh availability after its result', () => {
  const f=fixture();
  f.element('enable-op').fire('click');
  assert.equal(f.socket.sent.at(-1).type,'module_op');
  const count=f.socket.sent.length;
  f.heartbeat();
  assert.equal(f.socket.sent.length,count);
  f.socket.receive({type:'module_op_result',op:'disable',ok:true,enabled:false});
  f.heartbeat();
  assert.equal(f.socket.sent.length,count);
});

test('a delayed heartbeat stops and requires fresh input instead of resuming', () => {
  const f=fixture();
  f.window.fire('keydown',{code:'KeyW',target:{},preventDefault(){}});
  assert.equal(f.socket.sent.at(-1).x,1);
  f.advance(250);
  f.heartbeat();
  assert.equal(f.socket.sent.at(-1).type,'release');
  assert.equal(f.socket.sent.at(-2).type,'halt');
  const count=f.socket.sent.length;
  f.status('you');f.heartbeat();
  assert.equal(f.socket.sent.length,count);
  f.status('none');f.heartbeat();
  assert.equal(f.socket.sent.length,count);
  f.window.fire('keydown',{code:'KeyS',target:{},preventDefault(){}});
  assert.deepEqual(f.socket.sent.at(-1),{type:'drive',x:-1,y:0,yaw:0});
});

test('lease rejection clears a held key before the next status message', () => {
  const f=fixture();
  f.window.fire('keydown',{code:'KeyW',target:{},preventDefault(){}});
  f.socket.receive({type:'error',code:'lease_required',message:'lease expired'});
  const count=f.socket.sent.length;
  f.heartbeat();
  assert.equal(f.socket.sent.length,count);
});
