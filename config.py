"""全局配置 — 应用配置项的唯一来源。

约定：
  * 与 HOME 相关的路径**必须惰性解析**（用函数而非模块常量）。
    测试通过重定向 HOME 做隔离（见 tests/conftest.py），
    模块级常量会在 import 时被冻结，导致写入真实家目录。
  * 环境变量通过 .env 加载；已存在的真实环境变量优先级更高。

不在本模块管辖的范围：MQTT 连接参数由 mqtt/client.py 自行加载
（该逻辑自洽且被完整测试覆盖，改动收益低于回归风险）。
"""
from __future__ import annotations

import os
import shutil
import sys
from typing import Optional

from dotenv import load_dotenv

import version

# 软件命名：显示名 / 简称 / 版本号
APP_DISPLAY_NAME = "绿意追踪客户端软件"
APP_SHORT_NAME = "GTClient"
APP_VERSION = version.APP_VERSION

CONFIG_DIR_ENV = "GREEN_TRACKER_CONFIG_DIR"
CONFIG_DIRNAME = "gtclient"


def config_dir() -> str:
    """用户级配置目录（**每次调用重新解析**）。

    开发态配置在仓库根目录的 `.env` 里，但**安装态**下程序跑在
    `/opt` 或 `~/.local/share` 下、CWD 也不再是仓库根目录，靠 CWD 找 `.env`
    必然失败。因此统一由本函数给出配置目录：

      * `GREEN_TRACKER_CONFIG_DIR` 显式指定（测试 / 自定义部署）
      * Windows：`%APPDATA%\\GTClient`
      * 其他：`~/.config/gtclient`

    与 HOME 相关的路径必须惰性解析（见模块顶部约定）。
    """
    raw = (os.getenv(CONFIG_DIR_ENV) or "").strip()
    if raw:
        return os.path.expanduser(raw)
    if os.name == "nt":
        base = os.getenv("APPDATA") or os.path.expanduser("~")
        return os.path.join(base, APP_SHORT_NAME)
    base = os.getenv("XDG_CONFIG_HOME") or \
        os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, CONFIG_DIRNAME)


# 安装态：配置目录里的 .env 优先（不覆盖真实环境变量）
load_dotenv(os.path.join(config_dir(), ".env"))
# 开发态：仓库根目录的 .env（只补充上面没加载到的项）
load_dotenv()

# ============================================================
# 本地文件系统
# ============================================================
DEFAULT_DATA_DIRNAME = "green_tracker_data"


def data_root() -> str:
    """数据根目录（每次调用重新解析，兼容 HOME 重定向）。"""
    raw = os.getenv("GREEN_TRACKER_DATA_DIR") or f"~/{DEFAULT_DATA_DIRNAME}"
    return os.path.expanduser(raw)


# ============================================================
# 云端 HTTP
# ============================================================
DEFAULT_API_BASE_URL = "http://localhost:8000"


def api_base_url() -> str:
    """云端 API 基地址。总是返回非空值，避免拼出 "None/api/..." 形式的 URL。"""
    return (os.getenv("API_BASE_URL") or DEFAULT_API_BASE_URL).rstrip("/")


def edge_algorithm_id() -> str:
    """需要在客户端启动时同步部署版本的算法 ID。"""
    return os.getenv("GT_EDGE_ALGORITHM_ID", "").strip()


def secret_key() -> Optional[str]:
    """云端 API 鉴权密钥（未配置时返回 None）。"""
    return os.getenv("SECRET_KEY")


def api_timeout() -> float:
    """HTTP 请求超时（秒）。"""
    return float(os.getenv("API_TIMEOUT", "10"))


def device_id() -> str:
    """设备 ID —— 云端 HTTP 头 `X-Device-Id` 使用（与 MQTT_DEVICE_ID 同源）。"""
    return os.getenv("MQTT_DEVICE_ID", "")


def heartbeat_interval() -> float:
    """云端签到间隔（秒），文档建议 5~10 分钟，默认 300。"""
    return float(os.getenv("DEVICE_HEARTBEAT_INTERVAL", "300"))


# ============================================================
# 采集
# ============================================================
def collect_interval() -> float:
    """会话采集轮询间隔（秒）。"""
    return float(os.getenv("COLLECT_INTERVAL", "1.0"))


def virtual_sensor_interval() -> float:
    """后台虚拟传感器上报间隔（秒）。"""
    return float(os.getenv("VIRTUAL_SENSOR_INTERVAL", "5.0"))


# ============================================================
# 指令启用开关（本地策略文件）
# ============================================================
COMMAND_POLICY_FILENAME = "command_policy.json"
COMMAND_POLICY_FILE_ENV = "GREEN_TRACKER_COMMAND_POLICY_FILE"


def project_root() -> str:
    """项目根目录（冻结态返回 PyInstaller 解包目录 `sys._MEIPASS`）。"""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return str(getattr(sys, "_MEIPASS"))
    return os.path.dirname(os.path.abspath(__file__))


def ensure_user_config() -> str:
    """确保用户配置目录及模板文件存在（已存在的文件绝不覆盖）。"""
    cfg_dir = config_dir()
    os.makedirs(cfg_dir, exist_ok=True)
    root = project_root()
    templates = (
        (".env.example", ".env"),
        (os.path.join("config", COMMAND_POLICY_FILENAME), COMMAND_POLICY_FILENAME),
    )
    for rel_src, rel_dst in templates:
        src = os.path.join(root, rel_src)
        dst = os.path.join(cfg_dir, rel_dst)
        if not os.path.exists(dst) and os.path.exists(src):
            shutil.copyfile(src, dst)
    return cfg_dir


# ============================================================
# 自动升级（GitHub Releases）
# ============================================================
def update_repo() -> str:
    """自动升级检查的 GitHub 仓库（owner/repo）。"""
    return (os.getenv("GT_UPDATE_REPO") or version.DEFAULT_UPDATE_REPO).strip()


def auto_update_check() -> bool:
    """是否允许启动时自动检查更新。"""
    raw = (os.getenv("GT_AUTO_UPDATE_CHECK") or "1").strip().lower()
    return raw not in ("0", "false", "no", "off")


def update_channel() -> str:
    """更新通道：`stable` 或 `prerelease`。"""
    raw = (os.getenv("GT_UPDATE_CHANNEL") or "stable").strip().lower()
    return raw if raw in ("stable", "prerelease") else "stable"


def command_policy_file() -> str:
    """指令启用策略 JSON 文件的路径，**每次调用重新解析**。

    默认取仓库内 `config/command_policy.json`；部署方需要把策略放到仓库之外
    （只读部署、多实例共用同一份策略等）时用环境变量覆盖路径：

        GREEN_TRACKER_COMMAND_POLICY_FILE=/etc/gtclient/command_policy.json

    文件内容是扁平的 `{命令名: 是否启用}`，如
    `{"execute_shell": false, "cloud_probe": true}`。
    """
    raw = (os.getenv(COMMAND_POLICY_FILE_ENV) or "").strip()
    if raw:
        return os.path.expanduser(raw)
    installed = os.path.join(config_dir(), COMMAND_POLICY_FILENAME)
    if os.path.exists(installed):
        return installed
    return os.path.join(project_root(), "config", COMMAND_POLICY_FILENAME)
