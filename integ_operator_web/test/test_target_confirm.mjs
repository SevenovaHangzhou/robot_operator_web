import assert from 'node:assert/strict';
import {test} from 'node:test';
import {collisionNotice, unchanged, watchTarget} from '../web/arm/target-confirm.mjs';

test('warn about contact, distinguish positive clearance and missing checks', () => {
  const report = {status: 'collision', links: ['arm', 'tool'], distance_mm: -2, margin_mm: 10,
    scope: ['left_self', 'right_self', 'between_arms']};
  assert.match(collisionNotice(report).text, /^目标姿态会碰撞，是否确认继续运行？\narm \/ tool/);
  assert.match(collisionNotice({...report, status: 'near', distance_mm: 4}).text, /小于设定余量/);
  assert.equal(collisionNotice({status: 'clear'}).warning, false);
  assert.match(collisionNotice({status: 'unconfigured'}).text, /未经检查/);
  assert.equal(collisionNotice({status: 'collision'}), null);
  assert.equal(collisionNotice(undefined), null);
});

test('a different gear, target or axis list requires another preview', () => {
  const request = {gear: 'slow', target: {a: .1, b: .2}};
  assert(unchanged(request, {gear: 'slow', target: {b: .2, a: .1}}));
  for (const diff of [{gear: 'fast'}, {target: {a: .1, b: .3}}, {target: {a: .1}}]) {
    assert(!unchanged(request, {...request, ...diff}));
  }
});

test('only the current edited target may display a hint, even after disconnect', async () => {
  const start = {target: {j: 1}, gear: 'slow'};
  const calls = [], messages = [];
  const watch = watchTarget(request => new Promise(resolve => calls.push({request, resolve})),
    (text, level) => messages.push({text, level}), 0);
  const tick = () => new Promise(resolve => setTimeout(resolve, 0));
  const collision = {status: 'collision', scope: ['arm_vs_body'], distance_mm: -2,
    margin_mm: 30, links: ['arm', 'base']};
  watch(start);
  watch({...start});
  await tick();
  assert.equal(calls.length, 1);
  start.target.j = 2;
  watch(start);
  await tick();
  assert.equal(calls[0].request.target.j, 1);
  calls[1].resolve({collision});
  await tick();
  assert.match(messages.at(-1).text, /目标姿态会碰撞.*arm.*base/);
  assert.match(collisionNotice(collision).text, /已建模机身/);
  calls[0].resolve({collision: {status: 'near', links: ['old', 'pair'], distance_mm: 5, margin_mm: 30}});
  await tick();
  assert.equal(messages.at(-1).level, 'collision');
  watch({target: {j: 3}, gear: 'slow'});
  await tick();
  watch(null);
  calls[2].resolve({collision});
  await tick();
  assert.equal(messages.at(-1).text, '');
});
