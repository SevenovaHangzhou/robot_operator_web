// The inbox keeps received batches separate from ordinary drafts. No control socket.
const identityKey = (i) =>
  JSON.stringify([i?.robot_id || '', i?.model_sha256, i?.joints?.map((j) => [j.name, j.kind, j.unit])]);
export function prepareReceived(catalog, id, override = '') {
  const batch = catalog.sequences.find((s) => s.id === id);
  if (!batch) throw Error('请选择已接收整包序列');
  if (batch.pending_model_review.length) throw Error(`还有${batch.pending_model_review.length}个位姿待核对模型`);
  return draftSteps(catalog, batch, override);
}

// Keep recoverable cases (model review and explicit gear selection) in the picker.
// Use the same exclusions when a selected batch is read again immediately before load.
function unavailable(batch, identity) {
  if (batch.source_error) return batch.source_error;
  if (batch.changed_poses.length) {
    if (!batch.missing_poses) return batch.changed_poses.length + ' 个位姿已删除或改变';
    const missing = batch.missing_poses.length,
      changed = batch.changed_poses.length - missing;
    return [missing && missing + ' 个位姿缺失', changed && changed + ' 个位姿已改变'].filter(Boolean).join('，');
  }
  if (identity && identityKey(batch.observed_pose_identity) !== identityKey(identity))
    return '当前模型与导入时不一致';
  if (!batch.steps.length || batch.steps.length > 50) return '整包需要1～50段，超长包请先分批';
  return '';
}

function draftSteps(catalog, batch, override) {
  const reason = unavailable(batch, catalog.identity);
  if (reason) throw Error(reason);
  if (!catalog.identity) throw Error('请等待当前控制模型连接');
  if (override && !catalog.gears.some((g) => g.name === override)) throw Error('现场档位不存在');
  if (batch.missing_gears.length && !override)
    throw Error('包内档位不在现场配置中，请选择现场档位，并按新速度审核');
  return batch.steps.map((s) => ({ name: s.name, gear: override || s.gear, dwell_s: s.dwell_s }));
}

// Recognize exact copies made by earlier UI versions without deleting local data.
export function receivedSequenceName(batch) {
  const label = batch.label.replace(/[^\p{L}\p{N}]/gu, '').slice(0, 13);
  return `18141_${label}_${batch.id.slice(0, 12)}`;
}

function sameSteps(a, b) {
  return (
    Array.isArray(a) &&
    a.length === b?.length &&
    a.every((s, i) => s.name === b[i].name && s.gear === b[i].gear && s.dwell_s === b[i].dwell_s)
  );
}

function sameTarget(a, b) {
  return (
    !!a &&
    !!b &&
    Object.keys(a).length === Object.keys(b).length &&
    Object.entries(a).every(([name, q]) => Number.isFinite(q) && q === b[name])
  );
}

function zeroLabel(batch, name) {
  return sameTarget(batch.experiment_zero, batch.expected_poses?.[name]) ? '18141 实验零位' : name;
}

function zeroDescription(batch, identity) {
  const zero = batch.experiment_zero;
  if (!zero) return '';
  return identity.joints
    .map(({ name, unit }) => {
      const value = zero[name];
      if (!Number.isFinite(value) || !['m', 'rad'].includes(unit)) throw Error('实验零位轴或单位不完整');
      return (
        name +
        ' ' +
        (unit === 'm' ? (value * 1000).toFixed(4) + ' mm' : Number(((value * 180) / Math.PI).toFixed(4)) + '°')
      );
    })
    .join('，');
}

function element(tag, text, css = '') {
  const node = document.createElement(tag);
  node.textContent = text;
  if (css) node.className = css;
  return node;
}

