import pytest
from PyQt6.QtWidgets import QApplication

import ui.main_window as main_window_mod
from ui.collection_monitor import CollectionMonitorPage
from ui.main_window import MainWindow
from ui.model_panel import ModelPanel
from ui.theme import ThemeManager, THEMES


@pytest.fixture(autouse=True)
def _disable_background_services(monkeypatch):
    monkeypatch.setattr(main_window_mod, "init_data_sensor", lambda **kwargs: None)
    monkeypatch.setattr(MainWindow, "_auto_start_mqtt", lambda self: None)
    monkeypatch.setattr(MainWindow, "_start_edge_deployment", lambda self: None)
    monkeypatch.setattr(ModelPanel, "AUTO_REFRESH", False)
    monkeypatch.setattr(CollectionMonitorPage, "AUTO_FETCH_CLOUD", False)


def test_theme_switch_updates_stylesheet(qapp):
    window = MainWindow()
    ThemeManager.instance().set("light")
    style = QApplication.instance().styleSheet()
    assert THEMES["light"].bg in style
    assert window._theme_button.text().endswith("浅色")
