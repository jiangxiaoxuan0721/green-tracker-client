# 绿意追踪客户端软件（GTClient）

环境/农业数据采集、设备管理与云端远程管控的桌面客户端。

## 命名约定

| 用途 | 取值 |
| --- | --- |
| 显示名（窗口标题、应用菜单、包描述） | `绿意追踪客户端软件` |
| 简称（代码标识、安装目录、启动器） | `GTClient` |
| 包名 / 安装目录 / 启动命令 | `gtclient` |

以下标识符是**线上已在用的运行时约定**，不随软件简称调整，请勿改动：

| 标识符 | 说明 |
| --- | --- |
| 环境变量前缀 `GREEN_TRACKER_`（`GREEN_TRACKER_CONFIG_DIR` / `GREEN_TRACKER_DATA_DIR` / `GREEN_TRACKER_HEARTBEAT` / `GREEN_TRACKER_ENABLE_SHELL` / `GREEN_TRACKER_COMMAND_POLICY_FILE`） | 已部署设备在用，改名会导致配置不生效 |
| 数据目录 `~/green_tracker_data` | 已采集数据都在这里，改名等于丢数据 |
| MQTT 主题前缀 `green-tracker/device/{id}/...` | 与云端 Server 约定的协议前缀，改了设备会失联 |
| 后端域名 `green-tracker.cn` | 外部服务域名 |

软件默认**不附带任何图标**（避免第三方图标的版权/商标风险），桌面入口由系统使用默认图标呈现。

## 功能特性

- **任务管理**：从远程服务器获取采集任务，多任务并行管理
- **设备扫描**：局域网设备自动发现（ESP32-CAM、传感器等）
- **MQTT 通信**：
  - Topic Discovery 话题发现机制（announce 宣告 + retain 持久化）
  - 设备心跳上报与 LWT 遗嘱离线检测
  - 命令下发 / 响应收发（支持 `list_commands` 动态能力发现）
  - TCP 主动探测 + MQTT 信号辅助的双层设备在线检测
- **数据采集**：
  - 模拟传感器数据（环境数据、土壤数据）
  - ESP32-CAM 摄像头图像采集
- **本地存储**：支持断网续传，内存缓存层 + 文件持久化双写
- **批量上传**：智能扫描未上传数据，支持断点续传
- **优雅退出**：Ctrl+C / 关闭窗口统一清理后台服务（MQTT 发布 offline、停云端签到、停虚拟传感器、停 MCP），二次 Ctrl+C 强制退出

## 项目结构

```bash
gtclient/
├── main.py                 # 应用入口
├── config.py               # 唯一配置源（DATA_ROOT / API_BASE_URL / 采集间隔…）
├── requirements.txt         # 依赖列表
├── .env.example             # 环境变量模板
├── packaging/               # 一键安装包（deb / tar.gz / zip，见 packaging/README.md）
├── doc/                     # 文档
│   └── terminal_commands.md # 远程终端命令对接说明（云端 / Agent 参考）
├── api/                     # API 通信模块
│   ├── client.py            # 公共传输层（headers / post_json / post_file）
│   ├── device_commands.py   # 云端指令通道（签到 / 取指令 / 回执 + 错误分类）
│   ├── cloud_state.py       # 云端能力状态（capabilities 唯一事实源）
│   ├── heartbeat.py         # 签到编排（周期签到 / 退避 / HTTP 指令轮询）
│   ├── get_active_sessions.py   # 获取活跃任务
│   ├── upload_numeric_data.py  # 上传数字数据
│   └── upload_file_data.py     # 上传文件数据
├── device/                  # 设备与数据模块
│   ├── base.py              # AbstractBaseDevice（多态接口）
│   ├── registry.py          # device_type → 设备工厂
│   ├── runtime.py           # 全局虚拟传感器单例
│   ├── collector.py         # 会话采集引擎（与 UI 解耦）
│   ├── device_scanner.py    # 设备扫描器
│   ├── task_manager.py      # 任务管理器
│   ├── models/              # base / data_types / records / state
│   ├── virtual/             # 虚拟传感器设备
│   └── hardware/            # ESP32-CAM 等硬件设备
├── storage/                 # 本地文件系统单一边界（paths / batch / upload_state）
├── mqtt/                    # MQTT 通信模块
│   ├── __init__.py           # 模块导出（含 announce_topic）
│   ├── client.py             # 设备端 MQTT 客户端（announce/LWT/command/response）
│   ├── manager.py            # 服务管理器（QThread 封装 + Qt 信号事件总线）
│   ├── commands.py           # 命令处理器注册表（内置命令 + 公有/拓展预设与启用开关）
│   ├── terminal.py           # 常驻 PTY 终端（execute_shell 的真实环境后端）
│   └── topics.py             # Topic 定义常量（4 层通配，支持 announce）
├── config/                  # 本地配置（非代码）
│   └── command_policy.json   # 指令启用开关：{命令名: 是否启用}，优先级最高
├── tests/                   # pytest 测试（469 条）
└── ui/                      # PyQt6 图形界面
    ├── main_window.py        # 主窗口（仅做导航装配）
    ├── device_manager.py     # 设备管理页面（TCP 探测 + 心跳刷新）
    ├── device_assign.py      # 设备分配页面（扫描后自动刷新）
    ├── collection_monitor.py # 任务监控页面
    ├── local_data_page.py    # 本地数据页面（浏览/编辑/单条上传）
    ├── batch_upload.py       # 批量上传页面
    └── mqtt_panel.py         # MQTT 控制台面板（左：信息/命令/日志，右：命令调试）
```

