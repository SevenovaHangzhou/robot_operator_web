// Loading received sequences reads data only. Only the existing Play button sends a command.
export class ReceivedSequences {
  constructor(read, now = () => Date.now() / 1000, random = () => {
    const bytes = new Uint8Array(16); crypto.getRandomValues(bytes);
    return Array.from(bytes, x => x.toString(16).padStart(2, '0')).join('');
  }) { this.read = read; this.now = now; this.random = random; this.rows = []; this.loaded = null; this.fresh = false; }
  async refresh() {
    this.fresh = false;
    const result = await this.read('/api/arm/experiment-packages');
    this.rows = result.packages; this.capabilities = result.capabilities; this.fresh = true;
    return this.rows;
  }
  reason(row) {
    if (!this.fresh) return '接收状态未更新';
    if (row?.preview_only === true || row?.executable === false) return '仅接收测试，不可执行';
    if (!this.capabilities.execution_enabled) return '接收端配置未就绪';
    if (!row) return '请选择收到的动作序列';
    if (row.revoked) return '已撤回';
    if (row.attempt) return row.attempt.state === 'complete' ? '已执行完毕' : '已有执行记录，请对账';
    if (row.expires_at <= this.now()) return '已过期，请在18141撤回后重新下发';
    return '';
  }
  async load(id, status, info) {
    if (!status || !info) throw new Error('请先连接并等待机械臂状态');
    if (status.sequence || status.moving) throw new Error('运动中不能载入动作序列');
    await this.refresh();
    const row = this.rows.find(r => r.package_id === id), reason = this.reason(row);
    if (reason) throw new Error(reason);
    const result = await this.read('/api/arm/experiment-packages/' + encodeURIComponent(id));
    if (result.package_id !== id || result.sha256 !== row.sha256 || result.motion_started !== false ||
        result.expires_at <= this.now() || !Array.isArray(result.steps) || result.steps.length !== row.total ||
        !Array.isArray(info.gears)) throw new Error('载入内容或档位与接收记录不一致');
    const names = new Set(info.gears.map(g => g.name));
    const extra = result.experiment_gears ?? [];
    if (!Array.isArray(extra)) throw new Error('实验专属档位格式错误');
    for (const gear of extra) {
      if (!gear || typeof gear.name !== 'string' || !/^exp_[a-zA-Z0-9_-]{1,60}$/.test(gear.name) ||
          names.has(gear.name) || !result.steps.some(s => s.gear === gear.name) ||
          ![gear.velocity_deg_s, gear.acceleration_deg_s2, gear.jerk_deg_s3].every(v => Number.isFinite(v) && v > 0)) {
        throw new Error('实验专属档位无效或与现场档位冲突');
      }
      names.add(gear.name);
    }
    if (!result.steps.every(s => names.has(s.gear))) throw new Error('载入内容或档位与接收记录不一致');
    this.loaded = Object.freeze({...result, request_id: this.random()});
    return this.loaded;
  }
  command() {
    const loaded = this.loaded;
    if (!loaded) throw new Error('请先载入动作序列');
    const row = this.rows.find(r => r.package_id === loaded.package_id);
    const reason = this.reason(row);
    if (reason) throw new Error(reason);
    if (row.sha256 !== loaded.sha256) throw new Error('接收记录已变化，请重新载入');
    return {package_id: loaded.package_id, request_id: loaded.request_id};
  }
  clear() { this.loaded = null; }
}

export function experimentSpeed(step, running, loaded) {
  // During playback use the server's active step, including in observer tabs.
  const speed = running ? step.experiment_velocity_deg_s :
    loaded?.experiment_gears?.find(g => g.name === step.gear)?.velocity_deg_s;
  if (!Number.isFinite(speed) || speed <= 0) return null;
  return {name: step.gear, label: `实验 ${Number(speed.toPrecision(12))}°/s`};
}

