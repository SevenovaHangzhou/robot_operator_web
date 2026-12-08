export function identityKey(identity) {
  if (!identity || typeof identity.model_sha256 !== 'string' || !Array.isArray(identity.joints)) throw new Error('缺少控制模型身份');
  return JSON.stringify([identity.robot_id || '', identity.model_sha256,
    identity.joints.map(joint => [joint.name, joint.kind, joint.unit])]);
}

export function validateSteps(steps) {
  if (!Array.isArray(steps) || steps.length > 50) throw new Error('序列最多 50 个位姿');
  return steps.map(step => {
    if (!step || typeof step.name !== 'string' || !step.name.trim() || step.name.length > 32 ||
        typeof step.gear !== 'string' || !step.gear || step.gear.length > 64 ||
        !Number.isFinite(step.dwell_s) || step.dwell_s < 0) throw new Error('序列步骤格式无效');
    return {name: step.name, gear: step.gear, dwell_s: step.dwell_s};
  });
}

export function importedSequence(value, identity) {
  if (value?.schema_version !== 1 || identityKey(value.identity) !== identityKey(identity)) {
    throw new Error('序列的机器或控制模型不匹配，请在源机器核对并重新导出');
  }
  return validateSteps(value.steps);
}

export class SequenceLibrary {
  constructor(root, {getSteps, load, locked, toast, storage = globalThis.localStorage}) {
    Object.assign(this, {getSteps, load, locked, toast, storage});
    this.key = null; this.data = {draft: [], sequences: {}};
    const panel = document.createElement('div'); panel.className = 'sequence-library';
    this.select = document.createElement('select'); this.select.setAttribute('aria-label', '已保存的命名序列');
    this.name = document.createElement('input'); this.name.type = 'text'; this.name.maxLength = 32;
    this.name.placeholder = '序列名称'; this.name.setAttribute('aria-label', '序列名称');
    const buttons = [];
    const button = (text, action) => {
      const item = document.createElement('button'); item.type = 'button'; item.textContent = text;
      item.addEventListener('click', () => { if (!this.locked()) { try { action(); } catch (error) { toast(error.message, true); } } });
      buttons.push(item); return item;
    };
    const input = document.createElement('input'); input.type = 'file'; input.accept = '.json,application/json'; input.hidden = true;
    input.addEventListener('change', async () => {
      try {
        const file = input.files[0];
        if (!file || this.locked()) return;
        if (file.size > 1024 * 1024) throw new Error('序列文件超过 1 MB');
        const steps = importedSequence(JSON.parse(await file.text()), this.identity);
        if (confirm('载入该序列草稿？请核对位姿内容和机器标定；载入不会执行运动。')) this.load(steps);
      } catch (error) { toast(error.message, true); }
      finally { input.value = ''; }
    });
    panel.append(this.select, button('载入', () => {
      const steps = this.data.sequences[this.select.value];
      if (steps) this.load(validateSteps(steps));
    }), this.name, button('保存序列', () => {
      const name = this.name.value.trim();
      if (!name) { this.name.focus(); throw new Error('请填写序列名称'); }
      if (name.length > 32) throw new Error('名称最多 32 个字符');
      if (Object.hasOwn(this.data.sequences, name) && !confirm(`覆盖序列「${name}」？`)) return;
      if (!Object.hasOwn(this.data.sequences, name) && Object.keys(this.data.sequences).length >= 50) throw new Error('最多保存 50 个序列');
      this.data.sequences = {...this.data.sequences, [name]: validateSteps(this.getSteps())};
      this.write(); this.options(); this.select.value = name;
    }), button('删除', () => {
      const name = this.select.value;
      if (!name || !confirm(`删除命名序列「${name}」？`)) return;
      delete this.data.sequences[name]; this.write(); this.options();
    }), button('导出', () => {
      const value = {schema_version: 1, identity: this.identity, steps: validateSteps(this.getSteps())};
      const url = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2)], {type: 'application/json'}));
      const link = document.createElement('a'); link.href = url; link.download = 'operator-sequence.json'; link.click();
      setTimeout(() => URL.revokeObjectURL(url), 0);
    }), button('导入', () => input.click()), input);
    this.note = document.createElement('p'); this.note.className = 'hint';
    panel.append(this.note); root.prepend(panel); this.buttons = buttons;
  }
  configure(identity) {
    const key = 'operator-sequences:' + identityKey(identity);
    if (key === this.key) return;
    this.identity = identity; this.key = key; this.data = {draft: [], sequences: {}};
    try {
      const raw = this.storage.getItem(key);
      if (raw) {
        if (raw.length > 1024 * 1024) throw new Error('保存的序列数据过大');
        const value = JSON.parse(raw);
        this.data.draft = validateSteps(value.draft);
        for (const [name, steps] of Object.entries(value.sequences || {}).slice(0, 50)) {
          this.data.sequences = {...this.data.sequences, [name]: validateSteps(steps)};
        }
      }
      if (!this.getSteps().length && this.data.draft.length) this.load(validateSteps(this.data.draft));
    } catch (error) { this.toast(`草稿恢复失败：${error.message}`, true); }
    this.options();
    this.note.textContent = `草稿和命名序列保存在此浏览器；换机器前请导出。${identity.robot_id ? '' : '尚未配置机器标识，导入时还需人工核对机器与标定。'}`;
  }
  persist() {
    if (!this.key || this.locked()) return;
    this.data.draft = validateSteps(this.getSteps()); this.write();
  }
  write() {
    try { this.storage.setItem(this.key, JSON.stringify(this.data)); }
    catch { this.note.textContent = '浏览器存储不可用，请导出序列以免刷新后丢失。'; }
  }
  options() {
    this.select.replaceChildren(...['', ...Object.keys(this.data.sequences).sort()].map(name => {
      const option = document.createElement('option'); option.value = name; option.textContent = name || '选择已保存序列'; return option;
    }));
  }
  update() { for (const control of [...this.buttons, this.name]) control.disabled = this.locked() || !this.key; }
}
