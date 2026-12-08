import {absoluteRequest, numbers, PoseFeedback} from './pose.mjs';
import {renderDiagnostics} from './diagnostics.mjs';
import {JogInput, MotionFeedback, KEY_DIRECTIONS, isRotation, motionCommand} from './input.mjs';
import {AuthoritySocket} from './gateway.mjs';
import {ReachControls} from './reach-controls.mjs';
const $ = id => document.getElementById(id);
const embedded = location.pathname === '/arm/cartesian' && window.parent !== window &&
  window.parent.location.origin === location.origin;
const host = embedded ? window.parent.armCartesianHost : null;
if (embedded && !host) throw new Error('共享模型宿主未就绪，请从机械臂页面打开末端控制');
if (embedded) document.body.classList.add('embedded');
const client = crypto.randomUUID?.() || Array.from(crypto.getRandomValues(new Uint8Array(16)),
  value => value.toString(16).padStart(2, '0')).join('');
let state = null, epoch = '', sequence = 0, heartbeatSequence = 0, connected = false, pollBusy = false;
let heartbeatBusy = false, stopping = false, localBusy = false, lastState = 0;
let armGeneration = 0, notice = '';
const pointerCodes = new Map();
let modelView = null, modelTask = null, modelReady = false, modelError = '', modelRetryAt = 0;
let switchBusy = false;
const motionFeedback = new MotionFeedback();
const poseFeedback = new PoseFeedback();
let poseDraftArm = null;
let feedbackRevision = 0;
let holdId = 0;
let authorityPending = 0;
function reportHost() {
  host?.report({...state, pending: authorityPending > 0, armed: Boolean(epoch) || state?.armed,
    busy: localBusy || distanceBusy || state?.busy});
}
const rangeCard = document.createElement('section'); rangeCard.className = 'card reach-card';
document.querySelector('.control-column').insertBefore(rangeCard, document.querySelector('.control-column > .controls'));
const reachControls = new ReachControls(rangeCard, () => modelView,
  () => modelReady && !document.hidden && (!embedded || host.active()),
  () => localBusy || distanceBusy || input.held.size > 0);
const inputEvents = [];
function traceInput(type, event = {}) {
  inputEvents.push({type, code: event.code || '', repeat: Boolean(event.repeat),
    trusted: Boolean(event.isTrusted), at_ms: Math.round(performance.now()),
    focused: document.hasFocus(), hidden: document.hidden});
  if (inputEvents.length > 24) inputEvents.shift();
}
let authoritySocket = null;
const transportReady = fetch('/api/jog/config', {cache: 'no-store'})
  .then(response => response.ok ? response.json() : {})
  .then(config => {
    if (config.readonly_login && !config.preview_token) {
      $('login-note').textContent = '使用工控机操作台的访问令牌登录；当前为真机只读观测。';
    }
    if (config.authority_gateway) {
      $('primary-console').href = '/arm';
      $('login-note').textContent = config.keyboard_configured
        ? '与机械臂操作页共用登录、实时配置和机械臂互斥锁。'
        : '使用主操作台的访问令牌登录，两页共用双臂控制权。末端运动尚未开放。';
      if (config.follow_primary) $('login-note').textContent = '使用主操作台的访问令牌登录；配置与统一操作台同步，两页共用机械臂互斥锁。';
      authoritySocket = new AuthoritySocket(client, error => {
        connected = false; epoch = ''; armGeneration++;
        input.cancel(error.message); pointerCodes.clear();
        if (state) state = {...state, lease: 'none', armed: false, epoch: '', authority_available: false,
          feedback_fresh: false};
        modelView?.invalidate?.();
        if (error.loginRequired && !$('login').open) $('login').showModal();
        message(error.message); render();
      });
    }
  }).catch(() => {});
