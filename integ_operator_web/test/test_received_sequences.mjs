import assert from 'node:assert/strict';
import {experimentSpeed, ReceivedSequences, receivedSequencesUI} from '../web/arm/received-sequences.mjs';
let now=100, calls=[], row={package_id:'pkg',sha256:'hash',preset_id:'batch',total:2,expires_at:200,revoked:false,attempt:null};
const steps=[{name:'a',gear:'slow',dwell_s:2},{name:'b',gear:'slow',dwell_s:8}];
const m=new ReceivedSequences(async url=>{
 calls.push(url);
 return url.endsWith('/pkg')?{...row,steps,motion_started:false}:{packages:[{...row}],capabilities:{execution_enabled:true}};
},()=>now,()=>'request');
await m.refresh(); assert.equal(m.loaded,null); assert.equal(m.reason(row),'');
await m.load('pkg',{moving:null,sequence:null},{gears:[{name:'slow'}]});
assert.deepEqual(m.command(),{package_id:'pkg',request_id:'request'});assert.equal(calls.length,3);
assert(calls.every(c=>c.startsWith('/api/arm/experiment-packages')));
// An acknowledgement retry keeps the same request; it does not create another attempt.
assert.deepEqual(m.command(),m.command());
await assert.rejects(m.load('pkg',{moving:true},{gears:[]}),/运动/);
row.revoked=true;await m.refresh();assert.throws(()=>m.command(),/撤回/);
row.revoked=false;row.attempt={state:'complete'};await m.refresh();assert.throws(()=>m.command(),/已执行/);
row.attempt=null;now=201;await m.refresh();assert.throws(()=>m.command(),/过期/);
now=100;m.clear();assert.equal(m.loaded,null);
// A mixed inbox can still contain inspection-only rows when execution is enabled.
for (const flag of [{preview_only:true}, {executable:false}]) {
  const preview = {...row, ...flag};
  const inbox = new ReceivedSequences(async url => {
    assert.equal(url, '/api/arm/experiment-packages');
    return {packages:[preview], capabilities:{execution_enabled:true}};
  }, () => now);
  await assert.rejects(inbox.load('pkg', {moving:null,sequence:null}, {gears:[{name:'slow'}]}), /仅接收测试/);
  assert.equal(inbox.loaded, null);
}
m.read=async()=>{throw Error('network');};await assert.rejects(m.refresh());assert.match(m.reason(row),/未更新/);
console.log('Received sequence catalog/load/expiry/revoke/retry tests passed; no motion calls');

// Per-package speeds are displayed from the frozen load and the running server status.
const local = [{name:'slow'}];
const custom = {name:'exp_probe',velocity_deg_s:2.75,acceleration_deg_s2:8,jerk_deg_s3:30};
const packet = {...row,steps:[{...steps[0],gear:custom.name},steps[1]],experiment_gears:[custom],motion_started:false};
const scoped = new ReceivedSequences(async url => url.endsWith('/pkg') ? packet :
  {packages:[{...row}],capabilities:{execution_enabled:true}},()=>now,()=>'once');
const loadPacket = () => scoped.load('pkg',{}, {gears:local});
const loaded = await loadPacket();
assert.equal(experimentSpeed(packet.steps[0],null,loaded).label,'实验 2.75°/s');
assert.equal(experimentSpeed(packet.steps[1],null,loaded),null);
assert.equal(experimentSpeed({...steps[0],experiment_velocity_deg_s:1.25},true,loaded).label,'实验 1.25°/s');
assert.equal(experimentSpeed(packet.steps[0],true,loaded),null);
assert.deepEqual(scoped.command(),{package_id:'pkg',request_id:'once'});
assert.deepEqual(local,[{name:'slow'}]);
for (const invalid of [[],[custom,custom],[{...custom,name:'slow'}],[{...custom,velocity_deg_s:0}],[{...custom,jerk_deg_s3:null}]]) {
  packet.experiment_gears=invalid;
  await assert.rejects(loadPacket(),/档位/);
}
row.sha256='changed'; await scoped.refresh(); assert.throws(()=>scoped.command(),/变化/);
row.sha256='hash';

// Refreshing an unrelated inbox must preserve the operator's active draft inputs.
const elements = new Map();
const element = () => ({value: '', addEventListener() {}, replaceChildren() {}});
globalThis.document = {getElementById(id) {
  if (!elements.has(id)) elements.set(id, element());
  return elements.get(id);
}, createElement: element};
globalThis.window = {addEventListener() {}};
const originalInterval = globalThis.setInterval;
globalThis.setInterval = () => 1;
let renders = 0;
try {
  const ui = receivedSequencesUI({state: {status: {}}, render: () => renders++, toast() {},
    read: async () => ({packages: [], capabilities: {execution_enabled: false}})});
  await new Promise(setImmediate);
  await ui.refresh();
  ui.model.read = async () => { throw Error('offline'); };
  await ui.refresh();
  assert.equal(renders, 0);
} finally { globalThis.setInterval = originalInterval; }

