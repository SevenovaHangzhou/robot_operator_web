// Arm console page. The server checks every command; this page only proposes targets.
import { experimentSpeed, receivedSequencesUI } from "./received-sequences.mjs";
import { collisionNotice, unchanged, watchTarget } from "./target-confirm.mjs";
import { ArmViewer } from "./viewer.js";
import { CompletionSound } from "./completion-sound.mjs";
import { controlHoldersText } from "../control-holders.js";
import { VacuumControls } from "./vacuum-controls.mjs";
import { BatteryKeys } from "./battery-keys.mjs";
import { VacuumPressure } from "./vacuum-pressure.mjs";
import { VacuumSpeedControls } from "./vacuum-speed-controls.mjs";
import { headControls } from "../head/app.js";
import {canSwitch} from '../jog/reach-state.mjs';
import {ControllerMode} from './controller-mode.mjs';
import {operationHistory} from '../operation-history.mjs';
import {SequenceLibrary} from '/arm/sequence-library.mjs';
import {withReceivedBatches} from './received-batches.mjs';

const ArmSequenceLibrary = withReceivedBatches(SequenceLibrary);
import {waitingRequest, takeRequest, disconnectRequests, waitingText} from '../pending-request.mjs';

const $ = (id) => document.getElementById(id);
operationHistory(document.getElementById('joint-side'));
const DEG = 180 / Math.PI;
const unitFor = (joint) => joint.kind === "prismatic"
  ? { scale: 1000, unit: "mm", step: "1", changed: 0.5 }
  : { scale: DEG, unit: "°", step: "0.1", changed: 0.05 };

const state = {
  info: null,
  status: null,
  gear: null,
  target: {}, // SI: rad for revolute joints, m for prismatic joints
  edited: false, // true once the operator moved a slider since the last sync
  pending: null, // reviewed joint target and gear
  poses: [],
  experimentPackage: null,
  sequence: [], // {name, gear, dwell_s}, in execution order (repeats allowed)
};
let viewer = null;
let socket = null;
let reconnectTimer = null;
let infoRequest = 0;
let nextRequest = 1;
const advisory = new Map(); // Read-only hints must not disable Send or dismiss a confirmation.
const pending = new Map(); // request id -> {resolve, reject}
let loadedModelKey = null;
let received = null;
let sequenceLibrary = null;
let loadedViewModelKey = null;
let cartesianState = null;
function controlMode(mode) {
  if (!canSwitch({...state.status, pending: pending.size > 0}, cartesianState)) {
    toast('请先停止运动、退出接管并释放当前控制权，再切换控制方式', true); return false;
  }
  if (!viewer?.measured) { toast('请等待整机模型加载完成', true); return false; }
  const enabled = mode === 'cartesian';
  document.body.dataset.controlMode = mode;
  $('joint-side').hidden = enabled; $('cartesian-controls').hidden = !enabled;
  $('mode-joints').setAttribute('aria-pressed', String(!enabled));
  $('mode-cartesian').setAttribute('aria-pressed', String(enabled));
  for (const [id, active] of [['arm-link', !enabled], ['jog-link', enabled]]) {
    const link = $(id);
    link.classList.toggle('on', active);
    if (active) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  viewer.setCartesianMode(enabled);
  if (enabled && !$('cartesian-controls').getAttribute('src')) $('cartesian-controls').src = '/arm/cartesian';
  history.replaceState(null, '', enabled ? '#cartesian' : '#joints');
  return true;
}
// The same-origin child contains controls only. The parent retains the canvas,
// parsed robot, camera and GPU geometry across all mode switches.
window.armCartesianHost = {
  load: async info => {
    if (!viewer?.measured || !info.shared_view_compatible || info.view_model_key !== loadedViewModelKey) {
      throw new Error('共享显示模型与当前运动学不一致，请检查 18110 模型配置');
    }
  },
  update: value => { if (document.body.dataset.controlMode === 'cartesian') viewer?.updateCartesian(value); },
  report: value => { cartesianState = value; },
  fit: selected => viewer?.frame(selected && cartesianState?.joint_names?.length
    ? viewer.measured.joints[cartesianState.joint_names[0]] : viewer.measured),
  focusTCP: () => viewer?.tcp.focus(viewer.camera, viewer.controls),
  clear: () => viewer?.tcp.clear(),
  setReach: value => viewer?.tcp.setReach(value),
  invalidate: () => { viewer?.tcp.setEnabled(false); viewer?.tcp.setReach(null); },
  activate: () => viewer?.tcp.setEnabled(document.body.dataset.controlMode === 'cartesian'),
  active: () => document.body.dataset.controlMode === 'cartesian',
  switchToJoints: () => controlMode('joints'),
};
$('mode-joints').addEventListener('click', () => controlMode('joints'));
$('mode-cartesian').addEventListener('click', () => controlMode('cartesian'));
$('arm-link').addEventListener('click', event => {
  if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
  event.preventDefault(); controlMode('joints');
});
$('jog-link').addEventListener('click', event => {
  if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
  event.preventDefault(); controlMode('cartesian');
});
const completionAudio = new Audio('/static/arm/action-complete.mp3');
completionAudio.preload = 'auto';
const completionSound = new CompletionSound(completionAudio, (message) => toast(message, true));
const vacuumSpeed = new VacuumSpeedControls($("vacuum-panel"), body => post("/api/vacuum_speed", body));
const vacuumControls = new VacuumControls($("vacuum-panel"), body => post("/api/vacuum", body), vacuumSpeed);
const vacuumPressure = new VacuumPressure($("vacuum-pressure"));
const batteryKeys = new BatteryKeys($("battery-key-panel"), (body) => post("/api/battery_key", body));
const head = headControls(
  $("head-controls"),
  () => { $("login").hidden = false; },
  (positions) => viewer?.setMeasured(positions),
);
const controllerMode = new ControllerMode($('controller-mode'), body => post('/api/set_control_mode', body));
document.addEventListener('click', () => completionSound.unlock(), { capture: true });
document.addEventListener('keydown', () => completionSound.unlock(), { capture: true });

// Commands go over the page WebSocket as {type, id, ...}; the server answers {type: "result", id}.
function post(path, body = {}, background = false) {
  return new Promise((resolve, reject) => {
    if (!socket || socket.readyState !== WebSocket.OPEN) {
      reject(new Error("网页未连接"));
      return;
    }
    const id = nextRequest++;
    if (background) waitingRequest(advisory, id, resolve, reject, undefined, 8000);
    else waitingRequest(pending, id, resolve, reject, updateButtons);
    socket.send(JSON.stringify({ type: path.replace("/api/", ""), id, ...body }));
  });
}

function settle(result) {
  const request = takeRequest(pending, result.id) || takeRequest(advisory, result.id);
  if (!request) return;
  updateButtons();
  if (result.ok) request.resolve(result);
  else request.reject(new Error(result.message || result.error || "操作失败"));
}

async function login(token) {
  const response = await fetch("/api/login", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ token }),
  });
  const document = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(document.message || `HTTP ${response.status}`);
}