## 快速开始

> 想直接安装到机器上？见 **[`packaging/README.md`](packaging/README.md)**：
> `./packaging/build.sh` 产出 deb / tar.gz / zip，`dpkg -i` 或 `./install.sh` 一键装好
> （自动建 venv、装依赖、写菜单快捷方式、生成配置模板）。

以下是从源码运行的步骤：

边缘模型运行环境使用 64 位 Python 3.10–3.12（ONNX Runtime 1.17.3）。在「模型管理」中点击「获取云端算法」，选择算法后查看云端部署版本，再选中一个精度并下载。也可输入算法 ID 直接刷新清单。

模型以「唯一对象」`(算法 ID, 架构, 精度)` 管理，本地按 `models/{算法ID}/{架构}/{精度}/` 存放，**多算法可共存**；旧布局在启动时按安装记录自动迁移。远程 `list_algorithms` 返回云端算法列表（失败不回退缓存）；`list_models` 跨全部算法枚举本地安装/已加载，并给出可直接点名的 `model` 规范名；`load_model` 按规范名 `{算法ID}/{架构}/{精度}` **点名加载**——本地已安装则完全离线加载，未安装则按该算法清单精确下载（准备+下载+加载共享时限默认 30 秒、上限 300 秒），无任何缺省回退；`unload_model` 缺省卸载活动模型，也可按规范名精确卸载。客户端按清单校验 ZIP 的 SHA-256 和文件大小。可推理的 ONNX CPU 模型安装后可在面板中加载。PyTorch 算法包以原始 ZIP 保存，供查看或后续使用。

在 `.env` 中设置 `GT_EDGE_ALGORITHM_ID` 后，算法中心的算法 ID 输入框会预填该值并自动刷新清单（仅作 UI 默认，不参与点名加载的解析）。`GT_INFER_THREADS` 可设置 CPU 推理线程数，默认为 4。

### 1. 安装依赖

```bash
pip install -r requirements.txt
```

### 2. 配置环境变量

复制配置文件模板并填写实际值：

```bash
cp .env.example .env
```

编辑 `.env` 文件：

```env
API_BASE_URL=http://your-server.com       # 后端 API 地址
SECRET_KEY=your_secret_key                # 用户 API 密钥
MQTT_DEVICE_ID=your-device-id            # 设备唯一 ID
MQTT_DEVICE_SECRET=your-device-secret    # 设备密钥
MQTT_BROKER_HOST=green-tracker.cn        # MQTT Broker 地址
MQTT_BROKER_PORT=1883                    # MQTT Broker 端口
DEVICE_HEARTBEAT_INTERVAL=300            # 云端签到间隔（秒，可选）
GREEN_TRACKER_HEARTBEAT=1                # 设为 0 可关闭云端签到（调试用）
```

### 3. 运行应用

```bash
python main.py
```

## 使用说明

### 主界面

应用启动后进入主界面，提供以下功能入口：

| 功能 | 说明 |
|------|------|
| 获取可用任务 | 从服务器同步采集任务列表 |
| 任务管理 | 监控和管理多个采集任务，可为任务分配实时打标模型 |
| 算法单元 | 查看/加载/卸载/删除本地已安装的算法模型，用指定算法标注图片 |
| 设备管理 | 扫描和管理局域网设备（TCP 探测 + MQTT 双层检测） |
| MQTT 控制台 | 查看 MQTT 连接状态、消息日志、命令调试（左：客户端信息 / 已注册命令 / 消息日志；右：命令调试与执行结果） |

