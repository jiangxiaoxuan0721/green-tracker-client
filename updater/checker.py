"""GitHub Releases 更新检查模块。"""
from __future__ import annotations

import json
import os
import platform
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Sequence

import requests

import config
import version

GITHUB_API_BASE = "https://api.github.com"
_NON_INSTALLER_SUFFIXES = (".sha256", ".sha256sum", ".txt", ".sig", ".asc", ".md")


@dataclass(frozen=True)
class ReleaseAsset:
    name: str
    download_url: str
    size: int = 0
    sha256: str = ""


@dataclass(frozen=True)
class ReleaseInfo:
    version: str
    tag: str
    title: str
    notes: str
    published_at: str
    html_url: str
    prerelease: bool
    asset: Optional[ReleaseAsset] = None
    checksum_url: str = ""


@dataclass(frozen=True)
class UpdateCheckResult:
    current_version: str
    update_available: bool
    release: Optional[ReleaseInfo] = None
    ignored: bool = False
    error: Optional[str] = None


def detect_platform_arch(
    sys_platform: Optional[str] = None,
    machine: Optional[str] = None,
) -> tuple[str, str]:
    """标准化平台与架构标识。

    返回 `(platform_key, arch_key)`：
      * platform_key: `"windows"` / `"macos"` / `"linux"`
      * arch_key: `"x64"` / `"arm64"`（Linux 下返回 `"x86_64"` / `"arm64"`）
    """
    plat = (sys_platform or sys.platform).lower()
    mach = (machine or platform.machine()).lower()

    if plat.startswith("win"):
        platform_key = "windows"
    elif plat == "darwin":
        platform_key = "macos"
    else:
        platform_key = "linux"

    if mach in ("arm64", "aarch64"):
        arch_key = "arm64"
    elif mach in ("x86_64", "amd64", "x64"):
        arch_key = "x86_64" if platform_key == "linux" else "x64"
    else:
        arch_key = mach or "x64"

    return platform_key, arch_key


def _arch_aliases(arch_key: str) -> tuple[str, ...]:
    norm = arch_key.lower()
    if norm in ("x64", "x86_64", "amd64"):
        return ("x64", "x86_64", "amd64", "win64")
    if norm in ("arm64", "aarch64"):
        return ("arm64", "aarch64")
    return (norm,)


def _find_checksum_url(assets: Sequence[ReleaseAsset], chosen: Optional[ReleaseAsset]) -> str:
    if chosen is not None:
        specific = f"{chosen.name.lower()}.sha256"
        for asset in assets:
            if asset.name.lower() == specific:
                return asset.download_url
    for asset in assets:
        lower = asset.name.lower()
        if lower in ("sha256sums.txt", "sha256sums", "checksums.txt"):
            return asset.download_url
    return ""


def _arch_match_score(name_lower: str, arch_key: str) -> int:
    """返回值：2 = 精确匹配目标架构，1 = 无架构标记（通用），0 = 其他架构（不匹配）。"""
    aliases = _arch_aliases(arch_key)
    if any(alias in name_lower for alias in aliases):
        return 2
    other_aliases = (
        ("arm64", "aarch64")
        if arch_key.lower() in ("x64", "x86_64", "amd64")
        else ("x64", "x86_64", "amd64", "win64")
    )
    if any(other in name_lower for other in other_aliases):
        return 0
    return 1


def select_platform_asset(
    assets: Sequence[ReleaseAsset],
    platform_key: str,
    arch_key: str,
    *,
    prefer_appimage: bool = False,
) -> tuple[Optional[ReleaseAsset], str]:
    """根据平台与架构从 Release 资产列表中选出最佳安装包及校验文件 URL。"""
    candidates = [
        a for a in assets
        if not a.name.lower().endswith(_NON_INSTALLER_SUFFIXES)
    ]

    best: Optional[ReleaseAsset] = None
    best_score = (-1, -1)

    for asset in candidates:
        name = asset.name.lower()
        arch_score = _arch_match_score(name, arch_key)
        if arch_score == 0:
            continue

        kind_score = -1
        if platform_key == "windows":
            if name.endswith(".exe") and "setup" in name:
                kind_score = 40
            elif name.endswith(".exe"):
                kind_score = 30
            elif name.endswith(".zip") and ("windows" in name or "win" in name):
                kind_score = 20
        elif platform_key == "macos":
            if name.endswith(".dmg"):
                kind_score = 40
            elif name.endswith(".zip") and ("macos" in name or "darwin" in name or "mac" in name):
                kind_score = 20
        else:
            if name.endswith(".appimage"):
                kind_score = 50 if prefer_appimage else 40
            elif name.endswith(".tar.gz") and "linux" in name:
                kind_score = 30
            elif name.endswith(".deb"):
                kind_score = 20

        if kind_score < 0:
            continue

        score = (kind_score, arch_score)
        if score > best_score:
            best = asset
            best_score = score

    return best, _find_checksum_url(assets, best)