function toast(message, bad = false) {
  const element = $("toast");
  element.textContent = message;
  element.className = bad ? "toast bad" : "toast";
  element.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { element.hidden = true; }, bad ? 6000 : 2500);
}

async function guarded(action) {
  try {
    return await action();
  } catch (error) {
    toast(error.message, true);
    return null;
  }
}

// ------------------------------------------------------------------ login
$("login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.currentTarget.querySelector('button');
  if (button.disabled) return;
  button.disabled = true;
  infoRequest++; // Ignore an unauthorized GET sent before this login.
  $("login-error").textContent = "";
  try {
    await login($("token").value.trim());
    $("token").value = "";
    $("login").hidden = true;
    clearTimeout(reconnectTimer);
    const previous = socket;
    socket = null;
    if (previous && previous.readyState < WebSocket.CLOSING) previous.close();
    disconnected();
    head.connect({replace: true});
    await start();
  } catch (error) {
    $("login").hidden = false;
    $("login-error").textContent = error.message;
  } finally {
    button.disabled = false;
  }
});

function disconnected() {
  checkTarget(null);
  disconnectRequests(advisory);
  disconnectRequests(pending);
  state.pending = null;
  if ($("confirm").open) $("confirm").close("cancel");
  state.status = null;
  controllerMode.update(null);
  completionSound.reset();
  vacuumControls.setAccess(null);
  batteryKeys.setAccess(null);
  vacuumPressure.disconnect();
  setChip("conn-chip", "连接中断", "bad");
  $("enable-chip").textContent = "未连接";
  document.body.dataset.state = "down";
  updateButtons();
}

