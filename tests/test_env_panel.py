import os

from PyQt6.QtWidgets import QLineEdit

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


def test_env_panel_loads_configured_runtime_and_default_values(qapp, tmp_path, monkeypatch):
    cfg = tmp_path / "cfg"
    cfg.mkdir()
    (cfg / ".env").write_text(
        'API_BASE_URL="http://configured.example:8000"\n'
        'SECRET_KEY="super-secret-value"\n'
        'CUSTOM_FROM_FILE="alpha"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("GREEN_TRACKER_CONFIG_DIR", str(cfg))
    monkeypatch.setenv("API_BASE_URL", "http://runtime.example:9000")
    monkeypatch.setenv("MQTT_BROKER_HOST", "mqtt.runtime.local")
    monkeypatch.delenv("API_TIMEOUT", raising=False)
    monkeypatch.delenv("MQTT_BROKER_PORT", raising=False)

    page = EnvironmentPanel(None)
    page.on_enter()

    # 已配置值载入输入框，且与进程现有值不一致时在徽章中提示现有值
    assert page.inputs["API_BASE_URL"].text() == "http://configured.example:8000"
    assert "现有:" in page.source_badges["API_BASE_URL"].text()

    # 仅存在于进程环境的值也载入输入框
    assert page.inputs["MQTT_BROKER_HOST"].text() == "mqtt.runtime.local"
    assert page.source_badges["MQTT_BROKER_HOST"].text() == "当前环境"

    # 未配置且未在进程环境设置的项载入内置默认值
    assert page.inputs["API_TIMEOUT"].text() == "10"
    assert page.source_badges["API_TIMEOUT"].text() == "默认值"
    assert page.inputs["MQTT_BROKER_PORT"].text() == "1883"

    # 密钥默认隐藏，可点击显示按钮切换
    assert page.inputs["SECRET_KEY"].text() == "super-secret-value"
    assert page.inputs["SECRET_KEY"].echoMode() == QLineEdit.EchoMode.Password
    page._secret_toggles["SECRET_KEY"].click()
    assert page.inputs["SECRET_KEY"].echoMode() == QLineEdit.EchoMode.Normal

    # 高级键值加载 .env 中的自定义项
    advanced_map = {k.text(): v.text() for k, v, _ in page.advanced_rows}
    assert advanced_map["CUSTOM_FROM_FILE"] == "alpha"

    # 未改动的默认值不会被强制写入用户 .env
    page.save()
    saved = env_settings.read_user_env()
    assert "MQTT_BROKER_PORT" not in saved
    assert saved["MQTT_BROKER_HOST"] == "mqtt.runtime.local"
    assert saved["CUSTOM_FROM_FILE"] == "alpha"
