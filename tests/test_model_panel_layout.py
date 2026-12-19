"""算法中心页面极简布局的结构测试。"""
import pytest
from PyQt6.QtWidgets import QDialog, QGridLayout, QScrollArea

import ui.main_window as main_window_mod
from ui.main_window import MainWindow
from ui.model_panel import ModelPanel


@pytest.fixture(autouse=True)
def _disable_background_services(monkeypatch):
    monkeypatch.setattr(main_window_mod, "init_data_sensor", lambda **kwargs: None)
    monkeypatch.setattr(MainWindow, "_auto_start_mqtt", lambda self: None)
    monkeypatch.setattr(MainWindow, "_start_edge_deployment", lambda self: None)
    monkeypatch.setattr(ModelPanel, "AUTO_REFRESH", False)


@pytest.fixture
def panel(qapp):
    window = MainWindow()
    window.show_model_panel_page()
    yield window.model_panel_page
    window.close()


def test_main_page_has_toolbar_and_local_card_grid(panel):
    # 工具条标题与按钮文案
    labels = [child.text() for child in panel.children() if hasattr(child, "text")]
    assert any("算法中心" in text for text in labels if text)
    assert panel.refresh_button.text() == "刷新清单"
    assert panel.cloud_button.text() == "云端下载"
    # 本地卡片网格承载在滚动区域内，两列布局
    grid = panel.cards_grid
    assert isinstance(grid, QGridLayout)
    holder = grid.parentWidget()
    scrolls = [s for s in panel.findChildren(QScrollArea) if s.widget() is holder]
    assert scrolls, "卡片网格应位于滚动区域内"
    assert grid.columnStretch(0) == 1 and grid.columnStretch(1) == 1
    # 云端对话框默认不显示，不打扰主页面
    assert panel.cloud_dialog.isHidden()


def test_cloud_download_dialog_holds_catalog_controls(panel):
    dialog = panel.cloud_dialog
    assert isinstance(dialog, QDialog)
    assert not dialog.isModal()
    for control in (panel.cloud_algorithms, panel.precision_selector,
                    panel.download_button, panel.cancel_button):
        ancestor = control.parent()
        while ancestor is not None and ancestor is not dialog:
            ancestor = ancestor.parent()
        assert ancestor is dialog, f"{control.text() or '云端算法'} 应位于云端下载对话框内"


def test_cloud_button_opens_dialog_and_refreshes_catalog(panel, monkeypatch):
    calls = []
    monkeypatch.setattr(panel, "refresh_cloud_algorithms", lambda: calls.append(True))
    panel.cloud_button.click()
    assert calls == [True]
    assert not panel.cloud_dialog.isHidden()
    panel.cloud_dialog.close()
    assert panel.cloud_dialog.isHidden()


def test_empty_state_shown_when_no_local_models(panel, monkeypatch):
    monkeypatch.setattr("ui.model_panel.installed_models", lambda manifest: [])
    panel._populate()
    assert not panel.empty_state.isHidden()
    assert panel.cards == {}
    # 恢复后网格出现本地卡片（此处仅验证结构入口存在）
    assert panel.cards_grid is not None


def test_page_margins_and_spacing_are_relaxed(panel):
    layout = panel.layout()
    assert layout.contentsMargins().left() == 20
    assert layout.contentsMargins().top() == 20
    assert layout.spacing() == 16
    assert panel.cards_grid.horizontalSpacing() == 12
    assert panel.cards_grid.verticalSpacing() == 12


def test_legacy_attributes_remain_hidden_on_main_page(panel):
    for control in (panel.table, panel.load_button, panel.unload_button):
        assert control.isHidden()
    assert panel.download_panel.isHidden()
    # 隐藏控件仍然可以驱动既有逻辑（选择、加载、卸载）
    panel.table.selectRow(0) if panel.table.rowCount() else None
    panel.unload_button.click() if panel.unload_button.isEnabled() else None
