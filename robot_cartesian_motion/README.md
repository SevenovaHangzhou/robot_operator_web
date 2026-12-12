# 独立末端笛卡尔节点

`robot_cartesian_motion` 不启动或连接网页。它复用 `integ_operator_web` 包中的纯规划库、
运行配置发现、停稳查询和官方 RollingSender 绑定；需要安装该库，但不需要运行 18110。
一个可执行程序内部复用反馈桥与原生 Sender 的辅助 ROS 节点，不启动额外控制进程。

```text
MoveCartesian Action：arm + frame_id + XYZ(m) + RPY(°) + V(m/s) + 角速度(°/s)
  → 运行 URDF / 实测关节 / Rolling 包络 / 保持指令
  → Mink 全路径预检、碰撞与关节动态限制
  → C2 连续未来窗口（有界缓冲，按 ACK 替换后缀）
  → 官方 RollingSender → /rt/arms/rolling/target_batch → Rolling → 电机
```

## 输入、默认值与结果

Action：`/cartesian_motion/move`，类型 `robot_cartesian_interfaces/action/MoveCartesian`。

| 字段 | 含义 |
| --- | --- |
| `arm` | `left` / `right`，必须属于当前运行轴集合 |
| `frame_id` | 部署 `jog_config` 中的规划基座；不执行隐式 TF 转换 |
| `xyz` | 三个绝对 TCP 坐标，单位米 |
| `rpy` | 绝对 roll/pitch/yaw，单位度；固定轴 XYZ，矩阵 `Rz(yaw) Ry(pitch) Rx(roll)` |
| `v` | 平移速度上限，m/s；省略或 0 使用 **0.01 m/s（1 cm/s）** |
| `angular_velocity` | 旋转速度上限，°/s；省略或 0 使用 **3°/s** |

两种运动同步完成，采用零起止速度与加速度的进度曲线及最短 SO(3) 旋转。
受关节动态限制时会整体降速；速度参数是上限。原模块单次平移上限 **100 mm**，规划预算
600 秒，仍保留。目标既可同时平移与旋转，也可将另一部分填入当前实测位姿以保持它。
RPY 每项限定在 [-180°, 180°]；内部使用旋转矩阵/SO(3)，不直接线性插值欧拉角。

默认最大输入速度为 0.05 m/s、5°/s，由节点参数明确配置；不使用网页离散档位。
返回 `success/error_code/message/stopped/position_error_m/orientation_error_deg`。
只有 Rolling 正常终态、控制器停稳、反馈新鲜且实测 TCP 满足容差后才报告成功。
默认验收容差 1 mm、0.5°，可在节点配置中修改，不改变控制器的跟随误差包络。
反馈包含阶段、实测 XYZ/RPY、已发送序号和指令时间进度；进度不是实测到位精度。

节点一次只接受一个目标，不排队、不抢占、不在失败后自动续跑。Action 支持取消，
`/cartesian_motion/stop` (`std_srvs/srv/Trigger`) 也可请求减速；停车确认以结果 `stopped` 为准。
`/cartesian_motion/status` (`std_msgs/msg/String`) 发布最近一次结果。

## 构建和启动

将本仓库作为 colcon 源码的一部分，安装根目录 `requirements-jog.txt` 中规划依赖。
沿用 `compat.yaml/deps.repos` 的接口版本，不另外实现 Rolling 协议。

```bash
source /opt/ros/humble/setup.bash
source /路径/robot_driver/install/setup.bash
python3 -m pip install -r /路径/robot_operator_web/requirements-jog.txt
colcon build --packages-up-to robot_cartesian_motion
source install/setup.bash

# 按现场配置设置 ROS_DOMAIN_ID、DDS 和非实时 CPU，不自动选择设备环境。
ros2 run robot_cartesian_motion cartesian_motion_node --ros-args \
  --params-file /路径/robot_operator_web/robot_cartesian_motion/config/node.yaml \
  -p arm_config:=/现场路径/arm.yaml \
  -p jog_config:=/现场路径/jog.yaml
```

`arm.yaml` 使用现有操作台运动策略结构，`jog.yaml` 使用已有明确的基座、TCP、方向参考系和
碰撞参数，结构见仓库 `docs/cartesian-jog.md`。节点从运行栈读取 URDF、轴集合、限位和反馈，
支持双臂、仅左臂、仅右臂，以及完整控制范围中固定保持的辅助升降轴；不合成缺失反馈。

