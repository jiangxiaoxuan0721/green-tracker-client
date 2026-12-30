"""自动升级模块、冻结态配置与跨平台打包辅助的测试。"""
from __future__ import annotations

import hashlib
import importlib.util
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

import config
import env_settings
import version
from ui.env_panel import EnvironmentPanel
from ui.main_window import MainWindow
from ui.update_dialog import UpdateDialog
from updater import (
    ReleaseAsset,
    ReleaseInfo,
    UpdateCheckResult,
    check_for_updates,
    download_update,
    get_ignored_version,
    parse_sha256_sums,
    prepare_and_apply_update,
    select_platform_asset,
    set_ignored_version,
)

ROOT = Path(__file__).resolve().parent.parent


def _load_script_module(name: str, rel_path: str):
    path = ROOT / rel_path
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ============================================================
# 版本解析与比较
# ============================================================

def test_parse_and_compare_versions():
    assert version.parse_version("v2026.1230") == ((2026, 1230), False, "")
    assert version.parse_version("1.2.3-rc.1") == ((1, 2, 3), True, "rc.1")

    assert version.is_newer_version("v2026.1231", "2026.1230") is True
    assert version.is_newer_version("2026.1230.1", "2026.1230") is True
    assert version.is_newer_version("2026.1230", "v2026.1230") is False
    assert version.is_newer_version("2026.1229", "2026.1230") is False
    # 正式版高于同版本号的预发布版
    assert version.is_newer_version("2.0.0", "2.0.0-rc.1") is True
    assert version.is_newer_version("2.0.0-rc.2", "2.0.0-rc.1") is True
    assert version.is_newer_version("2.0.0-rc.1", "2.0.0") is False


# ============================================================
# 资产选择
# ============================================================

def _sample_assets() -> list[ReleaseAsset]:
    return [
        ReleaseAsset("GTClient-2026.1231-windows-x64-setup.exe", "https://example/win-setup.exe", 100),
        ReleaseAsset("GTClient-2026.1231-windows-x64.zip", "https://example/win.zip", 90),
        ReleaseAsset("GTClient-2026.1231-macos-arm64.dmg", "https://example/mac-arm64.dmg", 110),
        ReleaseAsset("GTClient-2026.1231-macos-x64.dmg", "https://example/mac-x64.dmg", 112),
        ReleaseAsset("GTClient-2026.1231-linux-x86_64.AppImage", "https://example/linux.AppImage", 120),
        ReleaseAsset("GTClient-2026.1231-linux-x86_64.tar.gz", "https://example/linux.tar.gz", 105),
        ReleaseAsset("gtclient_2026.1231_all.deb", "https://example/linux.deb", 20),
        ReleaseAsset("SHA256SUMS.txt", "https://example/SHA256SUMS.txt", 1),
    ]


def test_select_platform_asset_picks_best_match():
    assets = _sample_assets()

    win_asset, win_sum = select_platform_asset(assets, "windows", "x64")
    assert win_asset and win_asset.name.endswith("setup.exe")
    assert win_sum == "https://example/SHA256SUMS.txt"

    mac_arm, _ = select_platform_asset(assets, "macos", "arm64")
    assert mac_arm and "macos-arm64.dmg" in mac_arm.name

    mac_x64, _ = select_platform_asset(assets, "macos", "x64")
    assert mac_x64 and "macos-x64.dmg" in mac_x64.name

    linux_app, _ = select_platform_asset(assets, "linux", "x86_64", prefer_appimage=True)
    assert linux_app and linux_app.name.endswith(".AppImage")

    # 不匹配架构时不应误选
    mac_missing, _ = select_platform_asset(
        [ReleaseAsset("GTClient-1.0-macos-arm64.dmg", "https://example/a.dmg", 10)],
        "macos",
        "x64",
    )
    assert mac_missing is None


# ============================================================
# 更新检查（Mock GitHub Releases API）
# ============================================================

