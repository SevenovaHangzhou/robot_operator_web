import assert from 'node:assert/strict';
import test from 'node:test';
import {VacuumSpeedControls} from '../web/arm/vacuum-speed-controls.mjs';

function view(send) {
  const inputs = ['left', 'right'].map(pump => ({dataset: {speed: pump}, value: '0',
    addEventListener() {}, setAttribute() {}, style: {setProperty() {}}}));
  const outputs = inputs.map(input => ({dataset: {speedValue: input.dataset.speed}, textContent: ''}));
  const buttons = inputs.map(input => ({dataset: {speedApply: input.dataset.speed}, disabled: false,
    addEventListener() {}, textContent: ''}));
  const panel = {hidden: false, querySelectorAll(selector) {
    if (selector === '[data-speed]') return inputs;
    if (selector === '[data-speed-value]') return outputs;
    return buttons;
  }};
  const controls = new VacuumSpeedControls({querySelector: selector =>
    selector === '#vacuum-speed-controls' ? panel : null, querySelectorAll: panel.querySelectorAll.bind(panel)}, send);
  return {controls, inputs, outputs, buttons, panel};
}

test('speed controls send left and right voltage values only after access is granted', async () => {
  const sent = [];
  const {controls, inputs, outputs, buttons} = view(body => { sent.push(body); return Promise.resolve({ok: true}); });
  controls.setAccess({lease: 'you'});
  inputs[0].value = '2.5';
  controls.renderInput('left');
  assert.equal(outputs[0].textContent, '2.5 V');
  await controls.apply('left');
  assert.deepEqual(sent, [{pump: 'left', voltage: 2.5}]);
  assert.equal(buttons[0].disabled, false);
});

test('speed status initializes both sliders without enabling writes', () => {
  const {controls, inputs, outputs} = view(() => Promise.resolve({}));
  controls.update({configured: true, speeds: {
    left: {valid: true, voltage: 1.2}, right: {valid: true, voltage: 3.4},
  }});
  assert.equal(inputs[0].value, 1.2);
  assert.equal(inputs[1].value, 3.4);
  assert.equal(outputs[0].textContent, '1.2 V');
  assert.equal(outputs[1].textContent, '3.4 V');
});
