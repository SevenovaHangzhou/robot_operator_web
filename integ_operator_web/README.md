# integ_operator_web

RT-Control 操作网页：一个进程、一个端口、多个页面（设计稿 `domains/rt_control/docs/operator-web-and-diagnostics-design.md` §4）。页面：`/` 状态（只读，首页，ELECTRI-200），`/chassis` 底盘（原 `rt_control_operator_web`，ELECTRI-109/127），`/arm` 机械臂与头部（同一页面）。各控制区共用登录会话、审计日志与操作权规则：任一页面的控制权被另一个登录会话持有时，本会话不能取得其他页面的控制权。只给台架与调试使用。

Yomk 服务边界、构建依赖和 `--view-mesh-cache` 显示缓存见 [Yomk 控制台](../docs/yomk-console.md)。

## 状态页 `/`

只读首页，不取控制权、不下发命令；`/ws/status` 每秒推送一份快照。

| 区域 | 数据来源 |
| --- | --- |
| 整机姿态三维视图 | `/joint_states`；模型与网格来自已安装的 `robot_description` 包（`--view-model`，版本由部署固定），复用 `/arm` 的只读接口 |
| 电池与总放电电流 | `/rt/battery/left/state`、`/rt/battery/right/state`；总电流只在两包都新鲜时计入 |
| 底盘俯视图 | 车体轮廓与探头位置读同一份 Robot Model（`ultrasonic_channel_*_link`、`steer*_joint`）；四舵角取 `status_joint_steer1..4` 的关节位置；速度取 `/rt/base/odom`；八路距离取 `/rt/ultrasonic/channel1..8/range`。模型里没有探头坐标系时退回占位布局 |
| CPU | 操作台所在工控机的 `/proc/stat`、`/sys/devices/system/cpu/isolated`、可读的 `thermal_zone*`；实时核即隔离核，不写死核号 |
| 告警 | `/diagnostics` 与 `/rt/readiness` 的原文；`READY` 之外的条目按故障、警告、无数据排序，不自行判定健康 |

- 关节名不写在代码里：`status_joint_updown`、`status_joint_head_yaw`、`status_joint_head_pitch`、`status_joint_steer1..4` 由部署填写，空值显示“—”。
- `status_robot_label` 是页头显示的机型名，`status_camera_base` 是 NX 只读预览服务地址（空则不显示相机）。
- 任何数据源超过 3 秒没有更新就显示“—”，`/joint_states` 超过 3 秒判为与机器人断开；页面不会用旧值冒充当前状态。
- 尚未接入：控制周期、最大抖动、超时次数（需日志站提供），相机预览（需 NX 服务与地址配置）。

## 功能

- 使能、失能底盘；故障（FAILED）时复位。
- 摇杆或 WASD/QE 键盘遥控，休闲档与运动档。指令发到能力声明中的速度话题（`chassis_velocity`）。
- “停止移动”：软件停止，不是硬件急停。

## 边界

- 只用公共接口：`/rt/capabilities`、`/rt/enable`、`/rt/disable`、`/rt/reset_fault`（类型为 `rt_control_interfaces/srv/RtEnable`，仅 FAILED）、
  `/controller_manager/list_hardware_components`、控制器参数读取（关节列表）、`/diagnostics`、能力声明中的速度话题。
- 运行栈必须发布 `/rt/capabilities`，并声明 `enable` 与 `chassis_velocity`；实际硬件组件必须与声明一致。
- 不启动硬件，不写驱动控制字，不自动使能，不自动复位。
- 所有检查在服务端执行；浏览器只发请求。
- 登录：网页用令牌调用 `POST /api/login`，换得 HttpOnly 会话 cookie（`SameSite=Strict`）；WebSocket 握手时校验 cookie 与来源，消息中不再传令牌。会话保存在进程内存，服务重启后需要重新登录。修改转向参数、恢复默认时仍需再次输入令牌确认。
- 操作权：同一时间只有一个连接持有控制权，其他连接只读；持有者断开连接或心跳超时（50 ms 心跳、200 ms 超时）时底盘速度归零，不失能、不复位。
- 速度话题的发布者：网页只在持有底盘控制权时才创建 `/rt/base/cmd_vel` 的发布者，并以 50 Hz 发送（没有操作时发零速度）；释放控制权、断开或超时后，先减速到零并补发几帧零速度，然后销毁发布者。没人持有控制权，或底盘不接受指令（未使能、没有订阅者）时，网页在该话题上不是发布者，不影响导航（N-04 同一时间只允许一个发送方）。
- 审计：登录与所有命令（遥控速度流除外）追加到 `~/.ros/log/integ_operator_web/audit.jsonl`（`--audit-log` 改路径，空字符串关闭）；不写令牌和会话值。

