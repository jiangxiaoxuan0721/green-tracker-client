"""GTClient 自动升级模块（基于 GitHub Releases）。"""
from updater.checker import (
    ReleaseAsset,
    ReleaseInfo,
    UpdateCheckResult,
    check_for_updates,
    clear_ignored_version,
    detect_platform_arch,
    fetch_latest_release,
    get_ignored_version,
    select_platform_asset,
    set_ignored_version,
)
from updater.downloader import (
    DownloadProgress,
    compute_sha256,
    download_update,
    parse_sha256_sums,
)
from updater.installer import (
    InstallPlan,
    detect_install_mode,
    prepare_and_apply_update,
)

__all__ = [
    "DownloadProgress",
    "InstallPlan",
    "ReleaseAsset",
    "ReleaseInfo",
    "UpdateCheckResult",
    "check_for_updates",
    "clear_ignored_version",
    "compute_sha256",
    "detect_install_mode",
    "detect_platform_arch",
    "download_update",
    "fetch_latest_release",
    "get_ignored_version",
    "parse_sha256_sums",
    "prepare_and_apply_update",
    "select_platform_asset",
    "set_ignored_version",
]