### MQTT 通信

#### 控制台布局

`ui/mqtt_panel.py` 采用左右分区（可拖拽）：

- **左半区**：客户端信息 → 已注册命令（含**指令详情**：分类 / 启用状态与来源 / 描述 / 参数说明） → 消息日志（日志占据左列剩余高度）
- **右半区**：命令调试（命令下拉与左侧列表双向联动 / **按 Schema 自动生成的参数表单**（无 Schema 的自定义命令回退 JSON 单行框）/ 「执行指令」（本地直调）/ 刷新），
  其中「执行结果」标题固定高度，下方结果面板吃掉全部剩余空间（不换行，便于查看终端输出）

执行结果按可读文本渲染：多行字段（`stdout` 等）以**真实换行**展开，不再显示成 `\n` 字面量；
其余字段以 `key: value` 单行呈现，嵌套结构用 JSON。

#### 连接时序

```
connect Broker (MQTTv311, username=device_id, password=secret)
  ↓
set LWT will (topic: .../lwt, retain=True, qos=1)
  ↓
on_connect 回调:
  ├─ subscribe(.../command)           ← 接收云端指令
  ├─ subscribe(device/+/status)      ← 感知其他设备上线
  ├─ subscribe(device/+/lwt)         ← 感知其他设备离线
  ├─ report status("online")          ← 上报本机状态
  └─ ★ publish announce (retain=True) ← 宣告话题映射
  ↓
进入心跳循环（每30s 上报 status）
```

#### Topic Discovery（话题发现）

设备连接成功后自动发布宣告消息（retain=True），云端订阅 `+/device/+/announce` 即可动态获取所有设备的话题映射：

```json
{
  "protocol_version": "1.0",
  "device_id": "xxx",
  "topics": {
    "status":   "green-tracker/device/{id}/status",
    "response": "green-tracker/device/{id}/response",
    "command":  "green-tracker/device/{id}/command"
  },
  "lwt_topic": "green-tracker/device/{id}/lwt"
}
```

#### 内置命令

`分类` 一列即指令预设关键字：`公有` = 跨平台通用契约，`拓展` = 能力可选、由平台侧按需开关。

| 命令 | 分类 | 预设启用 | 说明 | 参数 | 返回 |
|------|------|----------|------|------|------|
| `ping` | 公有 | 是（不可禁用） | 心跳检测 | 无 | `{pong, timestamp, uptime}` |
| `get_info` | 公有 | 是 | 设备信息 | 无 | `{device_id, hostname, platform, local_ip}` |
| `get_metrics` | 公有 | 是 | 运行指标 | 无 | `{cpu_usage, memory_usage, temperature, uptime_seconds}` |
| `reboot` | 公有 | 是 | 重启设备 | `delay`(秒) | `{message, delay}` |
| `list_commands` | 公有 | 是（不可禁用） | **命令列表 + 各指令元数据** | 无 | `{commands: [...], specs: [...]}` |
| `list_algorithms` | 拓展 | 是 | 云端算法列表（点名加载前发现算法 ID，失败不回退缓存） | 无 | `{algorithms: [{id, name, version, manifest_url, edge_package_count}]}` |
| `revoke_control` | 公有 | 是（不可禁用） | **系统指令**：云端撤销控制权限 | `reason?` | `{message, reason, revoked}` —— 设备立即停止受控并重新签到 |
| `set_config` | 拓展 | 是 | 设置配置（占位实现） | `key`, `value` | `{message, key, value}` |
| `cloud_probe` | 拓展 | 是 | 云端探测（验证发现链路） | 无 | `{probe_response, device_id, timestamp, note}` |
| `list_algorithms` | 拓展 | 是 | 云端算法列表（点名加载前发现算法 ID） | 无 | `{algorithms: [{id, name, version, manifest_url}]}` |
| `list_models` | 拓展 | 是 | 本地已安装/已加载的模型唯一对象 | `algorithm_id?` | `{installed, loaded, active, manifest_updated_at, backend}` |
| `load_model` | 拓展 | 是 | **点名加载**模型唯一对象 `{算法ID}/{架构}/{精度}` | `model`(必填), `timeout?` | `{model, algorithm_id, arch, precision, format, backend, load_ms, rss_before_mb, rss_after_mb}` |
| `unload_model` | 拓展 | 是 | 卸载活动模型或按规范名卸载 | `model?` | `{unloaded, model, algorithm_id, arch, precision}` |
| `get_inference_stats` | 拓展 | 是 | 推理次数、延迟统计与最近一次结果 | `reset?` | `{total, mean_latency_ms, p95_latency_ms, alert_count, last}` |
| `execute_shell` | 拓展 | 是 | **远程执行 Shell**（高危，见下方说明） | `command`, `reset?`, `timeout?`, `cwd?`, `max_output?` | `{exit_code, stdout, stderr, ok, timed_out, duration, cwd, user, shell, tty, backend, restarted}` |
| `terminal_reset` | 拓展 | 是 | 重启远程终端（清空全部状态） | 无 | `{restarted, backend, message}` |
| `terminal_interrupt` | 拓展 | 是 | 向终端前台发送 Ctrl+C | 无 | `{interrupted, message}` |
| `terminal_info` | 拓展 | 是 | 查询终端状态 | 无 | `{shell, pid, alive, tty, backend, rows, cols, cwd, uptime_seconds}` |

