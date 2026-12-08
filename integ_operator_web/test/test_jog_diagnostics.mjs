import test from 'node:test';
import assert from 'node:assert/strict';
import {failureText} from '../web/jog/diagnostics.mjs';

test('failure text distinguishes the diagnosis from the raw code and keeps constraint evidence', () => {
  assert.equal(failureText({}), '暂无退出记录');
  const text = failureText({last_exit: {source: 'planner', stage: 'planning', code: 'mink_infeasible',
    summary: 'Mink 求解不可行；不能据此确认工作空间边界', message: '连续 Mink 求解没有可行解',
    details: {source: 'solver_constraints', joint: 'left_joint2', position_margin_rad: .02,
      collision_distance_m: .031, collision_minimum_m: .03}}});
  assert.match(text, /不能据此确认/);
  assert.match(text, /left_joint2/);
  assert.match(text, /31.000 mm/);
  assert.match(text, /mink_infeasible/);
});
