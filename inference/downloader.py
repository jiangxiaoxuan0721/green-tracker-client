"""校验并安装单个边缘包，保留可核对的 ZIP 摘要。"""

import errno
import hashlib
import json
import logging
import os
import re
import shutil
import stat
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Callable
from urllib.parse import urlsplit
from zipfile import BadZipFile, ZipFile

import requests
from urllib3.exceptions import ReadTimeoutError

from config import api_base_url
from storage import paths

from .manifest import load_cached_manifest, read_json, select_model, write_json
from .model_ref import format_key

logger = logging.getLogger(__name__)
CHUNK_SIZE = 1024 * 1024
MODEL_FIELDS = ("arch", "precision", "format", "backend")
_NETWORK_CHUNK_SIZE = 16 * 1024
_CONNECT_TIMEOUT = 30.0
_READ_TIMEOUT = 120.0
_MAX_STALLED_RETRIES = 2
_MAX_INTERRUPTED_RESPONSES = 128
_CONFIG = "config.json"
_ARCHIVE = "model.zip"
_INSTALLATION = ".installation.json"
_WEIGHTS = {name: f"model.{name}" for name in ("onnx", "rknn", "pth")}
_CONTENT_RANGE = re.compile(r"bytes ([0-9]+)-([0-9]+)/([0-9]+)", re.IGNORECASE)
_install_lock = threading.Lock()


@dataclass(frozen=True)
class DownloadProgress:
    stage: str
    received: int
    total: int | None
    detail: str = ""
    failed: bool = False


def _failure_detail(error: Exception) -> str:
    if isinstance(error, requests.HTTPError) and error.response is not None:
        code = error.response.status_code
        reason = {401: "服务端要求身份验证", 403: "服务端拒绝访问", 404: "服务端找不到该模型包"}.get(code)
        if code >= 500:
            reason = "平台或网关响应异常"
        return f"HTTP {code}，{reason or '服务端拒绝了下载请求'}"
    if isinstance(error, requests.exceptions.ConnectTimeout):
        return "连接平台超时"
    if isinstance(error, requests.Timeout) or isinstance(error.__context__, ReadTimeoutError):
        return "读取平台响应超时，连接未在限时内收到数据"
    if isinstance(error, requests.exceptions.ChunkedEncodingError):
        return "响应在传完文件前中断（ChunkedEncodingError）"
    if isinstance(error, requests.exceptions.SSLError):
        return "HTTPS 连接失败，无法建立安全连接或验证服务端证书"
    if isinstance(error, requests.exceptions.ProxyError):
        return "无法通过网络代理连接平台（ProxyError）"
    if isinstance(error, requests.ConnectionError):
        return "与平台的连接失败或已断开（ConnectionError）"
    if isinstance(error, requests.RequestException):
        return f"平台下载请求失败（{type(error).__name__}）"
    if isinstance(error, BadZipFile):
        return f"模型 ZIP 无效或有损坏：{error}"
    if isinstance(error, TimeoutError):
        return str(error) or "下载操作超时"
    if isinstance(error, OSError):
        reason = "本地磁盘空间不足" if error.errno == errno.ENOSPC else "本地文件读写失败"
        return f"{reason}：{error}"
    return str(error) or type(error).__name__


class _IncompleteDownload(ValueError):
    pass


