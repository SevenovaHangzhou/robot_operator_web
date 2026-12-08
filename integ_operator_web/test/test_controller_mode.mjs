import assert from 'node:assert/strict';
import {test} from 'node:test';
import {ControllerMode, modeSwitchState} from '../web/arm/controller-mode.mjs';

const leased = {lease: 'you', control_authority: {phase: 'leased'},
  enable: {state: 'IDLE'}, feedback_fresh: true,
  control_mode: {manual_supported: true, service_available: true, current: 'jtc'}};

test('a confirmed lease allows explicit mode selection without an enable operation', () => {
  assert.equal(modeSwitchState(leased).disabled, false);
  assert.equal(modeSwitchState({...leased, lease: 'none'}).disabled, true);
});

test('in-flight motion, authority reconciliation and concurrent switching remain exclusive', () => {
  for (const value of [{...leased, moving: {}}, {...leased, sequence: {}},
    {...leased, control_authority: {phase: 'stopping'}}]) {
    assert.equal(modeSwitchState(value).disabled, true);
  }
  assert.equal(modeSwitchState(leased, {pending: true}).disabled, true);
  assert.equal(modeSwitchState(leased, {cartesian: {armed: true}}).disabled, true);
});

function fixture(send) {
  const node = () => ({disabled: true, attributes: {}, classList: {toggle() {}},
    setAttribute(name, value) { this.attributes[name] = value; }, addEventListener() {}});
  const buttons = ['jtc', 'rolling'].map(mode => ({...node(), dataset: {controllerMode: mode}, textContent: mode}));
  const label = node(), note = node();
  const root = {querySelectorAll: () => buttons,
    querySelector: selector => selector.includes('current') ? label : note};
  return {control: new ControllerMode(root, send), buttons, note};
}

test('pending selection keeps the physical mode and does not submit twice', async () => {
  let finish; const requests = [];
  const {control, buttons} = fixture(body => {requests.push(body); return new Promise(resolve => {finish = resolve;});});
  control.update(leased);
  const pending = control.select('rolling');
  await control.select('rolling');
  assert.deepEqual(requests, [{mode: 'rolling'}]);
  assert.equal(buttons[1].attributes['aria-pressed'], 'false');
  assert.ok(buttons.every(button => button.disabled));
  finish({ok: true}); await pending;
  assert.equal(buttons[1].attributes['aria-pressed'], 'false');
  control.update({...leased, control_mode: {...leased.control_mode, current: 'rolling'}});
  assert.equal(buttons[1].attributes['aria-pressed'], 'true');
});

test('unknown results and disconnection require an explicit new operation', async () => {
  let calls = 0;
  const {control, buttons, note} = fixture(async () => {calls++; throw new Error('mode_timeout');});
  control.update(leased); await control.select('rolling');
  assert.equal(calls, 1); assert.match(note.textContent, /mode_timeout/);
  control.update(null); await control.select('rolling');
  assert.equal(calls, 1); assert.ok(buttons.every(button => button.disabled));
});