function openSocket() {
  if (socket && socket.readyState < WebSocket.CLOSING) return;
  clearTimeout(reconnectTimer);
  const current = socket = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/arm`);
  current.onmessage = (event) => {
    if (current !== socket) return;
    const data = JSON.parse(event.data);
    if (data.type === "status") {
      $("login").hidden = true;
      onStatus(data);
    } else if (data.type === "result") settle(data);
  };
  current.onclose = (event) => {
    if (current !== socket) return;
    disconnected();
    // 4401: no valid session cookie; the login form exchanges the token for one.
    if (event.code === 4401) $("login").hidden = false;
    else reconnectTimer = setTimeout(openSocket, 1000);
  };
}

async function start() {
  if (location.hash === "#head-controls") $("head-controls").open = true;
  head.connect();
  vacuumControls.start();
  batteryKeys.start();
  viewer = viewer || new ArmViewer($("viewer"));
  openSocket();
  await loadInfo();
  if (location.hash === '#cartesian') controlMode('cartesian');
}

async function loadInfo() {
  const request = ++infoRequest;
  let response;
  try { response = await fetch("/api/arm/info"); }
  catch {
    if (request === infoRequest) {
      $("model-msg").hidden = false;
      $("model-msg").textContent = '模型信息连接中断，正在重新连接';
      setTimeout(loadInfo, 2000);
    }
    return false;
  }
  if (request !== infoRequest) return false;
  if (response.status === 401) { $("login").hidden = false; return false; }
  const info = await response.json();
  if (request !== infoRequest) return false;
  if (response.ok) {
    $("login").hidden = true;
    head.connect();
    openSocket(); // Authentication and live status do not wait for mesh loading.
  }
  if (!response.ok || !info.urdf) {
    $("model-msg").hidden = false;
    $("model-msg").textContent = info.message || '等待控制模型与关节配置';
    setTimeout(loadInfo, 2000);
    return true;
  }
  state.info = info;
  state.gear = state.gear || info.gears[0].name;
  buildGears();
  buildJoints();
  renderPoses(info.poses);
  renderSequence();
  sequenceLibrary.configure(info.pose_identity, info.received_batches);
  if (info.received_batches) void received.refresh();
  const modelKey = info.urdf + JSON.stringify(info.arm_links || []);
  if (modelKey !== loadedModelKey) {
    loadedViewModelKey = null;
    $("model-msg").textContent = "正在加载整车模型…";
    $("model-msg").hidden = false;
    try { await viewer.load(info.urdf, info.arm_links || [], (loaded, total) => {
      $("model-msg").textContent = `整机网格 ${loaded} / ${total}`;
    }); }
    catch (error) {
      $("model-msg").textContent = "三维模型加载失败，关节数值仍可使用";
      console.error("Robot display failed", error);
      return true;
    }
    loadedModelKey = modelKey;
    loadedViewModelKey = info.view_model_key;
    renderTargets();
  }
  $("model-msg").textContent = "模型已加载，等待关节数据";
  $("model-msg").hidden = info.joints.length > 0;
  if (!info.joints.length) setTimeout(loadInfo, 2000);
  return true;
}

// ------------------------------------------------------------------ controls
function buildGears() {
  const gears = state.info.gears;
  const container = $("gears");
  if (gears.length > 4) {
    const select = document.createElement("select");
    select.id = "gear-select";
    select.setAttribute("aria-label", "运动速度");
    select.replaceChildren(...[...gears].sort((a, b) => a.velocity_deg_s - b.velocity_deg_s).map((gear) => {
      const option = document.createElement("option");
      option.value = gear.name;
      option.textContent = gear.label;
      return option;
    }));
    select.addEventListener("change", () => { state.gear = select.value; markGear(); });
    container.replaceChildren(select);
  } else if (gears.length === 2) {
    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.id = "gear-switch";
    toggle.className = "gear-switch";
    toggle.setAttribute("role", "switch");
    toggle.innerHTML = '<span class="knob"></span>';
    toggle.addEventListener("click", () => {
      state.gear = state.gear === gears[0].name ? gears[1].name : gears[0].name;
      markGear();
    });
    const label = document.createElement("span");
    label.id = "gear-label";
    label.className = "gear-label";
    container.replaceChildren(toggle, label);
  } else {
    const nav = document.createElement("nav");
    nav.className = "seg";
    nav.append(...gears.map((gear) => {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = gear.label;
      button.dataset.gear = gear.name;
      button.addEventListener("click", () => { state.gear = gear.name; markGear(); });
      return button;
    }));
    container.replaceChildren(nav);
  }
  markGear();
}

function markGear() {
  const gears = state.info.gears;
  const gear = gears.find((item) => item.name === state.gear) || gears[0];
  const select = $("gear-select");
  if (select) select.value = gear.name;
  const toggle = $("gear-switch");
  if (toggle) {
    const second = gear.name === gears[1].name;
    toggle.setAttribute("aria-checked", String(second));
    toggle.classList.toggle("on", second);
    toggle.title = `${gears[0].label} / ${gears[1].label}`;
    $("gear-label").textContent = gear.label;
    $("gear-label").classList.toggle("sport", second);
    return;
  }
  for (const button of $("gears").querySelectorAll("button")) {
    button.classList.toggle("active", button.dataset.gear === state.gear);
  }
}

function buildJoints() {
  const container = $("joints");
  container.replaceChildren(...state.info.joints.map((joint) => {
    const units = unitFor(joint);
    const row = document.createElement("div");
    row.className = "joint";
    row.dataset.joint = joint.name;
    const label = document.createElement("label");
    label.textContent = joint.name.replace(/^left_joint/, "J");
    label.title = joint.name;
    label.id = `label-${joint.name}`;
    label.textContent += ` (${units.unit})`;
    const range = document.createElement("input");
    range.type = "range";
    range.min = (joint.lower * units.scale).toFixed(1);
    range.max = (joint.upper * units.scale).toFixed(1);
    range.step = units.step;
    range.setAttribute("aria-labelledby", label.id);
    const number = document.createElement("input");
    number.type = "number";
    number.step = units.step;
    number.id = `target-${joint.name}`;
    label.htmlFor = number.id;
    number.min = range.min;
    number.max = range.max;
    const meta = document.createElement("div");
    meta.className = "meta";
    meta.innerHTML = `<span class="measured">实测 --</span><span>${range.min} ${units.unit} ~ ${range.max} ${units.unit}</span>`;
    const set = (displayValue) => {
      const clamped = Math.min(Math.max(displayValue, joint.lower * units.scale), joint.upper * units.scale);
      state.target[joint.name] = clamped / units.scale;
      state.edited = true;
      renderTargets();
    };
    range.addEventListener("input", () => set(Number(range.value)));
    number.addEventListener("change", () => {
      if (number.value.trim() && Number.isFinite(number.valueAsNumber)) set(number.valueAsNumber);
    });
    row.append(label, range, number, meta);
    return row;
  }));
}

function measured() {
  return state.status ? state.status.positions : {};
}

function syncTargets() {
  const positions = measured();
  for (const joint of state.info.joints) {
    const value = positions[joint.name];
    if (Number.isFinite(value)) {
      state.target[joint.name] = Math.min(Math.max(value, joint.lower), joint.upper);
    }
  }
  state.edited = false;
  renderTargets();
}

function targetComplete() {
  return state.info.joints.every((joint) => Number.isFinite(state.target[joint.name]));
}

const checkTarget = watchTarget(
  request => post("/api/preview", { ...request, check_collision: true }, true),
  (text, level) => {
    const alert = $("target-distance");
    alert.textContent = text;
    alert.dataset.level = level;
    alert.hidden = !text;
  },
);

function renderTargets() {
  const positions = measured();
  const moving = state.status && state.status.moving;
  for (const row of $("joints").children) {
    const name = row.dataset.joint;
    const units = unitFor(state.info.joints.find((joint) => joint.name === name));
    const [, range, number] = row.children;
    const value = (moving ? moving.target[name] : state.target[name]) * units.scale;
    if (Number.isFinite(value)) {
      if (document.activeElement !== number) number.value = value.toFixed(1);
      range.value = value.toFixed(1);
    }
    const current = positions[name] * units.scale;
    row.querySelector(".measured").textContent =
      Number.isFinite(current) ? `实测 ${current.toFixed(2)} ${units.unit}` : "实测 --";
    row.classList.toggle("changed", Math.abs(value - current) > units.changed);
  }
  const ghostTarget = moving ? moving.target : state.target;
  const differs = state.info.joints.some(
    (joint) => Math.abs((ghostTarget[joint.name] - positions[joint.name]) * unitFor(joint).scale) > unitFor(joint).changed);
  if (viewer) viewer.setGhost(ghostTarget, Boolean(moving) || differs);
  const editing = state.edited && targetComplete() && state.status?.feedback_fresh &&
    !moving && !state.status.sequence && document.body.dataset.controlMode !== "cartesian";
  checkTarget(editing ? {target: state.target, gear: state.gear} : null);
}

$("sync-btn").addEventListener("click", syncTargets);

// ------------------------------------------------------------------ motion
function currentTarget(request) {
  return !$("send-btn").disabled && !state.status?.sequence && unchanged(request, state);
}

async function openConfirm() {
  if (!targetComplete() || state.pending) return;
  const request = { target: { ...state.target }, gear: state.gear };
  const preview = await guarded(() => post("/api/preview", { ...request, check_collision: true }));
  if (!preview) return;
  if (!currentTarget(request)) return toast("目标或控制状态已变化，请重新预览", true);
  const notice = collisionNotice(preview.collision);
  if (!notice || !preview.target_review_id) return toast("未收到有效的目标碰撞检查结果，未发送", true);
  const gear = state.info.gears.find((item) => item.name === request.gear);
  state.pending = { ...request, target_review_id: preview.target_review_id };
  $("confirm").returnValue = "cancel";
  $("confirm-title").textContent = notice.warning ? "请核对目标姿态" : "发送到目标";
  $("confirm-collision").textContent = notice.text;
  $("confirm-collision").classList.toggle("warning", notice.warning);
  $("confirm-ok").textContent = notice.warning ? "确认继续运行" : "确认执行";
  $("confirm-ok").className = notice.warning ? "danger" : "primary";
  $("confirm-body").textContent =
    `${gear.label}档 · 预计 ${preview.duration_s.toFixed(1)} s · 最大关节变化 ` +
    `${preview.max_delta_deg.toFixed(1)}°` +
    (state.info.joints.some((joint) => joint.kind === "prismatic")
      ? ` / ${preview.max_delta_mm.toFixed(1)} mm` : "") +
    "（S 型曲线，各轴同时到达）";
  const positions = measured();
  const rows = state.info.joints.map((joint) => {
    const units = unitFor(joint);
    const from = positions[joint.name] * units.scale;
    const to = request.target[joint.name] * units.scale;
    return `<tr><td>${joint.name}</td><td>${from.toFixed(1)} ${units.unit}</td><td>→</td>` +
      `<td>${to.toFixed(1)} ${units.unit}</td><td>${(to - from >= 0 ? "+" : "") + (to - from).toFixed(1)} ${units.unit}</td></tr>`;
  });
  $("confirm-table").innerHTML = rows.join("");
  $("confirm").showModal();
}

$("confirm").addEventListener("close", async () => {
  const pending = state.pending;
  state.pending = null;
  if ($("confirm").returnValue !== "ok" || !pending) return;
  if (!currentTarget(pending)) return toast("目标或控制状态已变化，请重新预览", true);
  await guarded(() => post("/api/execute", pending));
});

$("send-btn").addEventListener("click", openConfirm);
$("stop-btn").addEventListener("click", () => guarded(() => post("/api/stop")));

// ------------------------------------------------------------------ poses
$("pose-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const name = $("pose-name").value.trim();
  try {
    await post("/api/save_pose", { name });
  } catch (error) {
    if (!error.message.includes("已存在") || !confirm(`覆盖已有位姿「${name}」？`)) {
      if (!error.message.includes("已存在")) toast(error.message, true);
      return;
    }
    if (!(await guarded(() => post("/api/save_pose", { name, overwrite: true })))) return;
  }
  $("pose-name").value = "";
  toast(`已保存位姿「${name}」`);
});

function renderPoses(poses) {
  if (JSON.stringify(poses) === JSON.stringify(state.poses)) return;
  state.poses = poses;
  if (sequenceLibrary?.key) void sequenceLibrary.refreshReceivedSequences?.();
  drawPoseRows(poses);
  // Keep invalid references visible so the operator can repair a draft.
  if (state.info) renderSequence();
  updateButtons();
}

function drawPoseRows(poses) {
  $("poses").replaceChildren(...poses.filter(p => !sequenceLibrary?.isReceivedPose?.(p)).map((pose) => {
    const item = document.createElement("li");
    const label = document.createElement("span");
    label.textContent = pose.name;
    const saved = document.createElement("small");
    saved.textContent = (pose.saved_at || "").slice(5, 16).replace("T", " ");
    const go = document.createElement("button");
    go.type = "button";
    go.className = "small primary motion";
    go.textContent = "到达";
    go.dataset.incompatible = String(pose.compatible === false);
    go.title = pose.compatible === false ? '请先核对该位姿与当前机器/模型的兼容性' : '';
    go.addEventListener("click", async () => {
      // Saved poses go straight to execution; the server keeps every motion check.
      Object.assign(state.target, pose.joints);
      state.edited = true;
      renderTargets();
      await guarded(() => post("/api/goto_pose", { name: pose.name, gear: state.gear }));
    });
    const add = document.createElement("button");
    add.type = "button";
    add.className = "small add";
    add.textContent = "+ 序列";
    add.dataset.incompatible = String(pose.compatible === false);
    add.addEventListener("click", () => {
      if (state.experimentPackage) return toast("请先清空已载入动作包，再编辑普通序列", true);
      const dwell = defaultDwell();
      if (dwell === null) return;
      if (state.sequence.length >= 50) return toast("序列最多 50 个位姿", true);
      state.sequence.push({ name: pose.name, gear: state.gear, dwell_s: dwell });
      renderSequence();
    });
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "small";
    remove.textContent = "删除";
    remove.addEventListener("click", () => {
      if (confirm(`删除位姿「${pose.name}」？`)) {
        guarded(() => post("/api/delete_pose", { name: pose.name }));
      }
    });
    item.append(label, saved, go, add, remove);
    if (pose.compatible === false) {
      const review = document.createElement('button'); review.type = 'button'; review.className = 'small'; review.textContent = '核对模型';
      review.addEventListener('click', async () => {
        Object.assign(state.target, pose.joints); state.edited = true; renderTargets();
        const values = state.info.joints.map(joint => {
          const unit = unitFor(joint); return `${joint.name}: ${(pose.joints[joint.name] * unit.scale).toFixed(2)} ${unit.unit}`;
        }).join('\n');
        if (confirm(`确认位姿「${pose.name}」适用于当前机器、模型和标定？\n${values}\n确认只更新兼容性记录，不会运动。`)) {
          await guarded(() => post('/api/review_pose', {name: pose.name}));
        }
      });
      item.append(review);
    }
    return item;
  }));
}

function renderSequence() {
  const running = state.status && state.status.sequence;
  const steps = running ? running.steps : state.sequence;
  $("sequence").replaceChildren(...steps.map((step, index) => {
    const item = document.createElement("li");
    const label = document.createElement("span");
    const pose = state.poses.find(pose => pose.name === step.name);
    label.textContent = step.name + (!state.experimentPackage && (!pose || pose.compatible === false) ? ' · 位姿待核对' : '');
    label.className = "sequence-name";
    const speed = document.createElement("select");
    speed.setAttribute("aria-label", `第 ${index + 1} 段速度`);
    const scoped = experimentSpeed(step, running, state.experimentPackage);
    const choices = scoped ? [scoped] : [...state.info.gears].sort((a, b) => a.velocity_deg_s - b.velocity_deg_s);
    speed.replaceChildren(...choices.map((gear) => {
      const option = document.createElement("option");
      option.value = gear.name;
      option.textContent = gear.label;
      return option;
    }));
    speed.value = step.gear;
    speed.disabled = Boolean(running || state.experimentPackage);
    speed.addEventListener("change", () => {
      step.gear = speed.value; sequenceLibrary.persist();
      $('sequence-preview-result').textContent = '草稿已更改，请重新预览。';
    });
    const dwellLabel = document.createElement("label");
    dwellLabel.textContent = "停留 ";
    const dwell = document.createElement("input");
    dwell.type = "number";
    dwell.min = "0";
    dwell.step = "0.1";
    dwell.value = String(step.dwell_s);
    dwell.setAttribute("aria-label", `第 ${index + 1} 段停留秒数`);
    dwell.disabled = Boolean(running || state.experimentPackage);
    dwell.addEventListener('input', () => {
      const value = Number(dwell.value);
      if (dwell.value.trim() && Number.isFinite(value) && value >= 0) {
        step.dwell_s = value; sequenceLibrary.persist();
        $('sequence-preview-result').textContent = '草稿已更改，请重新预览。';
      }
    });
    dwell.addEventListener("change", () => {
      const value = Number(dwell.value);
      if (dwell.value.trim() && Number.isFinite(value) && value >= 0) { step.dwell_s = value; sequenceLibrary.persist(); }
      else { dwell.value = String(step.dwell_s); toast("停留时间必须为非负有限秒数", true); }
    });
    dwellLabel.append(dwell, " 秒");
    item.append(label, speed, dwellLabel);
    if (running) {
      item.classList.toggle("done", index < running.index);
      item.classList.toggle("current", index === running.index);
    } else if (!state.experimentPackage) {
      const remove = document.createElement("button");
      remove.type = "button";
      remove.className = "small remove";
      remove.textContent = "×";
      remove.title = "移出序列";
      remove.addEventListener("click", () => {
        state.sequence.splice(index, 1);
        renderSequence();
      });
      item.append(remove);
      for (const [title, direction] of [['上移', -1], ['下移', 1], ['复制', 0]]) {
        const action = document.createElement('button'); action.type = 'button'; action.className = 'small'; action.textContent = title;
        action.disabled = direction === -1 && index === 0 || direction === 1 && index === steps.length - 1 || direction === 0 && steps.length >= 50;
        action.addEventListener('click', () => {
          if (direction) [state.sequence[index], state.sequence[index + direction]] = [state.sequence[index + direction], state.sequence[index]];
          else state.sequence.splice(index + 1, 0, {...step});
          renderSequence();
        });
        item.append(action);
      }
    }
    return item;
  }));
  $("sequence-empty").hidden = steps.length > 0;
  $("sequence-count").textContent = running
    ? `${running.dwelling ? `停留中 ${running.dwell_remaining_s.toFixed(1)}s` : "执行中"} ${Math.min(running.index + 1, running.total)} / ${running.total}`
    : steps.length ? `${steps.length} 个位姿` : "";
  updateButtons();
  if (!running && !state.experimentPackage) sequenceLibrary?.persist();
}

async function previewSequence(steps = state.sequence, batch = null) {
  const result = await post('/api/preview_sequence', {steps, received_id: batch?.id});
  if (batch && sequenceLibrary.receivedDraft() !== batch) throw Error('已切换接收批次，请重新预览。');
  $('sequence-preview-result').textContent = result.steps.map((step, index) => step.valid
    ? `${index + 1}. ${batch?.labels.get(step.name) || step.name}：运动约 ${step.motion_s.toFixed(1)} s，停留 ${step.dwell_s.toFixed(1)} s`
    : `${index + 1}. ${batch?.labels.get(step.name) || step.name}：${step.message}`).join('\n') +
    (result.valid ? `\n合计约 ${result.total_s.toFixed(1)} s（以执行结果为准）` : '\n请修正上述步骤后再执行');
  return result;
}
$('sequence-preview').addEventListener('click', () => guarded(previewSequence));

$("sequence-run").addEventListener("click", async () => {
  if (!state.sequence.length && !sequenceLibrary?.receivedActive?.()) return;
  if (state.experimentPackage) {
    if (!confirm(`播放收到的序列「${state.experimentPackage.preset_id}」？\n请核对现场、载荷、起点和周边空间；点击后机械臂将运动。`)) return;
    await guarded(async () => {
      const command = received.model.command();
      const result = await post("/api/run_experiment_package", command);
      toast(result.reused ? "此包已有执行记录，未重复播放" : "已提交机器人本地执行");
      await received.refresh();
    });
  } else await guarded(async () => {
    const batch = sequenceLibrary.receivedDraft();
    const steps = batch?.steps || state.sequence;
    const snapshot = JSON.stringify(steps);
    const result = await previewSequence(steps, batch);
    if (!result.valid) return;
    if (batch !== sequenceLibrary.receivedDraft() || $("sequence-run").disabled ||
        snapshot !== JSON.stringify(batch?.steps || state.sequence))
      throw Error('批次、草稿或控制状态已变化，请重新核对。');
    if (confirm(`${batch ? batch.label + "\n" : ""}依次执行 ${steps.length} 个位姿？预计 ${result.total_s.toFixed(1)} 秒（含停留）。\n请核对整段预览和现场空间。`)) {
      return post('/api/run_sequence', {steps, received_id: batch?.id, preview_id: result.preview_id});
    }
  });
});
function defaultDwell() {
  const input = $("sequence-dwell");
  const value = Number(input.value);
  if (!input.value.trim() || !Number.isFinite(value) || value < 0) {
    toast("停留时间必须为非负有限秒数", true);
    return null;
  }
  return value;
}
$("sequence-apply").addEventListener("click", () => {
  if (state.experimentPackage) return;
  const dwell = defaultDwell();
  if (dwell === null) return;
  state.sequence = state.sequence.map((step) => ({ ...step, gear: state.gear, dwell_s: dwell }));
  renderSequence();
});
$("sequence-clear").addEventListener("click", () => {
  state.experimentPackage = null; received?.model.clear();
  state.sequence = [];
  renderSequence();
});

// ------------------------------------------------------------------ lease / enable
$("lease-btn").addEventListener("click", () => {
  const mine = state.status && state.status.lease === "you";
  guarded(() => post(mine ? "/api/release" : "/api/acquire"));
});

$("enable-btn").addEventListener("click", async () => {
  const scope = state.status?.scope || '运行栈未声明';
  const joints = state.info?.joints.map(joint => joint.name).join('、') || '等待模型';
  if (!confirm(`确认使能运行栈作用域「${scope}」？\n当前页面控制轴：${joints}\n统一使能服务的影响范围由运行栈配置决定。`)) return;
  const result = await guarded(() => post("/api/enable", { enabled: true }));
  if (result) toast("使能完成");
});
$("disable-btn").addEventListener("click", async () => {
  const result = await guarded(() => post("/api/enable", { enabled: false }));
  if (result) toast("已失能");
});
$("reset-btn").addEventListener("click", async () => {
  if (!confirm("确认故障复位？\n只清除驱动故障并回到“禁止合闸”，不会使能，也不会运动。\n请先确认故障原因（急停、掉线、碰撞等）已经排除。")) return;
  const result = await guarded(() => post("/api/reset_fault"));
  if (result) toast("故障已复位，可以重新使能");
});

// ------------------------------------------------------------------ status
function setChip(id, text, kind = "") {
  const chip = $(id);
  chip.textContent = text;
  chip.className = `tag ${kind}`.trim();
}

function onStatus(status) {
  controllerMode.update(status, {cartesian: cartesianState});
  vacuumPressure.update(status.vacuum_pressure);
  vacuumControls.setAccess(status);
  batteryKeys.setAccess(status);
  completionSound.update(status);
  const wasMoving = Boolean(state.status && state.status.moving);
  const sequenceChanged =
    JSON.stringify((state.status && state.status.sequence) || null) !==
    JSON.stringify(status.sequence || null);
  state.status = status;
  if (sequenceChanged) renderSequence();
  if (status.poses) renderPoses(status.poses);
  // After a move (or stop) the sliders follow the measured pose again.
  if (state.info && (!state.edited || wasMoving) && !status.moving) syncTargets();
  setChip("conn-chip", status.feedback_fresh ? "反馈正常" : "反馈超时", status.feedback_fresh ? "ok" : "bad");
  const enable = status.enable;
  const enableText = { ENABLED: "已使能", IDLE: "未使能", DISCONNECTED: "使能管理未连接" }[enable.state]
    || (enable.state === "FAILED" ? `故障（${enable.stage}）` : `${enable.state} ${enable.stage}`);
  // The header pill carries the arm enable state; the note next to it the active controller.
  $("enable-chip").textContent = enable.busy ? "使能切换中…" : enableText;
  document.body.dataset.state = enable.busy ? "warn" : enable.state === "ENABLED" ? "ok"
    : enable.state === "IDLE" ? "idle" : enable.state === "FAILED" ? "fault" : "warn";
  const mode = status.control_mode;
  const modeName = mode?.current === "rolling" ? "Rolling" : "JTC";
  $("ctrl-chip").textContent = (mode?.switching ? `切换至 ${mode.target === "rolling" ? "Rolling" : "JTC"}…`
    : mode && mode.current !== "unknown" ? `${modeName} 激活`
    : `${status.controller.name || "控制器"} ${status.controller.active ? "激活" : "未激活"}`);
  $("mock-chip").hidden = status.mock !== true;
  const holderText = controlHoldersText(status.control_holders);
  if ($("control-holders").textContent !== holderText) $("control-holders").textContent = holderText;
  const lease = { you: "释放控制权", other: "他人控制中", none: "获取控制权" }[status.lease];
  $("lease-btn").textContent = lease;
  $("lease-btn").className = status.lease === "you" ? "held" : status.lease === "other" ? "other" : "";
  if (viewer) viewer.setMeasured(status.positions);
  if (state.info) renderTargets();
  renderProgress(status.moving);
  const readiness = [status.lease === 'you' ? '持有控制权' : status.lease === 'other' ? '其他终端持有控制权' : '未获取控制权',
    status.feedback_fresh ? '反馈有效' : '反馈过期', status.not_ready_reason].filter(Boolean);
  $("ready-msg").textContent = readiness.join(' · ');
  $("result-msg").textContent = status.last_result;
  updateButtons();
}

function renderProgress(moving) {
  const element = $("progress");
  element.hidden = !moving;
  if (!moving) return;
  const fraction = moving.duration_s > 0 ? Math.min(moving.elapsed_s / moving.duration_s, 1) : 1;
  element.querySelector("i").style.width = `${(fraction * 100).toFixed(1)}%`;
  const what = moving.kind === "stop" ? "正在停止" : moving.label ? `前往「${moving.label}」` : "运动中";
  element.querySelector("span").textContent =
    `${what} ${moving.elapsed_s.toFixed(1)} / ${moving.duration_s.toFixed(1)} s`;
}

function updateButtons() {
  sequenceLibrary?.update();
  const status = state.status;
  const mine = status && status.lease === "you";
  const moving = Boolean(status && (status.moving || status.control_mode?.switching));
  const busy = status && status.enable.busy;
  const ready = status && status.motion_ready && mine && !moving && !pending.size;
  $("send-btn").disabled = !ready || !state.info || Boolean(status?.sequence);
  if ($("confirm").open && $("send-btn").disabled) $("confirm").close("cancel");
  const sequencing = Boolean(status && status.sequence);
  $("stop-btn").disabled = !moving && !sequencing;
  $("sync-btn").disabled = moving;
  $("enable-btn").disabled = !mine || moving || busy || (status && status.enable.state === "ENABLED");
  $("disable-btn").disabled = !mine || moving || busy || (status && status.enable.state !== "ENABLED");
  // Only offered when enable_manager reports FAILED; enable_manager still decides.
  $("reset-btn").disabled = !mine || moving || busy || !(status && status.enable.state === "FAILED");
  $("reset-btn").hidden = !(status && status.enable.state === "FAILED");
  $("pose-form").querySelector("button").disabled = !mine || moving || !(status && status.feedback_fresh);
  for (const row of $("joints").children) {
    for (const input of row.querySelectorAll("input")) input.disabled = moving;
  }
  for (const button of $("poses").querySelectorAll("button.motion")) button.disabled = !ready || sequencing || button.dataset.incompatible === 'true';
  for (const button of $("poses").querySelectorAll("button.add")) button.disabled = sequencing || Boolean(state.experimentPackage) || button.dataset.incompatible === 'true';
  $('sequence-preview').disabled = sequenceLibrary?.receivedActive?.() || !state.info || !state.sequence.length || Boolean(state.experimentPackage) || sequencing || Boolean(pending.size);
  for (const button of $("poses").querySelectorAll("button:not(.motion):not(.add)")) button.disabled = !mine;
  $("sequence-run").disabled = !ready || sequencing || !(sequenceLibrary?.receivedActive?.() || state.sequence.length) ||
    Boolean(state.experimentPackage && (!received || received.model.reason(received.model.rows.find(r => r.package_id === state.experimentPackage.package_id))));
  $("sequence-run").textContent = state.experimentPackage ? "播放收到的序列" :
    sequenceLibrary?.receivedActive?.() ? "人工执行" : "依次执行";
  received?.update();
  sequenceLibrary?.updateReceivedAction?.();
  $("sequence-dwell").disabled = sequencing;
  $("sequence-apply").disabled = sequencing || !state.sequence.length || Boolean(state.experimentPackage);
  $("sequence-clear").disabled = sequencing || !state.sequence.length;
}
setInterval(() => { $('request-wait').textContent = waitingText(pending); }, 500);

// Saved test presets: prepare the existing editor only. Execution stays manual.
(async () => {
  const { preparePreset } = await import("./sequence-presets.mjs");
  const response = await fetch("/static/arm/sequence-presets.json", { cache: "no-store" });
  if (!response.ok) throw new Error("测试序列预设读取失败");
  const catalog = await response.json();
  const list = $("sequence");
  const row = document.createElement("div");
  row.className = "row";
  const select = document.createElement("select");
  select.id = "test-sequence-preset";
  select.setAttribute("aria-label", "测试序列预设");
  const groups = new Map();
  for (const preset of catalog.presets) {
    const groupName = preset.group || "其他预设";
    if (!groups.has(groupName)) {
      const group = document.createElement("optgroup");
      group.label = groupName;
      groups.set(groupName, group);
      select.append(group);
    }
    const option = document.createElement("option");
    option.value = preset.id;
    option.textContent = preset.label;
    option.disabled = Boolean(preset.blocked_reason);
    if (preset.blocked_reason) option.title = preset.blocked_reason;
    groups.get(groupName).append(option);
  }
  select.value = "j2-settled-three-rounds";
  const load = document.createElement("button");
  load.type = "button";
  load.id = "test-sequence-load";
  load.textContent = "载入序列（不执行）";
  load.addEventListener("click", () => {
    try {
      if (!state.info || !state.status) throw new Error("请先登录并等待操作台状态更新");
      const prepared = preparePreset(catalog, select.value, state.poses, state.status, state.info.gears);
      state.experimentPackage = null; received?.model.clear();
      state.sequence = prepared.names.map((name) => ({ name, gear: prepared.gear, dwell_s: prepared.dwell_s }));
      state.gear = prepared.gear;
      $("sequence-dwell").value = String(prepared.dwell_s);
      buildGears();
      renderSequence();
      toast(`已载入：${prepared.gear}，${prepared.names.length} 个位姿，${prepared.dwell_s ? `每点停留 ${prepared.dwell_s} 秒` : "连续执行"}；核对后再点“依次执行”`);
    } catch (error) {
      toast(error.message, true);
    }
  });
  row.append(select, load);
  const note = document.createElement("p");
  note.className = "hint";
  note.textContent = "载入会自动设置档位和停留时间，不会立即运动。T4整组：13个位姿、三轮，每点停留8秒，最终返回零位；请选择“T4：整组三轮自动执行”。原T4分步选项仍为每点2秒。";
  list.parentNode.insertBefore(row, list);
  list.parentNode.insertBefore(note, list);
})().catch((error) => toast(`测试序列入口不可用：${error.message}`, true));

received = receivedSequencesUI({
  state, render: () => state.info && renderSequence(), toast,
  onPreviews: rows => sequenceLibrary?.showPreviewReceipts?.(rows),
  batchLoaded: () => sequenceLibrary?.receivedActive?.(),
});
sequenceLibrary = new ArmSequenceLibrary($('sequence').parentNode, {
  getSteps: () => state.sequence,
  load: steps => { state.sequence = steps; renderSequence(); toast('已载入序列草稿，尚未执行'); },
  locked: () => Boolean(state.status?.sequence || state.experimentPackage), toast,
});
sequenceLibrary.reviewStatus = () => state.status;
sequenceLibrary.refreshPoseRows = () => { drawPoseRows(state.poses); updateButtons(); };
sequenceLibrary.refreshControls = updateButtons;
sequenceLibrary.reviewReceived = (package_id, sequence_id, review_id) =>
  post('/api/review_received_poses', {package_id, sequence_id, review_id});
sequenceLibrary.runReceivedBundle = async (batches) => {
  if (!Array.isArray(batches) || !batches.length) throw new Error('整组动作包为空');
  const waitIdle = async (waitForStart = false) => {
    const deadline = Date.now() + 24 * 60 * 60 * 1000;
    if (waitForStart) {
      while (!state.status?.sequence) {
        if (Date.now() > deadline) throw new Error('等待整组执行开始超时');
        await new Promise(resolve => setTimeout(resolve, 100));
      }
    }
    while (state.status?.sequence) {
      if (Date.now() > deadline) throw new Error('等待整组执行状态超时');
      await new Promise(resolve => setTimeout(resolve, 250));
    }
    const last = state.status?.last_result || '';
    if (/序列中止|序列已取消|失败|停止失败|运动未完成/.test(last)) throw new Error(last);
  };
  for (const batch of batches) {
    if (state.status?.sequence) await waitIdle();
    const steps = batch.steps;
    const preview = await post('/api/preview_sequence', {steps, received_id: batch.id});
    if (!preview.valid) throw new Error(`批次「${batch.label}」预览未通过`);
    await post('/api/run_sequence', {steps, received_id: batch.id, preview_id: preview.preview_id});
    await waitIdle(true);
  }
};

// An existing session (e.g. from the chassis page) connects directly; otherwise 4401 shows login.
start();
