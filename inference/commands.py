"""沿用现有 MQTT 指令注册和回执结构。"""

import logging

import requests

from config import edge_algorithm_id
from mqtt.commands import CommandHandler, VISIBILITY_EXTENSION

from .downloader import download_package, installed_models, read_installed_model
from .engine import get_engine
from .manifest import fetch_manifest, load_cached_manifest, select_model

logger = logging.getLogger(__name__)
MANIFEST_TIMEOUT = 4.0


def _refresh_manifest(timeout: float = MANIFEST_TIMEOUT) -> dict:
    cached = load_cached_manifest()
    algorithm_id = edge_algorithm_id() or cached.get("algorithm_id")
    if not algorithm_id:
        return {}
    if cached.get("algorithm_id") != algorithm_id:
        cached = {}
    try:
        return fetch_manifest(algorithm_id, timeout=timeout) or cached
    except (requests.RequestException, ValueError, OSError) as exc:
        logger.warning("刷新算法 %s 的模型清单失败: %s", algorithm_id, exc)
        return cached


@CommandHandler.register("list_models", visibility=VISIBILITY_EXTENSION, enabled=True,
                         description="已安装的边缘模型与当前加载状态")
def cmd_list_models(params: dict) -> dict:
    manifest = _refresh_manifest()
    return {"installed": installed_models(manifest), "active": get_engine().active,
            "manifest_updated_at": manifest.get("updated_at"), "backend": "cpu"}


@CommandHandler.register("load_model", visibility=VISIBILITY_EXTENSION, enabled=True,
                         description="加载指定架构与精度的边缘模型，缺失时从平台下载")
def cmd_load_model(params: dict) -> dict:
    arch, precision, backend = params.get("arch"), params.get("precision"), params.get("backend")
    if not isinstance(arch, str) or not arch or not isinstance(precision, str) or not precision:
        raise ValueError("缺少参数 arch 或 precision")
    if backend not in (None, "cpu"):
        raise NotImplementedError(f"当前仅支持 CPU 后端: {backend}")

    def prepare(remaining):
        try:
            read_installed_model(arch, precision)
        except FileNotFoundError:
            manifest = _refresh_manifest(min(MANIFEST_TIMEOUT, remaining()))
            entry = select_model(manifest, arch, precision)
            if not entry:
                logger.info("找不到可下载的模型 %s/%s，请核对算法 ID 和云端清单", arch, precision)
                raise
            if entry.get("backend") != "cpu" or entry.get("format") != "onnx":
                raise NotImplementedError("当前仅支持 ONNX CPU 模型")
            download_package(manifest["algorithm_id"], arch, precision, entry, remaining=remaining)

    return get_engine().load_with_timeout(arch, precision, backend, prepare=prepare)


@CommandHandler.register("unload_model", visibility=VISIBILITY_EXTENSION, enabled=True,
                         description="卸载当前模型并释放内存")
def cmd_unload_model(params: dict) -> dict:
    return get_engine().unload()


@CommandHandler.register("get_inference_stats", visibility=VISIBILITY_EXTENSION, enabled=True,
                         description="推理次数、延迟统计与最近一次结果")
def cmd_get_inference_stats(params: dict) -> dict:
    reset = params.get("reset", False)
    if type(reset) is not bool:
        raise ValueError("reset 必须是布尔值")
    return get_engine().stats(reset=reset)