def test_check_for_updates_available_and_ignored(tmp_path, monkeypatch):
    monkeypatch.setenv("GREEN_TRACKER_CONFIG_DIR", str(tmp_path / "cfg"))
    payload = {
        "tag_name": "v2027.0101",
        "name": "GTClient v2027.0101",
        "body": "- 修复问题",
        "published_at": "2027-01-01T00:00:00Z",
        "html_url": "https://github.com/owner/repo/releases/tag/v2027.0101",
        "prerelease": False,
        "draft": False,
        "assets": [
            {
                "name": "GTClient-2027.0101-linux-x86_64.AppImage",
                "browser_download_url": "https://example/new.AppImage",
                "size": 123,
            }
        ],
    }

    class FakeResp:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return payload

    monkeypatch.setattr("updater.checker.requests.get", lambda *a, **kw: FakeResp())

    res = check_for_updates(current_version="2026.1230", repo="owner/repo", channel="stable")
    assert res.update_available is True
    assert res.ignored is False
    assert res.release is not None and res.release.version == "2027.0101"

    set_ignored_version("2027.0101")
    assert get_ignored_version() == "2027.0101"
    res_ignored = check_for_updates(
        current_version="2026.1230", repo="owner/repo", respect_ignored=True
    )
    assert res_ignored.update_available is True
    assert res_ignored.ignored is True

    res_force = check_for_updates(
        current_version="2026.1230", repo="owner/repo", respect_ignored=False
    )
    assert res_force.ignored is False


def test_check_for_updates_handles_network_error(monkeypatch):
    def _boom(*args, **kwargs):
        raise RuntimeError("offline")

    monkeypatch.setattr("updater.checker.requests.get", _boom)
    res = check_for_updates(current_version="2026.1230", repo="owner/repo")
    assert res.update_available is False
    assert res.error == "offline"


# ============================================================
# 下载与 SHA-256 校验
# ============================================================

def test_parse_sha256_sums():
    digest = "a" * 64
    text = f"{digest}  GTClient-1.0-linux-x86_64.AppImage\n"
    assert parse_sha256_sums(text, "GTClient-1.0-linux-x86_64.AppImage") == digest
    assert parse_sha256_sums(digest, "any-file.exe") == digest
    assert parse_sha256_sums(text, "other.zip") is None


def test_download_update_verify_and_cancel(tmp_path, monkeypatch):
    content = b"fake-binary-payload-12345"
    good_sha = hashlib.sha256(content).hexdigest()
    bad_sha = "0" * 64

    class FakeStreamResp:
        def __init__(self, data: bytes, status_code: int = 200):
            self._data = data
            self.headers = {"Content-Length": str(len(data))}
            self.text = data.decode("utf-8", errors="ignore")
            self.status_code = status_code

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def raise_for_status(self):
            return None

        def iter_content(self, chunk_size=65536):
            yield self._data[:8]
            yield self._data[8:]

    monkeypatch.setattr("updater.downloader.requests.get", lambda *a, **kw: FakeStreamResp(content))

    events = []
    rel_ok = ReleaseInfo(
        version="2027.0101",
        tag="v2027.0101",
        title="t",
        notes="",
        published_at="",
        html_url="",
        prerelease=False,
        asset=ReleaseAsset("GTClient.AppImage", "https://example/app", len(content), sha256=good_sha),
    )
    out = download_update(rel_ok, dest_dir=tmp_path / "dl", on_progress=events.append)
    assert out.read_bytes() == content
    assert events[-1].stage == "complete"

    # 校验失败必须删除 .part
    rel_bad = ReleaseInfo(
        version="2027.0101",
        tag="v2027.0101",
        title="t",
        notes="",
        published_at="",
        html_url="",
        prerelease=False,
        asset=ReleaseAsset("bad.AppImage", "https://example/bad", len(content), sha256=bad_sha),
    )
    with pytest.raises(RuntimeError, match="SHA-256"):
        download_update(rel_bad, dest_dir=tmp_path / "dl_bad")
    assert not (tmp_path / "dl_bad" / "bad.AppImage.part").exists()

    # 取消下载必须删除 .part
    cancel = threading.Event()

    def _cancel_on_first(progress):
        if progress.stage == "download":
            cancel.set()

    with pytest.raises(RuntimeError, match="取消"):
        download_update(rel_ok, dest_dir=tmp_path / "dl_cancel", on_progress=_cancel_on_first, cancel_event=cancel)
    assert not (tmp_path / "dl_cancel" / "GTClient.AppImage.part").exists()