const armLabel = side => ({left: '左臂', right: '右臂', single: '当前臂'})[side] || side;
async function request(path, body, {timeout = 5000, keepalive = false, recoverSession = true} = {}) {
  if (authoritySocket && path.startsWith('/api/jog/') && body !== undefined) {
    return authoritySocket.command(path.split('/').pop(), body);
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeout);
  try {
    const response = await fetch(path, {method: body === undefined ? 'GET' : 'POST',
      headers: body === undefined ? {} : {'Content-Type': 'application/json'},
      body: body === undefined ? undefined : JSON.stringify(body),
      credentials: 'same-origin', signal: controller.signal, keepalive, cache: 'no-store'});
    if (response.status === 401 && authoritySocket && recoverSession && path !== '/api/login') {
      // Login on another page can replace the cookie
      // while this page's authenticated socket still belongs to its predecessor.
      await response.body?.cancel();
      await authoritySocket.reconnect();
      if (body === undefined) return request(path, body, {timeout, keepalive, recoverSession: false});
      throw new Error('登录会话已更新，请重新获取控制权后操作');
    }
    const data = await response.json();
    if (!response.ok) {
      if (response.status === 401 && !$('login').open) $('login').showModal();
      throw new Error(data.message || data.error || `HTTP ${response.status}`);
    }
    return data;
  } finally { clearTimeout(timer); }
}
function message(text) { $('result').textContent = text; }
async function command(action, extra = {}, options) {
  authorityPending++; reportHost();
  try {
    if (authoritySocket && ['acquire', 'release'].includes(action)) return await authoritySocket.command(action);
    return await request(`/api/jog/${action}`, {client, epoch, seq: action === 'heartbeat' ? ++heartbeatSequence : ++sequence,
    ...(['arm', 'velocity', 'move', 'move_rpy', 'move_pose', 'halt', 'stop'].includes(action) ? {input_events: [...inputEvents]} : {}), ...extra}, options);
  } finally { authorityPending--; reportHost(); }
}
async function stop(reason = '已请求停止') {
  holdId++;
  notice = reason;
  epoch = ''; armGeneration++; localBusy = false; distanceBusy = false;
  input.armed = false; input.held.clear(); pointerCodes.clear();
  message(reason); render();
  if (stopping || !connected) return;
  stopping = true;
  try { await command('stop', {reason}, {keepalive: true, timeout: 2000}); }
  catch (error) { message(`停止请求未确认：${error.message}。接管已退出。`); }
  finally { stopping = false; }
}
async function release(reason) {
  holdId++;
  const oldEpoch = epoch, generation = ++armGeneration;
  epoch = ''; input.armed = false; input.held.clear(); pointerCodes.clear();
  message(reason); render();
  if (!oldEpoch || !connected) return;
  try {
    const result = await request('/api/jog/halt', {client, epoch: oldEpoch, seq: ++sequence,
      reason, input_events: [...inputEvents]});
    if (generation !== armGeneration || document.hidden || !document.hasFocus()) return;
    armGeneration++; epoch = result.epoch; sequence = 0; heartbeatSequence = 0;
    state = {...state, armed: true, epoch}; input.arm(); render(); await poll();
  } catch (error) { await stop(`松键停止未确认：${error.message}`); }
}
let distanceBusy = false;
const input = new JogInput({
  release,
  step: async direction => {
    if (!connected || !epoch || localBusy) return;
    const angular = isRotation(direction);
    if (angular && !state?.rotation_supported) { await stop('当前后端不支持 J7 姿态点动'); return; }
    const stepEpoch = epoch;
    const startState = state, speed = Number($(angular ? 'angular-speed' : 'speed').value), revision = ++feedbackRevision, motionId = holdId;
    const continuous = state?.input_mode === 'continuous';
    localBusy = true; input.busy = true; message(angular ? '正在启动 J7 局部旋转…' : continuous ? '正在启动连续移动…' : '正在检查直线路径…'); render();
    try {
      const plan = await command(continuous ? 'velocity' : 'step',
        motionCommand(direction, Number($('speed').value), Number($('angular-speed').value)));
      if (epoch === stepEpoch && revision === feedbackRevision) {
        poseFeedback.start = null;
        motionFeedback.begin(startState, plan.direction, plan.continuous ? null : plan.distance_mm,
          plan.continuous ? null : plan.duration_s, speed, motionId, plan.rotation_axis);
        // Keep a continuous command busy until server feedback arrives. A stale
        // pre-command idle poll must not issue a second velocity start.
        if (plan.continuous) state = {...state, busy: true};
        feedbackRevision++;
      }
    }
    catch (error) { if (epoch === stepEpoch) await stop(error.message); }
    finally { localBusy = false; }
  },
  stop,
});
const panelIds = {jog: 'jog-controls', relative: 'numeric-controls', absolute: 'absolute-controls'};
let activePanel = Object.keys(panelIds).find(key => `#${panelIds[key]}` === location.hash) || 'jog';
function showPanel(panel, {focus = false, updateHash = false} = {}) {
  if (!Object.hasOwn(panelIds, panel)) return;
  if (panel !== activePanel && (localBusy || distanceBusy || state?.busy || input.held.size)) return;
  activePanel = panel;
  for (const [key, id] of Object.entries(panelIds)) {
    $(id).hidden = key !== panel;
    $(`tab-${key}`).setAttribute('aria-selected', String(key === panel));
    $(`tab-${key}`).tabIndex = key === panel ? 0 : -1;
  }
  if (focus) $(`tab-${panel}`).focus({preventScroll: true});
  if (updateHash) history.replaceState(null, '', `#${panelIds[panel]}`);
}
for (const button of document.querySelectorAll('[role="tab"]')) {
  button.addEventListener('click', () => showPanel(button.dataset.panel, {updateHash: true}));
  button.addEventListener('keydown', event => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.code)) return;
    event.preventDefault(); event.stopPropagation();
    const keys = Object.keys(panelIds), at = keys.indexOf(activePanel);
    const next = event.code === 'Home' ? 0 : event.code === 'End' ? keys.length - 1
      : (at + (event.code === 'ArrowRight' ? 1 : -1) + keys.length) % keys.length;
    if (!$(`tab-${keys[next]}`).disabled) showPanel(keys[next], {focus: true, updateHash: true});
  });
}
window.addEventListener('hashchange', () => {
  const panel = Object.keys(panelIds).find(key => `#${panelIds[key]}` === location.hash);
  if (panel) showPanel(panel);
});
showPanel(activePanel);
function render() {
  reportHost();
  reachControls.update(state);
  const readonly = state?.readonly === true;
  const mine = state?.lease === 'you';
  const armed = Boolean(connected && epoch && state?.armed && state.epoch === epoch);
  input.busy = localBusy || Boolean(state?.busy);
  const finiteBusy = Boolean(state?.distance_move) || distanceBusy;
  document.querySelectorAll('[role="tab"]').forEach(button => {
    button.disabled = button.dataset.panel !== activePanel && Boolean(localBusy || finiteBusy || state?.busy || input.held.size);
  });
  $('lease').textContent = mine ? '释放控制权' : state?.lease === 'other' ? '其他页面控制中' : '获取控制权';
  $('lease').disabled = !connected || state?.lease === 'other' || (!mine && (
    state?.mode === 'unavailable' || switchBusy || Boolean(state?.motion_disabled_reason)
    || state?.authority_available === false || readonly && !state?.authority_available));
  if (readonly && !state?.authority_gateway) $('lease').textContent = '只读观测';
  $('arm').disabled = !connected || !mine || !(state?.can_arm || state?.can_check_execution)
    || (!modelReady && !state?.can_check_execution) || state?.busy || Boolean(epoch);
  $('arm').textContent = epoch ? '键盘已接管' : '开启键盘接管';
  const sides = state?.arms || [];
  $('arm-layout').textContent = ({dual: '双臂 · 14 轴', left: '仅左臂 · 7 轴', right: '仅右臂 · 7 轴'})[state?.arm_layout] || (sides.length === 2 ? '双臂' : sides.length === 1 ? `仅${armLabel(sides[0])}` : '等待控制配置');
  if (state?.held_joint_names?.length) $('arm-layout').textContent += ` · 辅助轴保持：${state.held_joint_names.join('、')}`;
  if (Array.from($('arm-side').options, option => option.value).join(',') !== sides.join(',')) {
    $('arm-side').replaceChildren(...sides.map(side => new Option(armLabel(side), side)));
  }
  $('arm-side').value = state?.selected_arm || '';
  $('arm-side').disabled = !connected || (!mine && !readonly) || !modelReady || Boolean(epoch) || Boolean(state?.busy) || switchBusy || sides.length < 2;
  $('arm-side-help').textContent = readonly ? '可切换左右臂进行观测；当前入口不提供运动控制。' : '获取控制权后可选择左右臂；切换前请按 Esc 停止并退出接管。';
  if (sides.length === 1) $('arm-side-help').textContent = `当前运行配置仅控制${armLabel(sides[0])}，已自动选择；对侧仅按已有模型和反馈显示。`;
  $('selected-arm').textContent = state?.selected_arm ? `${armLabel(state.selected_arm)} / TCP 轨迹` : '等待机械臂信息';
  $('arm').disabled ||= switchBusy;
  $('stop').disabled = !connected || state?.mode === 'unavailable';
  $('stop').disabled ||= readonly;
  $('stop').textContent = readonly ? '只读入口无运动控制' : '停止 / 退出 Esc';
  document.querySelector('.controls h2').textContent = readonly ? '真机观测' : '运动控制';
  document.querySelector('.controls .pill').textContent = readonly ? '只读' : '单次 / 连续';
  document.querySelector('label[for="arm-side"]').textContent = readonly ? '观测机械臂' : '控制机械臂';
  document.querySelectorAll('.dir').forEach(button => {
    button.disabled = !armed || finiteBusy || (isRotation(KEY_DIRECTIONS[button.dataset.code]) && !state?.rotation_supported);
    button.classList.toggle('active', input.held.has(button.dataset.code));
  });
  document.querySelectorAll('.distance-move').forEach(button => {
    button.disabled = !armed || !state?.distance_supported || localBusy || input.busy || finiteBusy || input.held.size > 0;
  });
  document.querySelectorAll('.distance-row input').forEach(node => { node.disabled = finiteBusy || localBusy; });
  const poseDisabled = !armed || !state?.pose_supported || localBusy || input.busy || finiteBusy || input.held.size > 0;
  document.querySelectorAll('.relative-rpy-move, .absolute-move').forEach(button => { button.disabled = poseDisabled; });
  document.querySelectorAll('.pose-input').forEach(node => { node.disabled = finiteBusy || localBusy; });
  $('fill-current-pose').disabled = !connected || !state?.feedback_fresh || !state?.tcp_mm || finiteBusy || localBusy;
  $('absolute-pose-note').textContent = `参考系 ${state?.pose_frame || state?.frame || '待确认'} · 与左侧 TCP 读数一致。`;
  $('relative-rpy-note').textContent = `${state?.rotation_frame || 'J7'} 局部轴 · 输入正负角度，保持 TCP 位置。`;
  $('pose-status').textContent = !state?.pose_supported ? '当前入口未开放位姿移动' : finiteBusy ? '路径预检 / 执行中' : armed ? '可执行数值目标' : '数值移动待接管';
  const poseMovement = state && poseFeedback.update(state);
  if (poseMovement) $('pose-progress').textContent = `${poseMovement.label} · ${state.busy ? state.distance_move?.phase === 'planning' ? '路径预检中' : '执行中' : '已停止'} · 本次平移 ${poseMovement.distance.toFixed(3)} mm${poseMovement.angle === null ? '' : ` · 转角 ${poseMovement.angle.toFixed(3)}°`}`;
  $('distance-note').textContent = state?.distance_supported ? '机器人本体方向 · 单次 0–100 mm，距离须大于 0。' : '当前入口未开放定距移动。';
  $('motion').textContent = finiteBusy ? state?.distance_move?.phase === 'planning' ? '单次移动路径预检' : '单次移动中' : state?.stopping ? '正在减速' : state?.busy ? state?.input_mode === 'continuous' ? '连续移动中' : '路径执行中' : '空闲';
  $('speed').disabled = localBusy || Boolean(state?.stopping) || Boolean(state?.busy && !state?.publication?.continuous);
  $('speed').disabled ||= readonly || finiteBusy;
  $('angular-speed').disabled = $('speed').disabled || !(state?.rotation_supported || state?.pose_supported);
  $('rotation-note').textContent = state?.rotation_supported
    ? `旋转参考系 ${state.rotation_frame || '所选臂 J7'}：yaw/Z、pitch/Y、roll/X；正向遵循右手定则，旋转时保持 TCP 位置。`
    : '当前后端未开放 J7 姿态控制；真机 Mink → Rolling 支持以下旋转按键。';
  const speed = Number($('speed').value);
  $('speed-note').textContent = `所选速度 ${speed} mm/s；实际速度受加减速与关节限速约束，松键减速停止。`;
  $('keyboard-status').textContent = finiteBusy ? '单次移动中 · Esc 可中止' : !armed ? '未接管 · 获取控制权后开启接管'
    : editable(document.activeElement) ? '正在编辑数值 · 方向键不发送运动'
    : input.held.size ? '点动中 · 松开减速停止' : activePanel !== 'jog' ? '数值输入模式 · 点击执行，Esc 中止' : '已接管 · 按住单个方向键';
  const armingReason = state?.configuration_sync && state.configuration_sync.phase !== 'ready'
    ? state.configuration_sync.message : state?.arming_blockers?.join('；') ||
      (!modelReady ? modelError || '等待完整机器人模型加载完成' : switchBusy ? '正在切换机械臂' : '等待状态确认');
  $('arm').title = $('arm').disabled && !armed ? armingReason : '';
  if (mine && !armed && $('arm').disabled && !finiteBusy) {
    $('keyboard-status').textContent = `未接管 · ${armingReason}`;
  } else if (mine && !armed && !$('arm').disabled) {
    $('keyboard-status').textContent = '控制权已获取 · 可开启键盘接管';
  }
  if (readonly) {
    $('keyboard-status').textContent = state.motion_disabled_reason ? `仅观测 · ${state.motion_disabled_reason}` : '真机只读观测 · 方向键不发送运动';
    $('speed-note').textContent = '末端运动接口尚未开放，方向键不发送运动。';
    document.querySelector('.instruction').textContent = state.model_only
      ? '等待真机反馈；当前模型为零位预览，不代表实际姿态。'
      : '当前显示真机反馈计算的末端姿态与轨迹。';
  } else if (state?.execution_error) {
    $('keyboard-status').textContent = mine
      ? `未接管 · ${state.execution_error.message}`
      : '执行入口已开放 · 请先获取共享控制权';
    document.querySelector('.instruction').textContent = state.execution_error.message;
  } else {
    document.querySelector('.instruction').textContent = '一次按住一个方向键，松开停止；Esc 退出键盘接管。';
  }
  const movement = state && motionFeedback.update(state);
  const angular = Boolean(movement?.angular);
  if (state?.busy && angular) $('motion').textContent = state.stopping ? '正在减速' : '连续旋转中';
  const unit = angular ? '°' : 'mm';
  $('movement-phase').textContent = movement && movement.target !== null ? `${movement.label} · 目标 ${movement.target} mm · 剩余 ${movement.remaining.toFixed(3)} mm` : movement?.label || '等待本页发出运动';
  $('movement-distance-label').textContent = angular ? '本次按住已转' : movement?.target !== null && movement ? '本次定距已走' : '本次按住已走';
  $('movement-distance').textContent = movement ? `${movement.holdTravelled.toFixed(4)} ${unit}` : '—';
  $('movement-target-speed').textContent = `${state?.busy && movement ? movement.requestedSpeed : angular ? Number($('angular-speed').value) : speed} ${unit}/s`;
  const hardware = state?.publication?.feedback_source === 'hardware_joint_states';
  const actual = hardware || state?.publication?.feedback_source === 'mujoco_actual';
  const measuredSpeed = angular
    ? actual ? state?.tcp_actual_angular_speed_deg_s : state?.tcp_command_angular_speed_deg_s
    : actual ? state?.tcp_actual_speed_mm_s : state?.tcp_command_speed_mm_s;
  $('movement-speed').textContent = Number.isFinite(measuredSpeed) ? `${measuredSpeed.toFixed(3)} ${unit}/s` : '—';
  $('movement-speed-label').textContent = actual ? '当前实际速度' : '当前命令速度';
  $('movement-feedback').textContent = hardware ? state.feedback_fresh ? state.mock ? '仿真关节反馈' : '真机关节反馈' : '反馈已失效' : actual ? 'MuJoCo 实际状态' : '控制器命令反馈';
  $('movement-note').textContent = hardware && state.mock ? 'TCP 与轨迹由本地仿真关节反馈和当前 URDF 计算；当前联调不验证真机动力学。'
    : hardware ? 'TCP 与轨迹由真机实测关节角和当前 URDF 计算；不代表外部测量或 TCP 标定通过。'
    : actual ? '速度、位移和轨迹来自 MuJoCo 实际关节状态；运动受跟随误差、关节限速与避碰约束。'
    : '速度随加减速变化，受关节限速约束；这里显示命令反馈，物理跟随请看 MuJoCo。';
  $('metrics-title').textContent = actual ? angular ? '本次连续旋转' : '本次连续移动' : '本次路径检查';
  $('duration-label').textContent = actual ? '运行时长' : '轨迹时长';
  $('metrics-note').textContent = hardware ? readonly ? '只读观测未发出运动，不生成路径检查指标。'
    : '连续窗口经过关节动态限制与碰撞检查；TCP 位置与姿态来自实测关节反馈。'
    : actual ? '数值来自仿真模型实际状态，不能代表实机精度。' : '数值为模型离线计算结果，不能代表实机精度。';
  if (readonly) {
    $('metrics-title').textContent = '真机观测状态';
    $('motion').textContent = state.feedback_fresh ? '只读观测中' : '反馈已失效';
    $('movement-phase').textContent = state.feedback_fresh ? '观测当前姿态' : '显示最后有效姿态';
    $('movement-target-speed').textContent = '—';
  }
}
async function poll() {
  if (pollBusy || $('login').open) return;
  pollBusy = true;
  const generation = armGeneration;
  const revision = feedbackRevision;
  try {
    await transportReady;
    if (authoritySocket) await authoritySocket.connect();
    const next = authoritySocket.status;
    if (!next) return; // Authentication precedes the first status frame.
    if (performance.now() - authoritySocket.statusAt > 750) throw new Error('末端控制状态已过期');
    if (generation !== armGeneration || revision !== feedbackRevision) return;
    if (state?.runtime_generation && next.runtime_generation &&
        state.runtime_generation !== next.runtime_generation) {
      epoch = ''; input.armed = false; input.held.clear(); pointerCodes.clear();
      modelReady = false;
      location.reload();
      return;
    }
    renderDiagnostics(document, next);
    if (poseDraftArm !== next.selected_arm) {
      document.querySelectorAll('.absolute-grid input').forEach(node => { node.value = ''; });
      poseFeedback.start = null; poseDraftArm = next.selected_arm;
      $('pose-progress').textContent = '目标草稿会保留；切换机械臂后需重新读取。';
    }
    state = next; connected = true; lastState = performance.now();
    reachControls.update(next);
    if (!modelTask && !modelReady && performance.now() >= modelRetryAt &&
        ['mock', 'real-observe', 'real-rolling'].includes(next.mode)) modelTask = loadModel();
    if (next.mode === 'unavailable') $('model-status').textContent = '实机模型等待运行服务接入';
    const simulation = next.publication?.backend === 'mujoco_ros_mock';
    const minkRolling = next.publication?.backend === 'mujoco_mink_rolling';
    const mink = minkRolling || next.publication?.backend === 'mujoco_mink';
    $('connection').textContent = mink ? '● Mink 仿真已连接' : simulation ? '● MuJoCo 联调已连接' : next.mode === 'mock' ? '● 本地 Mock 已连接' : '● 操作台已连接';
    $('connection').className = 'connection ok';
    $('mode').textContent = minkRolling ? 'MINK → Rolling / MuJoCo' : mink ? 'MINK / MuJoCo 连续控制' : simulation ? 'MuJoCo 联调 / Mock 控制器' : next.mode === 'mock' ? 'MOCK / 无硬件连接' : '实机点动未开放';
    $('mode').className = next.mode === 'mock' ? 'pill' : 'pill warning';
    if (next.readonly) {
      $('connection').textContent = next.feedback_fresh ? '● 真机只读反馈已连接' : '● 真机反馈已失效';
      $('connection').className = next.feedback_fresh ? 'connection ok' : 'connection bad';
      $('mode').textContent = '真机 / 只读观测';
    }
    if (next.mode === 'real-rolling') {
      const target = next.mock ? '本地仿真' : '真机';
      $('connection').textContent = next.feedback_fresh ? `● ${target}反馈与共享控制权已连接` : `● 等待${target}反馈与共享控制权`;
      $('mode').textContent = `${target} / Mink → Rolling`;
      if (next.execution_error) $('mode').textContent = `${target} / 可执行 · 待就绪`;
    }
    if (next.configuration_sync && next.configuration_sync.phase !== 'ready') {
      $('connection').textContent = '● 等待操作台配置同步';
      $('connection').className = 'connection warning';
    }
    const publication = next.publication;
    $('publication').textContent = minkRolling ? `Mink → Rolling 连续会话 · 批次 ${publication.sequence || 0} · 未来尾段替换 ${publication.replacements || 0} 次${next.fault ? ` · ${next.fault}` : ''}` : mink ? `Mink 连续求解 · ${Math.round(1 / publication.control_dt_s)} Hz · 显示模型实际末端轨迹${next.fault ? ` · ${next.fault}` : ''}` : publication?.mode === 'rolling'
      ? `${simulation ? 'ROS Rolling · 显示控制器命令姿态' : 'Rolling 发布'} · 批次 ${publication.sequence || 0}${publication.pending_sequence ? ' · 等待确认' : ''}${next.fault || publication.fault ? ` · ${next.fault || publication.fault}` : ''}`
      : next.mode === 'unavailable' ? '轨迹发布尚未接入' : '单步执行';
    if (next.readonly) $('publication').textContent = '真机关节反馈 → 当前 URDF → 模型与 TCP；运动接口未开放';
    const gravity = next.gravity_compensation;
    $('gravity-status').hidden = !gravity;
    if (gravity) {
      $('gravity-status').textContent = gravity.fault ? `重力补偿故障：${gravity.fault}` : gravity.mode === 'static'
        ? `静态重力补偿已启用 · 双臂 · ${Math.round(1 / gravity.period_s)} Hz`
        : gravity.mode === 'mujoco' ? 'MuJoCo 模型偏置补偿已启用' : '仿真重力补偿已关闭';
    }
    $('frame').textContent = `坐标 / ${next.frame || '待确认'}`;
    $('direction-note').textContent = `方向以机器人本体 ${next.direction_frame || '待确认'} 为准：左为左臂侧，右为右臂侧；两臂共用同一方向定义。`;
    $('tip').textContent = `TCP / ${next.tip || '待确认'}`;
    if (next.tcp_mm) {
      next.tcp_mm.forEach((v, i) => $(`pos-${'xyz'[i]}`).textContent = v.toFixed(3));
      $('rpy').textContent = `RPY ${next.rpy_deg.map(v => v.toFixed(2)).join(' / ')} °`;
      modelView?.update(next);

    }
    const metrics = next.last_plan?.metrics;
    if (metrics) {
      $('duration').textContent = `${next.last_plan.duration_s.toFixed(2)} s`;
      $('path-error').textContent = `${metrics.max_path_error_mm.toFixed(5)} mm`;
      $('orientation-error').textContent = `${metrics.max_orientation_error_deg.toFixed(5)} °`;
      $('joint-delta').textContent = `${metrics.max_joint_delta_deg.toFixed(3)} °`;
    } else {
      for (const id of ['duration', 'path-error', 'orientation-error', 'joint-delta']) $(id).textContent = '—';
    }
    $('blockers').replaceChildren(...(next.blockers || []).map(text => {
      const li = document.createElement('li'); li.textContent = text; return li;
    }));
    if (!next.distance_move && !localBusy) distanceBusy = false;
    if (epoch && (!next.armed || next.epoch !== epoch)) {
      epoch = ''; input.cancel(next.result || '服务端已退出接管');
    }
    if (!localBusy && !stopping) message(notice || next.result || '末端点动暂不可用');
    render();
    input.resume();
  } catch (error) {
    if (generation !== armGeneration) return;
    connected = false; epoch = ''; input.cancel('连接中断，已退出接管');
    modelView?.invalidate?.(); reachControls.update(null);
    if (state?.readonly) state = {...state, feedback_fresh: false, hardware_connected: false,
      tcp_actual_speed_mm_s: null, tcp_actual_angular_speed_deg_s: null};
    $('connection').textContent = '● 连接中断'; $('connection').className = 'connection bad';
    message(error.message); render();
  } finally { pollBusy = false; }
}
async function loadModel() {
  try {
    const info = await request(embedded ? '/api/jog/model?shared=1' : '/api/jog/model');
    if (embedded) {
      await host.load(info);
      modelView = {update: value => { host.activate(); host.update(value); },
        fit: selected => host.fit(selected), focusTCP: () => host.focusTCP(), clear: () => host.clear(),
        setReach: value => host.setReach(value), invalidate: () => host.invalidate()};
      $('model-status').textContent = '共用操作台整机模型 · 切换控制方式无需重新加载';
    } else {
      const {ModelView} = await import('./model-view.mjs');
      modelView = new ModelView($('model-view'), text => $('model-status').textContent = text);
      await modelView.load(info);
    }
    if (state) modelView.update(state);
    if (state?.publication?.backend === 'mujoco_ros_mock') modelView.fit(true);
    modelReady = true; modelError = ''; render();
  } catch (error) {
    modelError = `模型校验失败：${error.message}`;
    $('model-status').textContent = modelError;
    modelReady = false; render();
  } finally {
    // The parent keeps its model; retry the handshake after configuration or login recovers.
    if (embedded) { modelTask = null; modelRetryAt = performance.now() + 5000; }
  }
}
$('view-arm').addEventListener('click', () => modelView?.fit());
$('view-selected').addEventListener('click', () => modelView?.fit(true));
$('view-tcp').addEventListener('click', () => modelView?.focusTCP());
$('clear-trail').addEventListener('click', () => modelView?.clear());
$('arm-side').addEventListener('change', async event => {
  const side = event.target.value;
  switchBusy = true; armGeneration++; render();
  try {
    await command('select_arm', {arm: side});
    armGeneration++;
    notice = ''; epoch = ''; sequence = 0; heartbeatSequence = 0;
    await poll();
  } catch (error) { message(error.message); }
  finally { switchBusy = false; render(); }
});
$('login-form').addEventListener('submit', async event => {
  event.preventDefault();
  const button = event.currentTarget.querySelector('button');
  if (button.disabled) return;
  button.disabled = true;
  try {
    await transportReady;
    await request('/api/login', {token: $('token').value});
    if (authoritySocket) await authoritySocket.reconnect();
    $('token').value = ''; $('login-error').textContent = ''; $('login').close(); await poll();
  } catch (error) { $('login-error').textContent = error.message; }
  finally { button.disabled = false; }
});
$('lease').addEventListener('click', async () => {
  try {
    if (state?.lease === 'you') { await stop('释放控制权'); await command('release'); }
    else await command('acquire');
    await poll();
  } catch (error) { message(error.message); }
});
$('arm').addEventListener('click', async () => {
  const generation = ++armGeneration;
  try {
    const result = await command('arm');
    notice = '';
    if (generation !== armGeneration || document.hidden || !document.hasFocus()) { await stop('页面已离开前台'); return; }
    armGeneration++; epoch = result.epoch; sequence = 0; heartbeatSequence = 0;
    state = {...state, armed: true, epoch}; input.arm(); render();
    await poll();
  } catch (error) { message(error.message); }
});
$('stop').addEventListener('click', () => stop('操作员停止'));
document.querySelectorAll('.distance-move').forEach(button => button.addEventListener('click', async () => {
  if (button.disabled || !epoch || localBusy || distanceBusy || state?.busy || input.held.size) return;
  const node = $(`distance-${button.dataset.direction}`), distance = Number(node.value);
  if (!node.reportValidity() || !Number.isFinite(distance) || distance <= 0) { message('请输入大于 0 且不超过 100 mm 的距离'); return; }
  const moveEpoch = epoch, revision = ++feedbackRevision, startState = state;
  const speed = Number($('speed').value);
  localBusy = distanceBusy = true; render(); message('正在预检定距路径…');
  try {
    const plan = await command('move', {robot_direction: button.dataset.axis, distance_mm: distance, speed_mm_s: speed});
    if (epoch === moveEpoch && revision === feedbackRevision) {
      poseFeedback.start = null;
      motionFeedback.begin(startState, plan.direction, distance, null, speed, ++holdId);
      state = {...state, busy: true, distance_move: {distance_mm: distance}};
      feedbackRevision++;
    }
  } catch (error) { if (epoch === moveEpoch) await stop(error.message); }
  finally { localBusy = false; render(); }
}));
async function finitePose(action, body, label) {
  if (!epoch || localBusy || distanceBusy || state?.busy || input.held.size) return;
  const moveEpoch = epoch, revision = ++feedbackRevision, startState = state;
  localBusy = distanceBusy = true; render(); message(`${label}：正在预检路径…`);
  try {
    const plan = await command(action, body);
    if (epoch === moveEpoch && revision === feedbackRevision) {
      motionFeedback.segment = null;
      poseFeedback.begin(startState, label);
      state = {...state, busy: true, distance_move: {...plan, phase: 'planning'}};
      feedbackRevision++;
    }
  } catch (error) { if (epoch === moveEpoch) await stop(error.message); }
  finally { localBusy = false; render(); }
}
$('fill-current-pose').addEventListener('click', () => {
  if ($('fill-current-pose').disabled || !state?.rpy_deg) return;
  [...state.tcp_mm, ...state.rpy_deg].forEach((value, i) => { $(`absolute-${'xyzrpw'[i]}`).value = value.toFixed(6); });
  $('pose-progress').textContent = `已读取${armLabel(state.selected_arm)}当前 TCP 坐标；修改后点击对应执行按钮。`;
});
document.querySelectorAll('.relative-rpy-move').forEach(button => button.addEventListener('click', async () => {
  if (button.disabled) return;
  const node = $(`relative-${button.dataset.axis}`);
  try {
    if (!node.reportValidity()) return;
    const delta = [0, 0, 0]; delta[Number(button.dataset.index)] = numbers([node.value, 0, 0], 180)[0];
    if (!delta.some(v => v !== 0)) throw new Error('相对旋转角度不能为 0');
    await finitePose('move_rpy', {frame: 'j7', relative_rpy_deg: delta, speed_deg_s: Number($('angular-speed').value)}, `相对 ${button.dataset.axis.toUpperCase()} ${node.value}°`);
  } catch (error) { message(error.message); }
}));
document.querySelectorAll('.absolute-move').forEach(button => button.addEventListener('click', async () => {
  if (button.disabled) return;
  try {
    const kind = button.dataset.kind;
    const nodes = [...(kind !== 'rpy' ? [...'xyz'].map(a => $(`absolute-${a}`)) : []),
      ...(kind !== 'xyz' ? [...'rpw'].map(a => $(`absolute-${a}`)) : [])];
    if (!nodes.every(node => node.reportValidity())) return;
    const body = absoluteRequest(kind, [...'xyz'].map(a => $(`absolute-${a}`).value),
      [...'rpw'].map(a => $(`absolute-${a}`).value), state.pose_frame || state.frame,
      Number($('speed').value), Number($('angular-speed').value));
    await finitePose('move_pose', body, `绝对 ${kind === 'pose' ? 'XYZ + RPY' : kind.toUpperCase()}`);
  } catch (error) { message(error.message); }
}));
$('export-exits').addEventListener('click', async () => {
  try {
    const data = await request('/api/jog/exits');
    const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2)], {type: 'application/json'}));
    const link = document.createElement('a'); link.href = url; link.download = `keyboard-exits-${Date.now()}.json`; link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (error) { message(`日志导出失败：${error.message}`); }
});
const editable = node => node instanceof Element && Boolean(node.closest('input,textarea,select,[contenteditable="true"]'));
for (const id of ['speed', 'angular-speed']) $(id).addEventListener('change', () => {
  render();
  if (state?.publication?.continuous && epoch && !state.stopping && input.held.size === 1) {
    const direction = KEY_DIRECTIONS[input.held.values().next().value];
    if (isRotation(direction) === (id === 'angular-speed')) input.step(direction);
  }
});
document.addEventListener('focusin', render);
document.addEventListener('focusout', () => queueMicrotask(render));
for (const pad of document.querySelectorAll('.pad, .rotation-pad')) {
pad.tabIndex = 0;
pad.addEventListener('pointerdown', event => {
  if (!event.target.closest('button')) pad.focus({preventScroll: true});
});
}
window.addEventListener('keydown', event => {
  if (host && !host.active()) return;
  if (event.code in KEY_DIRECTIONS && (activePanel !== 'jog' || event.target.closest?.('[role="tablist"]'))) return;
  if ((distanceBusy || state?.distance_move) && event.code in KEY_DIRECTIONS && !editable(event.target)) { event.preventDefault(); return; }
  if (isRotation(KEY_DIRECTIONS[event.code]) && !state?.rotation_supported) return;
  if (!editable(event.target) && (event.code in KEY_DIRECTIONS || event.code === 'Escape')) traceInput('keydown', event);
  if (event.code in KEY_DIRECTIONS && editable(event.target)) render();
  if (input.keyboardDown(event.code, {repeat: event.repeat, timeStamp: event.timeStamp, editable: editable(event.target), modified: event.ctrlKey || event.altKey || event.metaKey})) {
    event.preventDefault(); render();
  }
});
window.addEventListener('keyup', event => {
  if (event.code in KEY_DIRECTIONS && (!editable(event.target) || input.held.has(event.code))) traceInput('keyup', event);
  if (input.keyboardUp(event.code, {timeStamp: event.timeStamp})) { event.preventDefault(); render(); }
});
document.querySelectorAll('.dir').forEach(button => {
  button.addEventListener('pointerdown', event => {
    if (event.button !== 0) return;
    traceInput('pointerdown', {code: button.dataset.code, isTrusted: event.isTrusted});
    button.focus({preventScroll: true});
    event.preventDefault(); button.setPointerCapture(event.pointerId);
    pointerCodes.set(event.pointerId, button.dataset.code);
    input.down(button.dataset.code); render();
  });
  button.addEventListener('lostpointercapture', event => {
    const code = pointerCodes.get(event.pointerId);
    if (code) traceInput('lostpointercapture', {code, isTrusted: event.isTrusted});
    if (code) { pointerCodes.delete(event.pointerId); input.up(code); }
  });
});
for (const type of ['pointerup', 'pointercancel']) window.addEventListener(type, event => {
  const code = pointerCodes.get(event.pointerId);
  if (code) traceInput(type, {code, isTrusted: event.isTrusted});
  if (code) { pointerCodes.delete(event.pointerId); input.up(code); render(); }
});
window.addEventListener('blur', () => { traceInput('blur'); armGeneration++; input.cancel('页面失焦'); });
document.addEventListener('visibilitychange', () => { traceInput('visibilitychange'); if (document.hidden) { armGeneration++; input.cancel('页面已进入后台'); } });
window.addEventListener('pagehide', () => { traceInput('pagehide'); armGeneration++; input.cancel('页面已关闭'); });
setInterval(async () => {
  if (performance.now() - lastState > 1500 && epoch) { await stop('状态反馈超时'); return; }
  if (!epoch || !input.armed || heartbeatBusy || document.hidden || !document.hasFocus()) return;
  heartbeatBusy = true;
  const heartbeatEpoch = epoch;
  try { await command('heartbeat', {}, {timeout: 1000}); }
  catch (error) { if (epoch === heartbeatEpoch) await stop(`保活失败：${error.message}`); }
  finally { heartbeatBusy = false; }
}, 100);
setInterval(poll, 200);
await poll();
