import test from 'node:test';
import assert from 'node:assert/strict';
import {reachValid, canSwitch} from '../web/jog/reach-state.mjs';

const state = {feedback_fresh: true, busy: false, model_hash: 'model', selected_arm: 'left',
  runtime_generation: 7, model_joint_names: ['arm', 'lift', 'peer'], model_q_rad: [.1, .2, .3]};
const preview = {model_hash: 'model', runtime_generation: 7, arm: 'left',
  positions: {arm: .1, lift: .2, peer: .3}, receivedAt: 100, valid_for_s: 10};
test('a ray is invalidated by motion, feedback loss, either arm, lift, model and expiry', () => {
  assert.ok(reachValid(preview, state, 200));
  for (const change of [{busy: true}, {feedback_fresh: false}, {selected_arm: 'right'},
    {model_hash: 'new'}, {runtime_generation: 8}, {model_q_rad: [.101, .2, .3]},
    {model_q_rad: [.1, .201, .3]}, {model_q_rad: [.1, .2, .301]}]) {
    assert.equal(reachValid(preview, {...state, ...change}, 200), false);
  }
  assert.equal(reachValid(preview, state, 10101), false);
});
test('switching a retained viewer never hides an owner or pending command', () => {
  assert.ok(canSwitch({lease: 'none'}, {lease: 'other'}));
  for (const value of [{lease: 'you'}, {moving: {}}, {pending: true}]) assert.equal(canSwitch(value, {}), false);
  for (const value of [{lease: 'you'}, {busy: true}, {armed: true}, {pending: true}]) assert.equal(canSwitch({}, value), false);
});