def _state_path() -> Path:
    return Path(config.config_dir()) / "update_state.json"


def _read_state() -> dict:
    try:
        with open(_state_path(), encoding="utf-8") as stream:
            data = json.load(stream)
            return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_state(data: dict) -> None:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)


def get_ignored_version() -> str:
    return str(_read_state().get("ignored_version") or "").strip()


def set_ignored_version(ver: str) -> None:
    data = _read_state()
    data["ignored_version"] = (ver or "").strip().lstrip("vV")
    _write_state(data)


def clear_ignored_version() -> None:
    data = _read_state()
    if "ignored_version" in data:
        data.pop("ignored_version", None)
        _write_state(data)


def _github_headers() -> dict[str, str]:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"{config.APP_SHORT_NAME}/{config.APP_VERSION}",
    }
    token = (os.getenv("GITHUB_TOKEN") or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _parse_release_payload(
    payload: dict,
    *,
    platform_arch: Optional[tuple[str, str]] = None,
) -> ReleaseInfo:
    tag = str(payload.get("tag_name") or "").strip()
    ver = tag.lstrip("vV") or str(payload.get("name") or "").strip()
    raw_assets = payload.get("assets") or []
    assets = [
        ReleaseAsset(
            name=str(item.get("name") or ""),
            download_url=str(item.get("browser_download_url") or ""),
            size=int(item.get("size") or 0),
        )
        for item in raw_assets
        if isinstance(item, dict) and item.get("name") and item.get("browser_download_url")
    ]
    plat, arch = platform_arch or detect_platform_arch()
    prefer_appimage = bool((os.getenv("APPIMAGE") or "").strip())
    asset, checksum_url = select_platform_asset(
        assets, plat, arch, prefer_appimage=prefer_appimage
    )
    return ReleaseInfo(
        version=ver,
        tag=tag,
        title=str(payload.get("name") or tag or ver),
        notes=str(payload.get("body") or ""),
        published_at=str(payload.get("published_at") or ""),
        html_url=str(payload.get("html_url") or ""),
        prerelease=bool(payload.get("prerelease", False)),
        asset=asset,
        checksum_url=checksum_url,
    )


def fetch_latest_release(
    repo: str,
    *,
    channel: str = "stable",
    timeout: float = 10.0,
    platform_arch: Optional[tuple[str, str]] = None,
) -> Optional[ReleaseInfo]:
    """从 GitHub Releases 获取最新可安装版本。"""
    cleaned_repo = (repo or "").strip().strip("/")
    if not cleaned_repo or "/" not in cleaned_repo:
        raise ValueError(f"无效的 GitHub 更新仓库: {repo!r}")

    headers = _github_headers()
    if channel == "stable":
        latest_url = f"{GITHUB_API_BASE}/repos/{cleaned_repo}/releases/latest"
        resp = requests.get(latest_url, headers=headers, timeout=timeout)
        if resp.status_code != 404:
            resp.raise_for_status()
            payload = resp.json()
            if isinstance(payload, dict) and not payload.get("draft"):
                return _parse_release_payload(payload, platform_arch=platform_arch)
            return None

    list_url = f"{GITHUB_API_BASE}/repos/{cleaned_repo}/releases"
    resp = requests.get(list_url, headers=headers, timeout=timeout)
    resp.raise_for_status()
    items = resp.json()
    if not isinstance(items, list):
        return None
    for item in items:
        if not isinstance(item, dict) or item.get("draft"):
            continue
        if channel == "stable" and item.get("prerelease"):
            continue
        return _parse_release_payload(item, platform_arch=platform_arch)
    return None


def check_for_updates(
    *,
    current_version: Optional[str] = None,
    repo: Optional[str] = None,
    channel: Optional[str] = None,
    respect_ignored: bool = True,
    timeout: float = 10.0,
) -> UpdateCheckResult:
    """检查 GitHub Releases 是否有新版本，网络/解析失败时安全返回错误信息。"""
    cur = (current_version or config.APP_VERSION).strip()
    target_repo = (repo or config.update_repo()).strip()
    target_channel = (channel or config.update_channel()).strip().lower()

    try:
        release = fetch_latest_release(
            target_repo, channel=target_channel, timeout=timeout
        )
    except Exception as exc:
        return UpdateCheckResult(
            current_version=cur,
            update_available=False,
            error=str(exc),
        )

    if release is None or not release.version:
        return UpdateCheckResult(
            current_version=cur,
            update_available=False,
            release=release,
        )

    newer = version.is_newer_version(release.version, cur)
    ignored = bool(
        newer
        and respect_ignored
        and get_ignored_version() == release.version.lstrip("vV")
    )
    return UpdateCheckResult(
        current_version=cur,
        update_available=newer,
        release=release,
        ignored=ignored,
    )
