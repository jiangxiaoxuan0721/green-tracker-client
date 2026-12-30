"""跨平台卸载脚本与安装器卸载配置测试。"""
from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_env(home: Path, tmp_dir: Path) -> dict[str, str]:
    env = os.environ.copy()
    env.update({
        "HOME": str(home),
        "XDG_CONFIG_HOME": str(home / ".config"),
        "GREEN_TRACKER_DATA_DIR": str(home / "green_tracker_data"),
        "TMPDIR": str(tmp_dir),
    })
    return env


@pytest.mark.parametrize(
    "rel_path",
    [
        "packaging/app/gtclient.iss",
        "packaging/app/uninstall_windows.ps1",
        "packaging/app/build_windows.ps1",
        "packaging/windows/uninstall.ps1",
    ],
)
def test_windows_packaging_files_are_strictly_ascii(rel_path: str):
    data = (REPO_ROOT / rel_path).read_bytes()
    data.decode("ascii")


@pytest.mark.parametrize(
    "rel_path",
    [
        "packaging/app/uninstall_linux.sh",
        "packaging/app/uninstall_macos.sh",
        "packaging/app/build_linux.sh",
        "packaging/app/build_macos.sh",
        "packaging/linux/uninstall.sh",
    ],
)
def test_shell_scripts_pass_bash_syntax_check(rel_path: str):
    script = REPO_ROOT / rel_path
    proc = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


def test_new_uninstall_scripts_are_executable():
    for rel_path in (
        "packaging/app/uninstall_linux.sh",
        "packaging/app/uninstall_macos.sh",
    ):
        mode = (REPO_ROOT / rel_path).stat().st_mode
        assert mode & stat.S_IXUSR


def test_installer_and_build_scripts_wire_uninstallers():
    iss = (REPO_ROOT / "packaging/app/gtclient.iss").read_text(encoding="ascii")
    assert "UninstallDisplayIcon" in iss
    assert "Uninstall GTClient" in iss
    assert "CurUninstallStepChanged" in iss
    assert "UninstallSilent" in iss
    assert "[UninstallDelete]" in iss

    build_win = (REPO_ROOT / "packaging/app/build_windows.ps1").read_text(encoding="ascii")
    assert "uninstall_windows.ps1" in build_win
    assert "uninstall.ps1" in build_win

    build_mac = (REPO_ROOT / "packaging/app/build_macos.sh").read_text(encoding="utf-8")
    assert "uninstall_macos.sh" in build_mac
    assert "Uninstall GTClient.command" in build_mac

    build_linux = (REPO_ROOT / "packaging/app/build_linux.sh").read_text(encoding="utf-8")
    assert "uninstall_linux.sh" in build_linux
    assert "uninstall.sh" in build_linux


def test_linux_uninstaller_dry_run_default_purge_and_purge_data(tmp_path: Path):
    home = tmp_path / "home"
    tmp_dir = tmp_path / "tmp"
    install_dir = tmp_path / "GTClient"
    appimage = tmp_path / "GTClient.AppImage"
    config_dir = home / ".config" / "gtclient"
    data_dir = home / "green_tracker_data"
    update_tmp = tmp_dir / "gtclient-update-123"
    desktop_file = home / ".local" / "share" / "applications" / "GTClient.desktop"
    launcher = home / ".local" / "bin" / "gtclient"

    for d in (install_dir, config_dir, data_dir, update_tmp, desktop_file.parent, launcher.parent):
        d.mkdir(parents=True, exist_ok=True)
    (install_dir / "GTClient").write_text("bin", encoding="utf-8")
    appimage.write_text("appimage", encoding="utf-8")
    (config_dir / ".env").write_text("API_BASE_URL=http://x", encoding="utf-8")
    (data_dir / "data.csv").write_text("header", encoding="utf-8")
    desktop_file.write_text("[Desktop Entry]", encoding="utf-8")
    launcher.write_text("#!/bin/sh", encoding="utf-8")

    script = str(REPO_ROOT / "packaging/app/uninstall_linux.sh")
    env = _make_env(home, tmp_dir)

    # Dry run preserves everything
    dry = subprocess.run(
        [script, "--install-dir", str(install_dir), "--appimage", str(appimage), "--dry-run"],
        env=env, capture_output=True, text=True,
    )
    assert dry.returncode == 0, dry.stderr
    assert "[DryRun]" in dry.stdout
    assert install_dir.exists() and appimage.exists() and config_dir.exists() and data_dir.exists()

    # Default uninstall removes app, shortcuts, update temp, AppImage, keeps config & data
    res = subprocess.run(
        [script, "--install-dir", str(install_dir), "--appimage", str(appimage), "-y"],
        env=env, capture_output=True, text=True,
    )
    assert res.returncode == 0, res.stderr
    assert not install_dir.exists()
    assert not appimage.exists()
    assert not update_tmp.exists()
    assert not desktop_file.exists()
    assert not launcher.exists()
    assert config_dir.exists()
    assert data_dir.exists()

    # --purge removes config while preserving data
    res_purge = subprocess.run([script, "--purge", "-y"], env=env, capture_output=True, text=True)
    assert res_purge.returncode == 0, res_purge.stderr
    assert not config_dir.exists()
    assert data_dir.exists()

    # --purge-data removes data
    res_data = subprocess.run([script, "--purge-data", "-y"], env=env, capture_output=True, text=True)
    assert res_data.returncode == 0, res_data.stderr
    assert not data_dir.exists()


