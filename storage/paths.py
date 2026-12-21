"""本地文件系统的目录约定 — 全项目唯一的路径拼接处。

目录布局：
    {DATA_ROOT}/
    ├── device_assignments.json      # 执行单元分配关系
    ├── models/                      # 模型唯一对象 (algorithm_id, arch, precision)
    │   ├── {algorithm_id}/
    │   │   ├── manifest.json        # 该算法最近一次成功拉取的清单
    │   │   └── {arch}/{precision}/  # 已安装的模型包（config.json / 权重）
    │   └── manifest_cache.json      # 旧版「最近一次拉取」缓存（UI 预填算法 ID）
    └── {session_id}/
        ├── data.csv                 # 采集数据（CSV_HEADER 见 storage.batch）
        ├── meta.json                # 会话元信息
        ├── images/                  # 采集的图片文件
        └── images_status.json       # 图片上传状态

所有路径均为惰性解析，不缓存 HOME。
"""
from __future__ import annotations

import os
import re

import config

ASSIGNMENT_FILENAME = "device_assignments.json"
DATA_CSV_FILENAME = "data.csv"
META_FILENAME = "meta.json"
IMAGES_DIRNAME = "images"
IMAGE_STATUS_FILENAME = "images_status.json"
MODELS_DIRNAME = "models"
MANIFEST_CACHE_FILENAME = "manifest_cache.json"
INFERENCE_DIRNAME = "inference"
MODEL_ARCHES = ("resnet50", "vit_b16", "generic")
MODEL_PRECISIONS = ("fp32", "bf16", "fp16", "int8")
# 模型唯一对象 = (algorithm_id, arch, precision)；algorithm_id 会进入本地目录名，
# 因此必须限制字符集并禁止路径穿越（UUID / 普通短横线命名均匹配）。
ALGORITHM_ID_RE_PATTERN = r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}"
ALGORITHM_ID_RE = re.compile(rf"^{ALGORITHM_ID_RE_PATTERN}$")


def validate_model_key(key: tuple[str, str, str]) -> tuple[str, str, str]:
    """校验模型唯一对象 (algorithm_id, arch, precision)，非法时抛 ValueError。

    这是所有以模型标识拼路径处的统一入口（model_dir / 清单缓存 / 下载安装）。
    """
    if not isinstance(key, tuple) or len(key) != 3:
        raise ValueError(f"模型标识必须是 (algorithm_id, arch, precision) 三元组: {key!r}")
    algorithm_id, arch, precision = key
    if not isinstance(algorithm_id, str) or not ALGORITHM_ID_RE.fullmatch(algorithm_id):
        raise ValueError(f"算法 ID 非法: {algorithm_id!r}")
    if arch not in MODEL_ARCHES:
        raise ValueError(f"不支持的模型架构: {arch}")
    if precision not in MODEL_PRECISIONS:
        raise ValueError(f"不支持的模型精度: {precision}")
    return key


def data_root() -> str:
    """数据根目录。"""
    return config.data_root()


def ensure_dir(path: str) -> str:
    """确保目录存在并返回该路径。"""
    os.makedirs(path, exist_ok=True)
    return path


def device_assignment_json() -> str:
    """执行单元分配关系文件路径。"""
    return os.path.join(data_root(), ASSIGNMENT_FILENAME)


def session_dir(session_id: str) -> str:
    """会话目录。"""
    return os.path.join(data_root(), str(session_id))


def data_csv(session_id: str) -> str:
    """会话数据 CSV 路径。"""
    return os.path.join(session_dir(session_id), DATA_CSV_FILENAME)


def meta_json(session_id: str) -> str:
    """会话元信息路径。"""
    return os.path.join(session_dir(session_id), META_FILENAME)


def images_dir(session_id: str) -> str:
    """会话图片目录。"""
    return os.path.join(session_dir(session_id), IMAGES_DIRNAME)


def images_status_json(session_id: str) -> str:
    """会话图片上传状态文件路径。"""
    return os.path.join(session_dir(session_id), IMAGE_STATUS_FILENAME)


def models_root() -> str:
    return os.path.join(data_root(), MODELS_DIRNAME)


def model_dir(key: tuple[str, str, str]) -> str:
    """模型唯一对象的本地目录：{DATA_ROOT}/models/{algorithm_id}/{arch}/{precision}。"""
    algorithm_id, arch, precision = validate_model_key(key)
    return os.path.join(models_root(), algorithm_id, arch, precision)


def legacy_model_dir(arch: str, precision: str) -> str:
    """旧布局目录（迁移来源）：{DATA_ROOT}/models/{arch}/{precision}。"""
    if arch not in MODEL_ARCHES or precision not in MODEL_PRECISIONS:
        raise ValueError(f"不支持的模型版本: {arch}/{precision}")
    return os.path.join(models_root(), arch, precision)


def model_file(directory: str, filename: str) -> str:
    return os.path.join(directory, filename)


def legacy_manifest_cache_json() -> str:
    """旧版单一清单缓存（保留「最近一次拉取」语义，供 UI 预填算法 ID）。"""
    return os.path.join(models_root(), MANIFEST_CACHE_FILENAME)


def manifest_cache_json(algorithm_id: str) -> str:
    """按算法的清单缓存：{DATA_ROOT}/models/{algorithm_id}/manifest.json。"""
    if not isinstance(algorithm_id, str) or not ALGORITHM_ID_RE.fullmatch(algorithm_id):
        raise ValueError(f"算法 ID 非法: {algorithm_id!r}")
    return os.path.join(models_root(), algorithm_id, "manifest.json")


def inference_dir(session_id: str) -> str:
    return os.path.join(session_dir(session_id), INFERENCE_DIRNAME)


def inference_json(session_id: str, image_name: str) -> str:
    stem = os.path.splitext(os.path.basename(image_name))[0]
    return os.path.join(inference_dir(session_id), f"{stem}.json")