云端 / Agent 的完整对接说明（报文格式、参数与返回字段、超时与中断语义、最佳实践）
见 **[`doc/terminal_commands.md`](doc/terminal_commands.md)**。

云端通过下发 `list_commands` 可动态获取设备支持的完整能力列表：

```json
{
  "commands": ["ping", "get_info", "..."],
  "specs": [
    {"name": "ping", "visibility": "public", "enabled": true,
     "default_enabled": true, "description": "...", "source": "default"},
    {"name": "execute_shell", "visibility": "extension", "enabled": false,
     "default_enabled": true, "description": "...", "source": "cloud"}
  ]
}
```

- `commands` —— 当前**启用**的命令名（老字段，语义不变）
- `specs` —— 全部指令的元数据（**含已禁用的**），供平台侧渲染开关
  - `visibility`：`public` 公有 / `extension` 拓展
  - `enabled`：当前是否可用；`default_enabled`：代码内预设值
  - `source`：当前值来自 `default`（预设）/ `cloud`（平台下发）/ `file`（本地策略文件）

#### 指令预设与启用开关

每条指令在注册时用 `enabled` 关键字声明**默认是否启用**，其他平台无需改本仓库代码
即可做拓展配置。启用判定按**后者覆盖前者**：

| 层级 | 来源 | 用途 |
|------|------|------|
| 1 | 注册时的 `enabled` | 代码内预设（本仓库给出的默认值） |
| 2 | `CommandHandler.apply_policy({...})` | 云端 / 其他平台运行时下发的策略 |
| 3 | `config/command_policy.json` | 本地部署方的**最终否决权** |

```json
// config/command_policy.json —— 关掉高危远程终端、打开探测
{
  "execute_shell": false,
  "terminal_reset": false,
  "cloud_probe": true
}
```

文件默认取 `<项目根>/config/command_policy.json`；需要放到仓库之外（只读部署、
多实例共用同一份策略）时用环境变量覆盖路径：

```bash
# .env
GREEN_TRACKER_COMMAND_POLICY_FILE=/etc/gtclient/command_policy.json
```

改文件后**无需重启**：按 `路径 + mtime + 大小` 缓存，保存即生效；文件缺失等同于
「不覆盖任何预设」，内容非法则记 WARNING 并整体忽略。

仓库内这份默认文件按**保守基线**关闭了高危与破坏性指令
（`terminal_reset` / `terminal_interrupt` / `reboot` / `set_config`）；
需要开启时把对应项改为 `true`，或直接删掉该行（即回到代码预设）。

```python
# 其他平台运行时下发（MQTTService 亦有同名入口）
from mqtt.commands import CommandHandler
CommandHandler.apply_policy({"execute_shell": False})   # 返回实际生效的部分
CommandHandler.reset_policy()                            # 回到预设 + 本地策略文件
```

约束：

- 未启用的命令在 MQTT / HTTP 轮询 / 面板本地调试**三条入口**一律拒绝
  （`error = "命令已被禁用: xxx"`），且不出现在 `list_commands` 的 `commands` 中
- `ping` / `list_commands` / `revoke_control` 是维持链路必需的公有指令，
  **不允许**被任何策略禁用（对应项会被忽略并记 WARNING）