class _PackageDownload:
    def __init__(self, remaining: Callable[[], float] | None,
                 on_progress: Callable[[DownloadProgress], None] | None):
        self.remaining = remaining
        self.on_progress = on_progress
        self.phase = "prepare"
        self.size = 0
        self.total: int | None = None

    def report(self, stage: str, detail: str = "", *, failed: bool = False) -> None:
        self.phase = stage
        if self.on_progress is not None:
            self.on_progress(DownloadProgress(stage, self.size, self.total, detail, failed))

    def receive(self, partial: str, relative: str, request_path: str, expected_size: int | None) -> None:
        url = f"{api_base_url()}{relative}"
        furthest = 0
        stalled = 0
        interruptions = 0
        while True:
            headers = {"Accept-Encoding": "identity"}
            if self.size:
                headers["Range"] = f"bytes={self.size}-"
                self.report("resume", f"GET {request_path} · Range: {headers['Range']}")
            else:
                self.report("connect", f"GET {request_path}")

            try:
                self._receive_response(partial, url, headers, expected_size)
            except (requests.Timeout, requests.ConnectionError, requests.exceptions.ChunkedEncodingError,
                    _IncompleteDownload) as error:
                if isinstance(error, (requests.exceptions.SSLError, requests.exceptions.ProxyError)):
                    raise
                reason = _failure_detail(error)
                if self.size and self.size == self.total:
                    self.report("receive", f"{reason}。已接收预期大小，将校验完整文件")
                    return
                interruptions += 1
                stalled = 0 if self.size > furthest else stalled + 1
                furthest = max(furthest, self.size)
                if stalled > _MAX_STALLED_RETRIES or interruptions >= _MAX_INTERRUPTED_RESPONSES:
                    self.report(self.phase, "已达到下载重试上限")
                    raise
                self.report("retry", f"{reason}。已保留 {self.size:,} 字节，准备重试")
                pause = 0.25 * 2 ** stalled
                time.sleep(pause if self.remaining is None else min(pause, self.remaining()))
            else:
                if self.total is None or self.size == self.total:
                    self.total = self.size
                    return
                furthest = max(furthest, self.size)
                stalled = 0

    def _receive_response(self, partial: str, url: str, headers: dict[str, str],
                          expected_size: int | None) -> None:
        offset = self.size
        seconds = self.remaining() if self.remaining is not None else _READ_TIMEOUT
        with requests.get(url, headers=headers, stream=True,
                          timeout=(min(_CONNECT_TIMEOUT, seconds), min(_READ_TIMEOUT, seconds))) as response:
            response.raise_for_status()
            length = response.headers.get("Content-Length", "").strip()
            declared = int(length) if length.isascii() and length.isdecimal() else None
            identity = response.headers.get("Content-Encoding", "identity").strip().lower() == "identity"
            detail = f"HTTP {response.status_code}，Content-Length {declared if declared is not None else '未提供'}"

            if response.status_code == 206 and offset:
                content_range = response.headers.get("Content-Range", "").strip()
                bounds = _CONTENT_RANGE.fullmatch(content_range)
                if not bounds or not identity:
                    raise ValueError("HTTP 206 续传响应缺少有效的 Content-Range 或采用了内容编码")
                start, end, total = map(int, bounds.groups())
                if (start != offset or not start <= end < total or (self.total is not None and total != self.total)
                        or (declared is not None and declared != end - start + 1)):
                    raise ValueError(f"HTTP 206 的 Content-Range 与下载进度不符：{content_range}，预期从 {offset} 字节开始")
                self.total = total
                limit = end + 1
                detail += f"，Content-Range {content_range}"
                mode = "ab"
            elif response.status_code == 200:
                if expected_size is not None and identity and declared is not None and declared != expected_size:
                    raise ValueError(f"HTTP 200 的文件大小与清单不符：Content-Length {declared}，预期 {expected_size} 字节")
                self.total = expected_size if expected_size is not None else (declared if identity else None)
                limit = self.total
                mode = "wb"
            else:
                raise ValueError(f"意外的模型下载响应 HTTP {response.status_code}，完整下载需要 200，续传需要 206")

            with open(partial, mode) as stream:
                if offset and mode == "wb":
                    self.size = 0
                    self.report("restart", "续传请求收到 HTTP 200，已清空旧的部分文件，开始接收完整文件")
                self.report("receive", detail)
                last_update = 0.0
                last_mib = self.size // CHUNK_SIZE
                for chunk in response.iter_content(chunk_size=_NETWORK_CHUNK_SIZE):
                    if self.remaining is not None:
                        self.remaining()
                    if limit is not None and self.size + len(chunk) > limit:
                        raise ValueError("收到的数据超过响应声明或清单中的文件大小")
                    self.size += stream.write(chunk)
                    if self.on_progress is not None:
                        now = time.monotonic()
                        mib = self.size // CHUNK_SIZE
                        if now - last_update >= 0.1 or mib != last_mib or self.size == limit:
                            self.report("receive")
                            last_update = now
                            last_mib = mib
            if limit is not None and self.size < limit:
                raise _IncompleteDownload(f"响应提前结束，已接收 {self.size:,} 字节，本次响应应传到 {limit:,} 字节")


