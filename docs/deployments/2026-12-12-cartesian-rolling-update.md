# 末端笛卡尔模块同步新版 Rolling（2026-12-12）

## 版本与接口

本次基于操作台 main `f472147` 合入已有末端适配。固定依赖：

| 项目 | 提交 |
| --- | --- |
| robot_driver | `5fc7131ac71905445859b26fdcec6158c6155cb2` |
| robot_interfaces | `fb44c678593dd0c9fa6df4613a50b05095c01c6a` |
| robot_description（由 driver source-lock 指定） | `fe395bfbd0abeba7070dd2760f551284428189ab` |

driver 和接口均已发布提交，但新版候选尚未合入其 main；本记录不宣称上游发布或实机验收。
`compat.yaml` 与 `deps.repos` 使用完整 SHA。12-09 的历史候选记录保持原样，不能作为新版协议说明。

每点位置、速度均为固定 15 项，顺序由运行控制器和模型校验；现场配置是右臂 7、左臂 7、升降 1。
机械臂单位为 rad / rad/s，升降为 m / m/s。Mink 仅驱动选中机械臂；另一臂和辅助移动轴保持，
辅助轴轨迹使用 query_state 返回的保持指令，反馈仍须完整。15 轴模式必须有原生单位的
position_margins 逐轴数组，不能从旧标量推导。

M-09 的 points 改为无界序列；不再使用 MAX_POINTS=256。buffer_capacity=0 表示没有可选点数
限制；正值仍限制包含保留前缀的源。启用队列时还读取 queued_source_input_point_capacity，
它是所有待处理输入的总预算；客户端不能据此推算当前剩余量。上游 Advantech 配置为输入
65536 点、就绪块 8192，网页和独立节点继续按小窗口补轨，不积累整段历史点。

原生发送绑定必须重编，暴露 AXIS_COUNT 及 POINTS_BOUNDED=False。缺少元数据、轴数不同、
或仍为有界序列时，在模式切换、保持查询及发布前拒绝。旧固定 14 轴及旧固定 15 轴/有界
256 点二进制均不能与新接口混用；网页、独立节点、接口和驱动必须作为同套制品升级/回滚。

保留连续三次曲线的精确位置/速度极值、加速度、jerk、C2 接缝及碰撞检查。删除客户端旧恒减速度
停车估算，由新驱动从当前指令 q/v/a 生成 jerk 停车并执行位置保护。STOP_POSITION_GUARD=7
显示“位置保护停车”；队列预算、工作线程、候选构建、提交失败等新拒绝原因分别呈现，不自动重发。
独立 robot_cartesian_motion 节点直接复用这些实现，目标位姿和默认速度输入契约不变。

## 本轮验证

证据目录：`/tmp/robot-web-rolling-update-20261212/`。全部运动仅在 localhost 隔离域中执行。

- 三包重新构建：integ_operator_web、robot_cartesian_interfaces、robot_cartesian_motion。
- Python：688 项、11 项子测试通过；覆盖直接/队列模式，10 / 50 mm/s、左右臂、15 项保持及
  余量验证、旧发送库拦截、独立节点 Gateway、共享互斥和自动选模。
- ROS Action：2 项通过；消息发布、状态订阅、原生绑定 3 组 CTest 通过，绑定实收 4097 点，
  验证完整数组、epoch / sequence / ACK / final / reset 及错误数组长度拒绝。
- 前端：58 项通过；Ruff、shellcheck、仓库工具 unittest、git diff --check 通过。
- tools/check_compat.py 联网检查通过，确认接口 pin 一致及上述模型 source-lock。
- 完整链路：网页 WebSocket → Mink → 原生 RollingSender → 当前 Rolling 插件 → MuJoCo
  MotorSystem → joint_states，14 个场景通过。包括左臂六方向、长按 5 秒、松手同向重启、
  反向、右臂 50 mm/s 往返、相对 XYZ/RPY、绝对 XYZ/RPY、丢失心跳后停车。
- 此次物理仿真捕获 314 批 / 6594 点，每批 21 点且每点 15 项；观测到的序列递增，驱动
  拒绝码均为 0。升降指令保持约 -0.2 m，速度在浮点误差 1e-12 m/s 内为零。

仿真限制：桌面没有 SCHED_FIFO，仅仿真将 maximum_controller_period_ms 和
queued_source_ready_guard_ms 设为 20 / 20；上游现场配置的 2 / 4 ms 未改动。
物理模型采用零重力实验场景，不验证负载或重力补偿。辅助轴物理伺服反馈存在约 ±6.4 mm
波动，本轮只确认保持指令正确，不将仿真结果当作升降定位精度验收。完整链路通过 WS 接口
驱动，不包含浏览器 GPU 渲染性能验收。

首次测试程序切臂时让旧 epoch 心跳的拒绝结束了心跳任务，随后触发 input_timeout。
修正测试程序跨 epoch 的心跳处理后，全场景通过；没有放宽产品的输入超时、反馈或接管阈值。
心跳丢失用例的 input_timeout 是预期停车结果。

## 部署边界

本轮工控机 192.168.0.23 的 SSH 不可达，未部署、未重启远端服务，未对真机使能、复位、
发送轨迹或切换控制器。现场恢复后，需先读取当前制品及控制会话，确认新版无界 15 轴接口
已随驱动部署，再编译匹配的发送绑定并更新网页。不得只覆盖 Python 文件来跨越消息 ABI。