// A link is a one-time selection hint, even if the first poll needs login.
globalThis.setInterval = () => 1;
try {
  const id = 'PKG_' + 'a'.repeat(32), details = {open:false};
  window.location = {hash:'#received-experiments='+id};
  const panel = document.getElementById('received-experiments');
  panel.closest = () => details;
  panel.scrollIntoView = () => {};
  const select = document.getElementById('received-select');
  for (const blocked of [false,true]) {
    select.value = '';
    let login = false;
    const ui = receivedSequencesUI({state:{status:{}}, render:assert.fail, toast:assert.fail,
      read:async path => {
        assert.equal(path, '/api/arm/experiment-packages');
        if (!login) throw Error('login');
        return {packages:[{...row,package_id:id,expires_at:Date.now()/1000+300,revoked:blocked}],
          capabilities:{execution_enabled:true}};
      }});
    await new Promise(setImmediate);
    login = true;
    await ui.refresh();
    assert.equal(details.open, true);
    assert.equal(select.value, blocked ? '' : id);
    assert.equal(ui.model.loaded, null);
    select.value = '';
    await ui.refresh();
    assert.equal(select.value, '');
  }
} finally { globalThis.setInterval = originalInterval; }

// A slow background refresh must neither swallow a click nor load another row.
globalThis.setInterval = () => 1;
try {
  const button = document.getElementById('received-load');
  button.addEventListener = (name, fn) => { if (name === 'click') button.click = fn; };
  const select = document.getElementById('received-select');
  select.selectedOptions = [{disabled:false}];
  window.location = {hash:''};
  for (const changed of [false,true]) {
    let resolvePoll, reads = 0;
    const state = {status:{},info:{gears:[{name:'slow'}]}};
    const current = {...row,expires_at:Date.now()/1000+300};
    const inbox = {packages:[current],capabilities:{execution_enabled:true}};
    const ui = receivedSequencesUI({state, render(){}, toast(){}, read:async path => {
      if (++reads === 2) return new Promise(resolve => { resolvePoll = resolve; });
      if (path.endsWith('/pkg')) return {...current,steps,motion_started:false};
      return inbox;
    }});
    await new Promise(setImmediate);
    select.value = 'pkg';
    ui.update();
    assert.equal(button.disabled, false);
    const poll = ui.refresh();
    ui.update();
    assert.equal(button.disabled, false);
    const loading = button.click();
    assert.equal(button.disabled, true);
    if (changed) select.value = '';
    resolvePoll(inbox);
    await Promise.all([poll,loading]);
    assert.equal(state.experimentPackage?.package_id, changed ? undefined : 'pkg');
    assert.equal(reads,changed ? 2 : 4);
  }
} finally { globalThis.setInterval = originalInterval; }

// Native sync shows only formal packages here, preserving normal errors when a poll fails.
globalThis.setInterval = () => 1;
try {
  const panel = document.getElementById('received-experiments');
  const picker = document.getElementById('received-select');
  picker.replaceChildren = (...entries) => { picker.entries = entries; };
  const preview = {package_id:'PREVIEW_one', preview_only:true};
  const formal = {...row, package_id:'PKG_one', expires_at:Date.now()/1000+300};
  const packages = [preview];
  let previews, active = false;
  const ui = receivedSequencesUI({
    state: {status:{}, info:{received_batches:true}}, render(){}, toast(){},
    onPreviews: rows => { previews = rows; }, batchLoaded: () => active,
    read: async () => ({packages, capabilities:{execution_enabled:true}}),
  });
  await new Promise(setImmediate);
  assert.deepEqual(previews, [preview]);
  assert.equal(panel.hidden, true);
  packages.push(formal);
  await ui.refresh();
  assert.equal(panel.hidden, false);
  assert.deepEqual(picker.entries.map(e => e.value), ['', 'PKG_one']);
  picker.value = formal.package_id;
  active = true;
  ui.update();
  assert.equal(document.getElementById('received-load').disabled, true);
  packages.pop();
  await ui.refresh();
  assert.equal(panel.hidden, true);
  ui.model.read = async () => { throw Error('offline'); };
  await ui.refresh();
  assert.equal(panel.hidden, false);
  assert.equal(document.getElementById('received-status').textContent, 'offline');
} finally { globalThis.setInterval = originalInterval; }
