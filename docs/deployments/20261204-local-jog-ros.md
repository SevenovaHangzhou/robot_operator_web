本地末端键盘联调记录，2026-12-04。

入口为 `http://127.0.0.1:18131/jog`，令牌 `mock`。保留网页键盘入口，实际链路为统一操作台 `/ws/jog` → 共享机械臂控制权 → Mink → CurrentStream 连续补窗 → 原生 RollingSender → 当前 ROS Rolling 控制器 → GenericSystem 关节反馈。网页三维模型和 MuJoCo 原生窗口消费同一份反馈。独立笛卡尔 Action 节点没有加入本次链路。

使用 `/home/zlz/Desktop/ing_obj/frame/robot_driver_main_review` 当前工作树编译 `ctrl_trajectory_pipeline`、`ctrl_rolling_trajectory`、`ctrl_enable_manager`。HEAD 为 `ca3c9123d184c403dbca98dd37cfaa170bd67ef8`；工作树源码和安装库的逐文件 SHA256 在本机制品 `build-evidence.json`，并已核对运行进程实际加载的是这些库。不能将有工作树改动的构建等同于仅该 Git 提交的发行版。robot_interfaces 与驱动固定版本一致；联网兼容检查超时后，已用本地 Git 固定提交内容完成相同的 pin 检查。

模型取自同级 `robot_description/urdf/robot_alfav3_mobile.urdf`，源 SHA256 为 `51c9946cb3affa1cbba036a716d2fcb37f2b2677e5bac38d3dbaba4f20251713`。当前 MuJoCo 转换报告及显示网格 manifest 均对应此源哈希。仿真运行 URDF 仅替换 visual 网格 URI、添加显式 mock ros2_control；关节、TCP、限位、惯量和碰撞定义保留。网页显示与后端 TCP 对齐误差小于 0.000001 mm，原生 MuJoCo 与独立 URDF FK 核验也小于该值。

这次定位并处理了三项问题：

- 旧 `start_sim.sh` 启动的是无 ROS 协议模拟器，未运行当前驱动；物理仿真关闭重力补偿后有约 123 mm 静态持重偏差，起步即触发跟随保护。新默认入口使用当前 ROS 控制链，历史入口需显式加 `--legacy-protocol`。
- 原始整机网格约 601 MiB，在软件渲染浏览器中曾出现数秒卡顿。采用权威模型已有的轻量 visual 缓存、限制并发网格解析、按需重绘，保留控制模型和碰撞定义。页面明确标识本地仿真。
- 高速测试发现客户端速度响应及横向误差累计问题；连续源响应由 200 ms 改为 20 ms，平移目标沿初始直线推进并修正横向偏差。关节 q/v/a 限制、C2 接缝验证和碰撞检查继续执行。新增弯曲七旋转轴模型回归，旧响应参数会使该回归失败。

实际浏览器键盘测试使用 Chrome 桌面模式，三维模型正常加载。5、10、20、30、50 mm/s 各正反方向按住约 3 秒，均可松键停车、再按反方向起步，没有运动异常退出。以下速度由关节反馈经 URDF FK 得到的 TCP 位置，在稳态区间按时间拟合，单位 mm/s；不是物理测速结果。

| 选择速度 | 正向稳态 | 反向稳态 |
| --- | --- | --- |
| 5 | 5.038 | 4.965 |
| 10 | 10.068 | 9.916 |
| 20 | 20.244 | 19.902 |
| 30 | 30.374 | 29.983 |
| 50 | 50.754 | 49.774 |

修复前，50 mm/s 同类测试约为正向 57.19、反向 47.52 mm/s，且有明显横向漂移；纯 Mink 离线回放也可复现，因而不能归因于网络。修复后的额外长按测试中，50 mm/s 正反方向各按住约 5 秒，分别移动 260.50、256.98 mm，稳态速度 50.296、50.185 mm/s，均保持接管，松手后减速尾段正常完成。

迁移期间还验证了左臂连续按住 12 秒、松手后相同方向再次按下，以及右臂连续按住 30 秒、单会话超过 300 次补窗。只读 ROS 抓包观测到的批次最多 21 点，256 点约束作用于每批，不是按键累计寿命。最终版本通过主动丢弃客户端 heartbeat 的故障注入：服务端记录 `input_timeout`，退出接管、完成停车；不会自动续跑。

验证结果为 64 项 Python 回归、22 项前端测试通过，另有实际浏览器运动、模型对齐、运行库路径和源码哈希核验。速度拟合及原始反馈见本机制品目录的 `speed-check.json`、`fast-hold-check.json`、`watchdog-check.json`；这些测试日志包含中间尝试，检查结果应以本记录说明的各独立场景为准。

本机制品位于 `/home/zlz/.cache/codex-work/cartesian-ros-sim-20261204`，旧工具 `.runtime/current-ros-sim` 指向它。启动：

```bash
/home/zlz/Desktop/ing_obj/tool/18131-gripper_end_move_handle/script/start_sim.sh
# 不开原生窗口，或指定其他本地端口；启动前先退出已有实例。
/home/zlz/Desktop/ing_obj/tool/18131-gripper_end_move_handle/script/start_sim.sh --headless --port 18133
```

仅本机回环网络，ROS Domain 220；显式检查唯一硬件插件为 `mock_components/GenericSystem`，由仿真启动器执行 mock 使能及 Rolling 模式选择。桌面控制周期为 4 ms，本地 Rolling 周期参数为 nominal 4 ms、maximum 20 ms、quantization guard 4 ms，区别于实机 1 kHz 策略。JTC 已加载，Rolling 激活；同一时间只有网页发布 Rolling。碰撞策略沿用候选参数 30 mm / 120 mm / gain 0.05，只覆盖双臂互碰及臂自碰撞。

当前是功能联调：GenericSystem 跟随关节指令，MuJoCo 只显示反馈，不验证负载、接触和电机动态；重力补偿关闭。本次未连接、部署或操作远端真机，也未提交或推送仓库。