export function receivedSequencesUI({state, render, toast, onPreviews, batchLoaded, read = async path => {
  const response = await fetch(path, {cache:'no-store'});
  if (!response.ok) {
    if (response.status === 404) throw new Error('当前操作台未启用18141接收端');
    if (response.status === 401) throw new Error('登录后自动读取收到的动作序列');
    const body = await response.json().catch(() => ({}));
    throw new Error(body.error || `HTTP ${response.status}`);
  }
  return response.json();
}}) {
  const $ = id => document.getElementById(id), model = new ReceivedSequences(read);
  const select = $('received-select'), load = $('received-load'), note = $('received-status');
  // A workstation link may select one received package, never load or play it.
  let linkedId = /^#received-experiments=(PKG_[0-9a-f]{32})$/.exec(window.location?.hash)?.[1];
  let loading = false, polling = null;
  function update() {
    // The current option remains clickable during a read-only inbox poll.
    // Loading always waits for the poll and revalidates the exact package.
    const blocked = polling ? !select.value || select.selectedOptions[0]?.disabled :
      Boolean(model.reason(model.rows.find(r => r.package_id === select.value)));
    load.disabled = loading || batchLoaded?.() || !state.status || !state.info || Boolean(state.status.sequence || state.status.moving) || blocked;
  }
  function refresh() {
    if (loading || polling) return polling;
    polling = populate().finally(() => { polling = null; update(); });
    return polling;
  }
  async function populate() {
    try {
      const all = await model.refresh(), previous = select.value;
      const separate = state.info?.received_batches === true;
      const rows = separate ? all.filter(row => !row.preview_only) : all;
      if (separate) {
        onPreviews(all.filter(row => row.preview_only));
        $('received-experiments').hidden = !rows.length && !linkedId && !state.experimentPackage;
      }
      const placeholder = document.createElement('option'); placeholder.value = ''; placeholder.textContent = '选择18141发来的动作序列';
      select.replaceChildren(placeholder, ...rows.map(row => {
        const option = document.createElement('option'), why = model.reason(row);
        option.value = row.package_id; option.textContent = `${row.preset_id} · ${row.total}段${why ? ' · '+why : ''}`;
        option.disabled = Boolean(why); return option;
      }));
      select.value = rows.some(r => r.package_id === previous) ? previous : '';
      note.textContent = state.experimentPackage ? `已载入 ${state.experimentPackage.preset_id}；目标、速度和停留已冻结，核对后点击“播放收到的序列”。` :
        rows.length ? `已接收${rows.length}个动作包。选择后载入，仅准备列表，不运动。` : '暂无收到的动作序列；从18141执行区发送已审核批次。';
      if (linkedId) {
        const linked = rows.find(row => row.package_id === linkedId);
        linkedId = null;
        $('received-experiments').closest('details').open = true;
        $('received-experiments').scrollIntoView({block:'center'});
        if (linked && !model.reason(linked)) {
          select.value = linked.package_id;
          note.textContent = `已选中 ${linked.preset_id}，请核对后点击“载入动作序列”。`;
        } else {
          note.textContent = linked ? `${linked.preset_id} · ${model.reason(linked)}` : '未找到链接中的动作包，请在18141核对下发状态。';
        }
      }
    } catch (error) {
      if (state.info?.received_batches) $('received-experiments').hidden = false;
      note.textContent = error.message;
    }
    // Polling the inbox must not replace ordinary sequence inputs under the user's cursor.
  }
  load.addEventListener('click', async () => {
    if (loading) return;
    const id = select.value, previousLoaded = model.loaded;
    loading = true; update();
    try {
      await polling;
      if (select.value !== id) throw new Error('接收列表已变化，请重新选择动作序列');
      const loaded = await model.load(id,state.status,state.info);
      // State may change while the read is in flight.
      if (select.value !== id || batchLoaded?.() || !state.status || state.status.sequence || state.status.moving) {model.loaded = previousLoaded;throw new Error('选择或运动状态已变化，请重新核对后载入');}
      state.experimentPackage = loaded;
      state.sequence = loaded.steps.map(({name,gear,dwell_s}) => ({name,gear,dwell_s}));
      note.textContent = `已载入 ${loaded.preset_id}；${loaded.steps.length}段。核对后点击“播放收到的序列”。`;
      toast('已载入收到的序列，尚未运动');
    } catch (error) { toast(error.message,true); }
    finally { loading = false; update(); render(); }
  });
  select.addEventListener('change', update);
  $('received-refresh').addEventListener('click', refresh);
  // Polling updates the catalog, never loads a sequence or starts motion.
  const timer = setInterval(refresh,5000); void refresh();
  window.addEventListener('pagehide',() => clearInterval(timer),{once:true});
  return {model,update,refresh};
}
