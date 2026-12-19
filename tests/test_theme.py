import json

import pytest

import ui.theme as theme_mod


def test_all_themes_have_required_tokens():
    required = {
        "bg", "surface", "surface_alt", "border",
        "text", "text_muted", "text_on_accent",
        "accent", "accent_hover", "success", "warning", "danger",
        "nav_bg", "nav_text", "nav_active_bg", "nav_active_text",
        "statusbar_bg", "card_bg", "card_border",
    }
    for name, theme in theme_mod.THEMES.items():
        missing = required - set(vars(theme))
        assert not missing, f"{name} missing {missing}"


def test_default_theme_is_dark(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    manager = theme_mod.ThemeManager.instance()
    manager.load()
    assert manager.name == "dark"


def test_set_persists_theme(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    manager = theme_mod.ThemeManager.instance()
    manager.set("light")
    path = manager._config_path()
    assert json.loads(path.read_text()) == {"theme": "light"}


def test_invalid_config_falls_back_to_dark(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    manager = theme_mod.ThemeManager.instance()
    path = manager._config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"theme": "purple"}))
    manager.load()
    assert manager.name == "dark"


def test_qss_contains_theme_colors():
    theme_mod.ThemeManager.instance().set("dark_sidebar")
    style = theme_mod.qss()
    assert theme_mod.THEMES["dark_sidebar"].bg in style
    assert "QPushButton" in style


def test_qss_keeps_labels_transparent_and_tooltips_high_contrast():
    for name, theme in theme_mod.THEMES.items():
        theme_mod.ThemeManager.instance().set(name)
        style = theme_mod.qss()
        assert "QLabel {\n    background: transparent;\n}" in style
        assert f"background-color: {theme.surface};" in style
        assert f"color: {theme.text};" in style
        assert "QToolTip" in style
