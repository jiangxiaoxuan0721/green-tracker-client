import os

import env_settings
from ui.env_panel import EnvironmentPanel


def test_env_panel_loads_and_saves_common_and_advanced(qapp, tmp_path, monkeypatch):
    cfg = tmp_path / "cfg"
    monkeypatch.setenv("GREEN_TRACKER_CONFIG_DIR", str(cfg))
    for key in ("API_BASE_URL", "API_TIMEOUT", "CUSTOM_FLAG"):
        monkeypatch.delenv(key, raising=False)

    page = EnvironmentPanel(None)
    page.on_enter()
    page.inputs["API_BASE_URL"].setText("http://127.0.0.1:9100")
    page.inputs["API_TIMEOUT"].setText("7")
    page.add_advanced("CUSTOM_FLAG", "yes")
    page.save()

    saved = env_settings.read_user_env()
    assert saved["API_BASE_URL"] == "http://127.0.0.1:9100"
    assert saved["API_TIMEOUT"] == "7"
    assert saved["CUSTOM_FLAG"] == "yes"
    assert os.environ["CUSTOM_FLAG"] == "yes"
    assert "已保存" in page.message.text()


def test_env_panel_rejects_non_numeric_timeout(qapp, tmp_path, monkeypatch):
    monkeypatch.setenv("GREEN_TRACKER_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.delenv("API_TIMEOUT", raising=False)

    page = EnvironmentPanel(None)
    page.on_enter()
    page.inputs["API_TIMEOUT"].setText("abc")
    page.save()

    assert "API_TIMEOUT" in page.message.text()
    assert not (tmp_path / "cfg" / ".env").exists()
