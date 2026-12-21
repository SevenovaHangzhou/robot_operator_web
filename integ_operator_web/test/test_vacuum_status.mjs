import assert from 'node:assert/strict';
import test from 'node:test';
import {VacuumControls} from '../web/arm/vacuum-controls.mjs';

function panel() {
  const channels = ['subscription', 'digital', 'analog', 'left', 'right'].map(channel =>
    ({dataset: {channel}, classList: {toggle() {}}}));
  const buttons = ['pump', 'left', 'right'].map(vacuum => ({
    dataset: {vacuum}, classList: {toggle() {}}, addEventListener() {}, setAttribute() {},
    removeAttribute() {}, querySelector() { return {}; },
  }));
  const timestamp = {};
  const health = {hidden: true, querySelectorAll: () => channels, querySelector: () => timestamp};
  const view = new VacuumControls({querySelectorAll: () => buttons,
    querySelector: id => id === '#vacuum-health' ? health : {}}, () => assert.fail('unexpected write'));
  view.setAccess({lease: 'you'});
  return {view, channels, buttons, timestamp};
}

test('IO errors preserve channel identity and last valid time, stale reads disable buttons', async () => {
  const {view, channels, buttons, timestamp} = panel();
  const data = {valid: false, message: 'DI/DO: Modbus exception code 3',
    diagnostics: {subscription: 'ok', digital: 'fault', analog: 'ok', left: 'ok', right: 'invalid'},
    last_valid_at: '2026-12-18T09:14:33Z'};
  view.request = async () => data;
  await view.poll();
  assert.equal(view.message.textContent, data.message);
  assert.deepEqual(channels.map(c => c.textContent), ['正常', '异常', '正常', '正常', '无效']);
  assert.ok(buttons.every(button => button.disabled));
  const last = timestamp.textContent;
  view.request = async () => ({...data, diagnostics: {subscription: 'restarting'}});
  await view.poll();
  assert.equal(channels[0].textContent, '恢复中');
  assert.equal(channels[1].textContent, '未知');
  assert.equal(timestamp.textContent, last);
  view.request = async () => ({...data, message: '', valid: true,
    outputs: {pump: false, left: false, right: false}, diagnostics: {subscription: 'ok', digital: 'ok'}});
  await view.poll();
  assert.ok(buttons.every(button => !button.disabled));
  view.receivedAt -= 3100;
  view.render();
  assert.ok(buttons.every(button => button.disabled));
  assert.ok(channels.every(channel => channel.textContent === '未知'));
  assert.match(view.message.textContent, /网页状态更新超时/);
});