def _read_model(directory: str) -> tuple[dict, str]:
    cfg = read_json(paths.model_file(directory, _CONFIG))
    weight_name = _WEIGHTS.get(cfg.get("format"))
    if not weight_name:
        raise ValueError(f"未知模型格式: {cfg.get('format')}")
    weight = paths.model_file(directory, weight_name)
    if cfg["format"] == "pth" and not os.path.isfile(weight):
        weight = paths.model_file(directory, _ARCHIVE)
    if not os.path.isfile(weight):
        raise FileNotFoundError(weight)
    return cfg, weight


def _restore_install(directory: str) -> None:
    previous = f"{directory}.previous"
    if not os.path.exists(directory) and os.path.isdir(previous):
        os.replace(previous, directory)


def read_installed_model(key: tuple[str, str, str]) -> tuple[dict, str, tuple]:
    """读取模型唯一对象 (algorithm_id, arch, precision) 的本地安装。"""
    directory = paths.model_dir(key)
    with _install_lock:
        _restore_install(directory)
        try:
            cfg, weight = _read_model(directory)
            files = (paths.model_file(directory, _CONFIG), weight)
            version = tuple((info.st_size, info.st_mtime_ns, info.st_ino)
                            for info in map(os.stat, files))
        except FileNotFoundError as exc:
            raise FileNotFoundError(f"模型未安装: {format_key(key)}") from exc
    if (cfg.get("arch"), cfg.get("precision")) != (key[1], key[2]):
        raise ValueError(f"模型配置与本地目录不一致: {format_key(key)}")
    return cfg, weight, version


def _installation(directory: str) -> dict:
    try:
        return read_json(paths.model_file(directory, _INSTALLATION))
    except (OSError, ValueError):
        return {}


def _file_stamp(path: str) -> list[int]:
    info = os.stat(path)
    return [info.st_size, info.st_mtime_ns]


def _same_installation(meta: dict, algorithm_id: str, entry: dict) -> bool:
    return bool(meta and meta.get("algorithm_id") == algorithm_id
                and meta.get("sha256") == entry.get("sha256"))


def _discovered_model_keys() -> list[tuple[str, str, str]]:
    """扫描本地已安装的模型唯一对象（跨全部算法；旧布局残留不可点名，跳过）。"""
    combos: list[tuple[str, str, str]] = []
    root = paths.models_root()
    if not os.path.isdir(root):
        return combos
    for name in sorted(os.listdir(root)):
        directory = os.path.join(root, name)
        if not os.path.isdir(directory) or name in paths.MODEL_ARCHES:
            continue  # 旧布局 {arch}/{precision}：缺少算法身份，迁移后才会出现
        combos.extend((name, arch, precision)
                      for arch in paths.MODEL_ARCHES
                      for precision in paths.MODEL_PRECISIONS)
    return combos


def installed_models(manifest: dict | None = None) -> list[dict]:
    """枚举本地已安装的模型唯一对象。

    * manifest 带 algorithm_id：只扫描该算法目录，verified 与该清单核对（下载前的快捷判断）；
    * manifest 为 {} 或缺 algorithm_id：返回空（调用方语义是「当前算法上下文没有可展示项」）；
    * manifest 为 None：跨全部算法扫描，verified 与各算法的清单缓存核对。
    """
    algorithm_id = (manifest or {}).get("algorithm_id")
    if manifest is not None and not algorithm_id:
        return []
    keys = (_discovered_model_keys() if algorithm_id is None
            else [(algorithm_id, arch, precision)
                  for arch in paths.MODEL_ARCHES
                  for precision in paths.MODEL_PRECISIONS])
    installed = []
    for key in keys:
        directory = paths.model_dir(key)
        try:
            with _install_lock:
                _restore_install(directory)
                cfg, weight = _read_model(directory)
                if (cfg.get("arch"), cfg.get("precision")) != (key[1], key[2]):
                    continue
                meta = _installation(directory)
                tracked = meta.get("files", {})
                unchanged = bool(tracked) and all(
                    tracked.get(filename) == _file_stamp(paths.model_file(directory, filename))
                    for filename in (_CONFIG, os.path.basename(weight))
                )
                file_size = meta.get("file_size", os.path.getsize(weight))
        except FileNotFoundError:
            continue
        except (OSError, ValueError) as exc:
            logger.warning("读取已安装模型 %s 失败: %s", format_key(key), exc)
            continue
        scoped = manifest if manifest is not None else load_cached_manifest(key[0])
        entry = select_model(scoped, key[1], key[2]) if scoped.get("algorithm_id") == key[0] else {}
        verified = unchanged and _same_installation(meta, key[0], entry)
        name = scoped.get("name")
        installed.append({
            **{field: cfg.get(field) for field in MODEL_FIELDS},
            "model": format_key(key),
            "algorithm_id": key[0],
            "algorithm_name": name.strip() if isinstance(name, str) and name.strip() else key[0],
            "file_size": file_size,
            "sha256": meta.get("sha256"),
            "verified": verified,
        })
    return installed