## 启动

1. 加载工作区环境，设置与运行栈相同的 `ROS_DOMAIN_ID`（1–232），并使用 `ROS_LOCALHOST_ONLY=1`
   或只含 127.0.0.1 的 UDP DDS 配置。
   - 如果运行栈本身对局域网可见（例如导航在其他进程用默认 DDS 配置接入），只用回环的网页无法与运行栈通信。
     此时设置 `RT_CONTROL_OPERATOR_WEB_ALLOW_LAN_DDS=1`，并使用与运行栈相同的 DDS 配置。
   - 打开该开关后，同一 Domain 的局域网主机都能看到底盘话题，也能发送 `/rt/base/cmd_vel`。
     Domain 必须为非默认值，同一时间只允许一个 `/rt/base/cmd_vel` 发送方。
2. 令牌文件权限 0600，路径写入环境变量 `RT_OPERATOR_WEB_TOKEN_FILE`。
3. 启动：

   ```bash
   ros2 run integ_operator_web integ_operator_web \
     --bind-host <局域网地址> --port 18120 --cpus <非实时 CPU，如 0-6,8-19> \
     --view-model <本机型的模型文件，相对 robot_description 共享目录，如 urdf/<模型>.urdf>
   ```

   三维视图与状态页几何读 `--view-model` 指定的模型，默认取已安装的 `robot_description` 包，版本由部署固定的提交决定；
   `--view-model-share` 可指定其他共享目录。不给 `--view-model` 或没有安装该包时页面不显示三维视图；
   指定的模型文件不存在时启动失败。机型对应的模型文件由部署填写（与 `hwcfg_machines` 机型 manifest 的 `xacro_file` 一致）。
   控制用的限位仍取运行中的模型。

4. 浏览器打开 `http://<地址>:18120/`，输入令牌登录。

## 依赖

`python3-aiohttp`（Ubuntu 22.04 软件源）、`python3-yaml`、ROS 2 Humble 与工作区接口包。

# 手臂页

手臂页通过 `/ws/arm` WebSocket 接收状态并发送命令（每条命令一个请求号，服务端逐条回复）；持有控制权的连接断开时，手臂沿当前路径平滑停车，确认请求终态及实际停稳后才释放控制权。手臂、头部、诊断页的连接每 3 s 探测一次，1.5 s 无回应即判定断开（网络静默中断最多约 4.5 s 才被发现）。

用滑块设定当前受控关节的单次目标，确认后以 S 型曲线发送。
页面显示整车 Robot Model：实体为实测位姿（未受控关节在零位），半透明只显示受控手臂的目标预览。

## 边界

- 机械臂通过 ROS 契约调用以下接口：
  - `/rt/capabilities` 中的 `arm_joint_trajectory`（FollowJointTrajectory action）；
  - `/rt/enable`、`/rt/disable`、`/rt/reset_fault`（类型为 `rt_control_interfaces/srv/RtEnable`）；
  - `/controller_manager/list_controllers` 与参数读取；
  - `/joint_states`、`/diagnostics`。
- 操作台不写驱动控制字，通过 `/rt/arms/set_control_mode` 选模，不自动使能或复位。
- 所有检查在服务端执行。浏览器只提交目标。
- “停止”是软件平滑停车，不是急停。

## 临时真空开关（2026-10-24）

真空面板保留总泵和左右阀开关，另可单独启动左泵或右泵。启动只作用于所选泵，另一侧不变。
单泵开启时总控显示“单泵开启”，总关仍由原停泵保护决定；压力不可用时普通停泵会被拒绝。
开启状态不代表已建立真空或吸附成功；压力读数独立显示，不参与负载判断或开关联动。

生产 ROS 2 PLC 部署需在 `OPERATOR_WEB_EXTRA_ARGS` 中显式指定 `--vacuum-ros` 才能启用真空控制。此模式从配套 robot_driver 环境导入 `rt_control_interfaces.msg.PlcIoState`，使用独立 executor 和进程已有 ROS 上下文。订阅异常后按 1 至 30 秒退避重建，故障期间清空输出，直到收到新鲜有效样本。接收超时只标记无效，保留订阅等待下一帧。恢复从不重发请求。泵阀总控使用 `SetEnabled`，单泵启动使用 `Trigger`，手动调速使用 `SetVacuumSpeed`。三者共享命令锁，沿用控制权、动作互斥和 PLC 联锁。

