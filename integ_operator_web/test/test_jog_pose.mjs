import test from 'node:test';
import assert from 'node:assert/strict';
import {absoluteRequest, numbers, orientationDifference, PoseFeedback} from '../web/jog/pose.mjs';

test('absolute modes preserve omitted components and accept explicit zero', () => {
  assert.deepEqual(absoluteRequest('xyz',['0','2','3'],['','',''],'arm_carriage',5,1),
    {frame:'arm_carriage', speed_mm_s:5, speed_deg_s:1, target_xyz_mm:[0,2,3]});
  assert.deepEqual(absoluteRequest('rpy',['','',''],['-1','0','180'],'arm_carriage',5,1).target_rpy_deg, [-1,0,180]);
  const all = absoluteRequest('pose',[1,2,3],[4,5,6],'arm_carriage',5,1);
  assert.ok(all.target_xyz_mm && all.target_rpy_deg);
});
test('blank, nonfinite and out of range targets never become motion', () => {
  for (const v of ['', ' ', null, undefined, true, 'NaN', Infinity]) assert.throws(() => numbers([v,0,0]));
  assert.throws(() => numbers([181,0,0],180));
  assert.throws(() => absoluteRequest('pose',[0,0,0],['','',''],'arm_carriage',5,1));
});
test('pose feedback uses quaternion shortest difference across Euler wrap', () => {
  const q = angle => [0,0,Math.sin(angle*Math.PI/360),Math.cos(angle*Math.PI/360)];
  assert.ok(Math.abs(orientationDifference(q(179),q(-179))-2)<1e-9);
  assert.equal(orientationDifference([0,0,0,1],[0,0,0,-1]),0);
  const start = {selected_arm:'left',model_identity:'a',tcp_mm:[1,2,3],tcp_orientation_xyzw:q(179)};
  const f = new PoseFeedback(); f.begin(start,'绝对位姿');
  const result = f.update({...start,tcp_mm:[4,6,3],tcp_orientation_xyzw:q(-179)});
  assert.equal(result.distance,5); assert.ok(Math.abs(result.angle-2)<1e-9);
  assert.equal(f.update({...start,selected_arm:'right'}),null);
});
