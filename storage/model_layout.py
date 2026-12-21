"""旧模型布局 → 唯一对象布局的幂等迁移。

旧布局：{DATA_ROOT}/models/{arch}/{precision}/          （没有算法维度）
新布局：{DATA_ROOT}/models/{algorithm_id}/{arch}/{precision}/

规则：
  * 旧目录的 .installation.json 记录了 algorithm_id（download_package 写入）→
    整目录原子搬入新布局；
  * 记录缺失但配置了 GT_EDGE_ALGORITHM_ID → 归属该算法；
  * 两者都没有 → 留在原地（无算法身份，不可点名，也不参与已安装枚举）；
  * 目标已存在（同算法同版本重复迁移）→ 保留旧目录并告警，不做覆盖；
  * manifest_cache.json → 复制为对应算法的 manifest.json（原文件保留，
    继续承担「最近一次拉取」语义）。

迁移在客户端启动时执行一次（main.py），全程只记日志、不抛异常。
"""
from __future__ import annotations

import json
import logging
import os
import shutil

import config
from . import paths

logger = logging.getLogger(__name__)
_INSTALLATION = ".installation.json"


def _read_json(path: str) -> dict:
    with open(path, encoding="utf-8") as stream:
        data = json.load(stream)
    return data if isinstance(data, dict) else {}


def _installation_algorithm_id(directory: str) -> str | None:
    try:
        meta = _read_json(os.path.join(directory, _INSTALLATION))
    except (OSError, ValueError):
        return None
    algorithm_id = meta.get("algorithm_id")
    if isinstance(algorithm_id, str) and paths.ALGORITHM_ID_RE.fullmatch(algorithm_id.strip()):
        return algorithm_id.strip()
    return None


def _migrate_legacy_directories() -> None:
    for arch in paths.MODEL_ARCHES:
        for precision in paths.MODEL_PRECISIONS:
            legacy = paths.legacy_model_dir(arch, precision)
            if not os.path.isdir(legacy):
                continue
            algorithm_id = _installation_algorithm_id(legacy) or config.edge_algorithm_id()
            if not algorithm_id:
                logger.warning(
                    "旧模型目录缺少算法身份且未配置 GT_EDGE_ALGORITHM_ID，保持原位: %s",
                    legacy,
                )
                continue
            if not paths.ALGORITHM_ID_RE.fullmatch(algorithm_id):
                logger.warning("GT_EDGE_ALGORITHM_ID 非法，跳过迁移: %r", algorithm_id)
                continue
            target = paths.model_dir((algorithm_id, arch, precision))
            if os.path.exists(target):
                logger.warning("迁移目标已存在，保留旧目录不动: %s -> %s", legacy, target)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            try:
                os.replace(legacy, target)
            except OSError as exc:
                logger.warning("迁移旧模型目录失败（保持原位）: %s (%s)", legacy, exc)
                continue
            logger.info("旧模型目录已迁移: %s -> %s", legacy, target)


def _copy_legacy_manifest_cache() -> None:
    legacy = paths.legacy_manifest_cache_json()
    if not os.path.isfile(legacy):
        return
    try:
        manifest = _read_json(legacy)
    except (OSError, ValueError):
        return
    algorithm_id = manifest.get("algorithm_id")
    if not isinstance(algorithm_id, str) or not paths.ALGORITHM_ID_RE.fullmatch(algorithm_id.strip()):
        return
    target = paths.manifest_cache_json(algorithm_id.strip())
    if os.path.exists(target):
        return
    try:
        paths.ensure_dir(os.path.dirname(target))
        shutil.copyfile(legacy, target)
        logger.info("清单缓存已复制到按算法缓存: %s", target)
    except OSError as exc:
        logger.warning("复制清单缓存失败: %s (%s)", target, exc)


def migrate_legacy_models() -> None:
    """把旧布局迁移到唯一对象布局（幂等，可重复调用）。"""
    _migrate_legacy_directories()
    _copy_legacy_manifest_cache()


__all__ = ["migrate_legacy_models"]