- 拓展指令注册示例：

```python
@CommandHandler.register("my_probe", visibility="extension", enabled=False,
                         description="默认关闭的自定义探测")
def cmd_my_probe(params: dict) -> dict:
    ...
```

#### `execute_shell` 说明

以**当前启动程序的用户身份**执行一整条命令行 —— 不切换用户、不提权，权限与客户端进程完全一致。
`command` 被视为可含空格的完整字符串，原样交给系统真实 shell 解析，
因此管道、重定向、通配符等 shell 语法均可用。

```json
{
  "command": "execute_shell",
  "params": { "command": "ls -la /tmp | head -5", "timeout": 10 }
}
```

##### 单一真实终端：所有命令共享同一个常驻 shell

客户端内部只维护**一个**常驻终端（`mqtt/terminal.py`）：PTY + 常驻交互式 shell。
`cd`、环境变量、别名、shell 函数、`umask`、`set -e`、`trap`、未闭合的多行结构
**全部真实保留**，与本地打开一个终端逐条敲命令完全等价。依次下发：

```json
{"command": "execute_shell", "params": {"command": "cd /tmp"}}
{"command": "execute_shell", "params": {"command": "ls"}}
{"command": "execute_shell", "params": {"command": "export GT=1"}}
{"command": "execute_shell", "params": {"command": "echo $GT"}}
{"command": "execute_shell", "params": {"command": "greet() { echo hi-$1; }"}}
{"command": "execute_shell", "params": {"command": "greet bob"}}
```

第二条 `ls` 列出 `/tmp`，第四条输出 `1`，第六条输出 `hi-bob`。
命令内 `[ -t 1 ]`、`python -c "import sys;print(sys.stdout.isatty())"` 等 TTY 判断均为真，
因此 `vim` / `top` / `cat` 这类交互程序也能正常工作。

实现要点：

| 机制 | 说明 |
|------|------|
| **PTY** | `pty.fork` 分配伪终端，关闭回显并抑制提示符，读取到的输出剥除 ANSI 转义序列 |
| **哨兵协议** | 命令后追加 `printf`，回显 UUID 标记 + 退出码 + `PWD` 以判定结束；结尾 `(exit $__gt_ec)` 还原 `$?`，不污染后续命令 |
| **中断与自愈** | 超时即向前台进程组发 `\x03`（Ctrl+C）回收终端；`exit` 或 shell 意外死亡时自动重启，该次调用返回 `restarted=true` |
| **串行执行** | 只有一个终端，命令加锁串行执行，不会互相穿插 |
| **降级** | 非 POSIX 平台（无 `pty`）自动回退到子进程模式，此时返回 `tty=false`、`backend="subprocess"` |

因为 PTY 上 stdout / stderr 是同一条流，返回体中 `stderr` 恒为空串，**全部输出合并到 `stdout`**。

| 边界 | 规则 |
|------|------|
| **起点** | 首次调用时惰性创建，加载 shell rc（如 conda）后就绪；初始工作目录为客户端进程目录（或显式 `cwd`） |
| **终点** | 显式重置（`terminal_reset` 命令或 `reset: true` 参数）、或客户端进程退出 |
| **隔离** | 只有一个终端，**不再提供多会话隔离**（`session_id` 已移除） |
| **重置** | `{"command": "terminal_reset"}` 或 `{"command": "execute_shell", "params": {"command": "...", "reset": true}}` |

##### 安全约束

该能力等价于向云端开放远程命令执行，因此实现中强制施加三重约束：

- **超时上限**：默认 30s，调用方最多可放大到 300s。命令在 MQTT 网络线程中同步执行，
  挂起会阻塞心跳上报并导致设备假离线，故超时不允许无限放大。
  超时后终端会收到 Ctrl+C，无法被中断时可再下发 `terminal_interrupt`。
- **输出截断**：`stdout` 截断至 8000 字符（可用 `max_output` 调整），避免撑爆 MQTT 报文。
- **审计日志**：每次执行前后均记录执行用户、命令行、退出码与耗时。

如需彻底关闭该能力，在 `.env` 中设置 `GREEN_TRACKER_ENABLE_SHELL=false`，此后调用将直接返回错误。

### MCP 工具服务（开放给云平台 / 外部 Agent）

