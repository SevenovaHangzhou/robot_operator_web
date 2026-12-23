// A joint-target review is valid only for the values shown in the dialog.
export function unchanged(request, state) {
  return request.gear === state.gear && Object.keys(request.target).length === Object.keys(state.target).length &&
    Object.entries(request.target).every(([name, value]) => state.target[name] === value);
}

export function collisionNotice(result) {
  if (result?.status === 'unconfigured') {
    return {warning: true, text: '未配置碰撞检测，目标姿态未经检查。请核对现场，是否确认继续运行？'};
  }
  const scope = result?.scope?.includes('between_arms') ? '双臂互碰与自碰' : '配置单臂的自碰';
  const limit = result?.scope?.includes('arm_vs_body')
    ? `仅检查目标姿态的${scope}及手臂与已建模机身的碰撞，未检查沿途、独立活动部件及环境障碍。`
    : `仅检查目标姿态的${scope}，未检查沿途、躯干及环境障碍。`;
  if (result?.status === 'clear') return {warning: false, text: '未发现目标姿态碰撞。' + limit};
  if (!['near', 'collision'].includes(result?.status) || result.links?.length !== 2 ||
      !Number.isFinite(result.distance_mm) || !Number.isFinite(result.margin_mm)) return null;
  const question = result.status === 'collision' ? '目标姿态会碰撞，是否确认继续运行？'
    : '目标姿态间距小于设定余量，是否确认继续运行？';
  const detail = `${result.links.join(' / ')} · ${result.distance_mm < 0 ? "模型重叠" : "间距"} ${Math.abs(result.distance_mm).toFixed(2)} mm · 余量 ${result.margin_mm.toFixed(2)} mm`;
  return {warning: true, text: [question, detail, limit].join('\n')};
}

// Debounce edits rather than status frames. Only the explicit Send preview
// can supply a review ID for execution, even if the hint returned one.
export function watchTarget(preview, show, delay = 150) {
  let previous = null, generation = 0, timer;
  return request => {
    const key = request && JSON.stringify(request);
    if (key === previous) return;
    previous = key;
    const current = ++generation;
    clearTimeout(timer);
    show('', '');
    if (!request) return;
    const snapshot = {target: {...request.target}, gear: request.gear};
    timer = setTimeout(async () => {
      try {
        const {collision} = await preview(snapshot);
        if (current !== generation) return;
        const notice = collisionNotice(collision);
        if (!notice) throw new Error('invalid collision report');
        if (!notice.warning) return;
        if (collision.status === 'unconfigured') return show('未配置碰撞检测，目标姿态未经检查', 'unchecked');
        const title = collision.status === 'collision' ? '目标姿态会碰撞' :
          `目标间距 ${collision.distance_mm.toFixed(1)} mm，低于 ${collision.margin_mm.toFixed(1)} mm 余量`;
        show(`${title} · ${collision.links.join(' / ')}`, collision.status);
      } catch {
        if (current === generation) show('目标姿态暂时无法核验，请重新检查目标', 'unchecked');
      }
    }, delay);
  };
}
