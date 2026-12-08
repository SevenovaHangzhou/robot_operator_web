// Head controls embedded in the arm page; login belongs to the containing page.
import { controlHoldersText } from "../control-holders.js";
import {waitingRequest, takeRequest, disconnectRequests, waitingText} from '../pending-request.mjs';
const DEG = 180 / Math.PI;

// onPositions receives measured head joint positions (rad) for the shared 3D model.
export function headControls(root, loginRequired, onPositions) {
  const $ = (name) => root.querySelector(`[data-head="${name}"]`);
  let socket = null;
  let reconnectTimer = null;
  let nextRequest = 1;
  const pending = new Map();
  const targets = new Map();
  let status = null;
  let builtFor = "";

  function request(type, body = {}) {
    return new Promise((resolve, reject) => {
      if (!socket || socket.readyState !== WebSocket.OPEN) {
        reject(new Error("头部连接已断开"));
        return;
      }
      const id = nextRequest++;
      waitingRequest(pending, id, resolve, reject);
      socket.send(JSON.stringify({ type, id, ...body }));
    });
  }

  async function run(type, body) {
    try {
      $("result").textContent = "正在提交…";
      await request(type, body);
      $("result").textContent = ['move', 'hold'].includes(type)
        ? "请求已接受，执行状态见下方" : "请求已确认";
    } catch (error) {
      $("result").textContent = error.message;
    }
  }

  function buildJoints(joints) {
    const key = joints.map((joint) => `${joint.name}:${joint.lower}:${joint.upper}`).join(",");
    if (key === builtFor) return;
    builtFor = key;
    targets.clear();
    const container = $("joints");
    container.replaceChildren();
    for (const joint of joints) {
      // Same row layout as the arm joint sliders (arm/style.css .joint).
      const row = document.createElement("div");
      row.className = "joint";
      const label = document.createElement("label");
      label.textContent = joint.name;
      const slider = document.createElement("input");
      slider.type = "range";
      slider.step = "0.1";
      slider.min = (joint.lower * DEG).toFixed(1);
      slider.max = (joint.upper * DEG).toFixed(1);
      slider.value = String((joint.position ?? 0) * DEG);
      slider.setAttribute("aria-label", `${joint.name} 目标角度滑块`);
      const number = document.createElement("input");
      number.type = "number";
      number.step = "0.1";
      number.min = slider.min;
      number.max = slider.max;
      number.value = Number(slider.value).toFixed(1);
      number.setAttribute("aria-label", `${joint.name} 目标角度（度）`);
      const meta = document.createElement("div");
      meta.className = "meta";
      const actual = document.createElement("span");
      actual.textContent = "实测 --";
      const span = document.createElement("span");
      span.textContent = `${slider.min}° ~ ${slider.max}°`;
      meta.append(actual, span);
      slider.addEventListener("input", () => { number.value = Number(slider.value).toFixed(1); });
      number.addEventListener("input", () => { slider.value = number.value; });
      targets.set(joint.name, { slider, number, actual });
      row.append(label, slider, number, meta);
      container.append(row);
    }
  }

  function render(data) {
    status = data;
    const mine = data.lease === "you";
    $("lease").textContent = controlHoldersText(data.control_holders);
    $("lease").className = mine ? "tag ok" : data.lease === "other" ? "tag warn" : "tag";
    $("lease-op").textContent = mine ? "释放头部控制权" : "获取头部控制权";
    $("lease-op").disabled = !data.capability || data.lease === "other";
    const enable = data.enable;
    $("state").textContent = data.capability ? [
      `作用域 ${data.capability.scope}${data.capability.mock ? "（Mock）" : ""}`,
      `使能 ${enable.state}`,
      enable.motion_allowed ? "允许运动" : "未允许运动",
      enable.device_fault ? "设备故障锁存" : "",
      data.feedback_fresh ? "反馈正常" : "反馈超时",
    ].filter(Boolean).join(" · ") : "当前运行栈未提供头部控制";
    for (const action of ["enable-op", "disable-op", "reset-op"]) {
      $(action).disabled = !data.capability || !mine || data.busy;
    }
    const ready = !!data.capability && mine && !data.busy && enable.state === "ENABLED" &&
      enable.motion_allowed && !enable.device_fault && data.feedback_fresh && data.joints.length > 0;
    $("move-op").disabled = !ready;
    $("hold-op").disabled = !data.capability || !data.feedback_fresh;
    $("sync-op").disabled = !data.feedback_fresh;
    if (data.execution) {
      const execution = data.execution;
      const names = {submitting: '提交中', executing: '执行中', succeeded: '完成',
        cancelled: '已取消', failed: '失败', unknown: '结果待确认'};
      $("execution").textContent = `${names[execution.state] || '结果待确认'} · ${execution.message} · ${execution.elapsed_s.toFixed(1)} s`;
    }
    if (data.joints.length) buildJoints(data.joints);
    else {
      builtFor = "";
      targets.clear();
      $("joints").textContent = data.model_error || "等待头部控制器与机器人模型";
    }
    onPositions(Object.fromEntries(data.joints.map((joint) => [joint.name, joint.position])));
    for (const joint of data.joints) {
      const controls = targets.get(joint.name);
      controls.actual.textContent = joint.position == null ? "实测 --" : `实测 ${(joint.position * DEG).toFixed(2)}°`;
    }
  }

  function disconnected() {
    disconnectRequests(pending);
    if (status?.execution && ['submitting', 'executing'].includes(status.execution.state)) {
      $("execution").textContent = '连接中断，执行结果待确认；重新连接后读取状态。';
    }
    status = null;
    $("conn").textContent = "未连接";
    $("conn").className = "tag bad";
    $("state").textContent = "头部连接已断开，等待重新连接";
    $("lease").textContent = "控制权待确认";
    for (const button of root.querySelectorAll("button")) button.disabled = true;
  }

  function connect({replace = false} = {}) {
    if (!replace && socket && socket.readyState < WebSocket.CLOSING) return;
    clearTimeout(reconnectTimer);
    const previous = socket;
    const current = socket = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/head`);
    if (previous && previous.readyState < WebSocket.CLOSING) previous.close();
    disconnected();
    current.onmessage = (event) => {
      if (current !== socket) return;
      const data = JSON.parse(event.data);
      if (data.type === "status") {
        $("conn").textContent = "已连接";
        $("conn").className = "tag ok";
        render(data);
      } else if (data.type === "result") {
        const waiting = takeRequest(pending, data.id);
        if (!waiting) return;
        if (data.ok) waiting.resolve(data);
        else waiting.reject(new Error(data.message || data.error || "操作失败"));
      }
    };
    current.onclose = (event) => {
      if (current !== socket) return;
      disconnected();
      if (event.code === 4401) loginRequired();
      else reconnectTimer = setTimeout(connect, 1000);
    };
  }

  $("lease-op").addEventListener("click", () => run(status?.lease === "you" ? "release" : "acquire"));
  $("enable-op").addEventListener("click", () => {
    if (confirm(`确认使能运行栈作用域「${status?.capability?.scope || '未声明'}」？\n此操作调用统一使能服务，影响范围由运行栈决定。`)) run("enable", { enabled: true });
  });
  $("disable-op").addEventListener("click", () => run("enable", { enabled: false }));
  $("reset-op").addEventListener("click", () => {
    if (confirm(`确认对运行栈作用域「${status?.capability?.scope || '未声明'}」执行故障复位？\n复位前应先排除故障原因。`)) run("reset_fault");
  });
  $("move-op").addEventListener("click", () => {
    if (!status) return;
    const target = {};
    for (const joint of status.joints) target[joint.name] = Number(targets.get(joint.name).slider.value) / DEG;
    run("move", { target });
  });
  $("hold-op").addEventListener("click", () => run("hold"));
  setInterval(() => { $('wait').textContent = waitingText(pending); }, 500);
  $("sync-op").addEventListener("click", () => {
    if (!status?.feedback_fresh) return;
    for (const joint of status.joints) {
      const controls = targets.get(joint.name);
      if (!controls || !Number.isFinite(joint.position)) continue;
      controls.number.value = controls.slider.value = (joint.position * DEG).toFixed(1);
    }
  });
  return { connect };
}
