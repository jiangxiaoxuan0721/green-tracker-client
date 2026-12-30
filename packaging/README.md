# 一键安装包与独立应用打包

绿意追踪客户端软件（简称 `GTClient`）提供两种分发形态，均保留用户配置（`~/.config/gtclient` 或 `%APPDATA%\GTClient`）：

1. **三端独立可执行应用（PyInstaller，免装 Python）**—— 通过 `packaging/app/` 与 GitHub Actions 自动构建并发布到 GitHub Releases。
2. **源码 + venv 安装包** —— 目标机需 64 位 Python 3.10–3.12，通过 `packaging/build.sh` 构建。

软件名与简称的唯一来源在 `config.py`（`APP_DISPLAY_NAME` / `APP_SHORT_NAME`），版本号唯一来源在 `version.py`（`APP_VERSION`）。

## 独立应用产物（推荐）

| 平台 | 产物 | 说明 |
|---|---|---|
| Windows | `GTClient-<ver>-windows-x64-setup.exe` | Inno Setup 安装向导（支持自选目录、快捷方式、升级不覆盖配置） |
| Windows | `GTClient-<ver>-windows-x64.zip` | 免安装便携包（解压运行 `GTClient\GTClient.exe`） |
| macOS | `GTClient-<ver>-macos-{arm64,x64}.dmg` | 拖入 Applications 安装 |
| macOS | `GTClient-<ver>-macos-{arm64,x64}.zip` | `GTClient.app` 压缩包（用于自动替换升级） |
| Linux | `GTClient-<ver>-linux-x86_64.AppImage` | 免安装单文件应用（支持自动升级） |
| Linux | `GTClient-<ver>-linux-x86_64.tar.gz` | 独立目录压缩包 |

### 本地构建独立应用

```bash
pip install -r packaging/app/requirements-build.txt

# Linux
./packaging/app/build_linux.sh

# macOS（必须在 macOS 上执行）
./packaging/app/build_macos.sh

# Windows（PowerShell）
.\packaging\app\build_windows.ps1
```

### GitHub Actions 自动发版

推送 `v*` tag（如 `git tag v2026.1230 && git push origin v2026.1230`）或手动触发 `.github/workflows/release.yml`，会自动在 Windows / macOS（Apple Silicon & Intel）/ Ubuntu 上并行打包三端产物，生成统一 `SHA256SUMS.txt` 并发布到 GitHub Releases。

### 自动升级配置（GitHub Releases）

可在客户端「配置」页的「应用版本与更新」卡片手动点击「检查更新」，或在「版本与更新」环境变量中配置：

- `GT_AUTO_UPDATE_CHECK`：启动时自动检查更新（`1` / `0`，默认 `1`）
- `GT_UPDATE_REPO`：GitHub 更新仓库（默认 `jiangxiaoxuan0721/green-tracker-client`）
- `GT_UPDATE_CHANNEL`：更新通道（`stable` / `prerelease`，默认 `stable`）

### 独立应用卸载

所有平台默认**保留**用户配置与采集数据：

- **Windows 安装版（setup.exe）**：通过「设置 → 应用」或开始菜单中的「Uninstall GTClient」卸载；非静默卸载时会询问是否同步删除 `%APPDATA%\GTClient`（默认不删除，`green_tracker_data` 绝不会被自动删除）。
- **Windows 便携版（.zip）**：在解压目录内执行 `.\uninstall.ps1`（可选 `-Purge` 删除配置、`-PurgeData` 删除采集数据、`-DryRun` 仅预览）。
- **macOS**：双击 `.dmg` 中的 `Uninstall GTClient.command`，或运行 `packaging/app/uninstall_macos.sh`（支持 `--app`、`--purge`、`--purge-data`、`--dry-run`、`-y`）。
- **Linux**：运行解压目录内的 `./uninstall.sh`（或 `packaging/app/uninstall_linux.sh`），支持 `--appimage <path>`、`--install-dir <dir>`、`--purge`、`--purge-data`、`--dry-run`、`-y`。

---

## 源码 + venv 产物一览

| 平台 | 产物 | 安装方式 |
|------|------|---------|
| Debian / Ubuntu | `gtclient_<ver>_all.deb` | `sudo dpkg -i xxx.deb`（可 `sudo apt remove` 卸载） |
| 通用 Linux | `gtclient-<ver>-linux.tar.gz` | 解压后 `./install.sh` |
| Windows | `gtclient-<ver>-windows.zip` | 解压后 PowerShell 运行 `install.ps1` |

构建（在仓库根目录）：

```bash
./packaging/build.sh                  # 全部产物
VERSION=1.2.3 ./packaging/build.sh    # 指定版本
./packaging/build.sh --ref v2026.1009 # 从指定 git ref 导出源码
```

构建有两条护栏，保证产物能在 git 里找到对应提交：

- **工作区必须干净**：存在未提交的源码改动会直接拒绝构建（`tests/`、`doc/` 不进包，不计入）。
  确认无影响时加 `--allow-dirty` 绕过。
