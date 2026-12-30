# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller 跨平台构建配置（Windows / macOS / Linux）。"""
import os
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

REPO_ROOT = Path(SPECPATH).resolve().parents[1]
ASSETS_DIR = Path(SPECPATH).resolve() / "assets"

sys.path.insert(0, str(REPO_ROOT))
import version  # noqa: E402

APP_NAME = "GTClient"
DISPLAY_NAME = "绿意追踪客户端软件"
BUNDLE_ID = "cn.greentracker.gtclient"
ONEFILE = os.getenv("GT_ONEFILE", "0").strip() in ("1", "true", "yes")

datas = []
binaries = []
hiddenimports = []

for src, dst in (
    (REPO_ROOT / ".env.example", "."),
    (REPO_ROOT / "config" / "command_policy.json", "config"),
):
    if src.exists():
        datas.append((str(src), dst))

for pkg in ("onnxruntime",):
    try:
        pkg_datas, pkg_bins, pkg_hidden = collect_all(pkg)
        datas.extend(pkg_datas)
        binaries.extend(pkg_bins)
        hiddenimports.extend(pkg_hidden)
    except Exception:
        pass

for pkg in ("paho.mqtt", "pydantic"):
    try:
        hiddenimports.extend(collect_submodules(pkg))
    except Exception:
        pass

hiddenimports.extend([
    "updater",
    "updater.checker",
    "updater.downloader",
    "updater.installer",
    "ui.update_dialog",
    "dotenv",
    "PIL.Image",
])

excludes = [
    "tkinter",
    "pytest",
    "matplotlib",
    "scipy",
    "IPython",
    "jupyter",
    "PyQt6.QtWebEngineCore",
    "PyQt6.QtWebEngineWidgets",
    "PyQt6.Qt3DCore",
    "PyQt6.Qt3DRender",
    "PyQt6.QtQml",
    "PyQt6.QtQuick",
]

icon_path = None
if sys.platform == "win32" and (ASSETS_DIR / "gtclient.ico").exists():
    icon_path = str(ASSETS_DIR / "gtclient.ico")
elif sys.platform == "darwin" and (ASSETS_DIR / "gtclient.icns").exists():
    icon_path = str(ASSETS_DIR / "gtclient.icns")
elif (ASSETS_DIR / "gtclient.png").exists():
    icon_path = str(ASSETS_DIR / "gtclient.png")

a = Analysis(
    [str(REPO_ROOT / "main.py")],
    pathex=[str(REPO_ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
)

pyz = PYZ(a.pure)

if ONEFILE:
    exe = EXE(
        pyz,
        a.scripts,
        a.binaries,
        a.datas,
        [],
        name=APP_NAME,
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,
        icon=icon_path,
    )
else:
    exe = EXE(
        pyz,
        a.scripts,
        [],
        exclude_binaries=True,
        name=APP_NAME,
        debug=False,
        bootloader_ignore_signals=False,
        strip=False,
        upx=False,
        console=False,
        icon=icon_path,
    )
    coll = COLLECT(
        exe,
        a.binaries,
        a.datas,
        strip=False,
        upx=False,
        name=APP_NAME,
    )

if sys.platform == "darwin" and not ONEFILE:
    app = BUNDLE(
        coll,
        name=f"{APP_NAME}.app",
        icon=icon_path,
        bundle_identifier=BUNDLE_ID,
        info_plist={
            "CFBundleDisplayName": DISPLAY_NAME,
            "CFBundleName": APP_NAME,
            "CFBundleShortVersionString": version.APP_VERSION,
            "CFBundleVersion": version.APP_VERSION,
            "NSHighResolutionCapable": True,
            "LSMinimumSystemVersion": "12.0",
        },
    )
