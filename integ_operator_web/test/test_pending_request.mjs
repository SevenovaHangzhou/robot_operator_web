import assert from 'node:assert/strict';
import {test} from 'node:test';
import {waitingRequest, takeRequest, disconnectRequests} from '../web/pending-request.mjs';

test('missing reply becomes unknown and a late reply is not sent again', async () => {
  const pending = new Map();
  const promise = new Promise((resolve, reject) => waitingRequest(pending, 1, resolve, reject, () => {}, 5));
  await assert.rejects(promise, /结果待确认/);
  assert.equal(pending.size, 0); assert.equal(takeRequest(pending, 1), undefined);
});
test('disconnect cancels waiting and normal replies cancel their timers', async () => {
  const pending = new Map();
  const normal = new Promise((resolve, reject) => waitingRequest(pending, 1, resolve, reject));
  takeRequest(pending, 1).resolve('ok'); assert.equal(await normal, 'ok');
  const lost = new Promise((resolve, reject) => waitingRequest(pending, 2, resolve, reject));
  disconnectRequests(pending); await assert.rejects(lost, /需核对/); assert.equal(pending.size, 0);
});
