import test from 'node:test';
import assert from 'node:assert/strict';
import {ControllerMode, modeSwitchState} from '../web/arm/controller-mode.mjs';

const ready = {lease: 'you', feedback_fresh: true, enable: {state: 'ENABLED'},
  control_authority: {phase: 'leased'}, control_mode: {
    current: 'jtc', switching: false, manual_supported: true, service_available: true}};

test('manual switch follows live mode and all admission conditions', () => {
  assert.deepEqual(modeSwitchState(ready), {current: 'jtc', disabled: false, reason: '', target: 'rolling'});
  for (const change of [{lease: 'other'}, {feedback_fresh: false}, {moving: {}}, {sequence: {}},
    {enable: {state: 'IDLE'}}, {enable: {state: 'ENABLED', busy: true}},
    {control_authority: {phase: 'stopping'}}, {control_mode: null},
    ...[{switching: true}, {current: 'unknown'}, {service_available: false}]
      .map(change => ({control_mode: {...ready.control_mode, ...change}}))]) {
    assert.ok(modeSwitchState({...ready, ...change}).disabled);
  }
  for (const options of [{pending: true}, {cartesian: {armed: true}}, {cartesian: {busy: true}}]) {
    assert.ok(modeSwitchState(ready, options).disabled);
  }
});

function fixture(send) {
  const elements = new Map();
  const root = {querySelector: selector => {
    const element = {disabled: true, attributes: {}, classList: {toggle() {}},
      setAttribute(name, value) { this.attributes[name] = value; },
      addEventListener(type, handler) { this[type] = handler; }};
    elements.set(selector, element); return element;
  }};
  const control = new ControllerMode(root, send);
  return {control, button: elements.get('[data-controller="switch"]'),
    note: elements.get('[data-controller="note"]')};
}

test('pending selection never changes the displayed physical mode or submits twice', async () => {
  let finish; const requests = [];
  const {control, button} = fixture(body => {requests.push(body); return new Promise(resolve => {finish = resolve;});});
  control.update(ready);
  const pending = control.toggle();
  await control.toggle();
  assert.deepEqual(requests, [{mode: 'rolling'}]);
  assert.equal(button.attributes['aria-checked'], 'false');
  assert.ok(button.disabled);
  finish({ok: true}); await pending;
  assert.equal(button.attributes['aria-checked'], 'false');
  control.update({...ready, control_mode: {...ready.control_mode, current: 'rolling'}});
  assert.equal(button.attributes['aria-checked'], 'true');
});

test('unknown results and disconnection require a new explicit operation', async () => {
  let calls = 0;
  const {control, button, note} = fixture(async () => {calls++; throw new Error('mode_timeout');});
  control.update(ready); await control.toggle();
  assert.equal(calls, 1); assert.match(note.textContent, /mode_timeout/);
  assert.equal(button.attributes['aria-checked'], 'false');
  control.update(null); await control.toggle();
  assert.equal(calls, 1); assert.ok(button.disabled);
});
