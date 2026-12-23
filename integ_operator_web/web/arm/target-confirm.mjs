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
  const limit = `仅检查目标姿态的${scope}，未检查沿途、躯干及环境障碍。`;
  if (result?.status === 'clear') return {warning: false, text: '未发现目标姿态碰撞。' + limit};
  if (!['near', 'collision'].includes(result?.status) || result.links?.length !== 2 ||
      !Number.isFinite(result.distance_mm) || !Number.isFinite(result.margin_mm)) return null;
  const question = result.status === 'collision' ? '目标姿态会碰撞，是否确认继续运行？'
    : '目标姿态间距小于设定余量，是否确认继续运行？';
  const detail = `${result.links.join(' / ')} · 距离 ${result.distance_mm.toFixed(2)} mm · 余量 ${result.margin_mm.toFixed(2)} mm`;
  return {warning: true, text: [question, detail, limit].join('\n')};
}
