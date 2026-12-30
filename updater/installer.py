"""跨平台更新包安装与重启辅助模块。"""
from __future__ import annotations

import os
import stat
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import version


@dataclass(frozen=True)
class InstallPlan:
    mode: str
    command: list[str]
    message: str
    requires_exit: bool
    script_path: Optional[Path] = None


def detect_install_mode() -> str:
    """识别当前应用运行形态。"""
    if (os.getenv("APPIMAGE") or "").strip():
        return "appimage"
    if not version.is_frozen():
        return "source"
    if sys.platform == "win32":
        return "windows_exe"
    if sys.platform == "darwin":
        return "macos_app"
    return "linux_binary"


def _write_script(name: str, content: str, *, executable: bool = True) -> Path:
    path = Path(tempfile.gettempdir()) / name
    path.write_text(content, encoding="utf-8")
    if executable:
        try:
            mode = path.stat().st_mode
            path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        except OSError:
            pass
    return path


def _make_executable(path: Path) -> None:
    try:
        mode = path.stat().st_mode
        path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError:
        pass


def _spawn_detached(command: list[str]) -> None:
    if not command:
        return
    if sys.platform == "win32":
        flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(
            subprocess, "DETACHED_PROCESS", 0
        )
        subprocess.Popen(
            command,
            close_fds=True,
            creationflags=flags,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    else:
        subprocess.Popen(
            command,
            close_fds=True,
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def _sh_quote(value: object) -> str:
    text = str(value)
    return "'" + text.replace("'", "'\"'\"'") + "'"


def _build_windows_plan(pkg: Path, target: Path, pid: int) -> InstallPlan:
    lower = pkg.name.lower()
    if lower.endswith(".exe") and "setup" in lower:
        return InstallPlan(
            mode="windows_exe",
            command=[str(pkg), "/SILENT", "/CLOSEAPPLICATIONS", "/RESTARTAPPLICATIONS"],
            message="即将启动安装向导完成更新并重启应用。",
            requires_exit=True,
        )

    script_name = f"gtclient_update_{pid}.cmd"
    if lower.endswith(".zip"):
        target_dir = target.parent
        content = (
            "@echo off\r\n"
            f"set PID={pid}\r\n"
            f"set PKG={pkg}\r\n"
            f"set DST={target_dir}\r\n"
            f"set EXE={target}\r\n"
            ":waitloop\r\n"
            "tasklist /FI \"PID eq %PID%\" 2>nul | find \"%PID%\" >nul\r\n"
            "if not errorlevel 1 (\r\n"
            "  timeout /t 1 /nobreak >nul\r\n"
            "  goto waitloop\r\n"
            ")\r\n"
            "powershell -NoProfile -Command \"Expand-Archive -LiteralPath '%PKG%' -DestinationPath '%DST%' -Force\"\r\n"
            "if exist \"%EXE%\" start \"\" \"%EXE%\"\r\n"
            "del \"%~f0\"\r\n"
        )
    else:
        content = (
            "@echo off\r\n"
            f"set PID={pid}\r\n"
            f"set PKG={pkg}\r\n"
            f"set EXE={target}\r\n"
            ":waitloop\r\n"
            "tasklist /FI \"PID eq %PID%\" 2>nul | find \"%PID%\" >nul\r\n"
            "if not errorlevel 1 (\r\n"
            "  timeout /t 1 /nobreak >nul\r\n"
            "  goto waitloop\r\n"
            ")\r\n"
            "copy /Y \"%PKG%\" \"%EXE%\" >nul\r\n"
            "start \"\" \"%EXE%\"\r\n"
            "del \"%~f0\"\r\n"
        )
    script = _write_script(script_name, content, executable=False)
    return InstallPlan(
        mode="windows_exe",
        command=["cmd", "/c", str(script)],
        message="应用即将退出并自动替换为新版本后重新启动。",
        requires_exit=True,
        script_path=script,
    )


def _build_appimage_plan(pkg: Path, target: Path, pid: int) -> InstallPlan:
    _make_executable(pkg)
    script = _write_script(
        f"gtclient_update_{pid}.sh",
        "\n".join([
            "#!/bin/sh",
            f"PID={pid}",
            f"PKG={_sh_quote(pkg)}",
            f"TARGET={_sh_quote(target)}",
            "BAK=\"${TARGET}.bak\"",
            "while kill -0 \"$PID\" 2>/dev/null; do sleep 0.3; done",
            "cp -f \"$TARGET\" \"$BAK\" 2>/dev/null || true",
            "if mv -f \"$PKG\" \"$TARGET\"; then",
            "  chmod +x \"$TARGET\"",
            "  rm -f \"$BAK\"",
            "  \"$TARGET\" >/dev/null 2>&1 &",
            "else",
            "  [ -f \"$BAK\" ] && mv -f \"$BAK\" \"$TARGET\"",
            "fi",
            "rm -f \"$0\"",
        ]) + "\n",
    )
    return InstallPlan(
        mode="appimage",
        command=["/bin/sh", str(script)],
        message="应用即将退出并自动更新 AppImage 后重新启动。",
        requires_exit=True,
        script_path=script,
    )


def _build_linux_binary_plan(pkg: Path, target: Path, pid: int) -> InstallPlan:
    lower = pkg.name.lower()
    if lower.endswith(".appimage"):
        _make_executable(pkg)
        return InstallPlan(
            mode="linux_binary",
            command=[str(pkg)],
            message="即将启动新版本 AppImage。",
            requires_exit=True,
        )
    if lower.endswith(".deb"):
        return InstallPlan(
            mode="linux_binary",
            command=[],
            message=f"DEB 安装包已下载至：{pkg}\n请执行 sudo dpkg -i \"{pkg}\" 完成升级。",
            requires_exit=False,
        )

    app_dir = target.parent
    script = _write_script(
        f"gtclient_update_{pid}.sh",
        "\n".join([
            "#!/bin/sh",
            f"PID={pid}",
            f"PKG={_sh_quote(pkg)}",
            f"APP_DIR={_sh_quote(app_dir)}",
            f"EXE={_sh_quote(target)}",
            "TMP_DIR=\"$(mktemp -d)\"",
            "while kill -0 \"$PID\" 2>/dev/null; do sleep 0.3; done",
            "if tar -xzf \"$PKG\" -C \"$TMP_DIR\"; then",
            "  SRC=\"$(find \"$TMP_DIR\" -mindepth 1 -maxdepth 1 -type d | head -n 1)\"",
            "  [ -z \"$SRC\" ] && SRC=\"$TMP_DIR\"",
            "  cp -af \"$SRC\"/. \"$APP_DIR\"/",
            "fi",
            "rm -rf \"$TMP_DIR\"",
            "chmod +x \"$EXE\" 2>/dev/null || true",
            "\"$EXE\" >/dev/null 2>&1 &",
            "rm -f \"$0\"",
        ]) + "\n",
    )
    return InstallPlan(
        mode="linux_binary",
        command=["/bin/sh", str(script)],
        message="应用即将退出并解压替换新版本后重新启动。",
        requires_exit=True,
        script_path=script,
    )


def _find_macos_app_bundle(executable: Path) -> Path:
    for parent in [executable, *executable.parents]:
        if parent.name.endswith(".app"):
            return parent
    return executable.parent


def _build_macos_plan(pkg: Path, target: Path, pid: int) -> InstallPlan:
    lower = pkg.name.lower()
    if lower.endswith(".dmg"):
        return InstallPlan(
            mode="macos_app",
            command=["open", str(pkg)],
            message="已打开更新镜像，请将 GTClient.app 拖入「应用程序」文件夹完成覆盖升级。",
            requires_exit=False,
        )

    app_bundle = _find_macos_app_bundle(target)
    script = _write_script(
        f"gtclient_update_{pid}.sh",
        "\n".join([
            "#!/bin/sh",
            f"PID={pid}",
            f"PKG={_sh_quote(pkg)}",
            f"APP_BUNDLE={_sh_quote(app_bundle)}",
            "TMP_DIR=\"$(mktemp -d)\"",
            "while kill -0 \"$PID\" 2>/dev/null; do sleep 0.3; done",
            "if ditto -xk \"$PKG\" \"$TMP_DIR\"; then",
            "  NEW_APP=\"$(find \"$TMP_DIR\" -maxdepth 2 -name '*.app' -type d | head -n 1)\"",
            "  if [ -n \"$NEW_APP\" ]; then",
            "    rm -rf \"$APP_BUNDLE\"",
            "    mv \"$NEW_APP\" \"$APP_BUNDLE\"",
            "  fi",
            "fi",
            "rm -rf \"$TMP_DIR\"",
            "open \"$APP_BUNDLE\"",
            "rm -f \"$0\"",
        ]) + "\n",
    )
    return InstallPlan(
        mode="macos_app",
        command=["/bin/sh", str(script)],
        message="应用即将退出并自动替换 GTClient.app 后重新启动。",
        requires_exit=True,
        script_path=script,
    )


def prepare_and_apply_update(
    downloaded_file: Path,
    *,
    mode: Optional[str] = None,
    target_path: Optional[Path] = None,
    pid: Optional[int] = None,
    launch: bool = True,
) -> InstallPlan:
    """生成并（可选）执行更新安装计划。"""
    pkg = Path(downloaded_file).resolve()
    if not pkg.exists():
        raise FileNotFoundError(f"更新包不存在: {pkg}")

    effective_mode = mode or detect_install_mode()
    current_pid = os.getpid() if pid is None else int(pid)

    if effective_mode == "source":
        return InstallPlan(
            mode="source",
            command=[],
            message=f"当前为源码运行模式，更新包已下载至：{pkg}",
            requires_exit=False,
        )

    if target_path is not None:
        target = Path(target_path)
    elif effective_mode == "appimage" and (os.getenv("APPIMAGE") or "").strip():
        target = Path(os.environ["APPIMAGE"]).resolve()
    else:
        target = version.executable_path()

    if effective_mode == "windows_exe":
        plan = _build_windows_plan(pkg, target, current_pid)
    elif effective_mode == "appimage":
        plan = _build_appimage_plan(pkg, target, current_pid)
    elif effective_mode == "macos_app":
        plan = _build_macos_plan(pkg, target, current_pid)
    elif effective_mode == "linux_binary":
        plan = _build_linux_binary_plan(pkg, target, current_pid)
    else:
        plan = InstallPlan(
            mode=effective_mode,
            command=[],
            message=f"更新包已下载至：{pkg}",
            requires_exit=False,
        )

    if launch and plan.command:
        _spawn_detached(plan.command)
    return plan
