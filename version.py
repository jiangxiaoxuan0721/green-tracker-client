"""应用版本与运行形态的唯一来源。"""
from __future__ import annotations

import re
import sys
from pathlib import Path

APP_VERSION = "2026.1230"
DEFAULT_UPDATE_REPO = "jiangxiaoxuan0721/green-tracker-client"

_VERSION_SPLIT_RE = re.compile(r"^v?(?P<core>[0-9][0-9.]*)(?:-(?P<pre>[0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$", re.IGNORECASE)


def is_frozen() -> bool:
    """当前是否运行在 PyInstaller 冻结后的独立应用中。"""
    return bool(getattr(sys, "frozen", False))


def bundle_dir() -> Path:
    """返回资源根目录：冻结态为 sys._MEIPASS，开发态为仓库根目录。"""
    if is_frozen() and hasattr(sys, "_MEIPASS"):
        return Path(getattr(sys, "_MEIPASS"))
    return Path(__file__).resolve().parent


def executable_path() -> Path:
    """返回当前应用入口路径（冻结态为可执行文件，源码态为 main.py）。"""
    if is_frozen():
        return Path(sys.executable).resolve()
    return Path(__file__).resolve().parent / "main.py"


def parse_version(raw: str) -> tuple[tuple[int, ...], bool, str]:
    """解析版本号为 `(数字元组, 是否预发布, 预发布标签)`。

    同时兼容 CalVer（如 `v2026.1230`、`2026.1230.1`）与 SemVer（如 `1.2.3-rc.1`）。
    """
    text = (raw or "").strip()
    match = _VERSION_SPLIT_RE.match(text)
    if match:
        core_str = match.group("core")
        pre = (match.group("pre") or "").strip()
        parts = tuple(int(p) for p in core_str.split(".") if p.isdigit())
        if parts:
            return parts, bool(pre), pre.lower()

    nums = re.findall(r"\d+", text)
    if not nums:
        return (0,), False, ""
    return tuple(int(n) for n in nums), False, ""


def is_newer_version(candidate: str, current: str) -> bool:
    """判断 candidate 是否严格高于 current。"""
    cand_nums, cand_is_pre, cand_pre = parse_version(candidate)
    curr_nums, curr_is_pre, curr_pre = parse_version(current)

    width = max(len(cand_nums), len(curr_nums))
    cand_padded = cand_nums + (0,) * (width - len(cand_nums))
    curr_padded = curr_nums + (0,) * (width - len(curr_nums))

    if cand_padded != curr_padded:
        return cand_padded > curr_padded

    # 主版本号相同：正式版高于预发布版
    if cand_is_pre != curr_is_pre:
        return not cand_is_pre
    if cand_is_pre and curr_is_pre:
        return cand_pre > curr_pre
    return False
