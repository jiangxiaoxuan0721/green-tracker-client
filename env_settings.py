"""用户环境变量配置：编辑用户 .env 并热应用到当前进程。"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from dotenv import dotenv_values, set_key, unset_key

import config

_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


@dataclass(frozen=True)
class EnvField:
    key: str
    label: str
    group: str
    secret: bool = False
    numeric: bool = False


COMMON_FIELDS = (
    EnvField("API_BASE_URL", "云端 API 地址", "服务连接"),
    EnvField("SECRET_KEY", "用户密钥", "服务连接", secret=True),
    EnvField("API_TIMEOUT", "请求超时（秒）", "服务连接", numeric=True),
    EnvField("GT_EDGE_ALGORITHM_ID", "默认算法 ID", "服务连接"),
    EnvField("MQTT_DEVICE_ID", "设备 ID", "MQTT"),
    EnvField("MQTT_DEVICE_SECRET", "设备密钥", "MQTT", secret=True),
    EnvField("MQTT_BROKER_HOST", "Broker 地址", "MQTT"),
    EnvField("MQTT_BROKER_PORT", "Broker 端口", "MQTT", numeric=True),
    EnvField("MQTT_STATUS_INTERVAL", "状态上报间隔（秒）", "MQTT", numeric=True),
    EnvField("DEVICE_HEARTBEAT_INTERVAL", "云端签到间隔（秒）", "同步与采集", numeric=True),
    EnvField("COLLECT_INTERVAL", "采集轮询间隔（秒）", "同步与采集", numeric=True),
    EnvField("VIRTUAL_SENSOR_INTERVAL", "虚拟传感器间隔（秒）", "同步与采集", numeric=True),
)

_MQTT_KEYS = {
    "MQTT_DEVICE_ID",
    "MQTT_DEVICE_SECRET",
    "MQTT_BROKER_HOST",
    "MQTT_BROKER_PORT",
    "MQTT_STATUS_INTERVAL",
}


@dataclass(frozen=True)
class ApplyResult:
    path: Path
    changed_keys: tuple[str, ...]
    restarted_services: tuple[str, ...]
    errors: tuple[str, ...] = ()


def user_env_path() -> Path:
    return Path(config.config_dir()) / ".env"


def read_user_env() -> dict[str, str]:
    path = user_env_path()
    if not path.exists():
        return {}
    values = dotenv_values(path)
    return {
        str(key): "" if value is None else str(value)
        for key, value in values.items()
        if key
    }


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