def _package_config(archive, members, entry: dict) -> dict:
    config_item = members.get(_CONFIG) if entry.get("format") != "pth" else None
    config = {}
    if config_item is not None:
        with archive.open(config_item) as source:
            config = json.load(source)
        if not isinstance(config, dict):
            raise ValueError("包内 config.json 应为 JSON 对象")

    for field in (*MODEL_FIELDS, "input", "classes", "class_names_zh"):
        declared, expected = config.get(field), entry.get(field)
        if field == "input" and isinstance(declared, dict) and isinstance(expected, dict):
            if any(expected.get(key) != value for key, value in declared.items()):
                raise ValueError("模型配置与清单不一致: input")
        elif field == "class_names_zh" and not declared and not expected:
            pass
        elif field in config and declared != expected:
            raise ValueError(f"模型配置与清单不一致: {field}")
        config[field] = expected
    if not isinstance(config["input"], dict) or not isinstance(config["classes"], list):
        raise ValueError("模型清单缺少有效的 input 或 classes")
    if config["format"] == "onnx" and not config["classes"]:
        raise ValueError("ONNX 模型清单缺少类别 classes")
    return config


def _package_weights(members, entry: dict) -> list:
    format_name = entry.get("format")
    if format_name not in _WEIGHTS:
        raise ValueError(f"未知模型格式: {format_name}")
    extensions = (".pt", ".pth") if format_name == "pth" else (f".{format_name}",)
    root_weights, variant_weights = [], []
    has_precision_dirs = False
    for name, item in members.items():
        path = PurePosixPath(name)
        if path.suffix.lower() not in extensions:
            continue
        root = path.parts[0].lower()
        if len(path.parts) > 1 and root in paths.MODEL_PRECISIONS:
            has_precision_dirs = True
            if root == entry["precision"]:
                variant_weights.append(item)
        else:
            root_weights.append(item)
    return variant_weights if has_precision_dirs else root_weights


def _extract_package(archive_path: str, directory: str, entry: dict,
                     remaining: Callable[[], float] | None = None) -> dict:
    files = {}
    with ZipFile(archive_path) as archive:
        members = {}
        for item in archive.infolist():
            path = PurePosixPath(item.filename)
            if item.is_dir() or path.is_absolute() or ".." in path.parts or "\\" in item.filename or ":" in item.filename:
                continue
            name = path.as_posix()
            if name in members:
                raise ValueError(f"模型 ZIP 包含重名条目: {name}")
            if stat.S_ISLNK(item.external_attr >> 16):
                raise ValueError(f"模型 ZIP 包含符号链接: {name}")
            members[name] = item

        config = _package_config(archive, members, entry)
        format_name = config["format"]
        candidates = _package_weights(members, entry)
        if not candidates:
            raise ValueError(f"模型 ZIP 中找不到 {entry['precision']} 的 {format_name} 权重")

        if format_name != "pth":
            name = _WEIGHTS[format_name]
            weight = next((item for item in candidates if item.filename == name), None)
            if weight is None:
                if len(candidates) != 1:
                    raise ValueError(f"模型 ZIP 中有多个 {format_name} 权重，请明确提供 {name}")
                weight = candidates[0]
            selected = {name: weight}
            if "labels.txt" in members:
                selected["labels.txt"] = members["labels.txt"]
            for filename, item in selected.items():
                destination = paths.model_file(directory, filename)
                with archive.open(item) as source, open(destination, "xb") as target:
                    for chunk in iter(lambda: source.read(CHUNK_SIZE), b""):
                        if remaining is not None:
                            remaining()
                        target.write(chunk)
                files[filename] = _file_stamp(destination)

    if format_name == "pth":
        destination = paths.model_file(directory, _ARCHIVE)
        os.replace(archive_path, destination)
        files[_ARCHIVE] = _file_stamp(destination)
    config_path = paths.model_file(directory, _CONFIG)
    write_json(config_path, config)
    files[_CONFIG] = _file_stamp(config_path)
    return files


