# 功能优化远端发布 · 2026-12-08

现有入口：`http://192.168.0.23:18110/arm`；用户服务：`robot-operator-web.service`。
用户明确授权在同事停止使用后直接部署和测试。本次发布的是完整控制台。

发布目录：`/home/sev_v3/.local/share/robot-operator-web/releases/functional-optimization-20261208-r1`。
前一版本 `yomk-console-20261208-r1` 完整保留；新版本通过符号链接复用该版本的 Yomk 2.6.5、Python 依赖和 43 个网格显示缓存，因此回退版本目录不得删除。

## 发布范围

以刚导出的现场安装为基线，合入本轮功能优化及断线修复，共 36 个文件。包含 JTC / Rolling 显式选择、序列草稿与预览、位姿身份核对、头部终态、请求等待与操作历史、数据质量、快照和几何缓存、只读部署诊断。

保留现场 IP/18110、Domain 77、CPU 亲和性 `0,2,4`、模型、配置、原生发送扩展和轨迹算法。本地已有的停止轨迹实验、混合轴限速配置及实验包接收功能未随本次发布带入。末端运动仍为现场已有观察配置。

原有 schema 1 位姿共 3 个，原文件 SHA256：
`109ffc3d065a5a6ef1f7c3f8b680111af8897f2f4fedadc9c52920e823c629a6`。
已复制到新发布的 `backup/arm_console_poses.json`；部署前后原文件内容一致。新页面提示先人工核对旧位姿。现场尚无权威 `robot-id`，未用 IP 或关节名称代替机器/标定身份。

修改文件前后 SHA 在远端 `patch/manifest.json`，安装结果 SHA 在 `SHA256.json`。完整基线、覆盖文件和配置哈希在 `backup/`。本地准备证据在 `/tmp/operator-functional-deploy/`；没有提交或推送 Git。

## 验证和修复

- 远端真实依赖与候选安装 **234 项离线测试通过**，使用假驱动，没有在测试中启动 ROS 节点或操作硬件。覆盖模式服务、状态、头部、序列、位姿身份、认证、错误反馈、缓存和控制权。
- 初次远端回归暴露了 aiohttp 3.8 请求取消竞态：断线清理排队等待线程时，请求取消会同时取消清理。修复为持有独立清理任务并屏蔽请求取消，保留原停稳确认规则。新增确定性用例在修复前失败、修复后通过；本地机械臂/末端页面 27 项测试通过。修复同时写回源码。
- 本地复制的部署测试中，混合轴单位用例使用现场 Gear 配置，保留米/毫米和轨迹终点断言；未注入尚未发布的 `prismatic_limits` 配置字段。
- 认证后的 HTTP 页面、模型接口和五路 WebSocket 可读；所有修改的静态资源响应 SHA 与候选一致。共享模型兼容检查通过，显示缓存继续使用。
- 新网页 PID 为 `136957`，由旧 PID `4318` 切换；新进程核验约 2.8 秒后通过，期间模型异步准备曾短暂返回 503。
- 运控 PID `94010`、启动标识 `487529`、主机 boot ID 和两份控制参数 SHA 均未改变；没有重启运控栈。原版本与现场配置哈希未改变。
- 最终服务 `active/running`，新服务 `NRestarts=0`；日志未发现请求未捕获异常或断线清理失败。Python 编译、Ruff 和 `git diff --check` 通过。
- 用户补充明确授权后，使用现有站点令牌完成实机浏览器登录，只读核验状态、机械臂、末端和底盘页面。JTC/Rolling 在未获取控制权时正确禁用；原有 3 个位姿显示身份核对提示，关节显示度/毫米；底盘输出与实测分列，缺数据和未配置映射如实显示。部署诊断成功导出。没有获取实机控制权或发出设备操作。

## 现场故障与验收边界

第一次切换检查在重启网页前中止：现场从早先的 ENABLED/JTC/idle 进入 `FAILED / motion_fault`，控制器模式为 unknown，资源为 unverified。旧网页日志站记录时间为 **19:17:44.308**，关联 EtherCAT、cycle_overrun、WKC、反馈过期及从站离开 OP 等事件；这里只记录已有证据，没有对根因作出结论。

随后只读确认故障禁动、机械臂 JTC 不活动、头部 `motion_allowed=false`，且无网页控制权持有者、在途动作或使能请求，才执行网页服务更新。此依据不代表物理停稳验收。故障在新版本中继续如实显示，没有复位或掩盖。

本次主动验证未获取实机控制权，也未请求模式切换、使能、复位或运动。网页退出仍按既有实现发布底盘零命令；本次没有修改该停机行为。实机 JTC/Rolling 切换及运动未验收，当前受既有故障阻塞，恢复由操作员按现场流程完成。

## 回退

先确认无人持有网页控制权、无在途动作，且现场状态允许重启网页。恢复本次备份的覆盖文件：

```bash
cp /home/sev_v3/.local/share/robot-operator-web/releases/functional-optimization-20261208-r1/backup/30-cartesian-subpage.conf \
  /home/sev_v3/.config/systemd/user/robot-operator-web.service.d/30-cartesian-subpage.conf
systemctl --user daemon-reload
systemctl --user restart robot-operator-web.service
```

仅回退网页，不操作运控栈。若之后人工核对或编辑了位姿，先另存当前文件；不要自动覆盖为部署前备份。
远端记录包含 `verification.log`、`verification-initial-failed.log`、`deployment-result.json`、`after-observe.json` 和 `final-check.json`。

## 紫蓝外观恢复与后续只读验收（19:42–19:49）

用户反馈希望恢复之前紫蓝界面及模型反光。本次调整 6 个静态文件：
`web/common/base.css`、`web/arm/style.css`、`web/style.css`、`web/jog/jog.css`、
`web/arm/viewer.js`、`web/status/stage.js`。恢复紫蓝背景、紫色控件强调色和模型区渐变；
模型维持原有金属度/粗糙度，使用偏紫的环境光、紫色补光和蓝色轮廓光。
现有简洁布局、状态语义颜色、显示缓存、网格和控制逻辑保持原有实现。

6 个资源经逐个 SHA 对照后原子替换，更新前文件备份到远端
`backup/violet-blue-appearance/`；`appearance-update.json` 保存前后 SHA，
`SHA256.json` 同步为热更新后的安装内容。网页 PID 仍为 `136957`，未重启服务。
HTTP 返回内容与新 SHA 一致；两份 JS 语法及 `git diff --check` 通过。
这是显示修改，没有为它重跑与本次修改无关的硬件或 Python 全量测试。

登录后观察到现场已为 ENABLED、JTC 激活、控制权 idle；这不是本 Agent 发出的使能或恢复动作。
导出的诊断仍提示机器标识、旧位姿核对、状态关节映射和若干传感器数据尚不完整；末端维持观察模式。
状态页 43 个网格在本次缓存命中刷新中，解析/加载约 363 ms、首帧约 595 ms（1061×1087、像素比 1）。
这是热加载样本，不是冷加载、GPU 对比或跨网络性能承诺。

浏览器未记录 JS 错误或警告。服务日志记录到一次离开状态页时的
`ConnectionResetError: Cannot write to closing transport`，位于状态快照发送；
属于连接关闭与最后一次推送竞争，页面重连和实时显示已验证正常，当前未部署该日志问题的修复。
此项如实保存在 `appearance-verification.json`，没有将其写作“日志零异常”。

本地证据：`/tmp/operator-violet-appearance/`，包括更新清单、HTTP 验证、诊断导出和
`arm-violet-preview.jpg`。临时登录令牌已删除；没有提交或推送代码。
