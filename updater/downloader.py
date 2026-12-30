"""更新包流式下载与 SHA-256 校验模块。"""
from __future__ import annotations

import hashlib
import os
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

import requests

import config
from updater.checker import ReleaseInfo

_CHUNK_SIZE = 65536
_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


@dataclass(frozen=True)
class DownloadProgress:
    downloaded: int
    total: int
    stage: str


def parse_sha256_sums(content: str, filename: str) -> Optional[str]:
    """从 `SHA256SUMS.txt` 或单文件 `.sha256` 中提取目标文件的 SHA-256。"""
    target_lower = filename.strip().lower()
    for raw_line in (content or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if _SHA256_RE.match(line):
            return line.lower()
        parts = line.split(None, 1)
        if len(parts) == 2 and _SHA256_RE.match(parts[0]):
            name = parts[1].strip().lstrip("*").strip()
            if Path(name).name.lower() == target_lower or name.lower() == target_lower:
                return parts[0].lower()
    return None


def compute_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        while True:
            chunk = stream.read(_CHUNK_SIZE)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest().lower()


def _emit(
    on_progress: Optional[Callable[[DownloadProgress], None]],
    downloaded: int,
    total: int,
    stage: str,
) -> None:
    if on_progress is not None:
        on_progress(DownloadProgress(downloaded=downloaded, total=total, stage=stage))


def _cleanup(path: Path) -> None:
    try:
        if path.exists():
            path.unlink()
    except OSError:
        pass


def download_update(
    release: ReleaseInfo,
    *,
    dest_dir: Optional[Path] = None,
    on_progress: Optional[Callable[[DownloadProgress], None]] = None,
    cancel_event: Optional[threading.Event] = None,
    timeout: float = 30.0,
) -> Path:
    """下载更新包并校验 SHA-256，支持协作式取消与原子落盘。"""
    asset = release.asset
    if asset is None or not asset.download_url:
        raise ValueError("当前平台没有可用的更新安装包")

    target_dir = (
        Path(dest_dir)
        if dest_dir is not None
        else Path(config.data_root()) / "updates" / release.version
    )
    target_dir.mkdir(parents=True, exist_ok=True)
    target_path = target_dir / asset.name
    part_path = target_dir / f"{asset.name}.part"

    expected_sha = (asset.sha256 or "").strip().lower()
    headers = {"User-Agent": f"{config.APP_SHORT_NAME}/{config.APP_VERSION}"}
    token = (os.getenv("GITHUB_TOKEN") or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"

    _emit(on_progress, 0, asset.size, "connect")

    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("下载已取消")

    downloaded = 0
    total = asset.size
    try:
        with requests.get(
            asset.download_url, stream=True, headers=headers, timeout=timeout
        ) as resp:
            resp.raise_for_status()
            content_length = resp.headers.get("Content-Length")
            if content_length and content_length.isdigit():
                total = int(content_length)
            with open(part_path, "wb") as stream:
                for chunk in resp.iter_content(chunk_size=_CHUNK_SIZE):
                    if cancel_event is not None and cancel_event.is_set():
                        raise RuntimeError("下载已取消")
                    if not chunk:
                        continue
                    stream.write(chunk)
                    downloaded += len(chunk)
                    _emit(on_progress, downloaded, total, "download")

        if not expected_sha and release.checksum_url:
            _emit(on_progress, downloaded, total, "verify")
            sum_resp = requests.get(
                release.checksum_url, headers=headers, timeout=timeout
            )
            sum_resp.raise_for_status()
            parsed = parse_sha256_sums(sum_resp.text, asset.name)
            if parsed:
                expected_sha = parsed

        if expected_sha:
            _emit(on_progress, downloaded, total, "verify")
            actual_sha = compute_sha256(part_path)
            if actual_sha != expected_sha:
                raise RuntimeError("安装包 SHA-256 校验失败")

        os.replace(part_path, target_path)
        _emit(on_progress, downloaded, total or downloaded, "complete")
        return target_path
    except Exception:
        _cleanup(part_path)
        raise
