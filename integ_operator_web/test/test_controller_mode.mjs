import assert from 'node:assert/strict';
import {test} from 'node:test';
import {modeSwitchState} from '../web/arm/controller-mode.mjs';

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
