// Chassis enable, planar Twist commands, and leisure/sport profiles only.
import { controlHoldersText } from "./control-holders.js";
import {MeasuredVelocity} from './measured-velocity.mjs';
import {operationHistory} from './operation-history.mjs';
const $ = id => document.getElementById(id);
const labels = { leisure: '休闲档', sport: '运动档' };
const state = { ws:null, authed:false, lease:'none', enabled:false, connected:false,
  busy:false, driveAvailable:false, moving:false, gear:'leisure', gears:{},
  x:0, y:0, yaw:0, pointer:null, yawPointer:null, keys:new Set(), reconnect:500,
  releasing:false, leaving:false, lastDriveAt:null, commandTimeoutMs:null };
const fmt = x => Number.isFinite(x) ? x.toFixed(3) : '--';
const measuredVelocity = new MeasuredVelocity(value => {
  for (const key of ['vx', 'vy', 'wz']) $('measured-' + key).textContent = fmt(value?.[key]);
  $('measured-age').textContent = value?.odometry_age_s == null ? '实测反馈未收到' :
    `实测反馈 ${value.odometry_age_s.toFixed(1)} 秒前；指令归零不代表实机停稳`;
});
operationHistory(document.querySelector('.side'));
let toastTimer;
function toast(text) { $('toast').textContent=text; $('toast').classList.add('show'); clearTimeout(toastTimer); toastTimer=setTimeout(()=>$('toast').classList.remove('show'),2500); }
function send(message) { if(state.authed && state.ws?.readyState===WebSocket.OPEN) {state.ws.send(JSON.stringify(message));return true;} return false; }
function acquire() { if(state.releasing || state.leaving || document.hidden)return false;if(state.lease==='other'){toast('其他终端正在控制');return false;} if(state.lease!=='you') send({type:'acquire'});return true; }
function drive() {
  if(state.busy || !state.driveAvailable || state.releasing || state.leaving || document.hidden)return;
  const now=performance.now();
  // A stalled browser must not resume its old input after the server watchdog
  // has expired. Use the server's advertised timeout; never extend that limit.
  if(state.lastDriveAt!==null && now-state.lastDriveAt>=state.commandTimeoutMs){
    releaseControl();toast('输入更新中断，已停止；请重新操作');return;
  }
  if(acquire() && send({type:'drive',x:state.x,y:state.y,yaw:state.yaw}))state.lastDriveAt=now;
}
function drawStick() { const radius=$('stick').clientWidth*.34; $('stick-knob').style.transform=`translate(${-state.y*radius}px,${-state.x*radius}px)`; }
function resetInputs(transmit=true) { state.x=state.y=state.yaw=0;state.pointer=state.yawPointer=null;state.lastDriveAt=null;state.keys.clear();drawStick();document.querySelectorAll('.yaw-btn').forEach(b=>b.classList.remove('pressed'));if(transmit)send({type:'halt'}); }
function releaseControl() {
  resetInputs();
  // Fence the heartbeat before the server acknowledges release. A queued status
  // can still say "you" while the server has already revoked this connection.
  state.releasing=true;state.lease='none';send({type:'release'});locks();
}
function stop() { resetInputs(false);send({type:'soft_stop'}); }
function locks() {
  const blocked=!state.authed || !state.driveAvailable || state.busy || state.lease==='other';
  $('stick').classList.toggle('disabled',blocked || state.yaw!==0);
  document.querySelectorAll('.yaw-btn').forEach(b=>{b.disabled=blocked || state.pointer!==null;});
  $('enable-op').disabled=!state.authed || !state.connected || state.busy || state.lease==='other' || (!state.enabled && !state.canEnable);
  $('enable-op').textContent=state.busy?'操作中…':state.enabled?'失能底盘':'使能底盘';
  $('enable-op').classList.toggle('go',!state.enabled);
  $('reset-op').hidden=!state.canReset;
  $('reset-op').disabled=!state.authed || state.busy || state.lease==='other';
  $('lease-op').disabled=!state.authed || state.lease==='other';
  $('lease-op').textContent=state.lease==='you'?'释放控制权':state.lease==='other'?'其他终端控制中':'获取控制权';
  $('lease-op').className='btn'+(state.lease==='you'?' held':state.lease==='other'?' other':'');
  $('soft-stop').disabled=!state.authed;
  document.querySelectorAll('.gear-btn').forEach(b=>{b.disabled=state.moving || state.busy || state.lease==='other';b.classList.toggle('active',b.dataset.gear===state.gear);b.setAttribute('aria-checked',String(b.dataset.gear===state.gear));});
}
function renderGears() {
  $('gear-op').replaceChildren();
  for(const [name,gear] of Object.entries(state.gears)) {
    const b=document.createElement('button');b.type='button';b.className='gear-btn';b.dataset.gear=name;b.role='radio';b.textContent=labels[name]||name;
    b.addEventListener('click',()=>{if(state.moving){toast('请先停止操作再换档');return;}if(acquire())send({type:'gear',gear:name});});
    $('gear-op').appendChild(b);
  }
}
function status(message) {
  const backend=message.robot?.chassis || {};
  const wasAllowed=state.driveAvailable;
  if(state.lease==='you' && message.lease!=='you')resetInputs(false);
  state.lease=message.lease;state.gear=message.gear;state.moving=message.moving;
  if(message.lease!=='you')state.releasing=false;
  state.connected=backend.connected===true;state.enabled=backend.enabled===true;
  state.canEnable=backend.can_enable===true;state.busy=backend.busy===true;
  state.canReset=backend.can_reset===true;
  state.driveAvailable=message.robot?.drive_available===true;
  if(wasAllowed && !state.driveAvailable)resetInputs(false);
  $('backend-badge').textContent=backend.backend_kind==='mock'?'软件测试':backend.backend_kind==='real'?'真实底盘':'等待底盘';
  const fault=backend.state==='FAILED';
  $('ctrl-state').textContent=!state.connected?'未连接':fault?'故障':state.enabled?'已使能':'未使能';
  const detail=backend.message||'等待底盘运行栈启动';
  $('ctrl-detail').textContent=detail===$('ctrl-state').textContent?'':detail;
  document.body.dataset.state=!state.connected?'down':fault?'fault':state.enabled?'ok':'idle';
  $('endpoint').textContent=backend.command_topic || '/rt/base/cmd_vel';
  if(backend.last_error)$('last-result').textContent=backend.last_error;
  $('lease-chip').textContent=controlHoldersText(message.control_holders);
  $('lease-chip').className='tag'+(state.lease==='you'?' ok':state.lease==='other'?' warn':'');
  const target=message.target||{};
  $('rd-target').textContent=`${fmt(target.vx)} · ${fmt(target.vy)} · ${fmt(target.wz)}`;
  $('stop-reason').textContent=message.stop_reason||'—';
  $('moving').textContent=message.stopping_fast?'正在减小输出指令':message.moving?'指令输出中':'指令已归零';
  $('moving').classList.toggle('on',Boolean(message.moving));
  $('rd-vx').textContent=fmt(message.command.vx);$('rd-vy').textContent=fmt(message.command.vy);$('rd-wz').textContent=fmt(message.command.wz);
  const gear=state.gears[state.gear];
  if(gear)$('gear-detail').textContent=`平移 ${gear.linear} m/s · 旋转 ${gear.angular} rad/s`;
  $('gear-tag').textContent=labels[state.gear]||state.gear;
  document.body.classList.toggle('sport',state.gear==='sport');locks();
}
function connect() {
  const previous=state.ws;const socket=new WebSocket(`${location.protocol==='https:'?'wss':'ws'}://${location.host}/ws`);state.ws=socket;state.authed=false;if(previous && previous.readyState<2)previous.close();
  socket.addEventListener('message',event=>{
    if(state.ws!==socket)return;
    const data=JSON.parse(event.data);
    if(data.type==='auth_ok') {state.authed=true;state.reconnect=500;state.commandTimeoutMs=data.command_timeout_ms;state.gears=data.gears;renderGears();$('login').hidden=true;$('conn').className='tag ok';$('conn').textContent='网页已连接';measuredVelocity.connect();}
    else if(data.type==='status')status(data);
    else if(data.type==='module_op_result') {resetInputs(false);state.driveAvailable=false;$('last-result').textContent=data.op==='reset'?(data.stage||(data.ok?'故障已复位':'复位失败')):data.ok?(data.enabled?'底盘使能成功':'底盘已失能'):(data.stage||'操作失败');toast($('last-result').textContent);state.busy=false;locks();}
    else if(data.type==='error') {
      resetInputs(false);
      if(data.code==='lease_required')state.lease='none';
      if(data.code==='chassis_not_enabled')state.driveAvailable=false;
      toast(data.message);state.busy=false;locks();
    }
  });
  socket.addEventListener('close',event=>{
    if(state.ws!==socket)return;
    resetInputs(false);state.authed=state.enabled=state.connected=state.driveAvailable=false;state.lease='none';state.busy=false;state.releasing=false;
    $('conn').className='tag bad';$('conn').textContent='网页未连接';$('ctrl-state').textContent='待确认';$('ctrl-detail').textContent='网页连接已断开';document.body.dataset.state='down';locks();
    // 4401: no valid session cookie; the login form exchanges the token for one.
    if(event.code===4401)$('login').hidden=false;
    else{setTimeout(connect,state.reconnect);state.reconnect=Math.min(state.reconnect*2,5000);}
  });
}
$('login-form').addEventListener('submit',async event=>{
  event.preventDefault();const token=$('token').value.trim();$('token').value='';$('login-error').textContent='';
  const response=await fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({token})});
  if(response.ok)connect();else $('login-error').textContent=(await response.json()).message||'登录失败';
});
$('enable-op').addEventListener('click',()=>{
  if(!state.connected || state.busy)return;
  resetInputs();if(!acquire())return;
  const op=state.enabled?'disable':'enable';state.busy=true;locks();send({type:'module_op',op,modules:['chassis']});
});
$('reset-op').addEventListener('click',()=>{
  if(state.busy || !state.canReset)return;
  if(!acquire())return;
  state.busy=true;locks();send({type:'module_op',op:'reset',modules:['chassis']});
});
$('lease-op').addEventListener('click',()=>{if(state.lease==='you')releaseControl();else{resetInputs();acquire();}});
$('soft-stop').addEventListener('click',stop);
function pointerPosition(event) {
  const rect=$('stick').getBoundingClientRect(),r=$('stick').clientWidth*.34;
  let x=-(event.clientY-rect.top-rect.height/2)/r,y=-(event.clientX-rect.left-rect.width/2)/r;
  const norm=Math.max(1,Math.hypot(x,y));state.x=Math.trunc(x/norm*1000)/1000;state.y=Math.trunc(y/norm*1000)/1000;
  drawStick();drive();
}
$('stick').addEventListener('pointerdown',event=>{event.preventDefault();if(!state.driveAvailable || state.busy || state.yaw || state.lease==='other')return;state.pointer=event.pointerId;$('stick').setPointerCapture(event.pointerId);pointerPosition(event);});
window.addEventListener('pointermove',event=>{if(event.pointerId===state.pointer)pointerPosition(event);});
document.querySelectorAll('.yaw-btn').forEach(button=>button.addEventListener('pointerdown',event=>{event.preventDefault();if(button.disabled)return;state.yawPointer=event.pointerId;state.yaw=Number(button.dataset.yaw);button.setPointerCapture(event.pointerId);button.classList.add('pressed');locks();drive();}));
for(const name of ['pointerup','pointercancel'])window.addEventListener(name,event=>{if(event.pointerId===state.pointer || event.pointerId===state.yawPointer){resetInputs();locks();}});
function keyboardDrive() {
  state.yaw=(state.keys.has('KeyQ')?1:0)-(state.keys.has('KeyE')?1:0);
  state.x=state.yaw?0:(state.keys.has('KeyW')?1:0)-(state.keys.has('KeyS')?1:0);
  state.y=state.yaw?0:(state.keys.has('KeyA')?1:0)-(state.keys.has('KeyD')?1:0);
  const norm=Math.max(1,Math.hypot(state.x,state.y));state.x/=norm;state.y/=norm;drawStick();drive();locks();
}
window.addEventListener('keydown',event=>{
  if(event.target instanceof HTMLInputElement)return;
  if(event.code==='Space'){event.preventDefault();stop();return;}
  if(!['KeyW','KeyS','KeyA','KeyD','KeyQ','KeyE'].includes(event.code) || !state.driveAvailable || state.busy)return;
  event.preventDefault();state.keys.add(event.code);keyboardDrive();
});
window.addEventListener('keyup',event=>{if(state.keys.delete(event.code))keyboardDrive();});
window.addEventListener('blur',()=>resetInputs());
document.addEventListener('visibilitychange',()=>{if(document.hidden)releaseControl();});
window.addEventListener('pagehide',()=>{state.leaving=true;releaseControl();});
window.addEventListener('pageshow',()=>{state.leaving=false;resetInputs(false);});
setInterval(()=>{if(state.authed && state.driveAvailable && state.lease==='you' && !document.hidden)drive();},50);
locks();connect();