- **源码从 git 导出**：用 `git archive <ref>` 取源码，默认是 `v<版本>`（没有则 `HEAD`），
  因此 `.env`、`dist/`、`__pycache__` 等未入库文件不会误进包。

所以发版顺序是：提交 → 推送 → 打 tag → 构建 → 上传。

## 安装做了什么

1. 拷贝应用源码到安装目录（排除 `tests/`、`doc/`、`dist/`、`__pycache__`、本机 `.env`）
2. 建独立虚拟环境 `.venv` 并按 `requirements.txt` 安装依赖
3. 生成启动器（Linux: `bin/gtclient`；Windows: `gtclient.cmd`）
4. 写应用菜单项与桌面快捷方式（菜单名「绿意追踪客户端软件」，Windows 上为 `GTClient`）
5. 生成配置模板 `.env` 与 `command_policy.json`，**已存在则原样保留**

> 安装包**不附带任何图标**（避免第三方图标的版权/商标风险），桌面入口使用系统默认图标。
> 需要自定义图标时，在 `packaging/linux/gtclient.desktop.in` 里加一行 `Icon=<绝对路径>` 即可。

## 目录布局

| | Linux 用户级（默认） | Linux 系统级（deb / `--system`） | Windows |
|---|---|---|---|
| 应用 + venv | `~/.local/share/gtclient` | `/opt/gtclient` | `%LOCALAPPDATA%\GTClient` |
| 启动器 | `~/.local/bin/gtclient` | `/usr/bin/gtclient` | 安装目录下 `gtclient.cmd` |
| 配置 | `~/.config/gtclient` | 每个用户自己的 `~/.config/gtclient`（首次启动生成） | `%APPDATA%\GTClient` |
| 采集数据 | `~/green_tracker_data` | 同左 | `%USERPROFILE%\green_tracker_data` |

配置目录由 `GREEN_TRACKER_CONFIG_DIR` 决定（启动器会自动带上），程序启动时会
`cd` 到该目录，因此安装后即使 CWD 不是仓库根也能读到 `.env` 与策略文件。

## 升级与卸载

```bash
# 升级：重新跑一次安装脚本即可，配置不会被覆盖
./install.sh

# 卸载：删应用与快捷方式，保留配置与采集数据
./uninstall.sh
./uninstall.sh --purge        # 连配置一起删

# deb
sudo dpkg -i gtclient_<ver>_all.deb
sudo apt remove gtclient
```

> 从更名前的版本升级：安装脚本会自动把旧配置目录（`~/.config/green-tracker-client`、
> `%APPDATA%\GreenTrackerClient`）迁移到新目录，已填写的 `.env` 不会丢；
> 旧的应用目录（`~/.local/share/green-tracker-client`）不会被自动删除，确认新版本可用后手动清理即可。

Windows 对应：`uninstall.ps1` / `uninstall.ps1 -Purge`。

## Windows 注意事项

`install.ps1` / `uninstall.ps1` 保持**纯 ASCII（输出为英文）**：Windows PowerShell 5.1 会把无 BOM
的 `.ps1` 当作系统 ANSI（中文环境即 GBK）解码，含中文会出现乱码，严重时字节错位导致
`ParserError` 直接无法运行。PowerShell 7（`pwsh`）无此问题，但为兼容 5.1 一律只用 ASCII。

安装时若提示「未对文件进行数字签名」，是默认执行策略 `Restricted` 拦截，按如下方式运行：

```powershell
cd <解压目录>\packaging\windows
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass   # 仅当前窗口生效
.\install.ps1
```

或在 cmd 中一次性绕过：`powershell -ExecutionPolicy Bypass -File .\install.ps1`。
也可在解压前右键 zip → 属性 → 勾选「解除锁定」，去掉「来自互联网」标记。

## 首次使用

1. 编辑配置目录下的 `.env`：填 `API_BASE_URL`、`SECRET_KEY`、`MQTT_DEVICE_*`
2. 按需调整 `command_policy.json`（指令启用开关，改完保存即生效，无需重启）
3. 从应用菜单启动，或在终端执行 `gtclient`

## 目录结构

```
packaging/
├── build.sh                 统一构建入口（tar.gz / zip / deb）
├── common/
│   └── prepare_config.py    配置模板生成器（不覆盖已有文件）
├── linux/
│   ├── install.sh           一键安装（--system / --prefix / --in-place ...）
│   ├── uninstall.sh         卸载（--purge 清配置）
│   ├── launcher.sh.in       启动器模板
│   ├── gtclient.desktop.in  桌面入口模板（不设 Icon，使用系统默认图标）
│   ├── build_deb.sh         deb 构建
│   └── deb/DEBIAN/{control,postinst,prerm}
└── windows/
    ├── install.ps1          一键安装（-InstallDir / -ConfigDir / -NoShortcut）
    ├── uninstall.ps1        卸载（-Purge 清配置）
    └── gtclient.cmd 由 install.ps1 生成
```

## 测试

- `tests/test_config_dir.py` —— 配置目录解析、策略文件回退链、`.env` 加载（config 与 mqtt 两侧）
- `tests/test_prepare_config.py` —— 模板生成与「不覆盖已有配置」
