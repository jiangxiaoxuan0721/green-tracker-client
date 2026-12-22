"""沿用现有 MQTT 指令注册和回执结构。"""

import logging

import requests

from config import edge_algorithm_id
from mqtt.commands import CommandHandler, NO_PARAMS_SCHEMA, VISIBILITY_EXTENSION

from .downloader import download_package, installed_models, read_installed_model
from .engine import get_engine
from .manifest import fetch_edge_algorithms, fetch_manifest, load_cached_manifest, select_model
from .model_ref import format_key, parse_key

logger = logging.getLogger(__name__)
MANIFEST_TIMEOUT = 4.0
LOAD_DEFAULT_TIMEOUT = 30.0    # 点名加载（含按需下载）的默认时限（秒）
LOAD_MAX_TIMEOUT = 300.0       # 命令在 MQTT 网络线程同步执行，上限与 execute_shell 一致


def _refresh_manifest(algorithm_id: str | None = None,
                      timeout: float = MANIFEST_TIMEOUT) -> dict:
    """刷新指定算法（缺省为配置/最近一次的默认算法）的清单，失败沿用缓存。"""
    cached = load_cached_manifest()
    algorithm_id = algorithm_id or edge_algorithm_id() or cached.get("algorithm_id")
    if not algorithm_id:
        return {}
    cached = load_cached_manifest(algorithm_id)
    try:
        return fetch_manifest(algorithm_id, timeout=timeout) or cached
    except (requests.RequestException, ValueError, OSError) as exc:
        logger.warning("刷新算法 %s 的模型清单失败: %s", algorithm_id, exc)
        return cached


_LIST_MODELS_PARAMS = {
    "type": "object",
    "properties": {"algorithm_id": {"type": "string", "description": "只刷新并核对该算法清单；缺省为默认算法"}},
}

_LOAD_MODEL_PARAMS = {
    "type": "object",
    "properties": {
        "model": {"type": "string", "description": "模型唯一对象规范名 {算法ID}/{架构}/{精度}"},
        "timeout": {"type": "number", "description": "准备+下载+加载共享时限（秒），默认 30，上限 300"},
    },
    "required": ["model"],
}

_UNLOAD_MODEL_PARAMS = {
    "type": "object",
    "properties": {"model": {"type": "string", "description": "要卸载的规范名；缺省卸载活动模型"}},
}

_GET_STATS_PARAMS = {
    "type": "object",
    "properties": {"reset": {"type": "boolean", "description": "返回统计后清零计数"}},
}


@CommandHandler.register("list_models", visibility=VISIBILITY_EXTENSION, enabled=True,
                         description="本地已安装/已加载的模型唯一对象（{算法ID}/{架构}/{精度}）",
                         parameters=_LIST_MODELS_PARAMS)
def cmd_list_models(params: dict) -> dict:
    manifest = _refresh_manifest(
        params.get("algorithm_id") if isinstance(params.get("algorithm_id"), str) else None)
    engine = get_engine()
    return {
        "installed": installed_models(),
        "loaded": engine.loaded_models(),
        "active": engine.active,
        "manifest_updated_at": manifest.get("updated_at"),
        "backend": "cpu",
    }


@CommandHandler.register("list_algorithms", visibility=VISIBILITY_EXTENSION, enabled=True,
                         description="云端算法列表 —— 点名加载前用于发现算法 ID（失败不回退缓存）",
                         parameters=NO_PARAMS_SCHEMA)
def cmd_list_algorithms(params: dict) -> dict:
    return {"algorithms": fetch_edge_algorithms()}


@CommandHandler.register("load_model", visibility=VISIBILITY_EXTENSION, enabled=True,
                         description="按规范名点名加载模型唯一对象 {算法ID}/{架构}/{精度}，"
                                     "未安装时按清单精确下载",
                         parameters=_LOAD_MODEL_PARAMS)
def cmd_load_model(params: dict) -> dict:
    """按规范名点名加载模型唯一对象 —— 无任何缺省回退。

    params:
        model (str, 必填): 规范名 "{algorithm_id}/{arch}/{precision}"，
            如 "8f2c1d3a-4b5e-4c6d-9e7f-0a1b2c3d4e5f/vit_b16/fp32"
        timeout (number, 可选): 准备 + 下载 + 加载的共享时限，默认 30，上限 300

    解析路径单链：本地已安装 → 直接离线加载；未安装 → 拉该算法清单 →
    必须存在精确 (arch, precision) 条目 → 下载校验 → 加载。
    """
    name = params.get("model")
    if not isinstance(name, str) or not name.strip():
        raise ValueError("缺少参数 model（规范名 {算法ID}/{架构}/{精度}）")
    key = parse_key(name)
    algorithm_id, arch, precision = key

    try:
        timeout = float(params.get("timeout", LOAD_DEFAULT_TIMEOUT))
    except (TypeError, ValueError):
        raise ValueError("timeout 必须是数字")
    if timeout <= 0:
        raise ValueError("timeout 必须为正数")
    timeout = min(timeout, LOAD_MAX_TIMEOUT)

    def prepare(remaining):
        try:
            read_installed_model(key)
            return
        except FileNotFoundError:
            pass
        manifest = _refresh_manifest(algorithm_id, min(MANIFEST_TIMEOUT, remaining()))
        if not manifest:
            raise FileNotFoundError(f"算法清单不可用，无法安装 {format_key(key)}")
        entry = select_model(manifest, arch, precision)
        if not entry:
            raise ValueError(f"清单中不存在该版本: {format_key(key)}")
        if entry.get("backend") != "cpu" or entry.get("format") != "onnx":
            raise NotImplementedError("当前仅支持 ONNX CPU 模型")
        download_package(algorithm_id, arch, precision, entry, remaining=remaining)

    return get_engine().load_with_timeout(key, params.get("backend"), timeout, prepare=prepare)


@CommandHandler.register("unload_model", visibility=VISIBILITY_EXTENSION, enabled=True,
                         description="卸载活动模型，或按规范名卸载指定模型唯一对象",
                         parameters=_UNLOAD_MODEL_PARAMS)
def cmd_unload_model(params: dict) -> dict:
    model = params.get("model")
    if model is None or (isinstance(model, str) and not model.strip()):
        return get_engine().unload()
    return get_engine().unload_model(parse_key(model))


@CommandHandler.register("get_inference_stats", visibility=VISIBILITY_EXTENSION, enabled=True,
                         description="推理次数、延迟统计与最近一次结果",
                         parameters=_GET_STATS_PARAMS)
def cmd_get_inference_stats(params: dict) -> dict:
    reset = params.get("reset", False)
    if type(reset) is not bool:
        raise ValueError("reset 必须是布尔值")
    return get_engine().stats(reset=reset)
