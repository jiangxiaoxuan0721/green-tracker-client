"""用户环境变量配置：编辑用户 .env 并热应用到当前进程。"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from dotenv import dotenv_values, set_key, unset_key

import config
import version

_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


@dataclass(frozen=True)
class EnvField:
    key: str
    label: str
    group: str
    secret: bool = False
    numeric: bool = False
    default: str = ""


COMMON_FIELDS = (
    EnvField("API_BASE_URL", "云端 API 地址", "服务连接", default=config.DEFAULT_API_BASE_URL),
    EnvField("SECRET_KEY", "用户密钥", "服务连接", secret=True),
    EnvField("API_TIMEOUT", "请求超时（秒）", "服务连接", numeric=True, default="10"),
    EnvField("GT_EDGE_ALGORITHM_ID", "默认算法 ID", "服务连接"),
    EnvField("MQTT_DEVICE_ID", "设备 ID", "MQTT"),
    EnvField("MQTT_DEVICE_SECRET", "设备密钥", "MQTT", secret=True),
    EnvField("MQTT_BROKER_HOST", "Broker 地址", "MQTT", default="green-tracker.cn"),
    EnvField("MQTT_BROKER_PORT", "Broker 端口", "MQTT", numeric=True, default="1883"),
    EnvField("MQTT_STATUS_INTERVAL", "状态上报间隔（秒）", "MQTT", numeric=True, default="30"),
    EnvField("DEVICE_HEARTBEAT_INTERVAL", "云端签到间隔（秒）", "同步与采集", numeric=True, default="300"),
    EnvField("COLLECT_INTERVAL", "采集轮询间隔（秒）", "同步与采集", numeric=True, default="1.0"),
    EnvField("VIRTUAL_SENSOR_INTERVAL", "虚拟传感器间隔（秒）", "同步与采集", numeric=True, default="5.0"),
    EnvField("GT_AUTO_UPDATE_CHECK", "启动自动检查更新（1/0）", "版本与更新", default="1"),
    EnvField("GT_UPDATE_REPO", "更新仓库（GitHub）", "版本与更新", default=version.DEFAULT_UPDATE_REPO),
    EnvField("GT_UPDATE_CHANNEL", "更新通道（stable/prerelease）", "版本与更新", default="stable"),
)

EXTRA_KNOWN_KEYS = (
    "GREEN_TRACKER_DATA_DIR",
    "GREEN_TRACKER_HEARTBEAT",
    "GREEN_TRACKER_COMMAND_POLICY_FILE",
    "GREEN_TRACKER_ENABLE_SHELL",
)

_MQTT_KEYS = {
    "MQTT_DEVICE_ID",
    "MQTT_DEVICE_SECRET",
    "MQTT_BROKER_HOST",
    "MQTT_BROKER_PORT",
    "MQTT_STATUS_INTERVAL",
}


@dataclass(frozen=True)
class EnvEntry:
    """单个环境变量的完整来源快照（配置值 + 当前进程现有值 + 默认值）。"""

    key: str
    configured: str | None = None  # 用户配置目录 .env 中的值
    project: str | None = None     # 项目根目录 .env 中的值
    current: str | None = None     # 当前进程 os.environ 中的现有值
    default: str = ""              # 内置默认值

    @property
    def source(self) -> str:
        if self.configured is not None:
            return "user"
        if self.current is not None:
            return "env"
        if self.project is not None:
            return "project"
        if self.default:
            return "default"
        return "unset"

    @property
    def effective_value(self) -> str:
        """应加载到输入框中的值（优先用户配置 -> 当前进程现有值 -> 项目 .env -> 默认值）。"""
        if self.configured is not None:
            return self.configured
        if self.current is not None:
            return self.current
        if self.project is not None:
            return self.project
        return self.default

    @property
    def runtime_value(self) -> str:
        """当前进程正在生效的值（进程环境优先，否则回退内置默认）。"""
        if self.current is not None:
            return self.current
        return self.default


@dataclass(frozen=True)
class ApplyResult:
    path: Path
    changed_keys: tuple[str, ...]
    restarted_services: tuple[str, ...]
    errors: tuple[str, ...] = ()


def user_env_path() -> Path:
    return Path(config.config_dir()) / ".env"


def project_env_path() -> Path:
    return Path(config.project_root()) / ".env"


def _read_dotenv_file(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    values = dotenv_values(path)
    return {
        str(key): "" if value is None else str(value)
        for key, value in values.items()
        if key
    }


def read_user_env() -> dict[str, str]:
    return _read_dotenv_file(user_env_path())


def read_project_env() -> dict[str, str]:
    return _read_dotenv_file(project_env_path())


def read_effective_env(*, include_project_env: bool | None = None) -> dict[str, EnvEntry]:
    """汇总用户配置、项目 .env、进程环境变量与内置默认值。

    当 `GREEN_TRACKER_CONFIG_DIR` 显式重定向时（例如测试或隔离部署），默认不回退
    读取仓库根目录 `.env`，避免开发态密钥混入隔离配置。
    """
    user_env = read_user_env()
    if include_project_env is None:
        include_project_env = not bool((os.getenv(config.CONFIG_DIR_ENV) or "").strip())
    project_env = read_project_env() if include_project_env else {}

    field_map = {field.key: field for field in COMMON_FIELDS}
    ordered_keys: list[str] = [field.key for field in COMMON_FIELDS]
    extra_keys: set[str] = set(user_env) | set(project_env)
    for key in EXTRA_KNOWN_KEYS:
        if key in os.environ:
            extra_keys.add(key)
    for key in sorted(extra_keys):
        if key not in field_map and key != config.CONFIG_DIR_ENV:
            ordered_keys.append(key)

    entries: dict[str, EnvEntry] = {}
    for key in ordered_keys:
        field = field_map.get(key)
        entries[key] = EnvEntry(
            key=key,
            configured=user_env.get(key) if key in user_env else None,
            project=project_env.get(key) if key in project_env else None,
            current=os.environ.get(key) if key in os.environ else None,
            default=field.default if field else "",
        )
    return entries


def validate_user_env(values: Mapping[str, object]) -> dict[str, str]:
    normalized: dict[str, str] = {}
    numeric_keys = {field.key for field in COMMON_FIELDS if field.numeric}
    for raw_key, raw_value in values.items():
        key = str(raw_key).strip()
        if not _KEY_RE.match(key):
            raise ValueError(f"非法环境变量名: {raw_key!r}")
        value = "" if raw_value is None else str(raw_value).strip()
        if key in numeric_keys and value:
            try:
                number = float(value)
            except ValueError as exc:
                raise ValueError(f"{key} 必须是数字") from exc
            if key == "MQTT_BROKER_PORT":
                if not number.is_integer() or not (1 <= number <= 65535):
                    raise ValueError("MQTT_BROKER_PORT 必须是 1-65535 的整数")
            elif number < 0 or (key == "API_TIMEOUT" and number <= 0):
                raise ValueError(f"{key} 必须大于 0")
        elif key == "GT_AUTO_UPDATE_CHECK" and value:
            if value.lower() not in ("0", "1", "true", "false", "yes", "no", "on", "off"):
                raise ValueError("GT_AUTO_UPDATE_CHECK 必须是 1/0 或 true/false")
        elif key == "GT_UPDATE_CHANNEL" and value:
            if value.lower() not in ("stable", "prerelease"):
                raise ValueError("GT_UPDATE_CHANNEL 必须是 stable 或 prerelease")
        normalized[key] = value
    return normalized


def save_user_env(values: Mapping[str, object]) -> ApplyResult:
    normalized = validate_user_env(values)
    path = user_env_path()
    old = read_user_env()

    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        path.touch()

    for key in sorted(set(old) - set(normalized)):
        unset_key(str(path), key)
    for key, value in normalized.items():
        if old.get(key) != value:
            set_key(str(path), key, value, quote_mode="always")

    for key in set(old) - set(normalized):
        os.environ.pop(key, None)
    for key, value in normalized.items():
        os.environ[key] = value

    changed = tuple(sorted(
        key for key in set(old) | set(normalized)
        if old.get(key, "") != normalized.get(key, "")
    ))
    restarted, errors = reload_affected_services(changed)
    return ApplyResult(
        path=path,
        changed_keys=changed,
        restarted_services=tuple(restarted),
        errors=tuple(errors),
    )


def reload_affected_services(changed_keys: tuple[str, ...]) -> tuple[list[str], list[str]]:
    restarted: list[str] = []
    errors: list[str] = []

    if any(key in _MQTT_KEYS for key in changed_keys):
        try:
            from mqtt.client import reload_env_constants

            reload_env_constants()
            from mqtt.manager import MQTTService

            service = MQTTService.get_instance()
            if service.is_running:
                service.restart()
                restarted.append("mqtt")
        except Exception as exc:  # pragma: no cover - 防御性，环境/系统相关
            errors.append(f"MQTT 重启失败: {exc}")

    if "VIRTUAL_SENSOR_INTERVAL" in changed_keys:
        try:
            from device.runtime import get_data_sensor, init_data_sensor, reset_data_sensor

            if get_data_sensor() is not None:
                reset_data_sensor()
                init_data_sensor()
                restarted.append("virtual_sensor")
        except Exception as exc:  # pragma: no cover - 防御性
            errors.append(f"虚拟传感器重启失败: {exc}")

    return restarted, errors
