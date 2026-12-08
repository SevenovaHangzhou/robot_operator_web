// This bounds waiting for a reply, never the physical operation or its retry policy.
export function waitingRequest(pending, id, resolve, reject, onChange = () => {}, timeoutMs = 120000) {
  const request = {started: performance.now(), resolve, reject};
  request.timer = setTimeout(() => {
    if (pending.get(id) !== request) return;
    pending.delete(id); onChange();
    reject(new Error('请求响应超时，操作结果待确认；请查看操作记录与实际状态，不要直接重复发送。'));
  }, timeoutMs);
  pending.set(id, request); onChange();
  return request;
}

export function takeRequest(pending, id) {
  const request = pending.get(id);
  if (request) { clearTimeout(request.timer); pending.delete(id); }
  return request;
}

export function disconnectRequests(pending) {
  for (const id of [...pending.keys()]) takeRequest(pending, id).reject(new Error('网页连接中断，操作结果需核对；没有自动重试。'));
}

export function waitingText(pending) {
  if (!pending.size) return '';
  const elapsed = Math.max(...[...pending.values()].map(item => performance.now() - item.started));
  return `等待请求确认 · ${(elapsed / 1000).toFixed(0)} s`;
}
