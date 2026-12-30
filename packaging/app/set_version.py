#!/usr/bin/env python3
"""CI 构建辅助：注入版本号到 version.py 或生成发布目录 SHA256SUMS.txt。"""
from __future__ import annotations

import argparse
import hashlib
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
_SKIP_SUFFIXES = (".sha256", ".sha256sum")
_SKIP_NAMES = {"SHA256SUMS.txt", "sha256sums.txt"}


def set_version(new_version: str, version_file: Path | None = None) -> None:
    cleaned = new_version.strip().lstrip("vV")
    if not cleaned:
        raise ValueError("版本号不能为空")
    target = version_file or (REPO_ROOT / "version.py")
    content = target.read_text(encoding="utf-8")
    updated, count = re.subn(
        r'^APP_VERSION\s*=\s*"[^"]*"',
        f'APP_VERSION = "{cleaned}"',
        content,
        count=1,
        flags=re.MULTILINE,
    )
    if count != 1:
        raise RuntimeError(f"未在 {target} 中找到 APP_VERSION 声明")
    target.write_text(updated, encoding="utf-8")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        while True:
            chunk = stream.read(65536)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def write_checksums(release_dir: Path) -> Path:
    if not release_dir.is_dir():
        raise FileNotFoundError(f"目录不存在: {release_dir}")
    lines: list[str] = []
    for entry in sorted(release_dir.iterdir(), key=lambda p: p.name):
        if not entry.is_file():
            continue
        if entry.name in _SKIP_NAMES or entry.name.lower().endswith(_SKIP_SUFFIXES):
            continue
        lines.append(f"{_sha256(entry)}  {entry.name}")
    out_path = release_dir / "SHA256SUMS.txt"
    out_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return out_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="GTClient 发版辅助工具")
    parser.add_argument("--version", help="将版本号写入 version.py")
    parser.add_argument("--checksums", help="为指定目录生成 SHA256SUMS.txt")
    args = parser.parse_args(argv)

    if args.version:
        set_version(args.version)
        print(f"Updated APP_VERSION -> {args.version.strip().lstrip('vV')}")
    if args.checksums:
        out = write_checksums(Path(args.checksums))
        print(f"Wrote checksums -> {out}")
    if not args.version and not args.checksums:
        parser.error("请至少指定 --version 或 --checksums")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
