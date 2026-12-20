"""算法中心页面极简布局的结构测试。"""
import time

import pytest
from PyQt6.QtWidgets import QApplication, QGridLayout, QScrollArea

import ui.main_window as main_window_mod
from ui.cloud_download_page import CloudDownloadPage
from ui.main_window import MainWindow
from ui.model_panel import ModelPanel


@pytest.fixture(autouse=True)
def _disable_background_services(monkeypatch):
    monkeypatch.setattr(main_window_mod, "init_data_sensor", lambda **kwargs: None)
    monkeypatch.setattr(MainWindow, "_auto_start_mqtt", lambda self: None)
    monkeypatch.setattr(ModelPanel, "AUTO_REFRESH", False)
    monkeypatch.setattr(CloudDownloadPage, "AUTO_REFRESH", False)


@pytest.fixture
def panel(qapp):
    window = MainWindow()
    window.show_model_panel_page()
    yield window.model_panel_page
    window.close()


def _wait_idle(page, timeout=5.0):
    deadline = time.monotonic() + timeout
    while page.busy and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.005)
    assert not page.busy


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


def test_cloud_button_opens_secondary_page(panel, monkeypatch):
    opened = []
    monkeypatch.setattr(main_window_mod.MainWindow, "show_cloud_download_page",
                        lambda self, return_to="algorithms": opened.append(return_to))
    panel.cloud_button.click()
    assert opened == ["algorithms"]


def test_cloud_download_page_holds_selection_and_progress(panel):
    panel.cloud_button.click()
    page = panel.main_window.cloud_download_page
    assert isinstance(page, CloudDownloadPage)
    assert not page.isModal()
    # 主页不再承载下载进度控件
    assert not hasattr(panel, "download_bar")
    assert not hasattr(panel, "download_panel")
    assert not hasattr(panel, "precision_selector")
    _wait_idle(page)
    page._go_back()


def test_cloud_download_page_back_returns_to_algorithms(panel, monkeypatch):
    panel.cloud_button.click()
    page = panel.main_window.cloud_download_page
    shown = []
    monkeypatch.setattr(MainWindow, "show_page",
                        lambda self, name: shown.append(name))
    _wait_idle(page)
    page._go_back()
    assert shown == ["algorithms"]


def test_download_thread_survives_leaving_page(panel):
    import threading as _threading

    from ui.model_panel import ModelOperation

    panel.cloud_button.click()
    page = panel.main_window.cloud_download_page
    release = _threading.Event()

    def slow(_progress=None):
        release.wait(3)
        return "done"

    worker = ModelOperation(slow, page, track_download=True)
    page.worker = worker
    worker.finished.connect(lambda *_: setattr(page, "worker", None))
    worker.start()

    page._go_back()
    QApplication.processEvents()
    assert panel.main_window.stack.indexOf(page) != -1, "返回后页面应保留，不应销毁"
    assert worker.isRunning(), "返回后下载线程应继续在后台运行"

    release.set()
    deadline = time.monotonic() + 3
    while worker.isRunning() and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.005)
    assert not worker.isRunning()
    assert panel.main_window.stack.indexOf(page) != -1


def test_reentering_download_page_reuses_instance_and_state(panel):
    panel.cloud_button.click()
    page = panel.main_window.cloud_download_page
    page.manifest = {"algorithm_id": "algo-x"}
    page._go_back()

    panel.main_window.show_cloud_download_page()
    assert panel.main_window.cloud_download_page is page, "再次进入应复用同一页面实例"
    assert page.manifest["algorithm_id"] == "algo-x", "页面状态应保持离开时的原样"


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