# ============================================================
# 安装计划生成（不实际重启进程）
# ============================================================

def test_prepare_and_apply_update_plans(tmp_path):
    dummy = tmp_path / "GTClient-2027.0101-windows-x64-setup.exe"
    dummy.write_bytes(b"exe")
    plan_src = prepare_and_apply_update(dummy, mode="source", launch=False)
    assert plan_src.requires_exit is False
    assert plan_src.command == []

    plan_win_setup = prepare_and_apply_update(dummy, mode="windows_exe", launch=False)
    assert plan_win_setup.requires_exit is True
    assert "/SILENT" in plan_win_setup.command

    win_zip = tmp_path / "GTClient-2027.0101-windows-x64.zip"
    win_zip.write_bytes(b"zip")
    plan_win_zip = prepare_and_apply_update(
        win_zip, mode="windows_exe", target_path=tmp_path / "GTClient.exe", pid=99999, launch=False
    )
    assert plan_win_zip.requires_exit is True
    assert plan_win_zip.script_path and plan_win_zip.script_path.exists()
    plan_win_zip.script_path.unlink(missing_ok=True)

    appimage = tmp_path / "GTClient-2027.0101-linux-x86_64.AppImage"
    appimage.write_bytes(b"appimage")
    plan_appimage = prepare_and_apply_update(
        appimage, mode="appimage", target_path=tmp_path / "current.AppImage", pid=99998, launch=False
    )
    assert plan_appimage.requires_exit is True
    assert plan_appimage.script_path and plan_appimage.script_path.exists()
    plan_appimage.script_path.unlink(missing_ok=True)

    linux_tar = tmp_path / "GTClient-2027.0101-linux-x86_64.tar.gz"
    linux_tar.write_bytes(b"tar")
    plan_tar = prepare_and_apply_update(
        linux_tar, mode="linux_binary", target_path=tmp_path / "GTClient", pid=99997, launch=False
    )
    assert plan_tar.requires_exit is True
    assert plan_tar.script_path and plan_tar.script_path.exists()
    plan_tar.script_path.unlink(missing_ok=True)

    mac_dmg = tmp_path / "GTClient-2027.0101-macos-arm64.dmg"
    mac_dmg.write_bytes(b"dmg")
    plan_dmg = prepare_and_apply_update(mac_dmg, mode="macos_app", launch=False)
    assert plan_dmg.requires_exit is False
    assert plan_dmg.command[0] == "open"

    mac_zip = tmp_path / "GTClient-2027.0101-macos-arm64.zip"
    mac_zip.write_bytes(b"zip")
    plan_mac_zip = prepare_and_apply_update(
        mac_zip,
        mode="macos_app",
        target_path=tmp_path / "GTClient.app" / "Contents" / "MacOS" / "GTClient",
        pid=99996,
        launch=False,
    )
    assert plan_mac_zip.requires_exit is True
    assert plan_mac_zip.script_path and plan_mac_zip.script_path.exists()
    plan_mac_zip.script_path.unlink(missing_ok=True)


# ============================================================
# 冻结态配置兼容
# ============================================================

def test_frozen_project_root_and_ensure_user_config(tmp_path, monkeypatch):
    fake_bundle = tmp_path / "bundle"
    (fake_bundle / "config").mkdir(parents=True)
    (fake_bundle / ".env.example").write_text("API_BASE_URL=http://bundle\n", encoding="utf-8")
    (fake_bundle / "config" / "command_policy.json").write_text('{"a": true}', encoding="utf-8")

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "_MEIPASS", str(fake_bundle), raising=False)
    assert config.project_root() == str(fake_bundle)

    cfg = tmp_path / "user_cfg"
    monkeypatch.setenv("GREEN_TRACKER_CONFIG_DIR", str(cfg))
    config.ensure_user_config()
    assert (cfg / ".env").read_text(encoding="utf-8") == "API_BASE_URL=http://bundle\n"
    assert (cfg / "command_policy.json").read_text(encoding="utf-8") == '{"a": true}'

    # 二次调用不得覆盖已有配置
    (cfg / ".env").write_text("SECRET_KEY=keep\n", encoding="utf-8")
    config.ensure_user_config()
    assert (cfg / ".env").read_text(encoding="utf-8") == "SECRET_KEY=keep\n"