本机命令注册表（`@CommandHandler.register`）可同时以 **MCP 工具** 形式暴露：
工具与 MQTT 命令**同源同门控**——启用开关（预设/云端策略/本地策略文件）、
云端能力与撤销门控全部自动生效，禁用的命令不会出现在工具列表中。
依赖官方 `mcp` SDK（已加入 requirements），**默认关闭**、懒加载，不影响既有部署。

```env
GT_MCP_ENABLED=1            # 总开关（默认 0）
GT_MCP_TRANSPORT=http       # http（远程） / stdio（本机 Agent：python -m mcp_server）
GT_MCP_HOST=127.0.0.1       # 绑定非回环地址时必须设置 GT_MCP_TOKEN
GT_MCP_PORT=8765
GT_MCP_TOKEN=               # Bearer 令牌
GT_MCP_COMMANDS=            # 允许名单（逗号分隔，空=全部启用命令）
GT_MCP_EXCLUDE=             # 排除名单（优先于允许名单）
```

云平台 / Agent 侧对接（Streamable HTTP，无状态 JSON 模式，Bearer 鉴权）：

```python
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

async with streamablehttp_client(
    "http://<设备地址>:8765/mcp",
    headers={"Authorization": "Bearer <GT_MCP_TOKEN>"},
) as (read, write, _):
    async with ClientSession(read, write) as session:
        await session.initialize()
        tools = await session.list_tools()          # = 已启用命令 + JSON Schema
        result = await session.call_tool(
            "load_model",
            {"model": "8f2c1d3a-…/vit_b16/fp32"},   # 点名加载，规范名来自 list_models
        )
```

完整字段说明见 **[`doc/mcp_tools.md`](doc/mcp_tools.md)**。

### 云端接入：签到 / 能力开关 / 回执

设备只做三件事 —— **签到、取指令、回执**。权限由云端管理员在密钥上开关，
客户端**不解析权限含义**，只认签到回传的 `capabilities`。

```mermaid
sequenceDiagram
    participant D as 客户端
    participant C as 云端 /api/device-commands
    participant M as MQTT Broker

    D->>C: POST /heartbeat（X-API-Key + X-Device-Id）
    C-->>D: {registered, capabilities, command_channel, poll_interval_seconds}
    alt command_channel = mqtt
        M->>D: green-tracker/device/{id}/command
        D->>C: POST /{command_id}/result（acked / failed）
    else command_channel = http
        D->>C: GET /pending?device_id=…
        D->>C: POST /{command_id}/result
    else null
        Note over D: 不拉指令，只保持签到
    end
    C->>M: revoke_control（密钥失效时）
    D->>C: 立即重新 heartbeat
```

| 环节 | 实现 |
|------|------|
| 凭证 | 所有请求带 `X-API-Key`（`SECRET_KEY`）与 `X-Device-Id`（`MQTT_DEVICE_ID`） |
| 签到 | MQTT 服务启动时立即签到一次，之后每 **300s**（`DEVICE_HEARTBEAT_INTERVAL`）一次 |
| 能力开关 | `api/cloud_state.py` 保存 `upload_data` / `receive_commands` 与 `command_channel`；上传、执行指令两处统一查询它（**任务拉取不是权限项**，不查云状态，见下） |
| 取指令 | `mqtt` → 订阅 `green-tracker/device/{id}/command`；`http` → 按 `poll_interval_seconds`（默认 5s）轮询 `/pending` |
| 回执 | 每条指令都 `POST /{command_id}/result`（`acked` / `failed` + `error_message`）；MQTT `.../response` 仍保留 |
| 撤销 | 收到 `revoke_control` 立即置不可受控，仅保留 `ping` 与 `revoke_control`，并立刻重新签到，云端恢复后自动解除 |
| 退避 | 401 → 固定 300s；403 → 静默降级、保持原间隔；5xx / 网络错误 → 1→2→4…→60s 指数退避 |

MQTT 控制台右上角新增**云端受控指示灯**（与"已连接"同款）：

| 指示灯 | 含义 |
|--------|------|
| `◌ 同步中` | 尚未完成首次签到 |
| `✕ 未授权` | 已签到，云端未开放控制能力 |
| `● 已受控` | 云端已开放控制能力 |
| `! 已撤销` | 收到 `revoke_control`，等待重新签到 |

