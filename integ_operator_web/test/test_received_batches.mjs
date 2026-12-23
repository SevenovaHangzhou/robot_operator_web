import assert from 'node:assert/strict';
import { SequenceLibrary as Base } from '../web/arm/sequence-library.mjs';
import { prepareReceived, receivedSequenceName, withReceivedBatches } from '../web/arm/received-batches.mjs';
const identity = { model_sha256: 'a', joints: [{ name: 'j', unit: 'rad' }] };
const steps = [
  { name: 'reference', gear: 'slow', dwell_s: 2 },
  { name: 'one', gear: 'slow', dwell_s: 8 },
  { name: 'reference', gear: 'slow', dwell_s: 2 },
  { name: 'two', gear: 'slow', dwell_s: 8 },
  { name: 'reference', gear: 'slow', dwell_s: 2 },
];
const batch = {
  id: 'abcdef0123456789',
  label: '左臂 J3 · 静态电流—力矩比例 k · B01',
  steps,
  pending_model_review: [],
  changed_poses: [],
  missing_gears: [],
  observed_pose_identity: identity,
};
const id = batch.id;
const catalog = { sequences: [batch], identity, gears: [{ name: 'slow' }, { name: 'fast' }] };
assert.deepEqual(prepareReceived(catalog, id), steps);
assert.deepEqual(
  prepareReceived(catalog, id, 'fast'),
  steps.map((s) => ({ ...s, gear: 'fast' })),
);
assert.equal(steps[0].gear, 'slow');
for (const field of ['pending_model_review', 'changed_poses', 'missing_gears']) {
  batch[field] = ['one'];
  assert.throws(() => prepareReceived(catalog, id));
  batch[field] = [];
}
batch.missing_gears = ['old'];
assert.equal(prepareReceived(catalog, id, 'slow').length, 5);
batch.missing_gears = [];
assert.throws(() => prepareReceived(catalog, id, 'unknown'));
catalog.identity = { model_sha256: 'b' };
assert.throws(() => prepareReceived(catalog, id));
catalog.identity = identity;
batch.steps = steps.concat(Array(50).fill(steps[0]));
assert.throws(() => prepareReceived(catalog, id));
console.log('PASS full batch drafts: reference/action ordering, per-step dwell/gears, model and capacity gates');
const SequenceLibrary = withReceivedBatches(Base);
class E {
  constructor(tag) {
    this.tag = tag;
    this.children = [];
    this.value = '';
    this.disabled = false;
    this.events = {};
  }
  setAttribute(name, value) {
    this[name] = value;
  }
  append(...children) {
    for (const x of children) x.parentNode = this;
    this.children.push(...children);
  }
  prepend(...children) {
    for (const x of children) x.parentNode = this;
    this.children.unshift(...children);
  }
  replaceChildren(...children) {
    this.children = [];
    this.append(...children);
    if (this.tag === 'select') this.value = this.options[0]?.value || '';
  }
  get options() {
    return this.children.flatMap((x) => (x.tag === 'optgroup' ? x.children : [x]));
  }
  addEventListener(type, callback) {
    (this.events[type] ??= []).push(callback);
  }
  dispatch(type) {
    for (const callback of this.events[type] || []) callback();
  }
}
globalThis.document = { createElement: (tag) => new E(tag) };
globalThis.confirm = () => true;
batch.steps = steps;
batch.observed_pose_identity = { joints: identity.joints, model_sha256: 'a' };
let loaded = [],
  requested = [],
  toasts = [],
  resolveRequest = null;
globalThis.fetch = async (url) => {
  requested.push(url);
  if (resolveRequest !== null)
    await new Promise((resolve) => {
      resolveRequest = resolve;
    });
  return { ok: true, json: async () => structuredClone(catalog) };
};
const storage = new Map();
storage.setItem = storage.set.bind(storage);
storage.getItem = storage.get.bind(storage);
const userSteps = [{ ...steps[1] }];
const storageKey = 'operator-sequences:' + JSON.stringify(['', 'a', [['j', null, 'rad']]]);
storage.setItem(storageKey, JSON.stringify({ draft: [], sequences: { user: userSteps } }));
const page = new E('div');
let locked = false;
const library = new SequenceLibrary(page, {
  getSteps: () => loaded,
  load: (s) => {
    loaded = s;
  },
  locked: () => locked,
  toast: (...x) => toasts.push(x),
  storage,
});
library.configure(identity, true);
await library.refreshReceivedSequences();
// The batch picker is separate. Local save/load/delete cannot mutate the server list.
const panel = page.children.find((x) => x.id === 'received-batches');
const [bar, picker, note, gear, zero, details, review, hint, load] = panel.children,
  table = details.children[1];
