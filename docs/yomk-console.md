# Yomk 控制台

后端使用 YomkServerPy 2.6.5，完整源码提交由 `runtime.repos` 固定。网页继续使用原生 ES modules 和 aiohttp；Yomk 是进程内服务总线，ROS 的公共契约、设备能力发现和安全状态机继续由既有模块负责。

## 服务与寿命

| 服务 | 职责 |
| --- | --- |
| `/OperatorStatus/snapshot` | 只读整机状态，无命令端点 |
| `/OperatorChassis/command`、`snapshot` | 底盘控制权、速度、停止与状态 |
| `/OperatorArm/command`、`snapshot` | 机械臂、位姿、序列及既有 IO 操作 |
| `/OperatorHead/command`、`snapshot` | 头部操作与状态 |
| `/OperatorJog/command`、`snapshot` | 末端共享资源和 Rolling 输出入口 |

`runtime/services.py` 为每个 aiohttp app 创建独立的公开 `YomkServer` 实例，以便测试和嵌入使用能独立关闭。请求使用新 `YomkMsg`、`Response` 和 `ResStatus`；没有旧 YomkApi 兼容层。实例 API 避免进程单例 shutdown 后不能重新初始化的限制。

`arm/commands.py`、`head/commands.py` 持有操作策略；页面保留 HTTP/WS、认证、模型和连接寿命，`runtime/transport.py` 统一解析与审计。底盘异步使能结果、末端规划与心跳调度仍由原 asyncio 路径管理；不得搬进 Yomk 请求池而改变停止/保活时序。底层控制权、未知结果和停稳确认规则保持。

所有服务注册完成后才监听 HTTP；启动失败关闭已创建的服务。关闭顺序为页面 socket、后台轮询、服务注销和框架关闭。框架不自动串行化业务请求，原控制模块的锁和资源屏障仍是唯一裁决者。

## 构建

在 ROS Humble 的 Python 环境安装 `requirements-runtime.txt`（Cython 与 readerwriterlock），导入并构建固定的框架。路径由当前工作区选择：

```bash
python3 -m pip install -r requirements-runtime.txt
mkdir -p /tmp/operator-runtime-src
vcs import /tmp/operator-runtime-src < runtime.repos
python3 tools/build_yomk.py \
  --source /tmp/operator-runtime-src/yomk_server_py \
  --build /tmp/operator-runtime-build --prefix /tmp/operator-runtime
export CMAKE_PREFIX_PATH="/tmp/operator-runtime:${CMAKE_PREFIX_PATH:-}"
export PYTHONPATH="/tmp/operator-runtime/lib/python3.10/site-packages:${PYTHONPATH:-}"
```

随后沿用根 README 的 colcon 构建。`find_package` 要求框架精确版本，安装的环境 hook 将对应 Python 路径加入 overlay。`build_yomk.py` 拒绝非固定 SHA 或有改动的框架源树。生产前缀应使用稳定目录；不要将 `/tmp` 测试前缀用于现场部署。`deploy/install.sh` 将框架构建到该版本 release 自己的 runtime 目录；运行前需要已安装上述构建依赖，不会自动安装系统软件。

## 整机模型加载

机械臂状态流与整机模型下载分别启动，模型下载不再阻塞连接和状态显示。三个三维视图均显示已加载网格数，总下载/解码并发仍有界。

大型 CAD 显示 STL 可在离线环境生成独立派生缓存：

```bash
python3 -m pip install -r requirements-view-meshes.txt
python3 tools/prepare_view_meshes.py \
  --share /path/to/robot_description \
  --model urdf/<部署模型>.urdf \
  --output /path/to/new-display-cache
```

将 `--view-mesh-cache /path/to/new-display-cache` 加到原启动参数，systemd 部署可通过 `OPERATOR_WEB_EXTRA_ARGS` 传入。目标目录必须新建，生成失败保留诊断现场；重新生成用新的目录。程序处理全部 visual STL，保留相同局部坐标，不重定位、不缩放。URDF、关节、控制限位和碰撞模型不写入也不替换。

每个网格的显示目标为 20,000 个三角面；不连续的小零件可能保留更多面。默认只允许显示包围盒相对最长边偏移不超过 5%，否则明确记录 `retained_original` 并保留该网格原形。此项只控制显示质量，不是运动或安全阈值。`manifest.json` 记录逐文件原始/派生 SHA、压缩 SHA、面数、字节数与包围盒偏移。

启动时校验当前 URDF、原始网格、派生网格和 gzip 内容；不匹配直接报错，需重新生成。状态、机械臂和末端页共享版本化网格 URL 与浏览器私有缓存，FileResponse 自动选用预压缩 gzip。正常启动不做网格简化，避免占用机器人操作时的 CPU。

## 本次验证边界

- 固定 Yomk 源码实际 Cython 构建并安装到临时前缀，使用编译模块完成服务/页面测试。
- 离线 Python 测试覆盖服务隔离、类型拒绝、启动失败清理、认证、控制权、模式切换、停止、迟到结果、序列、末端控制及缓存失配。
- Node 检查覆盖前端输入、网格并发/进度、接收序列等；浏览器使用本地空反馈预览，未连接设备。
- 完整 ROS overlay 配置受本机缺少 `robot_interfaces_rolling_client` 安装前缀阻塞；未执行完整包构建、ROS 节点测试、现场部署或实机验收。兼容性检查的远端请求超时，使用本地 Git 中同一固定提交对象核验通过。

## 换机器与显卡

显示缓存按 `--view-model-share` 与 `--view-model` 指向的部署模型生成，路径和机型不写死。新机器安装框架和操作台后，用它实际加载的 Robot Model 生成缓存，再加 `--view-mesh-cache`。同一份模型可在工作站生成后连同缓存复制到目标机，目标机启动会重新核验内容 SHA；文件一致才可复用。STL 改动后重新生成到新目录，并由操作员按部署流程切换。

当前链路是远端 HTTP 发送资源 → 浏览器 CPU 解析 STL → 浏览器 WebGL 使用客户端显卡绘制。AMD 和 NVIDIA 都可以走 WebGL，不依赖 CUDA。远端若只是运行 Python Web 服务，其显卡不参与客户端渲染；若在远端运行浏览器，则由那个浏览器的 GPU 路径决定。实际是否启用了硬件加速需要在浏览器 GPU 信息页确认，不能只根据机器装有独显推断。

`prepare_view_meshes.py` 当前使用 CPU 做离线简化；原始读取、压缩传输和 STL 解析不会因为增加远端 GPU 自动提速。优先减少传输体积和三角面，再确认客户端浏览器硬件加速。当前没有服务器 GPU 渲染/视频串流或 GPU 网格简化实现。

2026-12-08 本地完整显示模型验证：43 个 visual STL，原始 630,555,612 字节、12,611,040 面；最终缓存 108,716,412 字节、2,174,256 面，gzip 34,958,768 字节。两个相机网格因为简化后包围盒偏移过大保留原形。压缩传输体积减少约 94.5%，不是实机加载耗时或帧率提升的测量结论。