def _commit_package(payload: str, directory: str, remaining: Callable[[], float] | None) -> None:
    previous = f"{directory}.previous"
    with _install_lock:
        if remaining is not None:
            remaining()
        _restore_install(directory)
        if os.path.isdir(previous):
            shutil.rmtree(previous)
        if os.path.exists(directory):
            os.replace(directory, previous)
        try:
            os.replace(payload, directory)
        except OSError:
            _restore_install(directory)
            raise
        if os.path.isdir(previous):
            shutil.rmtree(previous, ignore_errors=True)


def download_package(algorithm_id: str, arch: str, precision: str, entry: dict, *,
                     remaining: Callable[[], float] | None = None,
                     on_progress: Callable[[DownloadProgress], None] | None = None,
                     cancel_event=None) -> str:
    transfer = _PackageDownload(remaining, on_progress)

    def check_cancel():
        if cancel_event is not None and cancel_event.is_set():
            raise RuntimeError("下载已取消")

    check_cancel()
    try:
        key = (algorithm_id, arch, precision)
        directory = paths.model_dir(key)
        if (entry.get("arch"), entry.get("precision")) != (arch, precision):
            raise ValueError("模型清单条目与待下载版本不一致")
        expected_size = entry.get("file_size")
        if expected_size is not None and (type(expected_size) is not int or expected_size <= 0):
            raise ValueError("模型清单中的文件大小无效")
        transfer.total = expected_size
        expected = entry.get("sha256", "")
        if not isinstance(expected, str) or not re.fullmatch(r"[0-9a-f]{64}", expected):
            raise ValueError("模型清单的 SHA-256 无效")
        relative = entry.get("download_url")
        if not isinstance(relative, str) or not relative.startswith("/") or relative.startswith("//") or "\\" in relative:
            raise ValueError("模型下载地址必须是平台相对路径")
        location = urlsplit(relative)
        if location.netloc:
            raise ValueError("模型下载地址必须是平台相对路径")

        manifest = {"algorithm_id": algorithm_id, "models": [entry]}
        archive_present = os.path.isfile(paths.model_file(directory, _ARCHIVE))
        if (entry.get("format") != "pth" or archive_present) and any(
            item["verified"] and (item["arch"], item["precision"]) == (arch, precision)
            for item in installed_models(manifest)
        ):
            transfer.report("cached", "已找到通过校验的本地版本")
            return directory

        parent = paths.ensure_dir(os.path.dirname(directory))
        with tempfile.TemporaryDirectory(prefix=".download-", dir=parent) as staging:
            partial = paths.model_file(staging, "model.zip.part")
            for attempt in range(2):
                transfer.receive(partial, relative, location.path, expected_size)
                check_cancel()
                transfer.report("verify")
                if transfer.size == 0:
                    raise ValueError("模型 ZIP 为空")
                digest = hashlib.sha256()
                with open(partial, "rb") as stream:
                    for chunk in iter(lambda: stream.read(CHUNK_SIZE), b""):
                        if remaining is not None:
                            remaining()
                        check_cancel()
                        digest.update(chunk)
                actual = digest.hexdigest()
                if actual == expected:
                    break
                detail = f"模型 ZIP 的 SHA-256 校验失败\n预期 {expected}\n实际 {actual}"
                if attempt:
                    raise ValueError(detail)
                os.unlink(partial)
                transfer.size = 0
                transfer.total = expected_size
                transfer.report("restart", f"{detail}\n已删除校验失败的文件，将从头重下 1 次")

            transfer.report("extract", "SHA-256 校验通过")
            payload = paths.ensure_dir(paths.model_file(staging, "payload"))
            files = _extract_package(partial, payload, entry, remaining)
            write_json(paths.model_file(payload, _INSTALLATION), {
                "algorithm_id": algorithm_id, "sha256": expected, "file_size": transfer.size, "files": files,
            })
            check_cancel()
            transfer.report("install")
            _commit_package(payload, directory, remaining)
        transfer.report("complete")
        return directory
    except Exception as error:
        if on_progress is not None:
            transfer.report(transfer.phase, _failure_detail(error), failed=True)
        raise


def remove_installed_model(key: tuple[str, str, str]) -> None:
    """删除模型唯一对象的本地安装目录；调用方负责确认未被加载或占用。"""
    directory = paths.model_dir(key)
    if os.path.isdir(directory):
        shutil.rmtree(directory)
