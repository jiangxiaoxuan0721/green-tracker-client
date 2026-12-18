import pytest

import ui.main_window as main_window_mod
from ui.collection_monitor import CollectionMonitorPage
from ui.main_window import MainWindow, NAV_ITEMS
from ui.model_panel import ModelPanel


@pytest.fixture(autouse=True)
def _disable_background_services(monkeypatch):
    monkeypatch.setattr(main_window_mod, "init_data_sensor", lambda **kwargs: None)
    monkeypatch.setattr(MainWindow, "_auto_start_mqtt", lambda self: None)
    monkeypatch.setattr(MainWindow, "_start_edge_deployment", lambda self: None)
    monkeypatch.setattr(ModelPanel, "AUTO_REFRESH", False)
    monkeypatch.setattr(CollectionMonitorPage, "AUTO_FETCH_CLOUD", False)


def test_shell_has_six_navigation_buttons(qapp):
    window = MainWindow()
    assert window.nav_buttons.keys() == {
        "tasks", "units", "algorithms", "upload", "mqtt", "config"
    }
    assert "home" not in window.nav_buttons
    assert [key for key, _label in NAV_ITEMS] == [
        "tasks", "units", "algorithms", "upload", "mqtt", "config"
    ]


def test_show_page_activates_stack_and_calls_enter(qapp, monkeypatch):
    window = MainWindow()
    entered = []
    monkeypatch.setattr(window, "on_page_enter", entered.append)
    window.show_page("algorithms")
    assert window.stack.currentWidget() is window.nav_pages["algorithms"]
    assert entered == ["algorithms"]
