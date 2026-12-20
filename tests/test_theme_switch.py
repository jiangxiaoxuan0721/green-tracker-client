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


def test_batch_upload_page_restyles_on_theme_change(qapp):
    """二级页（批量上传）在主题切换时按新主题重新生成局部样式。"""


    from PyQt6.QtWidgets import (QApplication, QFrame, QProgressBar, QTableWidget,
                                 QLabel, QPushButton, QWidget)

    from ui.batch_upload import BatchUploadPage

    ThemeManager.instance().set("dark")
    page = BatchUploadPage.__new__(BatchUploadPage)
    QWidget.__init__(page)  # 跳过任务/扫描逻辑，只建 C++ 对象
    # 只测样式钩子：直接构造控件
    from PyQt6.QtWidgets import QFrame, QProgressBar, QTableWidget, QLabel, QPushButton
    page._is_destroyed = False
    page.title_label = QLabel()
    page.summary_card = QFrame(); page.summary_card.setObjectName("batchSummaryCard")
    page.info_label = QLabel(); page.info_label.setObjectName("cardTitle")
    page.progress_bar = QProgressBar()
    page.progress_label = QLabel(); page.progress_label.setObjectName("cardMeta")
    page.btn_scan = QPushButton(); page.btn_upload = QPushButton(); page.btn_stop = QPushButton()
    page.detail_card = QFrame(); page.detail_card.setObjectName("batchDetailCard")
    page.detail_label = QLabel(); page.detail_label.setObjectName("cardTitle")
    page.detail_table = QTableWidget()
    page._apply_styles()

    assert THEMES["dark"].card_bg in page.detail_table.styleSheet()
    ThemeManager.instance().set("light")
    page.refresh_theme()
    assert THEMES["light"].card_bg in page.detail_table.styleSheet()
    assert THEMES["dark"].card_bg not in page.detail_table.styleSheet()
    ThemeManager.instance().set("dark")


def test_qss_checkbox_checked_shows_checkmark(qapp):
    """勾选指示器必须带对勾图标，而不是仅靠底色区分。"""
    ThemeManager.instance().set("dark")
    style = QApplication.instance().styleSheet()
    assert "QCheckBox::indicator:checked" in style
    assert "image: url(" in style
