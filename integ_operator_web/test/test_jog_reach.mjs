import test from 'node:test';
import assert from 'node:assert/strict';
import {reachValid, reachVisible, updateReachDisplay, canSwitch, IdleReachRefresh} from '../web/jog/reach-state.mjs';

const state = {feedback_fresh: true, busy: false, model_hash: 'model', selected_arm: 'left',
  runtime_generation: 7, model_joint_names: ['arm', 'lift', 'peer'], model_q_rad: [.1, .2, .3],
  reach_position_tolerances: {arm: 2e-4, lift: 2e-6, peer: 2e-4}};
const preview = {model_hash: 'model', runtime_generation: 7, arm: 'left',
  position_tolerances: state.reach_position_tolerances,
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
test('display tolerates encoder jitter while rejecting cumulative drift, lift motion and missing policy', () => {
  const jitter = {...state, model_q_rad: [.10009, .20000015, .30005]};
  assert.ok(reachValid(preview, jitter, 200));
  assert.equal(reachValid(preview, {...state, model_q_rad: [.1003, .2, .3]}, 200), false);
  assert.equal(reachValid(preview, {...state, model_q_rad: [.1, .20001, .3]}, 200), false);
  assert.equal(reachValid({...preview, position_tolerances: null}, state, 200), false);
  const timer = new IdleReachRefresh(), idle = {...state, tcp_mm: [1, 2, 3]};
  assert.equal(timer.ready(idle, 0, {active: true}), false);
  assert.equal(timer.ready({...jitter, tcp_mm: idle.tcp_mm}, 750, {active: true}), true);
  assert.equal(new IdleReachRefresh().ready({...idle, reach_position_tolerances: null}, 1000, {active: true}), false);
});
test('switching a retained viewer never hides an owner or pending command', () => {
  assert.ok(canSwitch({lease: 'none'}, {lease: 'other'}));
  for (const value of [{lease: 'you'}, {moving: {}}, {pending: true}]) assert.equal(canSwitch(value, {}), false);
  for (const value of [{lease: 'you'}, {busy: true}, {armed: true}, {pending: true}]) assert.equal(canSwitch({}, value), false);
});

test('reach automatically appears after settling and renews before expiry', () => {
  const idle = {...state, tcp_mm: [1, 2, 3]}, timer = new IdleReachRefresh();
  assert.equal(timer.ready(idle, 0, {active: true}), false);
  assert.equal(timer.ready(idle, 749, {active: true}), false);
  assert.equal(timer.ready(idle, 750, {active: true}), true);
  timer.started(750);
  assert.equal(timer.ready(idle, 800, {active: true, pending: true}), false);
  assert.equal(timer.ready(idle, 7400, {active: true, preview}), false);
  assert.equal(timer.ready(idle, 7600, {active: true, preview}), true);
});

test('motion, background pages and changed feedback postpone automatic work', () => {
  const idle = {...state, tcp_mm: [1, 2, 3]}, timer = new IdleReachRefresh();
  for (const change of [{busy: true}, {stopping: true}, {feedback_fresh: false}]) {
    assert.equal(timer.ready({...idle, ...change}, 1000, {active: true}), false);
  }
  assert.equal(timer.ready(idle, 2000, {active: false}), false);
  assert.equal(timer.ready(idle, 3000, {active: true}), false);
  assert.equal(timer.ready({...idle, model_q_rad: [.2, .2, .3]}, 3800, {active: true}), false);
  assert.equal(timer.ready({...idle, model_q_rad: [.2, .2, .3]}, 4600, {active: true}), true);
  timer.started(4600);
  assert.equal(timer.ready({...idle, model_q_rad: [.2, .2, .3]}, 5000, {active: true}), false);
});

test('held input retains the start estimate through motion and braking, then clears on idle', () => {
  const retained = updateReachDisplay(preview, state, 200, true);
  assert.ok(retained.retained);
  assert.equal(retained.positions, preview.positions);
  const moving = {...state, busy: true, model_q_rad: [.5, .2, .3]};
  assert.equal(updateReachDisplay(retained, moving, 15000), retained);
  assert.ok(reachVisible(retained, moving, 15000));
  assert.equal(reachValid(retained, moving, 15000), false);
  const braking = {...moving, stopping: true};
  assert.equal(updateReachDisplay(retained, braking, 16000), retained);
  assert.equal(updateReachDisplay(retained, {...moving, busy: false}, 17000), null);
  assert.equal(updateReachDisplay(retained, state, 17000), null);
});

test('the first moving feedback frame may already contain joint movement', () => {
  const moving = {...state, busy: true, model_q_rad: [.5, .2, .3]};
  const retained = updateReachDisplay(preview, moving, 200);
  assert.ok(reachVisible(retained, moving, 200));
  assert.equal(reachValid(retained, moving, 200), false);
});

test('retained rays still disappear on feedback loss, arm, model or runtime change', () => {
  const retained = updateReachDisplay(preview, state, 200, true);
  for (const change of [{feedback_fresh: false}, {selected_arm: 'right'},
    {model_hash: 'new'}, {runtime_generation: 8}]) {
    const changed = {...state, ...change, busy: true};
    assert.equal(updateReachDisplay(retained, changed, 300, true), null);
    assert.equal(reachVisible(retained, changed, 300), false);
  }
});

test('release refreshes at the stopped pose without disarming or a stale retry delay', () => {
  const timer = new IdleReachRefresh(), idle = {...state, armed: true, tcp_mm: [1, 2, 3]};
  timer.started(1000);
  assert.equal(timer.ready(idle, 1100, {active: true, motion: true}), false);
  timer.stopped();
  assert.equal(timer.ready(idle, 1200, {active: true}), false);
  assert.equal(timer.ready(idle, 1950, {active: true}), true);
});
