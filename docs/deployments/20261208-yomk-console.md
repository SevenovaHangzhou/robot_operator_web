# Yomk 控制台远端部署，2026-12-08

入口：`http://192.168.0.23:18110/`。用户服务：`robot-operator-web.service`。
发布目录：`/home/sev_v3/.local/share/robot-operator-web/releases/yomk-console-20261208-r1`。
上一个版本：`field-merge-20261204-manual-r1`，完整保留，可以回滚。

本次在现场安装副本上合入 28 个文件的 Yomk、界面和显示缓存改动，保留现场控制权持有者显示、
JTC/Rolling 手动切换、关节/末端共享模型、TCP 叠加与日志站链接。现场未配置的实验包接收功能未带入。
每个修改文件的前后 SHA 保存在发布目录 `patch/manifest.json`，最终安装 SHA 在 `SHA256.json`。
本地工作树的其他已有改动没有整仓覆盖现场。未提交或推送 Git。

YomkServerPy 2.6.5 从 `runtime.repos` 固定源码在远端独立编译，安装到该发布的 `runtime/`；
依赖安装到该发布的 `runtime-deps/`。沿用现场 housekeeping CPU 亲和性并以 nice 19 构建。
没有安装系统软件，也没有重建、替换运控或原生 RollingSender。不是完整 ROS overlay 重建验收。

## 模型与缓存

现场运行模型 SHA256：`b41ed4634b894a4676b0a0df75e424a54c0cf5ced4497a4fad67adab9df3d0d3`。
已安装 `urdf/robot_alfav3_mobile.urdf` SHA256：
`c1b7c47197332664fa6df61a247373e650e41a9c1cd291a7fb8086156a025952`。
两者逐关节定义和逐 link visual 的 XML 规范化比较一致；原始 XML 的其他内容不作为同一文件声称。

43 个 STL 的路径和源内容 SHA 与本地已生成的缓存完全一致，因此复用派生 STL/gzip，
重新生成绑定现场 URDF SHA 的 manifest，并记录原 manifest SHA。远端启动重新校验 URDF、
全部源 STL、派生 STL 和 gzip。原 URDF、mesh、控制模型及碰撞模型均未改动。

部署显式设置 `OPERATOR_WEB_VIEW_MODEL=urdf/robot_alfav3_mobile.urdf`，
`OPERATOR_WEB_EXTRA_ARGS` 增加该发布的 `--view-mesh-cache .../display-cache`。
未增加 `--jog-motion-enabled`；末端入口继续为现场既有 `real-observe` 模式。

浏览器验收发现状态页的包 URI 映射遗漏 `robot_description`，已修正 `web/status/stage.js`，
以原子替换更新静态文件，无须重启服务。独立末端页也使用共享的版本化缓存 URL。

## 测量和验证

在同一本机连接远端 HTTP，使用同样的认证方式、`Accept-Encoding: gzip`、并发 2，
分别下载机械臂页实际引用的 41 个 visual 网格；无客户端 HTTP 缓存，流式消费响应。

| 指标 | 更新前 | 更新后 |
| --- | ---: | ---: |
| 传输字节数 | 605,523,144 | 31,126,245 |
| 网格传输耗时 | 190.204 秒 | 11.718 秒 |

传输体积下降 94.86%，这次测量的传输耗时缩短约 16.23 倍。此数值不包含浏览器解析与 GPU 绘制，
不是跨网络条件的性能承诺。整个 43 网格缓存 gzip 总量约 35 MB。

- 远端实际编译的 Yomk、现场 aiohttp 3.8.1 与候选安装运行 124 项离线回归测试通过。
  测试使用假的命令后端，覆盖页面/认证、类型服务、异常、模式切换路径及缓存校验。
- `/`、`/chassis`、`/arm`、`/jog`、状态和模型接口通过 HTTP 检查；全部更新静态资源的响应 SHA 对齐发布清单。
- 五路 WebSocket 状态可读；机械臂与头部反馈新鲜，末端共享模型运动学检查通过。
- 浏览器验证机械臂整机模型、真实关节数据、嵌入式末端共享模型和状态页；没有获取控制权或发送操作命令。
- 最后核验网页为 active/running，`NRestarts=0`，最近日志无未捕获异常。
  双臂启动对账最终恢复 `idle`，当前 JTC，无网页控制权持有者。

准备过程中现场运控 PID 从 79182 变为 89898，切换前检查因此主动中止；未切换网页。
重新核验模型、参数哈希和状态一致后保留原证据并更新进程基线。第二次检查发现编码器采样有微小变化，
因此使用现场既有、持续有效的控制器停稳确认与请求终态证据，而非增加新的数值停稳阈值。
实际网页切换前后运控 PID 89898、启动标识及两份参数 SHA 未改变。仅网页 PID 3892 → 104145。

本次没有使能、复位、模式切换、运动命令或控制栈启停。网页读取到的已使能状态来自现场运行栈。
现场传感器缺数和定位融合诊断继续如实显示，没有为通过检查而填入默认数据或调整参数。

## 回滚

在确认无人持有控制权、无在途动作且既有停稳对账完成后，恢复以下覆盖文件：

```bash
cp /home/sev_v3/.local/share/robot-operator-web/releases/yomk-console-20261208-r1/backup/30-cartesian-subpage.conf \
  /home/sev_v3/.config/systemd/user/robot-operator-web.service.d/30-cartesian-subpage.conf
systemctl --user daemon-reload
systemctl --user restart robot-operator-web.service
```

只回滚网页服务，不执行运控启停。发布目录保存 `backup/`、构建/验证日志、
`deployment-result.json` 和 `final-check.json`。本地测量与合并证据位于 `/tmp/operator-yomk-deploy/`。