启动本节点前关闭其他向同一 Rolling topic 发布的入口，例如开启末端输出的网页服务。
本节点在启动目标和持续运动时检查目标 topic 仅有本节点一个发布者，多发布者报
`publisher_conflict`。该检查不等于跨进程分布式锁：现场应只保留一个运动发布入口，
不可同时用独立 JTC 客户端绕过它。启动节点本身不使能、不复位、不发轨迹；只有有效 Action
目标才会在已使能、反馈新鲜并确认停稳后，通过公开模式服务选择 Rolling。

## 调用示例

以下仅说明接口；目标必须由现场操作员根据当前实测姿态填写。

```bash
ros2 action send_goal /cartesian_motion/move robot_cartesian_interfaces/action/MoveCartesian \
  "{arm: left, frame_id: '<现场规划基座>', xyz: [<x米>, <y米>, <z米>], rpy: [<roll度>, <pitch度>, <yaw度>], v: 0.01, angular_velocity: 3.0}" \
  --feedback

ros2 service call /cartesian_motion/stop std_srvs/srv/Trigger '{}'
```

取消会优先发送经过校验的减速尾段。连接、反馈、碰撞、求解或 Rolling 异常时停止补窗，
由运控已有超时制动负责停车；节点等待控制器终态和 EnableManager 停稳证据。
若无法确认停车，结果为 `stop_unconfirmed`，节点保留执行栅栏并拒绝新目标，需现场处理。
这是有限目标节点，执行不依赖浏览器焦点、键盘长按事件或 400 ms 键盘保活。
节点每 100 ms 核对反馈与空闲/停车状态，不依赖网页刷新来恢复下一次目标的执行条件。

碰撞覆盖范围和几何近似沿用现有模块，不扩展为环境/躯干/工具的完整避障。

## 离线验证

```bash
PYTHONPATH=integ_operator_web:robot_cartesian_motion \
  python3 -m pytest robot_cartesian_motion/test/test_motion.py
# 构建并 source 接口后，在回环隔离域运行 Action 收发测试：
ROS_LOCALHOST_ONLY=1 ROS_DOMAIN_ID=221 \
  python3 -m pytest robot_cartesian_motion/test/test_action.py
```

验证覆盖默认速度与单位、输入拒绝、双臂独立目标、实际 Mink 预检、累计超过 256 点的有界续轨、
取消减速、Rolling 拒绝、停车未确认栅栏，以及 ROS Action 的反馈、取消和并发拒绝。
此源码交付不代表实机运动验收；不自动部署到工控机。

## 2026-12-04 第二版

同步当前共享笛卡尔库，包括连续方向控制的 20 ms 响应时间与直线横向误差校正。
有限绝对目标仍通过 `RealDistanceSource` 全路径预检和时间参数化，不使用键盘连续追踪算法。
补齐独立节点的后台空闲状态核对，验证启动后与停车后的再次执行；默认速度仍为
0.01 m/s、3°/s，最大平移输入仍为 0.05 m/s。
有限目标每个 20 ms 路径点最多执行三次 IK 校正，减小高速下单步线性近似产生的曲率误差；
仍对实际插值曲线执行原有精度、碰撞与动态限制检查。修复 ROS Humble 在成功/失败日志级别
切换时丢失 Action 结果的问题，失败仍返回原始错误码和停车确认。

模型与驱动由运行栈提供，本包不内置旧模型或协议模拟器。模型显示的轻量网格与按需渲染修复
随共享包交付，独立节点执行本身不依赖浏览器或 MuJoCo 动力学。


### 15 轴 Rolling

节点复用统一操作台的模型、Mink 规划和 Rolling 发送适配，支持匹配编译接口的双臂加辅助
移动轴配置。每点显式发送 15 项；辅助轴采用控制器保持指令并持续发送零速度，XYZ / RPY
目标只驱动所选机械臂。辅助轴完整实测反馈仍用于碰撞与起点检查。

固定 15 轴接口必须重新编译 `integ_operator_web` 的 `_rolling_sender`；仅替换 Python
文件不能升级消息 ABI。模型限值读取原生单位的 `position_margins`，拒绝缺项或无效数组。
依赖版本已锁定到上游已发布的候选提交（尚未合入上游 main），本地验证说明见
[新版接口适配记录](../docs/deployments/2026-12-12-cartesian-rolling-update.md)。

当前 M-09 点序列无固定 256 点上限；节点读取控制器缓冲/队列输入预算，仍按有界窗口持续补轨。
`buffer_capacity=0` 按不限制点数处理。停车采用驱动的 jerk 停车及位置保护；节点不会复制旧
恒减速度可停证明，拒绝或停车后不自动重发。
