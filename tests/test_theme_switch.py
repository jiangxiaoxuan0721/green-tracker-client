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
    monkeypatch.setattr(ModelPanel, "AUTO_REFRESH", False)
    monkeypatch.setattr(CollectionMonitorPage, "AUTO_FETCH_CLOUD", False)


def test_theme_switch_updates_stylesheet(qapp):
    window = MainWindow()
    ThemeManager.instance().set("light")
    style = QApplication.instance().styleSheet()
    assert THEMES["light"].bg in style
    assert window._theme_button.text().endswith("浅色")


def test_device_assign_page_restyles_on_theme_change(qapp, monkeypatch):
    """二级页（分配执行单元）在主题切换时按新主题重新生成局部样式。"""
    from device import get_device_state_manager

    monkeypatch.setattr(
        "device.runtime.get_data_sensor", lambda: None)
    dm = get_device_state_manager()
    dm.register_device(ip="10.9.9.9", device_type="VirtualSensor")

    ThemeManager.instance().set("dark")
    from ui.device_assign import DeviceAssignPage
    page = DeviceAssignPage("sess-theme", "任务A", None)
    try:
        dark_style = page.device_table.styleSheet()
        assert THEMES["dark"].card_bg in dark_style

        ThemeManager.instance().set("light")
        page.refresh_theme()  # MainWindow._on_theme_changed 会调用该钩子
        assert THEMES["light"].card_bg in page.device_table.styleSheet()
        assert THEMES["dark"].card_bg not in page.device_table.styleSheet()
    finally:
        ThemeManager.instance().set("dark")
        page.close()


def test_qss_styles_checkbox_indicator(qapp):
    """勾选框指示器必须由主题 QSS 着色，深色模式下才可见。"""
    ThemeManager.instance().set("dark")
    style = QApplication.instance().styleSheet()
    assert "QCheckBox::indicator" in style
    assert THEMES["dark"].surface in style