const history = panel.children.at(-2),
  [historyTitle, historyList] = history.children;
const choose = (value = id) => {
  picker.value = value;
  picker.dispatch('change');
};
const nativeLoad = library.select.parentNode.children.find((x) => x.textContent === '载入');
assert.deepEqual(
  library.select.options.map((o) => o.value),
  ['', 'user'],
);
assert.deepEqual(
  picker.options.map((o) => o.value),
  ['', id],
);
assert.equal(picker['aria-label'], '选择批次');
assert.equal(loaded.length, 0);
assert(load.hidden);
library.select.value = 'user';
nativeLoad.dispatch('click');
assert.deepEqual(loaded, userSteps);
choose();
assert.deepEqual(
  table.children.slice(1).map((row) => row.children[1].textContent),
  steps.map((s) => s.name),
);
assert.equal(load.disabled, false);
assert.equal(load.textContent, '整组载入');
globalThis.confirm = () => true;
await load.onclick();
const name = receivedSequenceName(batch);
assert.deepEqual(loaded, userSteps);
assert.equal(library.select.value, 'user');
assert.equal(picker.value, id);
assert.deepEqual(library.data.sequences.user, userSteps);
assert.equal(JSON.parse(storage.getItem(library.key)).sequences[name], undefined);
assert.equal(library.receivedDraft().id, id);
choose('');
assert.equal(library.receivedDraft(), null);
choose();
await load.onclick();
assert.equal(Object.keys(library.data.sequences).length, 1);
choose('');
library.select.value = 'user';
nativeLoad.dispatch('click');
assert.deepEqual(loaded, userSteps);
batch.pending_model_review = ['one'];
await library.refreshReceivedSequences();
choose();
assert.equal(load.disabled, true);
assert.match(hint.textContent, /缺少整组核对/);
console.log('PASS standalone inbox, local sequence independence, duplicate load, incomplete review');

let status = { lease: 'none' },
  calls = [],
  finishReview;