`GET /api/arm/vacuum` 的 `diagnostics` 分别给出订阅、数字量回读、模拟量两路读寄存器是否完成和左右压力是否有效。数字量回读异常也可能来自双泵状态不一致。模拟量未启用时按未启用显示。超过 1 秒无样本时各通道显示未知。`last_valid_at` 是本次进程最后有效接收的 UTC 时间，浏览器按本地时区显示。`message` 保留驱动错误。驱动侧可在启动日志查找 `/plc/io_state fault` 和 `recovered` 快照。旧驱动不一定给出错误来源。

默认不启用泵阀输出与调速，`GET /api/arm/vacuum` 返回 `configured=false`、`valid=false`。压力只读显示独立保留。即使本机有旧脚本也不会加载，ROS 服务缺失或反馈失效时不切换后端。启动及轮询不写输出。

升级时从启动配置中移除旧 `--vacuum-script` 及其路径。启动参数须用完整名称，旧参数或缩写将被拒绝。仅在部署已配套 ROS PLC 服务且需要真空操作时显式启用；无需删除主机上的旧文件。

`GET /api/arm/vacuum` 需要登录，页面每 500 ms 请求缓存状态，超过 1.5 秒无更新禁用操作。单泵线圈状态超过 1 秒、编码无效或与总控状态不匹配时，单泵显示未知并禁止启动。`speeds` 单独显示两路 AO 寄存器读数，编辑滑块不改变回读。
写入为 WebSocket 消息 `{type: "vacuum", output: "pump"|"left"|"right"|"left_pump"|"right_pump", enabled: bool, expected: bool}`。单侧泵只接受 enabled=true、expected=false，未收到有效的域内泵状态时禁用。
写入需要原有登录、同源和控制权检查，运动或使能切换期间拒绝；实际线圈值已与
浏览器显示值不同则拒绝本次操作。写入后核对回显及读回；超时或未知结果不自动重试。
写请求使用既有审计日志。脚本的文件锁协调同一用户的 CLI 与 Web 请求。

接线映射由 PLC 节点的台套配置提供。网页不接受用户提供的线圈地址、脚本路径或 shell 命令。
更换后端需要在无运动时重启 Web 操作台，刷新后重新登录、获取控制权。

## 真空压力显示（2026-10-27）

右上角显示左、右真空表压，单位 kPa，保留一位小数。读取
`/rt/vacuum/left/pressure`、`/rt/vacuum/right/pressure`（R-OUT-05L/R，`sensor_msgs/FluidPressure`，
表压 Pa，负值为真空；无效样本不发布），只除以 1000 显示，不在浏览器重复换算或自动归零。
现场已确认 AI0=左、AI1=右，ZSE30A 的大气压为 0 kPa，真空为负值。
非有限值或超过 1 秒未收到消息时清除数字并显示原因（无效原因见 `/rt/sensors/state`）；
网页连接断开或停滞 1 秒也清除数字。两路独立判定，未收到压力不阻止机械臂操作。
压力由独立 IO 节点发布；`arm start` 的操作台订阅不会启动或改写模拟量模块。

## 运动规则

- 轨迹为 7 段 S 型曲线（加加速度分段恒定），起止速度和加速度为 0。
- 所有关节沿关节空间直线运动，同时出发、同时到达。移动量最大的关节使用档位上限。
- 档位（`config/console.yaml`）：提供 2～15°/s 的每个整数速度，保留 30°/s 运动档；多档使用速度下拉框。
  新档沿用加速度 = 2 × 速度、加加速度 = 8 × 速度的既有比例。示例：

  | 档位 | 速度 | 加速度 | 加加速度 |
  | --- | --- | --- | --- |
  | 休闲 | 10°/s | 20°/s² | 80°/s³ |
  | 运动 | 30°/s | 60°/s² | 240°/s³ |

- 运动关节的 Robot Model 速度上限低于档位时，使用模型上限。
- 目标必须在 Robot Model 位置限位内侧 2° 以内。
- 发送前检查：持有控制权、已使能、轨迹控制器已激活、关节反馈不超过 0.2 s、无运动在执行。
- 轨迹第一点等于发送时的实测位置，用于通过控制器的起点一致性检查（1°）。
- 停止：从运行状态沿同一直线减速到静止，不越过原目标。控制器拒绝停止轨迹时，取消目标，
  由控制器原地保持。

## 启动

