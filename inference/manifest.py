"""公开模型清单、最近一次成功响应和版本选择。"""

import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from urllib.parse import quote

import requests

from config import api_base_url
from storage import paths

logger = logging.getLogger(__name__)


def read_json(path: str) -> dict:
    with open(path, encoding="utf-8") as stream:
        data = json.load(stream)
    if not isinstance(data, dict):
        raise ValueError(f"需要 JSON 对象: {path}")
    return data


def write_json(path: str, data: dict) -> None:
    directory = paths.ensure_dir(os.path.dirname(path))
    with tempfile.NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=directory, delete=False,
    ) as stream:
        temporary = stream.name
        try:
            json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.close()
            os.replace(temporary, path)
        finally:
            stream.close()
            if os.path.exists(temporary):
                os.unlink(temporary)


def fetch_edge_algorithms(timeout: float = 10.0) -> list[dict]:
    response = requests.get(f"{api_base_url()}/api/algorithms/edge/list", timeout=timeout)
    response.raise_for_status()
    payload = response.json()
    items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(items, list) or any(
        not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"].strip()
        or not isinstance(item.get("name"), str) or not item["name"].strip()
        for item in items
    ):
        raise ValueError("云端算法列表响应格式无效")
    return items


def fetch_manifest(algorithm_id: str, timeout: float = 10.0) -> dict:
    algorithm_id = algorithm_id.strip()
    if not algorithm_id:
        raise ValueError("请输入算法 ID")
    endpoint = f"{api_base_url()}/api/algorithms/{quote(algorithm_id, safe='')}/edge/manifest"
    response = requests.get(endpoint, timeout=timeout)
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError("模型清单响应必须是 JSON 对象")
    if "data" in payload and payload.get("code", 200) != 200:
        raise ValueError(payload.get("message") or "模型清单请求失败")
    manifest = payload.get("data", payload)
    if not isinstance(manifest, dict) or manifest.get("schema_version") != "1.0":
        version = manifest.get("schema_version") if isinstance(manifest, dict) else None
        logger.warning("不支持的模型清单版本: %s", version)
        return {}
    if not isinstance(manifest.get("models"), list):
        raise ValueError("模型清单缺少 models 数组")
    if manifest.get("algorithm_id") != algorithm_id:
        raise ValueError("模型清单的算法 ID 与请求不一致")
    deployed_model(manifest)
    save_manifest_cache(manifest)
    return manifest


def load_cached_manifest(algorithm_id: str | None = None) -> dict:
    """读取清单缓存。

    * 给出 algorithm_id：优先读按算法缓存 models/{algorithm_id}/manifest.json，
      缺失时回退旧版单一缓存（且要求其中 algorithm_id 一致）；
    * 未给出：读旧版「最近一次拉取」缓存（UI 预填算法 ID 的数据源）。
    """
    paths_to_try: list[str] = []
    if algorithm_id:
        paths_to_try.append(paths.manifest_cache_json(algorithm_id))
        legacy = paths.legacy_manifest_cache_json()
        if legacy not in paths_to_try:
            paths_to_try.append(legacy)
    else:
        paths_to_try.append(paths.legacy_manifest_cache_json())

    for index, path in enumerate(paths_to_try):
        try:
            manifest = read_json(path)
            if manifest.get("schema_version") != "1.0" or not isinstance(manifest.get("models"), list):
                raise ValueError("缓存中的模型清单版本或格式无效")
            if index > 0 and manifest.get("algorithm_id") != algorithm_id:
                continue  # 回退缓存属于别的算法，不能冒用
            deployed_model(manifest)
            return manifest
        except FileNotFoundError:
            continue
        except (ValueError, OSError) as exc:
            logger.warning("读取模型清单缓存失败: %s", exc)
            return {}
    return {}


def algorithm_name(algorithm_id: str) -> str:
    """算法显示名：优先取按算法清单缓存的 name，缺失时回退算法 ID。"""
    manifest = load_cached_manifest(algorithm_id)
    name = manifest.get("name") if manifest.get("algorithm_id") == algorithm_id else None
    if isinstance(name, str) and name.strip():
        return name.strip()
    return algorithm_id


def save_manifest_cache(manifest: dict) -> None:
    """缓存清单：旧版单一文件（最近一次拉取）+ 按算法缓存（离线点名加载用）。"""
    write_json(paths.legacy_manifest_cache_json(), manifest)
    algorithm_id = manifest.get("algorithm_id")
    if isinstance(algorithm_id, str) and algorithm_id.strip():
        write_json(paths.manifest_cache_json(algorithm_id.strip()), manifest)


def _created_at(entry: dict) -> datetime:
    try:
        stamp = datetime.fromisoformat(entry["created_at"].replace("Z", "+00:00"))
        return stamp if stamp.tzinfo is not None else stamp.replace(tzinfo=timezone.utc)
    except (KeyError, ValueError, AttributeError):
        return datetime.min.replace(tzinfo=timezone.utc)


def select_model(manifest: dict, arch: str, precision: str) -> dict:
    matches = (
        entry for entry in manifest.get("models", [])
        if isinstance(entry, dict) and (entry.get("arch"), entry.get("precision")) == (arch, precision)
    )
    return max(matches, key=_created_at, default={})


def deployed_model(manifest: dict) -> dict | None:
    """将云端指针解析为可下载的清单条目，保留 ZIP 校验所需信息。"""
    target = manifest.get("deployed_model")
    if target is None:
        return None
    fields = ("arch", "precision", "download_url")
    if not isinstance(target, dict) or any(
        not isinstance(target.get(name), str) or not target[name] for name in fields
    ):
        raise ValueError("清单的 deployed_model 格式无效")
    entry = select_model(manifest, target["arch"], target["precision"])
    if not entry or entry.get("download_url") != target["download_url"] or entry.get("deployed") is False:
        raise ValueError("云端部署版本与清单条目不一致")
    return entry