> 未同步过（云端不可达）时，上传沿用本地旧行为（fail-open），
> 避免云端抖动打断采集；一旦签到成功就以云端结论为准。
>
> **任务拉取不受权限约束**：`POST /api/collection-sessions/active_sessions`
> 是设备作业通道的默认能力，任意一把有效密钥都能拉（云端不再校验 `data_read`，
> 不会返回 403）。`data_read` 只约束「读取 / 导出已上传数据」那类接口 ——
> 领活不设限，取回自己交上去的东西才要授权。
> 调试时可用 `.env` 中 `GREEN_TRACKER_HEARTBEAT=0` 关闭签到。

### 算法单元

侧边栏「算法单元」打开算法中心页：列出**本地全部已安装**的模型单元，每张卡片带
算法名 · 架构/精度 标题、**算法 ID**、大小与四个操作。

- **加载 / 卸载 / 删除**：管理本地模型
- **用此算法标注**：未加载时先自动加载，然后打开批量标注对话框并预选该模型
- **刷新**：从云端拉取输入框算法 ID 的清单并同步本地模型状态；**云端下载**专门负责下载安装

### 任务管理

1. 点击「获取可用任务」同步服务器任务
2. 进入「任务管理」页面
3. 为任务分配设备（点击「分配单元」）
4. （可选）点击「分配标注模型」选择一个已加载模型——采集图片将用它**实时打标**：
   采集运行中也可切换；分配写入会话 `meta.json`，重启后保留；选择「不指定」则使用当前活动模型
5. 点击「开始」启动数据采集

### 设备管理

1. 点击「扫描执行单元」发现局域网内的设备
2. 扫描完成后**自动刷新**设备状态和列表
3. 后台 **TCP 主动探测**（每 5s，超时 0.5s）+ MQTT 心跳信号双层检测在线状态
4. 离线设备自动清理（不显示，直接移除）

### 数据上传

#### 单次上传

在任务执行页面点击「上传数据」

#### 批量上传

在主界面选择任务进入批量上传页面：
- 自动扫描未上传的数据
- 智能跳过已上传文件（通过 `images_status.json` 记录状态）
- 支持断点续传

## 数据存储

本地数据存储在 `~/green_tracker_data/` 目录：

```
~/green_tracker_data/
├── device_assignments.json   # 设备分配关系
├── sensor_data.json          # 传感器记录
└── {session_id}/
    ├── data.csv              # 采集数据
    ├── images/               # 采集图像
    │   └── {ip}_{timestamp}.jpg
    ├── meta.json             # 批次元数据
    └── images_status.json    # 图片上传状态
```

## 支持的数据类型

### 环境数据

- 温度 (temperature)、湿度 (humidity)、CO2 浓度 (co2)
- 光照强度 (light)、气压 (pressure)

### 土壤数据

- 土壤湿度 (moisture)、土壤 pH 值 (ph)
- 电导率 (ec)、土壤温度 (temperature_soil)

### 文件数据

- RGB 图像、NIR 近红外图像、热成像图像、多光谱图像

## 技术架构

### 设备状态管理

| 状态 | 说明 |
|------|------|
| IDLE (空闲) | 设备未被分配，可分配给任务 |
| ASSIGNED (已分配) | 已分配给任务，但任务未启动 |
| BUSY (忙碌) | 任务运行中，正在采集数据 |

**性能优化**：
- 内存缓存层 (`self._cache`) 替代频繁文件 I/O
- TCP socket 主动探测（`connect_ex`）作为主要在线检测手段
- MQTT pub/sub 信号作为辅助实时感知
- 设备离线后自动清理（不保留 OFFLINE 显示）

### 线程安全

- 设备扫描使用独立 QThread
- TCP 健康检查使用独立后台线程（HealthCheckThread）
- MQTT 客户端在 _MQTTWorker(QThread) 中运行
- UI 更新通过 Qt pyqtSignal 跨线程投递

### UI 样式规范

所有页面按钮统一风格：

- `font-size: 14px`（小按钮 13px）
- `padding: 8px 16px`
- `border: 2px solid`
- `border-radius: 4px`
- 固定高度 32~40px
- hover 态带 border-color 变化

## 依赖库

| 库 | 版本 | 用途 |
|----|------|------|
| PyQt6 | >=6.7 | GUI 框架 |
| requests | >=2.31 | HTTP 请求 |
| paho-mqtt | >=2.0,<3.0 | MQTT 客户端 |
| pydantic | >=2.0 | 数据模型（设备记录 / 数据类型） |
| python-dotenv | >=1.0 | 环境变量 |

## 许可证

MIT License