与底盘页同一进程、同一端口（见上文「启动」），浏览器打开 `http://<主机地址>:18120/arm`。运行栈需使用发布 `arm_joint_trajectory` 能力的作用域，例如 `bench_left_arm`。手臂页启动参数：`--arm-config`、`--target-collision-config`、`--joint-state-topic`、`--vacuum-ros`、`--view-model-share`。

部署时通过 `--robot-id` 提供稳定的机器/标定版本标识。空值会在诊断中提示标识未知；不根据 IP、
关节名或显卡型号推断机器身份。

## 故障复位

使能状态为"故障"（FAILED）时显示"故障复位"按钮：需要先取得控制权，确认后调用 `/rt/reset_fault`
（使能管理器整组 CiA402 复位，只把故障轴清回"禁止合闸"，不使能、不运动）。是否接受由使能管理器决定：
`restart_required` 等状态会被拒绝并给出处理建议（例如重启控制栈）。复位前应先排除故障原因。

## 操作审计日志

每个操作请求（登录、取得/释放控制权、预览、执行、停止、使能/失能）
追加一行 JSON 到与底盘页共用的 `~/.ros/log/integ_operator_web/audit.jsonl`。
内容：时间、`ROS_DOMAIN_ID`、操作、参数（目标、档位、使能）、结果与拒绝原因、会话摘要（8 位哈希）、客户端地址。
不写令牌和会话值；写失败不影响操作。Runtime-LOG 按 ROS 域和时间把它们归入运行时间线。

## 浏览器库

`web/vendor/` 内为离线使用的 three.js 与 urdf-loader，来源和许可证见 `web/vendor/README.md`。

## 指定网页显示模型（R2S-VIEW-MODEL-20261021）

`--view-model-share <robot_description目录>` 选择浏览器整车几何来源，入口为
`urdf/robot_alfav3_mobile.urdf`，网格从同一发行目录读取。未显式指定时，若存在
`~/.local/share/rt-control/view_robot_description`（可为软链接），自动采用该目录；
否则保持原有运行时模型行为。参数不改变 ROS 控制器模型、运动限位或速度准入。

本地当前链接指向用户指定的 `/home/kkozia/桌面/ing_obj/sim/robot_description`。
远端采用同一仓库提交的完整发行目录，不能把 URDF 或网格单独复制到 `web/` 私改。
切换模型目录后需重启网页服务；先检查无运动，并保留机器人控制栈和 guard。

`/api/arm/info` 的 `view_model` 返回入口和资源版本。资源版本取 URDF 与
`config/mesh_assets.json` 的修改时间和大小，网格 URL 使用 `/view-mesh/<版本>/...stl`，
避免浏览器沿用旧缓存。更换网格时应同步更新权威资源清单。
选定模型不兼容受控关节时返回 `view_model_unavailable`，不静默切回旧模型。
控制栈未提供关节数据时也可显示模型，页面提示“模型已加载，等待关节数据”；
模型加载成功不表示设备已经就绪或已使能。

版本、验证边界及回退资料见
[变更记录](../../../domains/rt_control/docs/areas/control/records/2026-10-21-console-latest-view-model.md)。


# 头部控制区

头部控制嵌入 `/arm`，与机械臂共用一个页面和登录框；旧 `/head` 地址跳转到 `/arm#head-controls`。两区独立显示设备反馈，无机械臂模型时仍能使用头部区。页面保持不自动取得控制权或发送目标。

头部区经 `/ws/head` 推送状态（20 Hz）并接收命令。运行栈需声明能力 `head_move`（R-IN-16 `/rt/head/move`，`robot_rt_control_interfaces/action/MoveHead`，由 `integ_head_move` 经 `head_position_controller` 执行）；每个目标发一个 Action 目标，新目标前先取消正在执行的目标（头部原地保持）；关节顺序取自该控制器的 `joints` 参数，限位取自机器人模型。

- 操作：取得/释放控制权、使能/失能（`/rt/enable`、`/rt/disable`，类型为 `rt_control_interfaces/srv/RtEnable`）、故障复位（`/rt/reset_fault`）、发送绝对目标位置、停止（以实测位置作为目标原地保持）。
- 发送目标前在服务端检查：持有控制权、作用域已使能、头部设备已允许运动且无故障锁存、关节反馈不超过 0.2 s、目标在机器人模型限位内侧 2°（`config/head.yaml`）。运动速度由驱动参数（制品中的 `velocity_limit`）限制。
- 持有控制权的连接断开时，以实测位置作为目标原地保持并释放控制权；不失能、不复位。
- 与其他页面共用登录、审计与"同一时间一位操作员"规则。
- **头部正方向与机械行程尚未确认**；当前限位只来自机器人模型（±π），页面会显示提示。实测安全行程确认后应写入机器人模型或驱动命令限位，不在网页里另设。


