import assert from 'node:assert/strict';
import {test} from 'node:test';
import {identityKey, importedSequence, validateSteps} from '../web/arm/sequence-library.mjs';

const identity = {robot_id: 'test', model_sha256: 'model', joints: [{name: 'lift', kind: 'prismatic', unit: 'm'}]};
const steps = [{name: 'home', gear: 'slow', dwell_s: 1}];
test('sequence transfer retains SI model identity and requires the same machine', () => {
  assert.deepEqual(importedSequence({schema_version: 1, identity, steps}, identity), steps);
  assert.throws(() => importedSequence({schema_version: 1, identity, steps}, {...identity, robot_id: 'other'}));
  assert.throws(() => importedSequence({schema_version: 1, identity, steps}, {...identity, model_sha256: 'changed'}));
  assert.notEqual(identityKey(identity), identityKey({...identity, joints: [{...identity.joints[0], unit: 'mm'}]}));
});
test('invalid or oversized drafts never become executable input', () => {
  assert.throws(() => validateSteps(Array(51).fill(steps[0])));
  for (const dwell_s of [NaN, Infinity, -1, '1', true]) assert.throws(() => validateSteps([{...steps[0], dwell_s}]));
  const value = validateSteps(steps); value[0].name = 'changed'; assert.equal(steps[0].name, 'home');
});
