import assert from 'node:assert/strict';
import test from 'node:test';
import {VacuumSpeedControls} from '../web/arm/vacuum-speed-controls.mjs';

const feedback = (voltage = 1.2) => ({configured: true, valid: true, speeds: {
  left: {valid: true, voltage}, right: {valid: true, voltage: 3.4},
}});

function view(send) {
  const fields = new Map();
  const inputs = ['left', 'right'].map(pump => ({dataset: {speed: pump}, value: '0',
    addEventListener(event, listener) { this[event] = listener; }, setAttribute() {}}));
  const controls = new VacuumSpeedControls({querySelectorAll: () => inputs,
    querySelector(selector) {
      const element = {addEventListener(event, listener) { this[event] = listener; }};
      fields.set(selector, element);
      return element;
    }}, send);
  return {controls, inputs, find: selector => fields.get(selector)};
}

test('status initializes both sliders without enabling writes or confusing zero with unknown', () => {
  const {controls, inputs, find} = view(assert.fail);
  controls.update(feedback());
  assert.equal(inputs[0].value, 1.2);
  assert.equal(inputs[1].value, 3.4);
  assert.equal(find('[data-speed-value="left"]').textContent, '1.2 V');
  assert.equal(find('[data-speed-value="right"]').textContent, '3.4 V');
  assert.ok(inputs.every(input => input.disabled));
  controls.update(feedback(0));
  assert.equal(find('[data-confirmed="left"]').textContent, '寄存器 0.000 V');
  controls.update(null);
  assert.equal(find('[data-confirmed="left"]').textContent, '寄存器 —');
  controls.update({configured: true, valid: true});
  assert.equal(find('#vacuum-speed-controls').hidden, true);
});

test('polling refreshes readback without overwriting an edit, only Apply sends', async () => {
  const sent = [];
  const {controls, inputs, find} = view(async body => sent.push(body));
  controls.update(feedback());
  controls.setAccess({lease: 'you'});
  inputs[0].value = '2.5';
  inputs[0].input();
  controls.update(feedback(5));
  assert.equal(find('[data-speed-value="left"]').textContent, '2.5 V');
  assert.equal(find('[data-confirmed="left"]').textContent, '寄存器 5.000 V');
  assert.deepEqual(sent, []);
  await find('[data-speed-apply="left"]').click();
  assert.deepEqual(sent, [{pump: 'left', voltage: 2.5}]);
  assert.equal(find('[data-speed-apply="left"]').disabled, false);
  controls.setAccess({lease: 'other'});
  await controls.apply('right');
  controls.setAccess({lease: 'you', moving: true});
  await controls.apply('right');
  controls.setAccess({lease: 'you'});
  controls.update(null);
  await controls.apply('left');
  assert.equal(sent.length, 1);
});

test('independent channels, one in-flight write, mismatch remains visible after poll', async () => {
  const sent = [];
  const {controls, inputs, find} = view(async body => {
    sent.push(body);
    throw new Error('analog speed readback mismatch');
  });
  controls.setAccess({lease: 'you'});
  const state = feedback();
  state.speeds.left.valid = false;
  controls.update(state);
  assert.equal(inputs[0].disabled, true);
  assert.equal(inputs[1].disabled, false);
  const request = controls.apply('right');
  await controls.apply('right');
  await request;
  controls.update(feedback());
  assert.match(find('[data-result="right"]').textContent, /回读不一致/);
  assert.deepEqual(sent, [{pump: 'right', voltage: 3.4}]);
});
