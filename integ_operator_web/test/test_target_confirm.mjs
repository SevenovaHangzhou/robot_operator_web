import assert from 'node:assert/strict';
import {test} from 'node:test';
import {collisionNotice, unchanged} from '../web/arm/target-confirm.mjs';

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