# ============================================================
# UI 与环境变量校验
# ============================================================

def test_env_validation_for_update_settings():
    with pytest.raises(ValueError, match="GT_AUTO_UPDATE_CHECK"):
        env_settings.validate_user_env({"GT_AUTO_UPDATE_CHECK": "maybe"})
    with pytest.raises(ValueError, match="GT_UPDATE_CHANNEL"):
        env_settings.validate_user_env({"GT_UPDATE_CHANNEL": "nightly"})
    ok = env_settings.validate_user_env(
        {"GT_AUTO_UPDATE_CHECK": "0", "GT_UPDATE_CHANNEL": "prerelease"}
    )
    assert ok["GT_AUTO_UPDATE_CHECK"] == "0"
    assert ok["GT_UPDATE_CHANNEL"] == "prerelease"


def test_update_dialog_and_env_panel_and_main_window_pill(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("GREEN_TRACKER_CONFIG_DIR", str(tmp_path / "cfg"))
    rel = ReleaseInfo(
        version="2099.0101",
        tag="v2099.0101",
        title="GTClient 2099",
        notes="新增自动升级功能",
        published_at="2099-01-01T00:00:00Z",
        html_url="https://github.com/owner/repo/releases/tag/v2099.0101",
        prerelease=False,
        asset=ReleaseAsset("GTClient-2099.0101.AppImage", "https://example/a", 2048),
    )

    dialog = UpdateDialog(rel)
    assert "新增自动升级功能" in dialog.notes_view.toPlainText()
    assert dialog.download_button.isEnabled() is True
    dialog._on_ignore()
    assert get_ignored_version() == "2099.0101"

    env_panel = EnvironmentPanel(None)
    assert env_panel.check_update_button.text() == "检查更新"
    assert f"v{config.APP_VERSION}" in env_panel.update_status_label.text() or "GitHub Releases" in env_panel.update_status_label.text()

    monkeypatch.setattr("ui.main_window.init_data_sensor", lambda **kw: None)
    monkeypatch.setattr(MainWindow, "_auto_start_mqtt", lambda self: None)
    window = MainWindow()
    try:
        assert window._update_pill.isHidden()
        window._on_auto_update_result(
            UpdateCheckResult(current_version="2026.1230", update_available=True, release=rel, ignored=False)
        )
        assert not window._update_pill.isHidden()
        assert "2099.0101" in window._update_pill.text()
    finally:
        window.close()


# ============================================================
# 打包脚本健康检查
# ============================================================

def test_packaging_helpers_and_ascii_ps1(tmp_path):
    gen_icon = _load_script_module("generate_icon", "packaging/app/generate_icon.py")
    outputs = gen_icon.generate_icons(tmp_path / "icons")
    assert outputs["png"].exists() and outputs["png"].stat().st_size > 100
    assert outputs["ico"].exists() and outputs["ico"].stat().st_size > 100

    set_ver = _load_script_module("set_version", "packaging/app/set_version.py")
    rel_dir = tmp_path / "release"
    rel_dir.mkdir()
    sample = rel_dir / "GTClient-1.0.zip"
    sample.write_bytes(b"hello-world")
    sums = set_ver.write_checksums(rel_dir)
    expected = hashlib.sha256(b"hello-world").hexdigest()
    assert f"{expected}  GTClient-1.0.zip" in sums.read_text(encoding="utf-8")

    # Windows PowerShell 脚本必须为纯 ASCII，兼容 PowerShell 5.1
    ps1_text = (ROOT / "packaging" / "app" / "build_windows.ps1").read_bytes()
    assert all(byte < 128 for byte in ps1_text)
    iss_text = (ROOT / "packaging" / "app" / "gtclient.iss").read_bytes()
    assert all(byte < 128 for byte in iss_text)
