import os

import pytest

import env_settings


def _use_config_dir(tmp_path, monkeypatch):
    cfg = tmp_path / "cfg"
    monkeypatch.setenv("GREEN_TRACKER_CONFIG_DIR", str(cfg))
    return cfg


def test_save_and_read_user_env_roundtrip(tmp_path, monkeypatch):
    cfg = _use_config_dir(tmp_path, monkeypatch)
    values = {
        "API_BASE_URL": "http://127.0.0.1:9000",
        "SECRET_KEY": "a=b#c",
        "CUSTOM_FLAG": "on",
    }
    for key in values:
        monkeypatch.delenv(key, raising=False)

    result = env_settings.save_user_env(values)

    assert result.path == cfg / ".env"
    assert env_settings.read_user_env() == values
    assert result.changed_keys == ("API_BASE_URL", "CUSTOM_FLAG", "SECRET_KEY")
    assert os.environ["API_BASE_URL"] == "http://127.0.0.1:9000"
    assert os.environ["SECRET_KEY"] == "a=b#c"
    assert os.environ["CUSTOM_FLAG"] == "on"


def test_removed_user_key_is_removed_from_process_env(tmp_path, monkeypatch):
    _use_config_dir(tmp_path, monkeypatch)
    monkeypatch.delenv("CUSTOM_REMOVE_ME", raising=False)
    monkeypatch.delenv("KEEP_ME", raising=False)
    env_settings.save_user_env({"CUSTOM_REMOVE_ME": "1", "KEEP_ME": "2"})

    result = env_settings.save_user_env({"KEEP_ME": "2"})

    assert result.changed_keys == ("CUSTOM_REMOVE_ME",)
    assert "CUSTOM_REMOVE_ME" not in env_settings.read_user_env()
    assert "CUSTOM_REMOVE_ME" not in os.environ
    assert os.environ["KEEP_ME"] == "2"


def test_invalid_key_is_rejected(tmp_path, monkeypatch):
    _use_config_dir(tmp_path, monkeypatch)
    with pytest.raises(ValueError, match="非法环境变量名"):
        env_settings.save_user_env({"bad-key": "1"})


def test_mqtt_env_change_reloads_constants_and_restarts_running_service(
    tmp_path, monkeypatch
):
    _use_config_dir(tmp_path, monkeypatch)
    monkeypatch.delenv("MQTT_DEVICE_ID", raising=False)
    calls = []

    class FakeService:
        is_running = True

        def restart(self):
            calls.append("restart")
            return True

    monkeypatch.setattr(
        "mqtt.client.reload_env_constants",
        lambda: calls.append("reload") or {},
    )
    monkeypatch.setattr(
        "mqtt.manager.MQTTService.get_instance",
        classmethod(lambda cls: FakeService()),
    )

    result = env_settings.save_user_env({"MQTT_DEVICE_ID": "dev-2"})

    assert result.restarted_services == ("mqtt",)
    assert calls == ["reload", "restart"]


def test_mqtt_reload_env_constants_updates_module_globals(monkeypatch):
    import mqtt.client as mc

    for attr in ("DEVICE_ID", "DEVICE_SECRET", "BROKER_HOST", "BROKER_PORT", "STATUS_INTERVAL"):
        monkeypatch.setattr(mc, attr, getattr(mc, attr))
    monkeypatch.setenv("MQTT_DEVICE_ID", "new-device")
    monkeypatch.setenv("MQTT_DEVICE_SECRET", "new-secret")
    monkeypatch.setenv("MQTT_BROKER_HOST", "broker.example")
    monkeypatch.setenv("MQTT_BROKER_PORT", "1884")
    monkeypatch.setenv("MQTT_STATUS_INTERVAL", "45")

    values = mc.reload_env_constants()

    assert mc.DEVICE_ID == "new-device"
    assert mc.DEVICE_SECRET == "new-secret"
    assert mc.BROKER_HOST == "broker.example"
    assert mc.BROKER_PORT == 1884
    assert mc.STATUS_INTERVAL == 45
    assert values["MQTT_BROKER_PORT"] == "1884"


def test_read_effective_env_priority_and_sources(tmp_path, monkeypatch):
    cfg = _use_config_dir(tmp_path, monkeypatch)
    cfg.mkdir(parents=True, exist_ok=True)
    (cfg / ".env").write_text('API_BASE_URL="http://user.example"\n', encoding="utf-8")

    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / ".env").write_text(
        'API_BASE_URL="http://project.example"\n'
        'MQTT_DEVICE_ID="proj-device"\n'
        'EXTRA_PROJ_KEY="proj-extra"\n',
        encoding="utf-8",
    )
    monkeypatch.setattr(env_settings, "project_env_path", lambda: proj / ".env")
    monkeypatch.setenv("API_BASE_URL", "http://runtime.example")
    monkeypatch.setenv("MQTT_BROKER_HOST", "env.broker.local")
    monkeypatch.delenv("MQTT_DEVICE_ID", raising=False)
    monkeypatch.delenv("API_TIMEOUT", raising=False)

    entries = env_settings.read_effective_env(include_project_env=True)

    assert entries["API_BASE_URL"].source == "user"
    assert entries["API_BASE_URL"].effective_value == "http://user.example"
    assert entries["API_BASE_URL"].current == "http://runtime.example"
    assert entries["API_BASE_URL"].runtime_value == "http://runtime.example"

    assert entries["MQTT_BROKER_HOST"].source == "env"
    assert entries["MQTT_BROKER_HOST"].effective_value == "env.broker.local"

    assert entries["MQTT_DEVICE_ID"].source == "project"
    assert entries["MQTT_DEVICE_ID"].effective_value == "proj-device"

    assert entries["API_TIMEOUT"].source == "default"
    assert entries["API_TIMEOUT"].effective_value == "10"

    assert entries["EXTRA_PROJ_KEY"].source == "project"
    assert entries["EXTRA_PROJ_KEY"].effective_value == "proj-extra"
