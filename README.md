# robot_operator_web

RT-Control 操作网页：一个进程、一个端口，页面有状态（首页）、底盘、机械臂与头部、末端控制。只给台架与调试使用。
2026-11-16 从 [robot_driver](https://github.com/SevenovaHangzhou/robot_driver) 拆出（ELECTRI-209），
保留 `src/rt_control/integ_operator_web` 自 #159 起的提交历史。页面功能与边界见
[integ_operator_web/README.md](integ_operator_web/README.md)。

网页仍属 RT-Control 域：它和运行栈一起部署，可以使用下面列出的 RT-Control 内部接口。
它不启动硬件、不写驱动控制字、不自动使能或复位。

需要通过 ROS 目标位姿控制末端时，可使用新增的独立节点
[robot_cartesian_motion](robot_cartesian_motion/README.md)。输入 XYZ（米）、RPY（度），默认
线速度 0.01 m/s、角速度 3°/s，经 Mink 规划后输出 Rolling；无需运行网页服务。

## 目录

| 路径 | 内容 |
| --- | --- |
| `integ_operator_web/` | ROS 2 Humble 包（aiohttp 服务、网页静态资源、测试） |
| `robot_cartesian_interfaces/` | `MoveCartesian` Action：目标位姿、速度、反馈和取消结果 |
| `robot_cartesian_motion/` | 可独立启动的 Mink → Rolling 末端目标节点，复用当前规划库 |
| `deps.repos` | 构建依赖：`robot_interfaces` 的固定提交 |
| `compat.yaml` | 适配的 `robot_driver` 固定提交 |
| `tools/check_compat.py` | 检查两边固定的 `robot_interfaces` 一致，并给出模型提交 |
| `tools/pr_contract_gate.py` | PR 描述合同检查（与 robot_driver 相同） |

## 版本

- `compat.yaml` 固定一个 `robot_driver` 提交，它同时决定：
  - `robot_interfaces`：本仓库 `deps.repos` 必须固定同一个提交（CI 检查）；
  - 模型：`robot_driver` 的 `src/description/source-lock.yaml` 里的 `robot_description` 提交。
    目标机上网页叠加在 `robot_driver` 的安装之上，用的就是那份已安装的 `robot_description`。
  - 下面列出的内部接口的行为。
- 升级 `robot_driver` 时：改 `compat.yaml`；若它的 `robot_interfaces` 变了，同步改 `deps.repos`；
  跑 `python3 tools/check_compat.py` 与测试，开 PR。

## 使用的接口

公共接口（`robot_interfaces` 的 `contract/endpoints.yaml`）：
`/rt/capabilities`、`/rt/readiness`、`/diagnostics`、
`/joint_states`、`/rt/base/odom`、`/rt/battery/{left,right}/state`、`/rt/ultrasonic/channel1..8/range`、
`/rt/arms/set_control_mode`、`/rt/arms/rolling/state`、`/rt/arms/follow_joint_trajectory`、
在 `--vacuum-ros` 模式下，网页每 500 ms 读取同一份真空状态。设定与寄存器回读分开显示，过期或无效时回读显示 `—`。驱动的寄存器回读不能替代端子电压或转速实测。启动单泵不会改写调速电压。

左泵调用 `/rt/vacuum/left_pump/set_speed`，右泵调用 `/rt/vacuum/right_pump/set_speed`，电压范围为 0–5 V。驱动负责将电压换算为模拟量寄存器并回读确认。调速请求复用操作台控制权，网页只提交用户输入，不包含自动降速或恢复策略。



台架替代发送方（N-04、M-09 的约束里登记，与 Motion 互斥）：`/rt/base/cmd_vel`、
`/rt/arms/rolling/target_batch`（经 `robot_interfaces_rolling_client`）。

RT-Control 内部接口（不进公共仓库；行为以 `compat.yaml` 固定的 `robot_driver` 为准）：

| 接口 | 用途 |
| --- | --- |
| `/rt/enable`、`/rt/disable`、`/rt/reset_fault`（`rt_control_interfaces/srv/RtEnable`） | 底盘、机械臂与头部共用；仅显式操作触发。旧公共类型不能与新服务匹配，服务端与操作台须同窗切换或回退。 |
| `/controller_manager/list_controllers`、`/controller_manager/list_hardware_components` | 控制器与硬件组件状态 |
| `/controller_manager/get_parameters`、各控制器 `get_parameters` | 运行中的模型（`robot_description`）、关节列表、限位 |
| `/enable_manager/get_parameters`（`motion_groups`、`<组>.motion_joints`）、`/<enable_manager>/<组>/confirm_standstill` | 机械臂所在运动组的关节、停稳确认 |
| `/<controller>/controller_state`、`/<controller>/query_state`、FJT `/_action/status` | 手臂轨迹执行状态 |
| 诊断条目 `/robot/rt_control/enable_manager` | 使能状态与阶段 |
| `/plc/io_state`（`rt_control_interfaces/PlcIoState`） | `--vacuum-ros` 模式下仅订阅泵阀、压力、有效位和原始错误。类型由配套 robot_driver 安装提供，控制仍经 `/rt/vacuum/{pump,left_valve,right_valve}/set_enabled`。 |
| `/plc_io_modbus/battery/{left,right}/{power_off,replaced}`（`std_srvs/Trigger`）、`/plc_io_modbus/battery/power_off_state`（JSON 字符串，transient_local） | 电池 Key 断开与已更换确认；守卫由 PLC 节点执行（ELECTRI-273） |
| `/plc_io_modbus/pump/{left,right}/start`（`std_srvs/Trigger`）、`/plc_io_modbus/pump/state`（`std_msgs/UInt8`） | 只启动指定侧，PLC 核对另一侧保持不变。位 0 左、位 1 右、255 无效；没有可信状态时禁止单侧启动（ELECTRI-286）。 |

本版使用根目录的配套锁和 15 轴 Rolling 接口。`deploy/advantech-vacuum/` 是迁移前双泵验证版本的历史锁，只可与当时版本的 Web 配套回退，不提供本版所需的域内 `RtEnable`。调速周期回读还需核实驱动包含双泵 AO 周期采集功能。

## Yomk 控制台

控制台使用 YomkServerPy 2.6.5 组织进程内服务，界面统一为简洁深色布局。框架构建、模块边界与大型整机模型的显示缓存见 [Yomk 控制台](docs/yomk-console.md)。开始 colcon 构建前，先按该文档构建 `runtime.repos` 固定的框架并设置前缀。

## 构建与测试

```bash
mkdir -p ~/ws/src && cd ~/ws/src
git clone https://github.com/SevenovaHangzhou/robot_operator_web.git
vcs import < robot_operator_web/deps.repos
# 独立构建时只引入配套驱动的内部 IDL；已加载同版本驱动安装的工作区无需重复引入。
revision=$(python3 -c 'import yaml; print(yaml.safe_load(open("robot_operator_web/compat.yaml"))["robot_driver"]["revision"])')
git clone --filter=blob:none --no-checkout https://github.com/SevenovaHangzhou/robot_driver.git
git -C robot_driver sparse-checkout set src/interfaces/rt_control_interfaces
git -C robot_driver checkout --detach "$revision"
cd ~/ws && source /opt/ros/humble/setup.bash
rosdep install --from-paths src --ignore-src -r -y
colcon build --packages-up-to integ_operator_web
colcon test --packages-select integ_operator_web && colcon test-result --verbose
```

仓库工具：`python3 -m unittest discover -s tools/tests -t .`、`python3 tools/check_compat.py`、`ruff check .`。

## 部署（systemd 用户服务）

网页在叠加于目标机 `robot_driver` 安装之上的工作区里构建，带上 `deps.repos` 固定的 `robot_interfaces`；
`robot_driver` 提供模型与其余依赖。部署前确认运行栈的接口定义与固定提交一致（`compat.yaml` 的版本自动满足；
更旧的运行栈要逐文件比对它安装的 `.msg/.srv/.action`）。

```bash
# 1. 构建指定提交并切为 current（~/.local/share/robot-operator-web/releases/<commit>）
deploy/install.sh <commit> <robot_driver 安装的 setup.bash>
# 2. 本机配置：复制模板后逐项填写，没有默认值
mkdir -p ~/.config/robot-operator-web
cp deploy/robot-operator-web.env.example ~/.config/robot-operator-web/env
# 3. 安装并启动服务
cp deploy/robot-operator-web.service ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now robot-operator-web
```

升级：对新提交运行 `deploy/install.sh`，再 `systemctl --user restart robot-operator-web`；回滚同理指向旧提交。
`deploy/start.sh` 只读取环境文件中的值；`OPERATOR_WEB_VIEW_MODEL` 填该机型的模型文件（与 `robot_driver`
机型 manifest 的 `xacro_file` 一致）。页面功能与启动参数见 [integ_operator_web/README.md](integ_operator_web/README.md)。

## 关节目标碰撞提示

调整关节目标后，模型上方提示碰撞连杆或间距不足。“发送到目标”会独立复核。检查使用运行 URDF 的碰撞几何和机器的 `--jog-config` 中的机械臂及碰撞策略，依赖 `requirements-jog.txt`，无需开启 Rolling 运动。检查目标姿态下配置臂的自碰、双臂互碰及手臂与机身的碰撞，包含模型中的末端碰撞体。机身检查限于通过固定或受控关节与基座相连的碰撞体，沿用同一焊接体和直接相邻焊接体的排除规则。网格按凸包计算。运动沿途、独立活动的头部和车轮、外部障碍及未建模物体不在检查范围内。

检测到接触或重叠时，确认框提示“目标姿态会碰撞，是否确认继续运行？”。间距为正但低于配置余量时单独提示。取消或按 Esc 均不发送。确认时重新核对目标、档位、模型和碰撞结果，仍执行原控制权、使能、反馈与限位检查。未配置策略时明确提示未经检查，已配置但检查失败时拒绝本次发送。启用策略时，关节页 WebSocket 的 `execute` 必须携带 `preview`（`check_collision: true`）返回的 `target_review_id`。升级后请刷新旧页面。位姿、序列与末端运动入口保持原流程。

## 可选：末端控制子页面

原 18131 末端控制已接入同一服务的 `/jog`，与 `/arm` 共用登录、配置、反馈和互斥控制权。
保留 Mink → Rolling 连续点动、相对 XYZ/RPY、绝对位姿、完整机器人和 TCP 轨迹。
部署时安装 `requirements-jog.txt`，提供机器自身的 `--jog-config` 并显式启用 `--jog-motion-enabled`。
未配置时页面显示原因，原有页面不受影响。配置、链路与验证边界见 [末端控制](docs/cartesian-jog.md)。

## 可选：18141动作包接收

工作站发送正式实验包，机器人本地持久化后，操作员在 `/arm` 的“载入动作序列 · 来自18141”中选择并载入，再点击“播放收到的序列”。接收列表每5秒更新；载入不使能、不获取控制权、不运动。载入后目标、档位及停留锁定；普通位姿库和预设继续保留。停止、断线和控制权规则仍由原ArmConsole处理，当前不是断网自主执行。

接收端启用 `pose_library_sync` 后，进入 **位姿与序列 → 18141 接收列表 → 选择批次 → 确认模型兼容并整组载入 → 人工执行**。已核对的批次可直接整组载入。核对前请检查现场机器、标定、固定轴快照和目标值。执行前会预览并再次确认。退出批次即可返回原草稿。过期、位姿缺失或来源异常的批次归入只读历史记录。

- 接收组件 1.4.0 和 1.5.0 的 `received-pose-sequence/1` 导入记录由 18110 原生读取。保留部署中的 `sequence_library_sha256` 配置。未开启同步时沿用原功能。
- 登录后可读取 `GET /api/arm/received-batches`。只有持有控制权的操作员能通过原机械臂连接提交 `review_received_poses`。服务端核对原包和整组位姿，一次性更新兼容记录。共享同一位姿副本的批次会共享核对结果。
- 预览包只提供普通位姿副本，沿用 `preview_sequence` 和 `run_sequence` 的人工执行流程。接收、选择、核对和载入均不启动运动。正式实验包独立使用 `run_experiment_package` 和执行台账。两者的结果分开记录。

可选Python包 `robot-experiment-transfer` 由 [robot_dynamic_parameter_Identification](https://github.com/SevenovaHangzhou/robot_dynamic_parameter_Identification) 的 `toolchain/remote_execution` 构建。机器人不需要18141、MuJoCo或分析库。使用固定提交构建并核验wheel后安装到专用目录；设置 `OPERATOR_WEB_PYTHONPATH` 指向该目录，`ROBOT_EXPERIMENT_RECEIVER_CONFIG` 指向机器人本地接收配置。未设置接收配置时不导入依赖、不注册接收路由，原操作保持不变；开启时缺依赖直接报错，不静默降级。

部署配置和验证步骤见 [动作包交接](docs/experiment-transfer.md)。该扩展仅增加HTTP数据传输和既有WebSocket命令，不增加ROS/硬件接口。接收端只接受绑定当前模型、规划器、关节顺序、逐轴单位、档位和现场上下文的签名包；配置不同必须重新生成并审核，不能通过复制哈希解锁。
