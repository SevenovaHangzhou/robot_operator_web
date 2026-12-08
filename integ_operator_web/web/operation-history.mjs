const phases = {requested: '已请求', accepted: '已接受', succeeded: '已完成', failed: '失败',
  unknown: '结果待确认', cancel_requested: '停止确认中', cancelled: '已取消'};
const actions = {acquire: '获取控制权', release: '释放控制权', execute: '关节目标', stop: '停止',
  goto_pose: '到达位姿', run_sequence: '执行序列', set_control_mode: '控制器选择',
  enable: '切换使能', reset_fault: '故障复位', save_pose: '保存位姿', delete_pose: '删除位姿',
  vacuum: '真空输出', head_move: '头部目标', head_hold: '头部保持', head_enable: '作用域使能',
  head_acquire: '获取头部控制权', head_release: '释放头部控制权', preview_sequence: '序列预览',
  review_pose: '核对位姿模型', login: '登录', logout: '退出登录'};

export function operationHistory(root) {
  const details = document.createElement('details');
  details.className = 'glass card operation-history';
  const summary = document.createElement('summary'); summary.textContent = '最近操作记录';
  const note = document.createElement('p'); note.className = 'hint';
  const list = document.createElement('ol');
  const download = document.createElement('button'); download.type = 'button'; download.textContent = '导出记录';
  details.append(summary, note, download, list); root.append(details);
  let events = [], busy = false;
  async function refresh() {
    if (!details.open || document.hidden || busy) return;
    busy = true;
    try {
      const response = await fetch('/api/operations');
      if (!response.ok) throw new Error(response.status === 401 ? '登录后查看操作记录' : '操作记录暂不可用');
      events = (await response.json()).events;
      const groups = new Map();
      for (const event of events) groups.set(event.operation_id || `${event.ts}:${event.action}`, event);
      list.replaceChildren(...[...groups.values()].reverse().slice(0, 30).map(event => {
        const item = document.createElement('li');
        const title = document.createElement('div');
        title.textContent = `${new Date(event.ts * 1000).toLocaleTimeString()} · ${actions[event.action] || event.action} · ${phases[event.phase] || (event.ok ? '请求成功' : '请求失败')}`;
        const content = document.createElement('pre'); content.textContent = JSON.stringify(event.args, null, 2);
        const message = document.createElement('p'); message.textContent = event.message || event.error || '';
        item.append(title, message, content); return item;
      }));
      note.textContent = '当前服务最近 200 条事件；已接受的请求仍可能在执行。';
    } catch (error) { note.textContent = error.message; }
    finally { busy = false; }
  }
  details.addEventListener('toggle', refresh);
  setInterval(refresh, 3000);
  download.addEventListener('click', () => {
    const url = URL.createObjectURL(new Blob([JSON.stringify({events}, null, 2)], {type: 'application/json'}));
    const link = document.createElement('a'); link.href = url; link.download = 'operator-events.json'; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 0);
  });
}