library.reviewStatus = () => status;
library.reviewReceived = (...args) => {
  calls.push(args);
  return new Promise((resolve) => {
    finishReview = resolve;
  });
};
Object.assign(batch, {
  package_id: 'PREVIEW_test',
  review_id: 'snapshot',
  source_preview_only: true,
  expected_poses: { one: { j: 1 }, reference: { j: 0 }, two: { j: -1 } },
  pending_model_review: ['one', 'reference'],
});
await library.refreshReceivedSequences();
assert.equal(load.disabled, true);
assert.match(hint.textContent, /控制权/);
assert.equal(review.children[3].children[0].children.length, 2);
assert.equal(review.children[3].children[0].children[0].children[0].children[0].textContent, '第 1、3、5 段');
status.lease = 'you';
library.update();
assert.equal(load.disabled, false);
assert.match(load.textContent, /确认模型兼容并整组载入/);
status.moving = {};
library.update();
assert(load.disabled);
await load.onclick();
status.moving = null;
library.update();
assert.equal(calls.length, 0);
globalThis.confirm = () => true;
batch.review_id = 'changed';
await load.onclick();
assert.equal(calls.length, 0);
assert.match(hint.textContent, /已变化/);
batch.review_id = 'snapshot';
await library.refreshReceivedSequences();
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));
const failed = load.onclick();
await tick();
await load.onclick();
assert(picker.disabled);
assert.equal(calls.length, 1);
finishReview({ sequence_id: 'different', reviewed: 2, motion_started: false });
await failed;
assert(load.disabled);
assert.match(hint.textContent, /回执不匹配/);
assert.deepEqual(loaded, userSteps);
const ack = { sequence_id: id, reviewed: 2, motion_started: false };
await library.refreshReceivedSequences();
const lost = load.onclick();
await tick();
status.lease = 'none';
finishReview(ack);
await lost;
assert.deepEqual(loaded, userSteps);
assert.match(hint.textContent, /控制权/);
status.lease = 'you';
await library.refreshReceivedSequences();
const stale = load.onclick();
await tick();
finishReview(ack);
await stale;
assert.deepEqual(loaded, userSteps);
assert.match(hint.textContent, /待核对/);
await library.refreshReceivedSequences();
const success = load.onclick();
await tick();
assert.deepEqual(calls.at(-1), ['PREVIEW_test', id, 'snapshot']);
batch.pending_model_review = [];
finishReview(ack);
await success;
assert.equal(picker.value, id);
assert.deepEqual(loaded, userSteps);
assert.deepEqual(library.receivedDraft().steps, steps);
assert.equal(library.receivedDraft().id, id);
assert.equal(review.children.length, 0);
assert.equal(calls.length, 4);
assert.equal(note.textContent, batch.label);
assert.match(note.children.at(-1).textContent, /已载入 5 段/);
loaded[0].dwell_s = 44;
assert.throws(() => library.receivedDraft(), /草稿已变化/);
assert.equal(library.data.sequences[name], undefined);
assert.equal(library.data.sequences.user[0].dwell_s, 8);
console.log(
  'PASS explicit one-click confirmation and load; no writes on cancel, stale list, missing lease or duplicate click; receipt and readback required',
);
choose('');
batch.pending_model_review = ['one'];
batch.changed_poses = ['reference'];
await library.refreshReceivedSequences();
assert(picker.hidden && load.disabled && load.hidden);
assert(!history.hidden);
assert.match(historyList.children[0].children[0].children[0].textContent, /改变/);
batch.changed_poses = [];
batch.expected_poses.one.j = NaN;
await library.refreshReceivedSequences();
choose();
assert(load.disabled);
assert.match(hint.textContent, /不完整/);
batch.pending_model_review = [];
batch.missing_gears = ['old'];
await library.refreshReceivedSequences();
assert(load.disabled);
assert(!gear.hidden);
assert.match(hint.textContent, /档位缺失/);
gear.value = 'fast';
gear.onchange();
library.data.sequences = { user: userSteps };
assert(!load.disabled);
globalThis.confirm = () => false;
await load.onclick();
assert.equal(library.receivedDraft(), null);
globalThis.confirm = () => true;
await load.onclick();
assert.deepEqual(
  library.receivedDraft().steps,
  steps.map((s) => ({ ...s, gear: 'fast' })),
);
choose('');
choose();
assert.equal(gear.value, '');
assert(load.disabled);
batch.missing_gears = [];
const original = structuredClone(loaded);
library.data.sequences = Object.fromEntries(Array.from({ length: 50 }, (_, i) => ['user' + i, userSteps]));
await library.refreshReceivedSequences();
await load.onclick();
assert.equal(library.receivedDraft().id, id);
assert.equal(Object.keys(library.data.sequences).length, 50);
assert.deepEqual(loaded, original);
choose('');
catalog.imported_pose_names = ['reference', 'one'];
batch.expected_poses = { one: { j: 1 }, reference: { j: 0 }, two: { j: -1 } };
batch.experiment_zero = { j: 0 };
await library.refreshReceivedSequences();
choose();
assert.equal(library.isReceivedPose({ name: 'reference', joints: { j: 0 } }), true);
assert.equal(library.isReceivedPose({ name: 'DPI_user', joints: { j: 0 } }), false);
assert.equal(library.isReceivedPose({ name: 'one', joints: { j: 2 } }), false);
assert.equal(library.isReceivedPose({ name: 'two', joints: { j: -1 } }), false);
assert.match(zero.children[0].textContent, /第 1、3、5 段/);
assert.deepEqual(
  table.children.slice(1).map((row) => row.children[1].textContent),
  ['18141 实验零位', 'one', '18141 实验零位', 'two', '18141 实验零位'],
);
batch.source_error = '实验零位无法核验';
await library.refreshReceivedSequences();
assert(load.disabled);
assert.match(note.textContent, /实验零位无法核验/);
delete batch.source_error;
// Match a field inbox containing 37 broken references and one usable preview.
const current = {
  ...batch,
  label: '右臂 J5 · 静态电流—力矩比例 k · B02 · 7e4a6fb6 · AG_007',
  steps: [...steps, steps[0]],
  pending_model_review: ['one', 'two'],
  review_id: 'new',
};
const archives = Array.from({ length: 37 }, (_, i) => ({
  ...batch,
  id: 'old' + i,
  package_id: 'PREVIEW_old' + i,
  label: '旧批次 ' + i,
  changed_poses: ['reference', 'one'],
  missing_poses: ['reference'],
}));
catalog.sequences = [...archives, current];
await library.refreshReceivedSequences();
assert.deepEqual(
  picker.options.map((o) => o.value),
  ['', id],
);
assert.match(picker.options[1].textContent, /右臂 J5 · B02 · AG_007 · 6 段 · 2 个位姿待核对/);
assert.equal(picker.value, '');
assert.equal(historyList.children.length, 37);
assert(!history.open);
assert.match(historyTitle.textContent, /37 批/);
const item = historyList.children[0];
assert.equal(item.children[0].children[0].textContent, '1 个位姿缺失，1 个位姿已改变');
item.open = true;
item.dispatch('toggle');
item.dispatch('toggle');
assert.equal(item.children.length, 2);
assert.equal(item.children[1].children.length, steps.length);
choose('old0');
await load.onclick();
assert(load.hidden && load.disabled);
assert.equal(calls.length, 4);
choose();
assert(!load.disabled);
assert.equal(note.textContent, current.label);
catalog.sequences.unshift({ ...current, id: 'reimport-1', package_id: 'PREVIEW_repeat' });
await library.refreshReceivedSequences();
assert.notEqual(picker.options[1].textContent, picker.options[2].textContent);
assert.equal(picker.options[1].title, current.label);
assert.equal(picker.value, id);
catalog.sequences.shift();
const newer = { ...batch, id: 'newer', package_id: 'PREVIEW_newer', observed_pose_identity: identity };
catalog.sequences.unshift(newer);
await library.refreshReceivedSequences();
assert.deepEqual(
  picker.options.map((o) => o.value),
  ['', 'newer', id],
);
assert.equal(picker.value, id);
current.observed_pose_identity = { ...identity, model_sha256: 'changed' };
await library.refreshReceivedSequences();
assert.equal(picker.value, '');
assert(load.hidden);
assert.match(note.textContent, /模型与导入时不一致/);
assert.equal(historyList.children.length, 38);
choose('newer');
await load.onclick();
assert.equal(library.receivedDraft().id, 'newer');
newer.changed_poses = ['one'];
await library.refreshReceivedSequences();
assert.equal(library.receivedDraft(), null);
assert(load.hidden && picker.hidden);
assert.match(note.textContent, /历史记录/);
assert.equal(historyList.children.length, 39);
assert.equal(calls.length, 4);
assert.deepEqual(loaded, original);
catalog.sequences = [batch];
await library.refreshReceivedSequences();
assert(history.hidden);
assert(!picker.hidden);
assert.equal(picker.value, '');
console.log(
  'PASS read-only history, newest first, explicit choice, invalidation and recovery without automatic loading',
);
const old = { draft: steps, sequences: { [name]: steps, user: userSteps, '18141_手动': userSteps } };
const other = new E('div');
let restored = [];
const legacy = new SequenceLibrary(other, {
  getSteps: () => restored,
  load: (s) => {
    restored = s;
  },
  locked: () => false,
  toast: () => {},
  storage,
});
storage.setItem(storageKey, JSON.stringify(old));
legacy.configure(identity, true);
await legacy.refreshReceivedSequences();
assert.deepEqual(restored, []);
assert.deepEqual(
  legacy.select.options.map((o) => o.value),
  ['', '18141_手动', 'user'],
);
legacy.persist();
assert.deepEqual(JSON.parse(storage.getItem(storageKey)), old);
legacy.data.sequences[name][0].dwell_s = 99;
legacy.options();
assert(legacy.select.options.some((o) => o.value === name));
console.log(
  'PASS signed zero aliases, preserved user poses, full local library, non-destructive legacy filtering',
);
const syncNote = panel.children.at(-1);
library.showPreviewReceipts([{ package_id: batch.package_id }]);
assert(syncNote.hidden);
library.showPreviewReceipts([{ package_id: 'PREVIEW_unsynced' }]);
assert(!syncNote.hidden);
const normalPage = new E('div'),
  before = requested.length;
const normal = new SequenceLibrary(normalPage, {
  getSteps: () => [],
  load: () => {},
  locked: () => false,
  toast: () => {},
  storage,
});
normal.configure(identity, false);
assert.equal(requested.length, before);
assert.equal(normalPage.children.length, 1);
assert.equal(normal.receivedDraft(), null);
