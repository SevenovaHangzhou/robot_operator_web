// Presentation only: capture state is supplied by the log station, never inferred from a counter.
export function logStatus(log) {
  if (!log || !log.available) {
    const label = log?.error === "not_configured" ? "日志站未配置"
      : log?.error === "pending" ? "日志站连接中" : "日志站不可达";
    return { label, recording: false };
  }
  if (log.error) return { label: "日志站连接中断", recording: false };
  if (!log.run) return { label: "暂无控制运行", recording: false };
  const capture = log.capture || { state: "unknown" };
  const names = {
    not_recording: "未启用周期采集", unknown: "采集状态未知", waiting: "等待周期数据",
    stopped: "周期采集已停止", stale: "采集数据过期", recording: "周期采集中",
  };
  let label = names[capture.state] || names.unknown;
  if (capture.archive_errors > 0) label += " · 有归档失败";
  else if (capture.gaps > 0) label += " · 有采样缺口";
  return { label, recording: capture.state === "recording" && !log.cycle?.stale };
}

// A configured public base of ":PORT" means "the host this page was opened on": the machine's
// address changes between networks, the port of its log station does not.
export function logHref(url, here = window.location) {
  if (!url) return "";
  return url.startsWith(":") ? `${here.protocol}//${here.hostname}${url}` : url;
}
