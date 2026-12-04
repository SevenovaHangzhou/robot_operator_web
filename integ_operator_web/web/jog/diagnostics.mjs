const stages = {distance_planning: '单次移动路径预检', completed: '运动完成', source: '初始化求解', planning: '轨迹求解', feedback: '状态检查', window_rpc: '发布窗口', waiting: '等待下一周期', idle: '空闲'};
const sources = {request: '启动与请求准入', planner: '规划与控制链', browser_or_disconnect: '按键、页面或连接'};
const labels = {key_to_publish: '按键至发出窗口', key_to_ack: '按键至控制器确认', begin_rpc: '启动请求', source: '模型初始化', window_plan: '窗口求解与检查', window_rpc: '发布请求', ack: '发布至确认', loop_interval: '规划周期'};

export function latencyRows(diagnostics) {
  return Object.entries(labels).filter(([key]) => diagnostics?.latency_ms?.[key])
    .map(([key, label]) => ({label, ...diagnostics.latency_ms[key]}));
}

export function failureText(diagnostics) {
  const exit = diagnostics?.last_exit;
  if (!exit) return '暂无退出记录';
  const evidence = exit.details?.source === 'solver_constraints' ? `；最近关节 ${exit.details.joint}，位置余量 ${exit.details.position_margin_rad.toFixed(6)} rad；最小碰撞距离 ${(exit.details.collision_distance_m*1000).toFixed(3)} mm（约束 ${(exit.details.collision_minimum_m*1000).toFixed(3)} mm）` : exit.details?.path_error_mm !== undefined ? `；路径误差 ${exit.details.path_error_mm.toFixed(5)} mm` : '';
  return `${exit.summary ? `${exit.summary}。` : ''}${sources[exit.source] || exit.source} / ${stages[exit.stage] || exit.stage || '—'}${exit.code ? ` / ${exit.code}` : ''}：${exit.message}${evidence}`;
}

export function renderDiagnostics(document, state) {
  const d = state?.diagnostics;
  document.getElementById('diagnostics').hidden = !d;
  if (!d) return;
  const rows = latencyRows(d).map(row => {
    const tr = document.createElement('tr');
    for (const value of [row.label, row.retained, row.p50, row.p95, row.p99, row.max]) {
      const td = document.createElement('td'); td.textContent = String(value); tr.append(td);
    }
    return tr;
  });
  document.getElementById('latency-rows').replaceChildren(...rows);
  document.getElementById('last-exit').textContent = failureText(d);
  const summary = document.getElementById('exit-summary');
  summary.textContent = failureText(d);
  summary.classList.toggle('exit-abnormal', Boolean(d.last_exit?.abnormal));
  const monitor = d.monitor;
  document.getElementById('export-exits').disabled = !monitor;
  document.getElementById('exit-count').textContent = `退出日志监管 · 本次服务累计 ${monitor?.counts?.total || 0} 条 / 异常 ${monitor?.counts?.abnormal || 0} 条`;
  document.getElementById('monitor-status').textContent = monitor?.log_error ? `日志写入异常：${monitor.log_error}`
    : monitor?.persistent ? `异常自动记录，磁盘日志轮转保存；下方显示最近 ${monitor.display_limit} 条，导出保留最近 ${monitor.capacity} 条。` : '当前仅保留内存记录；导出可保存本次服务记录。';
  document.getElementById('exit-rows').replaceChildren(...(monitor?.events || []).map(event => {
    const tr = document.createElement('tr');
    if (event.abnormal) tr.classList.add('exit-abnormal');
    for (const text of [new Date(event.ts*1000).toLocaleTimeString(), event.abnormal ? '异常' : '正常', failureText({last_exit: event})]) {
      const td = document.createElement('td'); td.textContent = text; tr.append(td);
    }
    return tr;
  }));
  const t = d.timing;
  document.getElementById('timing-note').textContent = !t ? '' :
    `首窗提前 ${t.initial_lead_ms} ms，续窗提前 ${t.replacement_lead_ms} ms。` +
    (t.profile === 'trial' ? '当前为提前量试验档，继续观测耗时峰值。' :
      !t.sample_ready ? '有效样本不足 30 组，继续采集。' :
      t.trial_fits_observed_budget ? '已有耗时记录支持下一档提前量试验，需停止后由启动配置选择。' : '已观测的耗时峰值需要保留当前提前量。');
}