// A narrow arm sidebar clips the end of long labels. Keep the group next to
// the joint and retain the full, unchanged label for review and confirmation.
function pickerLabel(batch, brief = false) {
  const parts = batch.label.split(' · ');
  const first = parts.shift();
  const code = (part) => /^(B\d+|AG_\d+)$/.test(part);
  const state = batch.missing_gears.length
    ? '需选档位'
    : batch.pending_model_review.length
      ? batch.pending_model_review.length + ' 个位姿待核对'
      : '已核对';
  const codes = parts.filter(code);
  const suffix = parts.find((part) => /^[0-9a-f]{8}$/i.test(part));
  const title = codes.length ? [first, ...codes].join(' · ') : batch.label;
  const detail = codes.length ? suffix || parts.filter((part) => !code(part)).join(' · ') : '';
  return [title, batch.steps.length + ' 段', state, !brief && detail].filter(Boolean).join(' · ');
}

function historyEntry(batch, reason) {
  const item = element('details', '', 'history-entry');
  const summary = element('summary', batch.label + ' · ' + batch.steps.length + ' 段');
  summary.append(element('span', reason, 'history-reason'));
  item.append(summary);
  // Materialize potentially long historical lists only when inspected.
  item.addEventListener('toggle', () => {
    if (!item.open || item.children.length > 1) return;
    const list = element('ol', '', 'past-steps');
    for (const step of batch.steps)
      list.append(element('li', step.name + ' · ' + step.gear + ' · 停留 ' + step.dwell_s + ' 秒'));
    item.append(list);
  });
  return item;
}

// Show identical joints once, and every changing joint for each distinct pending target.
function reviewTable(batch, identity) {
  const targets = batch.expected_poses,
    pending = new Set(batch.pending_model_review);
  const rows = new Map();
  batch.steps.forEach(({ name }, index) => {
    if (!pending.has(name)) return;
    if (!rows.has(name)) rows.set(name, []);
    rows.get(name).push(index + 1);
  });
  const names = [...rows.keys()],
    joints = identity.joints;
  if (
    !names.length ||
    names.length !== pending.size ||
    !joints.length ||
    joints.some(
      (j) => !['m', 'rad'].includes(j.unit) || names.some((n) => !Number.isFinite(targets?.[n]?.[j.name])),
    )
  )
    throw Error('待核对位姿不完整，请刷新后核对');
  const value = (n, j) =>
    j.unit === 'm'
      ? (targets[n][j.name] * 1000).toFixed(4) + ' mm'
      : ((targets[n][j.name] * 180) / Math.PI).toFixed(4) + '°';
  const shared = [],
    varying = [];
  for (const j of joints) {
    if (Object.hasOwn(batch.fixed_axis_snapshot || {}, j.name)) continue;
    if (names.every((n) => targets[n][j.name] === targets[names[0]][j.name]))
      shared.push(j.name + ' ' + value(names[0], j));
    else varying.push(j);
  }
  const info = element(
    'p',
    `机器 ${identity.robot_id || '未配置标识，请现场核实'} · ${joints.length} 轴 · 模型 ${identity.model_sha256.slice(0, 12)}`,
  );
  info.title = identity.model_sha256;
  const snapshot = Object.keys(batch.fixed_axis_snapshot || {}).map((name) => {
    const j = joints.find((x) => x.name === name);
    if (j?.unit !== 'm' || names.some((n) => targets[n][name] !== batch.fixed_axis_snapshot[name]))
      throw Error('补入的固定轴与位姿不一致');
    return name + ' ' + value(names[0], j);
  });
  const fixed = element('strong', snapshot.length ? '导入时补入的固定轴快照 · ' + snapshot.join('，') : '');
  const constant = element('p', shared.length ? '共同目标 · ' + shared.join('，') : '', 'common-target');
  const viewport = element('div', '', 'review-scroll');
  viewport.tabIndex = 0;
  const grid = element('table', '', 'review-table');
  grid.setAttribute('aria-label', '待核对位姿的关节值');
  for (const [name, indices] of rows) {
    const tr = document.createElement('tr'),
      cell = element('td', '', 'target-cell');
    const step = element('strong', '第 ' + indices.join('、') + ' 段', 'step-title');
    const id = element('small', zeroLabel(batch, name), 'target-name');
    const axes = element('div', '', 'target-axes');
    for (const j of varying) {
      const item = element('span', '', 'axis');
      item.append(element('small', j.name, 'axis-name'), element('span', value(name, j)));
      axes.append(item);
    }
    cell.append(step, id, axes);
    tr.append(cell);
    grid.append(tr);
  }
  viewport.append(grid);
  return [info, fixed, constant, viewport];
}