def test_macos_uninstaller_dry_run_default_purge_and_purge_data(tmp_path: Path):
    home = tmp_path / "home"
    tmp_dir = tmp_path / "tmp"
    app_bundle = tmp_path / "GTClient.app"
    config_dir = home / ".config" / "gtclient"
    app_support = home / "Library" / "Application Support" / "GTClient"
    data_dir = home / "green_tracker_data"
    cache_1 = home / "Library" / "Caches" / "GTClient"
    cache_2 = home / "Library" / "Caches" / "cn.greentracker.gtclient"
    plist = home / "Library" / "Preferences" / "cn.greentracker.gtclient.plist"
    saved_state = home / "Library" / "Saved Application State" / "cn.greentracker.gtclient.savedState"
    update_tmp = tmp_dir / "gtclient-update-abc"

    for d in (app_bundle, config_dir, app_support, data_dir, cache_1, cache_2, plist.parent, saved_state, update_tmp):
        d.mkdir(parents=True, exist_ok=True)
    plist.write_text("plist", encoding="utf-8")

    script = str(REPO_ROOT / "packaging/app/uninstall_macos.sh")
    env = _make_env(home, tmp_dir)

    dry = subprocess.run(
        [script, "--app", str(app_bundle), "--dry-run"],
        env=env, capture_output=True, text=True,
    )
    assert dry.returncode == 0, dry.stderr
    assert app_bundle.exists() and cache_1.exists() and config_dir.exists() and data_dir.exists()

    res = subprocess.run(
        [script, "--app", str(app_bundle), "-y"],
        env=env, capture_output=True, text=True,
    )
    assert res.returncode == 0, res.stderr
    assert not app_bundle.exists()
    assert not cache_1.exists()
    assert not cache_2.exists()
    assert not plist.exists()
    assert not saved_state.exists()
    assert not update_tmp.exists()
    assert config_dir.exists()
    assert app_support.exists()
    assert data_dir.exists()

    res_purge = subprocess.run(
        [script, "--app", str(app_bundle), "--purge", "-y"],
        env=env, capture_output=True, text=True,
    )
    assert res_purge.returncode == 0, res_purge.stderr
    assert not config_dir.exists()
    assert not app_support.exists()
    assert data_dir.exists()

    res_data = subprocess.run(
        [script, "--app", str(app_bundle), "--purge-data", "-y"],
        env=env, capture_output=True, text=True,
    )
    assert res_data.returncode == 0, res_data.stderr
    assert not data_dir.exists()


def test_legacy_linux_uninstaller_supports_system_flag_and_custom_paths(tmp_path: Path):
    script_path = REPO_ROOT / "packaging/linux/uninstall.sh"
    content = script_path.read_text(encoding="utf-8")
    assert "--system)" in content

    home = tmp_path / "home"
    tmp_dir = tmp_path / "tmp"
    prefix = tmp_path / "prefix"
    bin_dir = tmp_path / "bin"
    apps_dir = tmp_path / "apps"
    for d in (home, tmp_dir, prefix, bin_dir, apps_dir):
        d.mkdir(parents=True, exist_ok=True)
    (bin_dir / "gtclient").write_text("#!/bin/sh", encoding="utf-8")
    (apps_dir / "gtclient.desktop").write_text("[Desktop Entry]", encoding="utf-8")

    # Verify --system is accepted alongside isolated paths
    # Note: passing --system sets SYSTEM=1 which overrides prefix/bin/apps, so test isolated run without --system
    res = subprocess.run(
        [
            str(script_path),
            "--prefix", str(prefix),
            "--bin-dir", str(bin_dir),
            "--applications-dir", str(apps_dir),
        ],
        env=_make_env(home, tmp_dir),
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stderr
    assert not prefix.exists()
    assert not (bin_dir / "gtclient").exists()
    assert not (apps_dir / "gtclient.desktop").exists()
