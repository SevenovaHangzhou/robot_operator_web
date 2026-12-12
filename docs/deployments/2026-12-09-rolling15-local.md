# Rolling 15 轴本地适配（2026-12-09）

## 接口来源

已读取「V3 Rolling 控制接口与测试」会话
`01a190bb-de84-7081-bdca-efb563950963` 的部署交接。其 2026-12-08 候选已安装到工控机：

`~/Robot_sev/runtime/candidates/rolling15-main-43503c5-20261208`

本轮只读取得现场运行 URDF 和 `runtime/generated/advantech_full-real/controllers.yaml`。
取得时控制进程 PID 为 46057。所有新程序编译、求解和 DDS 测试均在本机完成；本轮没有
更新远端网页或控制栈，没有切换控制器、使能、复位或发送真机运动。

## 适配结果

- 现场顺序为 `right_joint1..7`、`left_joint1..7`、`updown`；每点位置和速度都是固定 15 项。
- 机械臂单位 rad、rad/s，升降单位 m、m/s；不自动补齐旧 14 项数据。
- Mink 只驱动选中机械臂，另一臂和升降保持。升降每点发送 `query_state` 提供的保持指令
  和零速度，实测反馈仍必须完整。升降不会参与末端 XYZ / RPY 求解。
- 读取原生单位的 `position_margins` 15 项数组；15 轴模式拒绝标量、缺项、非有限值和
  负余量。现场机械臂余量 0.05 rad，升降余量 0.02 m；未修改这些参数。
- 绑定提供由 C++ Point 类型推导的 `Sender.AXIS_COUNT`。轴数不匹配或旧绑定缺少该字段
  时，先于控制器模式切换、保持查询及发布返回 `jog_wire_mismatch`。
- 保留原 epoch、sequence、未来接缝替换和 final 协议。单批 256 点上限仍适用，连续按住
  通过受 buffer/horizon 限制的小窗口持续替换；不会累积成一批无限增长的轨迹。
- 独立 `robot_cartesian_motion` 节点复用相同模型和发送适配，无需增加另一套规划器。
- 第 15 轴的拒绝诊断按运行轴序匹配，不再因固定 14 轴判断丢失升降错误证据。

## 验证与制品

构建目录：`/tmp/robot-web-rolling15-20261209/`。

使用上游 `rolling-main-15-axis-20261208/candidate-fixed15-complete/` 的接口及客户端 overlay，
构建 `integ_operator_web`、`robot_cartesian_interfaces`、`robot_cartesian_motion` 三个包。
未将候选加入系统默认 ROS 环境。

已验证：10 / 50 mm/s、左右臂、超过 256 点的连续补轨与减速停止；每个点都保持完整
15 项，升降保持非零查询指令且速度为零。XYZ 目标及相对 RPY 路径、逐轴余量拒绝、
完整升降反馈要求、独立节点 Gateway、共享互斥及自动选模均有离线回归覆盖。

localhost DDS 测试使用独立域：217（消息发布）、218（状态订阅）、219（原生 Rolling
绑定）、221（独立节点 Action）。绑定实收验证包含非零末轴位置，拒绝错误数组长度，
并验证 epoch / sequence / ACK / final / reset；没有连接域 77。

现场真实 URDF 和当前控制参数已在本地完成 15 轴 Runtime 构建，确认辅助固定轴为
`updown`；碰撞检查对为双臂 64 对、左臂自碰 20 对、右臂自碰 20 对。此检查没有进行
实机运动验收，原碰撞覆盖范围未扩大。

最终通过 567 项 Python 测试和 11 项子测试、2 项 ROS Action 测试、3 组 ROS 传输 CTest、
8 组前端脚本检查及 Ruff。现有正式 pin 的兼容检查使用本地缓存的精确 driver 提交通过；
该结果不代表尚未发布的 15 轴候选已纳入正式 pin。汇总为 `validation-summary.json`。

本地测试结果及只读模型记录位于上述构建目录中的 `pytest.log`、`field-model-validation.json`
和各包 `build/` 测试结果；输入快照为 `remote-model-config.json`。

## 正式版本边界

上游候选基于 robot_driver `43503c54128b746389b8e38527fb6a9c8d0e1945`、
robot_interfaces `35ac712b9feb8906ff0079ad5b3d082606c4621f`，并包含尚未提交的固定
15 轴修改。以上基础提交本身不代表完整候选，不能用它们冒充已发布的 15 轴版本。

本库 `compat.yaml` 与 `deps.repos` 保留现有已发布完整 SHA。正式发布仍需上游提交候选、
取得实际包含接口变化的提交，并一起更新这两个 pin、重新执行兼容检查。部署时必须使用
同套 15 轴接口重编原生发送库；仅同步网页和 Python 文件不能完成 ABI 升级。