// Keep the receiver-pinned SequenceLibrary unchanged. Only the opt-in arm
// page extends it. All ordinary storage, import/export and editing stay native.
export function withReceivedBatches(SequenceLibrary) {
  return class ArmSequenceLibrary extends SequenceLibrary {
    configure(identity, enabled) {
      if (!enabled) return super.configure(identity);
      if (!this.refreshReceivedSequences) attachReceivedSequences(this);
      // Defer restoration only for exact auto-saves made by the previous UI.
      const load = this.load;
      let restored;
      this.load = (steps) => {
        restored = steps;
      };
      try {
        super.configure(identity);
      } finally {
        this.load = load;
      }
      if (restored) this.restoreOrdinaryDraft(restored);
      void this.refreshReceivedSequences();
    }
    receivedDraft() {
      return null;
    }
    options() {
      super.options();
      if (this.receivedCopy)
        this.select.replaceChildren(
          ...Array.from(this.select.options).filter((o) => !o.value || !this.receivedCopy(o.value)),
        );
    }
    persist() {
      if (this.preserveReceivedDraft?.()) return;
      super.persist();
      this.updateReceivedAction?.();
    }
    update() {
      this.updateReceivedSequences?.();
      super.update();
    }
  };
}

function attachReceivedSequences(library) {
  const panel = element('section', '');
  panel.id = 'received-batches';
  panel.setAttribute('aria-label', '18141 接收列表');
  const bar = element('div', '', 'inbox-bar');
  const title = element('strong', '18141 接收列表');
  const refresh = element('button', '刷新', 'refresh');
  refresh.type = 'button';
  refresh.setAttribute('aria-label', '刷新接收列表中的批次');
  bar.append(title, refresh);
  const select = element('select', '', 'batch-choice');
  select.setAttribute('aria-label', '选择批次');
  const note = element('p', '', 'selection-note');
  note.setAttribute('role', 'status');
  const gear = element('select', '', 'batch-choice');
  gear.setAttribute('aria-label', '整包现场档位');
  const review = element('div', '', 'review');
  const details = element('details', '', 'batch-details');
  const summary = element('summary', ''),
    table = element('table', '', 'step-table');
  table.setAttribute('aria-label', '已接收整组动作序列表');
  details.append(summary, table);
  const hint = element('p', '', 'batch-hint');
  const load = element('button', '整组载入', 'load-batch');
  load.type = 'button';
  load.className += ' primary';
  const bundleRun = element('button', '一键执行整组');
  bundleRun.type = 'button';
  bundleRun.className = 'primary';
  bundleRun.hidden = true;
  const unload = element('button', '退出批次，返回普通编排');
  unload.type = 'button';
  unload.hidden = true;
  const zero = element('details', '', 'batch-zero');
  const zeroTitle = element('summary', '18141 实验零位 · 查看关节值');
  const zeroValues = element('p', '', 'zero-values');
  zero.append(zeroTitle, zeroValues);
  const action = element('div', '', 'run-action'),
    result = element('div', '', 'preview-result');
  const history = element('details', '', 'batch-history');
  const historyTitle = element('summary', '', 'history-heading');
  const historyList = element('div', '', 'history-scroll');
  historyList.tabIndex = 0;
  history.append(historyTitle, historyList);
  const unsynced = element('p', '', 'sync-note');
  unsynced.hidden = true;
  panel.append(
    bar,
    select,
    note,
    gear,
    zero,
    details,
    review,
    hint,
    load,
    bundleRun,
    action,
    result,
    unload,
    history,
    unsynced,
  );
  const host = library.select.closest?.('details[aria-label="位姿"]');
  if (host) host.querySelector('summary').after(panel);
  else library.select.parentNode.parentNode.prepend(panel);
  // The native executable inbox stays independent of ordinary pose drafts.
  let catalog = { sequences: [], gears: [] },
    visible = [],
    busy = false,
    refreshing = null,
    problem = '',
    loaded = null;
  const inbox = document.getElementById?.('received-experiments');
  if (inbox && host) {
    panel.after(inbox);
    inbox.querySelector('.head b').textContent = '正式实验包 · 来自18141';
  }
  let receipts = [];
  library.showPreviewReceipts = (rows) => {
    const known = new Set(receipts.map((row) => row.package_id));
    const arrived = rows.some((row) => !known.has(row.package_id));
    receipts = rows;
    const synced = new Set(catalog.sequences.map((b) => b.package_id));
    const missing = rows.filter((row) => !synced.has(row.package_id)).length;
    // A poll may announce new imports. Never replace an operator's active review.
    if (missing && arrived && !select.value && !busy && library.key && host?.open)
      void library.refreshReceivedSequences();
    unsynced.hidden = !missing || !catalog.identity;
    if (!unsynced.hidden)
      unsynced.textContent =
        missing + ' 个预览包尚未出现在位姿库，请刷新接收列表。若仍缺失，请在 18141 查看同步回执。';
  };
  // Keep the complete pose inventory for validation and preview. Only filter
  // display rows whose import metadata AND current values match the catalog.
  let imported = new Map(),
    restoring = null;
  const oldCopies = new Map();
  library.isReceivedPose = (pose) => sameTarget(imported.get(pose.name), pose.joints);
  library.receivedCopy = (name) => sameSteps(oldCopies.get(name), library.data.sequences[name]);
  library.restoreOrdinaryDraft = (steps) => {
    // Configuration precedes the asynchronous catalog. Defer only a draft
    // identical to a possible legacy auto-save, never an ordinary user draft.
    const maybe = Object.entries(library.data.sequences).some(
      ([name, value]) => /^18141_.*_[a-f0-9]{12}$/.test(name) && sameSteps(value, steps),
    );
    restoring = maybe ? { key: library.key, steps } : null;
    if (!maybe) library.load(steps);
  };
  library.preserveReceivedDraft = () => {
    if (restoring?.key === library.key && !library.getSteps().length) return true;
    restoring = null;
    return false;
  };
  function updateOrdinaryLists(next) {
    const names = new Set(next.imported_pose_names || []);
    imported = new Map();
    oldCopies.clear();
    for (const batch of next.sequences) {
      for (const [name, target] of Object.entries(batch.expected_poses || {})) {
        if (names.has(name) && !batch.changed_poses.includes(name)) imported.set(name, target);
      }
      oldCopies.set(receivedSequenceName(batch), batch.steps);
    }
    const previous = library.select.value;
    library.options();
    if (previous && Object.hasOwn(library.data.sequences, previous) && !library.receivedCopy(previous))
      library.select.value = previous;
    if (
      restoring?.key === library.key &&
      connected() &&
      !library.getSteps().length &&
      !Object.keys(library.data.sequences).some(
        (n) => library.receivedCopy(n) && sameSteps(restoring.steps, library.data.sequences[n]),
      )
    ) {
      const steps = restoring.steps;
      restoring = null;
      library.load(steps);
    }
    library.refreshPoseRows?.();
  }
  const selected = () => visible.find((b) => b.id === select.value);
  const bundleOf = (batch) => {
    if (!batch?.bundle?.id) return [];
    return catalog.sequences
      .filter((row) => row.bundle?.id === batch.bundle.id)
      .sort((a, b) => (a.bundle.index || 0) - (b.bundle.index || 0));
  };
  const bundleSummary = (rows) => {
    const match = rows[0]?.bundle?.label?.match(/·\s*(\d+)组\/(\d+)批/);
    return match ? `${match[1]}组/${rows.length}批` : `${rows.length}批`;
  };
  const option = (value, text) => {
    const item = element('option', text);
    item.value = value;
    return item;
  };
  const message = (node, text) => {
    if (node.textContent !== text) node.textContent = text;
  };
  const connected = () =>
    library.key && catalog.identity && identityKey(library.identity) === identityKey(catalog.identity);
  function blocked(b) {
    if (!b) return '请选择批次';
    if (!connected()) return '请等待连接当前控制模型后刷新。';
    if (library.locked()) return '请等待当前序列结束或清空已载入的正式包。';
    const status = library.reviewStatus?.();
    if (status?.moving || status?.enable?.busy || status?.control_mode?.switching) return '请等待操作台空闲。';
    if (b.missing_gears.length && !gear.value) return '包内档位缺失，请选择现场档位并重新审核速度。';
    if (b.pending_model_review.length) {
      if (!library.reviewReceived || !b.review_id) return '缺少整组核对信息，请刷新后核对。';
      if (status?.lease !== 'you') return '请由持有机械臂控制权的操作员确认兼容并载入。';
    }
    return '';
  }
  function bundleBlocked(rows) {
    if (!rows.length) return '当前批次不属于整组动作包';
    const expected = rows[0]?.bundle?.total;
    if (Number.isInteger(expected) && rows.length !== expected) return `整组尚未完整接收，当前 ${rows.length}/${expected} 批`;
    if (Number.isInteger(expected) && rows.some((row, index) => row.bundle?.index !== index + 1))
      return '整组接收顺序不完整，请刷新接收列表';
    if (rows.some((row) => unavailable(row, catalog.identity))) return '整组中有无法核验的批次，请刷新接收列表';
    if (rows.some((row) => blocked(row))) return '整组中有批次未完成模型、档位或状态核验';
    if (rows.some((row) => row.pending_model_review.length)) return '请先完成整组全部位姿的模型核对';
    if (!library.runReceivedBundle) return '当前页面不支持整组执行，请刷新页面';
    return '';
  }

  // A change of batch, model or manual draft invalidates the temporary selection.
  // Its event listener, motion readiness, preview, confirm and dispatch remain native.
  const run = document.getElementById?.('sequence-run'),
    preview = document.getElementById?.('sequence-preview-result');
  const clear = document.getElementById?.('sequence-clear'),
    previewButton = document.getElementById?.('sequence-preview');
  const matches = () =>
    loaded &&
    loaded.id === select.value &&
    loaded.key === library.key &&
    loaded.draft === JSON.stringify(library.getSteps());
  library.receivedActive = () => !!matches() && connected() && !library.locked();
  library.receivedDraft = () => {
    if (!loaded) return null;
    if (busy) throw Error('正在更新接收批次，请稍候。');
    if (!matches() || library.locked() || !connected()) throw Error('批次或草稿已变化，请重新核对。');
    return loaded;
  };
  library.updateReceivedAction = () => {
    unload.hidden = !loaded;
    if (loaded && (!matches() || !connected())) {
      loaded = null;
      unload.hidden = true;
      if (!busy) describe();
    }
    if (!run || !preview || !clear || !previewButton) return;
    if (loaded && !library.locked()) {
      if (run.parentNode !== action) {
        action.append(run);
        result.append(preview);
      }
    } else if (run.parentNode === action) {
      clear.before(run);
      previewButton.after(preview);
      preview.textContent = '';
    }
  };
  function runHint() {
    const status = library.reviewStatus?.();
    if (status?.sequence) return '正在执行序列，请在下方查看进度。';
    if (status?.lease !== 'you') return '已载入批次。人工执行需要机械臂控制权。';
    if (!status.motion_ready) return status.not_ready_reason || '请查看操作台就绪状态。';
    return '点击后先自动预览，弹窗确认才会运动。';
  }
  library.updateReceivedSequences = () => {
    const b = selected(),
      count = b?.pending_model_review.length || 0;
    const reason = problem || blocked(b);
    select.disabled = refresh.disabled = busy || library.locked();
    gear.disabled = busy || library.locked();
    unload.disabled = busy || library.locked();
    load.disabled = busy || !!reason;
    const bundleRows = bundleOf(b), bundleReason = bundleBlocked(bundleRows);
    bundleRun.hidden = bundleRows.length < 2;
    bundleRun.disabled = busy || !!bundleReason || library.locked();
    message(bundleRun, busy ? '正在核验…' : bundleRows.length ? `一键执行整组（${bundleSummary(bundleRows)}）` : '一键执行整组');
    message(load, busy ? '正在核验…' : count && library.reviewReceived ? '确认模型兼容并整组载入' : '整组载入');
    message(
      hint,
      busy
        ? '正在核验所选批次，请稍候。'
        : !b
          ? ''
          : loaded
            ? runHint()
            : reason ||
              (count
                ? '请核对全部目标、机器、模型与标定。确认将更新共用位姿的兼容记录，载入不运动。'
                : '载入后在接收列表内人工执行，不会自动启动。'),
    );
  };

  function describe() {
    const b = selected();
    problem = '';
    review.replaceChildren();
    details.open = false;
    details.hidden = !b;
    gear.hidden = !b?.missing_gears.length;
    zero.hidden = !b?.experiment_zero;
    zero.open = false;
    zeroValues.textContent = '';
    load.hidden = !b || !!loaded;
    table.replaceChildren();
    if (!b) {
      note.textContent = visible.length
        ? '最近导入 · ' + pickerLabel(visible[0], true)
        : catalog.sequences.length
          ? '当前没有可选批次。展开下方历史记录查看原因。'
          : '暂无同步到位姿库的接收批次。';
    } else {
      const count = b.pending_model_review.length;
      const gears = [...new Set(b.steps.map((s) => gear.value || s.gear))].map(
        (name) => catalog.gears.find((g) => g.name === name)?.label || name,
      );
      const state = loaded ? '已载入 ' + b.steps.length + ' 段' : count ? count + ' 个位姿待核对' : '位姿已核对';
      note.textContent = b.label;
      note.append(
        element(
          'span',
          state + (b.source_preview_only ? ' · 预览包的普通位姿副本，不计入正式实验' : ' · 接收批次'),
          'selection-state',
        ),
      );
      summary.textContent = (gear.value ? '全组改用' : '保留包内档位') + ' · ' + gears.join(' / ') + ' · 查看明细';
      const row = (tag, cells) => {
        const tr = document.createElement('tr');
        for (const value of cells) tr.append(element(tag, String(value), 'step-cell'));
        table.append(tr);
      };
      row('th', ['段', '位姿', '档位', '停留（秒）']);
      b.steps.forEach((s, i) => row('td', [i + 1, zeroLabel(b, s.name), gear.value || s.gear, s.dwell_s]));
      if (b.experiment_zero) {
        try {
          const indices = b.steps.flatMap((s, i) =>
            sameTarget(b.experiment_zero, b.expected_poses?.[s.name]) ? [i + 1] : [],
          );
          zeroTitle.textContent =
            '18141 实验零位 · ' + (indices.length ? '第 ' + indices.join('、') + ' 段' : '审核起点');
          zeroValues.textContent =
            '本批使用 18141 审核起点，独立于操作台保存的零位。' + zeroDescription(b, b.observed_pose_identity);
        } catch (error) {
          problem = error.message;
        }
      }
      const bundleRows = bundleOf(b);
      bundleRun.hidden = bundleRows.length < 2;
      bundleRun.title = bundleRows.length ? (bundleBlocked(bundleRows) || '按包内顺序逐批执行') : '';
      if (count && connected() && library.reviewReceived && b.review_id) {
        try {
          review.append(...reviewTable(b, catalog.identity));
        } catch (error) {
          problem = error.message;
        }
      }
    }
    library.updateReceivedSequences();
  }

  async function readCatalog() {
    const response = await fetch('/api/arm/received-batches', { cache: 'no-store' });
    if (!response.ok)
      throw Error(response.status === 401 ? '请先登录后刷新接收列表' : '接收列表读取失败，请刷新。');
    const next = await response.json();
    if (!Array.isArray(next.sequences) || (next.sequences.length && !Array.isArray(next.gears)))
      throw Error('接收列表格式无效，请刷新。');
    return next;
  }
  function populate(next) {
    const previous = selected(),
      override = gear.value;
    catalog = next;
    // Preserve the receiver's newest-first order. Keep the full catalog for
    // provenance, duplicate suppression and read-only history.
    visible = [];
    const archived = [];
    for (const batch of next.sequences) {
      const reason = unavailable(batch, next.identity);
      if (reason) archived.push(historyEntry(batch, reason));
      else visible.push(batch);
    }
    history.hidden = !archived.length;
    historyTitle.textContent = '历史记录 · ' + archived.length + ' 批暂不可载入';
    historyList.replaceChildren(...archived);
    if (history.hidden) history.open = false;
    library.showPreviewReceipts(receipts);
    if (next.identity && connected()) updateOrdinaryLists(next);
    else {
      imported.clear();
      oldCopies.clear();
      library.options();
      library.refreshPoseRows?.();
    }
    title.textContent = '18141 接收列表 · ' + visible.length + ' 批可选';
    select.hidden = !visible.length;
    // Re-imports can have the same arm, experiment and group. Distinguish them
    // without changing the frozen label or using a display name as the key.
    const labels = visible.map((b) => pickerLabel(b)),
      counts = new Map();
    for (const label of labels) counts.set(label, (counts.get(label) || 0) + 1);
    select.replaceChildren(
      option('', '选择批次'),
      ...visible.map((b, i) => {
        const prefix = counts.get(labels[i]) > 1 ? '[' + b.id.slice(0, 8) + '] ' : '';
        const row = option(b.id, prefix + labels[i]);
        row.title = b.label;
        return row;
      }),
    );
    if (previous && visible.some((b) => b.id === previous.id)) select.value = previous.id;
    gear.replaceChildren(option('', '请选择替代档位'), ...(next.gears || []).map((g) => option(g.name, g.label)));
    const b = selected();
    if (b?.missing_gears.length && next.gears.some((g) => g.name === override)) gear.value = override;
    if (
      !b ||
      !connected() ||
      b.pending_model_review.length ||
      (loaded && (evidence(b) !== loaded.source || gear.value !== loaded.override))
    )
      loaded = null;
    describe();
    if (previous && !b) {
      const old = next.sequences.find((x) => x.id === previous.id);
      note.textContent =
        previous.label +
        ' 已取消选择。' +
        (old ? unavailable(old, next.identity) + '，请查看历史记录。' : '本次刷新未找到该批次。');
    }
    library.updateReceivedAction();
    library.refreshControls?.();
  }
  library.refreshReceivedSequences = () => {
    if (refreshing || busy) return refreshing;
    const key = library.key;
    busy = true;
    library.updateReceivedSequences();
    refreshing = readCatalog()
      .then((next) => {
        if (library.key === key) populate(next);
      })
      .catch((error) => {
        populate({ sequences: [], gears: [] });
        note.textContent = error.message;
      })
      .finally(() => {
        busy = false;
        refreshing = null;
        library.updateReceivedSequences();
        if (key !== library.key) void library.refreshReceivedSequences();
      });
    return refreshing;
  };

  const evidence = (x) =>
    JSON.stringify([
      x.package_id,
      x.label,
      x.steps,
      x.expected_poses,
      x.fixed_axis_snapshot,
      x.observed_pose_identity,
      x.source_preview_only,
      x.bundle,
      x.experiment_zero,
      x.source_error,
    ]);
  async function loadSelected() {
    const b = selected();
    if (busy || loaded || problem || blocked(b)) return;
    const key = library.key,
      override = gear.value,
      draft = JSON.stringify(library.getSteps());
    const pending = b.pending_model_review.length;
    let submitted = false;
    busy = true;
    library.updateReceivedSequences();
    try {
      draftSteps(catalog, b, override);
      if (override && !confirm('改用所选现场档位需要重新核对完整路径。确认已核对新速度并载入草稿？')) return;
      const checkCurrent = () => {
        if (
          key !== library.key ||
          b !== selected() ||
          gear.value !== override ||
          draft !== JSON.stringify(library.getSteps())
        )
          throw Error('批次、模型或草稿已变化，请刷新后重新选择。');
        const reason = blocked(b);
        if (reason) throw Error(reason);
      };
      const checkSource = async () => {
        const next = await readCatalog();
        checkCurrent();
        const row = next.sequences.find((x) => x.id === b.id);
        if (!row || identityKey(next.identity) !== identityKey(library.identity) || evidence(row) !== evidence(b))
          throw Error('批次或模型已变化，请刷新后重新核对。');
        draftSteps(next, row, override);
        return { next, row };
      };
      let { next, row } = await checkSource();
      if (pending) {
        if (
          row.review_id !== b.review_id ||
          JSON.stringify(row.pending_model_review) !== JSON.stringify(b.pending_model_review)
        )
          throw Error('待核对清单已变化，请刷新后重新核对。');
        submitted = true;
        const ack = await library.reviewReceived(b.package_id, b.id, b.review_id);
        if (ack?.sequence_id !== b.id || ack.motion_started !== false || ack.reviewed !== pending)
          throw Error('核对回执不匹配');
        checkCurrent();
        ({ next, row } = await checkSource());
      }
      const steps = prepareReceived(next, b.id, override);
      checkCurrent();
      if (preview) preview.textContent = '';
      // Use a transient inbox selection. Neither the
      // ordinary draft nor the 50 named-sequence slots belong to the inbox.
      const labels = new Map(steps.map((s) => [s.name, zeroLabel(row, s.name)]));
      loaded = {
        id: b.id,
        label: b.label,
        key,
        steps,
        labels,
        draft: JSON.stringify(library.getSteps()),
        source: evidence(b),
        override,
      };
      populate(next);
      library.toast('已整组载入 ' + steps.length + ' 段，未启动动作。');
    } catch (error) {
      problem = error.message + (submitted ? ' 请刷新核实核对结果，不会自动重试。' : ' 请刷新后重试。');
      library.toast(problem, true);
    } finally {
      busy = false;
      library.updateReceivedSequences();
      if (library.key !== key) void library.refreshReceivedSequences();
    }
  }
  refresh.onclick = library.refreshReceivedSequences;
  function exitBatch() {
    loaded = null;
    describe();
    library.updateReceivedAction();
    library.refreshControls?.();
  }
  unload.onclick = exitBatch;
  select.addEventListener('change', () => {
    gear.value = '';
    exitBatch();
  });
  gear.onchange = exitBatch;
  load.onclick = loadSelected;
  bundleRun.onclick = async () => {
    const b = selected(), rows = bundleOf(b), reason = bundleBlocked(rows);
    if (busy || reason) {
      if (reason) library.toast(reason, true);
      return;
    }
    if (!confirm(`整组动作包共 ${bundleSummary(rows)}，将按 18141 顺序逐批执行。\n每批执行前都会重新预览并检查控制权、反馈、模型和路径。\n确认后机械臂将运动。`)) return;
    const key = library.key;
    busy = true;
    library.updateReceivedSequences();
    try {
      await library.runReceivedBundle(rows);
      library.toast(`整组执行已提交，共 ${rows.length} 批。`);
    } catch (error) {
      library.toast('整组执行中止：' + error.message, true);
    } finally {
      busy = false;
      library.updateReceivedSequences();
      if (library.key !== key) void library.refreshReceivedSequences();
    }
  };
  const refreshOpen = () => {
    if (host?.open && library.key && !library.locked()) void library.refreshReceivedSequences();
  };
  host?.addEventListener('toggle', refreshOpen);
  document.addEventListener?.('visibilitychange', () => {
    if (!document.hidden) refreshOpen();
  });
  populate(catalog);
}
