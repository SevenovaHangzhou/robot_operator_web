# 远端末端网页更新，2026-12-04

入口为 `http://192.168.0.23:18110/jog`，systemd 用户服务 `robot-operator-web.service`。
当前发布目录为 `/home/sev_v3/.local/share/robot-operator-web/releases/cartesian-speed-20261204-r2`。

在原 `cartesian-lift-20261203-120216` 安装副本上更新六个文件：

- `cartesian/real_source.py`：连续速度响应 200 ms → 20 ms，按原始直线修正横向误差。
- `cartesian/real_distance.py`：有限目标每个 20 ms 路径点最多三次 IK 校正；原路径精度、碰撞和动态限制保留。
- `arm/jog.py`、`web/jog/jog.mjs`：传播并显示运行栈的仿真标识。
- `web/jog/model-view.mjs`、`web/mesh_loading.mjs`：限制模型加载并发、按需渲染。

保留现场控制权持有者显示、日志站、其他页面及原生 RollingSender。未部署或启动独立笛卡尔
Action 节点。没有替换机器人模型、碰撞网格、驱动或运动参数；本轮不包含模型网格制品更新。

复制发布目录后发现原 `install/setup.bash` 内包含旧绝对路径，首次切换的资源哈希检查因此失败。
已修正新目录的 Python/ament 前缀，重新检查各页无人持有控制权、运动请求为空、反馈静止后，
再次只重启网页，确认实际导入和资源均来自新目录。原发布目录保持完整，可以回滚。

验证：

- 上轮完整本地 Python/ROS 测试及仿真结果见独立节点 0.1.1 r2 制品；本轮 26 项前端检查通过。
- 使用远端当前模型、运行控制器参数和只读关节反馈离线构建候选；控制范围 15 轴，Rolling
  14 轴，升降轴固定保持。候选碰撞策略沿用 30 mm / 120 mm / gain 0.05，未完成实机验收。
- `/`、`/arm`、`/jog` 和新增静态模块返回 200；返回资源 SHA256 与发布清单一致。
- 网页 PID 为核验时的 `56534`，真机运控 PID `18114`、进程启动标识和两份参数文件哈希在
  部署前后相同。原生发送库、jog 配置和原发布安装文件哈希不变。
- 未发送运动、使能、复位或模式切换请求；控制模式仍为 JTC。

部署完成时 JTC 空闲证据不足，共享资源为 `unverified`，无人持有控制权。此状态在更新前已存在；
末端运行时因此等待“释放控制权并确认停稳”，不能宣称键盘已接管或真机运动验收通过。
本轮未通过控制器切换或放宽准入来解除该阻塞。

制品根目录保存 `SHA256.json`、`offline-model-result.json`、`deployment-result.json` 和
`backup/`。原服务覆盖文件位于 `backup/30-cartesian-subpage.conf`；回滚需要先确认无控制会话，
恢复该覆盖文件后仅重启网页。原目录及其 Python 依赖继续保留。
本地操作证据位于 `/home/zlz/.cache/codex-work/web-remote-20261204`；本轮未提交或推送 Git。