## 双臂控制权与控制器选择

`/ws/arm` 连接共享唯一 `ArmConsole.authority` 的 `dual_arms` 资源。同一登录的不同连接也互斥。关节动作和作用域使能/复位通过同一资源；不确定的请求结果持续占用，不能强制交接。运动中断线先停车，提交请求终态和终态之后的实测静止证据齐全才归还。

启动状态为 `unverified`。JTC active 时要求无活动 Action、目标速度为零；Rolling active 时要求新鲜 HOLDING 状态且 JTC 不活动。两者都 inactive 时也不能直接交接。所有路径都必须取得 EnableManager 域内只读 `~/<组>/confirm_standstill`（类型 `std_srvs/srv/Trigger`；组为 `<组>.motion_joints` 等于本页轨迹控制器关节的那个运动组）的成功确认；查询必须晚于本次终态/停车屏障，且响应仍新鲜。该服务复用模式切换已有的内部实时采样、连续窗口、反馈时效和 `stableActualInterval()` 判据，不切换模式、不使能、不写驱动命令。结果不明、超时或没有新的实时样本时不能返回空闲。网页不计算位置/速度停稳窗口。

`/arm` 的单次关节动作选择 JTC。有效请求在同一权限代次内预留运动资源，确认已使能、反馈新鲜与停稳，再通过公开 `/rt/arms/set_control_mode` 选模；当前模式已匹配时不重复请求。服务成功后确认实际控制器互斥及切换后的停稳反馈，才允许发送。

获取关节页控制权后，可直接点选 **JTC / Rolling**。手动切换只调用现有公共模式服务，不附带使能或
轨迹。网页保留控制权、反馈、无在途操作和停稳检查；运行栈服务自己的已使能等准入条件继续生效，
拒绝原因显示在按钮下方。实际控制器反馈确认后才显示切换成功；运动入口仍按上述规则自动选模。

## 操作反馈与只读自检

头部按 Action 结果显示执行中、完成、取消、失败或结果待确认；接受请求不等于完成。
机械臂与头部请求显示等待时间，断线/响应超时不自动重试。使能与复位提示当前运行栈声明的作用域。
底盘分别显示输出指令和新鲜里程计实测速度；指令归零不代表实机已停稳。

登录后可查询 `GET /api/operations`（本次服务最近 200 条审计事件）和 `GET /api/diagnostics`。
操作 ID 关联请求、接受及执行终态，参数保留档位、模式及 IO 输出；页面可导出 JSON。
完整历史继续写入原审计文件，网页内存历史在服务重启后清空。

状态页“数据接入与配置”区分未配置、缺失、过期与有效，不把可选传感器缺失当作设备故障。
CPU 按相邻采样差分计算，首个样本显示等待。客户端共享每个采样周期的快照，URDF 几何按文件版本缓存；
状态模型只在姿态、视角或窗口变化时绘制。浏览器诊断导出包含模型网格数、URDF 解析耗时、网格就绪耗时
与包含 URDF 请求的首帧耗时（毫秒）；网格就绪耗时包含下载和解码，不把它宣称为纯解码耗时。

仓库提供只读脚本，在线模式仅登录、查询诊断、退出，不取得控制权：

```bash
python3 tools/check_console_deployment.py --config integ_operator_web/config/operator.yaml
python3 tools/check_console_deployment.py --url http://<绑定地址>:<端口> --token-file <现有令牌文件> --output diagnostics.json
```

离线还可指定 `--model <URDF>` 检查映射，配合 `--model-share <模型包目录>` 和 `--view-mesh-cache <派生缓存目录>`
校验显示缓存。文件检查不代表现场接口或实机运动验收通过。

状态 `control_mode` 提供 `automatic/current/target/switching/error`，网页显示当前模式和切换中状态。每条 WebSocket 最多一个待执行运动请求；模式服务等待期间仍处理停止、释放及断线，取消后不会迟到发布。模式明确拒绝则不发轨迹；响应超时或模式结果不明则继续保留资源等待核查，不自动交接或重试。启动网页、登录与取得权限不触发选模。

此锁只约束该主操作台的入口，独立 ROS 发布者仍需统一管理。

标准验证：构建后执行 `colcon test --packages-select integ_operator_web` 和 `colcon test-result --verbose`。离线测试不代表实机验收。
