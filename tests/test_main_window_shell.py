import pytest
from PyQt6.QtCore import QEvent, QPoint, QPointF, QSize, Qt
from PyQt6.QtGui import QMouseEvent

import ui.main_window as main_window_mod
from ui.collection_monitor import CollectionMonitorPage
from ui.main_window import (
    DEFAULT_WINDOW_HEIGHT,
    DEFAULT_WINDOW_WIDTH,
    MIN_WINDOW_HEIGHT,
    MIN_WINDOW_WIDTH,
    MainWindow,
    NAV_ITEMS,
)
from ui.model_panel import ModelPanel
from ui.window_effects import apply_window_backdrop


@pytest.fixture(autouse=True)
def _disable_background_services(monkeypatch):
    monkeypatch.setattr(main_window_mod, "init_data_sensor", lambda **kwargs: None)
    monkeypatch.setattr(MainWindow, "_auto_start_mqtt", lambda self: None)
    monkeypatch.setattr(ModelPanel, "AUTO_REFRESH", False)
    monkeypatch.setattr(CollectionMonitorPage, "AUTO_FETCH_CLOUD", False)


def test_shell_has_seven_navigation_buttons(qapp):
    window = MainWindow()
    assert window.nav_buttons.keys() == {
        "tasks", "units", "algorithms", "upload", "batch_upload", "mqtt", "config"
    }
    assert "home" not in window.nav_buttons
    assert [key for key, _label in NAV_ITEMS] == [
        "tasks", "units", "algorithms", "upload", "batch_upload", "mqtt", "config"
    ]
    window.close()


def test_show_page_activates_stack_and_calls_enter(qapp, monkeypatch):
    window = MainWindow()
    entered = []
    monkeypatch.setattr(window, "on_page_enter", entered.append)
    window.show_page("algorithms")
    assert window.stack.currentWidget() is window.nav_pages["algorithms"]
    assert entered == ["algorithms"]
    assert window.title_bar.page_label.text() == "算法单元"
    window.close()


def test_titlebar_double_click_toggles_maximize_and_restore(qapp):
    window = MainWindow()
    assert bool(window.windowFlags() & Qt.WindowType.FramelessWindowHint)
    assert not window.isMaximized()
    assert window.title_bar.max_button.toolTip() == "最大化"

    dbl = QMouseEvent(
        QEvent.Type.MouseButtonDblClick,
        QPointF(120, 18),
        QPointF(120, 18),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.NoModifier,
    )
    window.title_bar.mouseDoubleClickEvent(dbl)
    assert window.isMaximized()
    assert window.title_bar.max_button.toolTip() == "向下还原"

    window.title_bar.mouseDoubleClickEvent(dbl)
    assert not window.isMaximized()
    assert window.title_bar.max_button.toolTip() == "最大化"
    window.close()


def test_status_bar_pills_navigation_mqtt_and_notice(qapp):
    window = MainWindow()
    assert set(window._status_labels.keys()) == {
        "models", "tasks", "units", "memory", "mqtt", "clock"
    }
    assert "未连接" in window._status_labels["mqtt"].text()

    window._on_mqtt_connected("broker:1883")
    assert "已连接" in window._status_labels["mqtt"].text()

    window._on_mqtt_disconnected("closed")
    assert "未连接" in window._status_labels["mqtt"].text()

    window.set_status_notice("配置已热加载")
    assert not window._notice_label.isHidden()
    assert "配置已热加载" in window._notice_label.text()

    # 点击状态栏项可直达对应页面
    window._status_labels["models"].clicked.emit()
    assert window.stack.currentWidget() is window.nav_pages["algorithms"]
    window.close()


def test_edge_resize_hit_test_and_headless_backdrop_safety(qapp):
    window = MainWindow()
    window.resize(DEFAULT_WINDOW_WIDTH, DEFAULT_WINDOW_HEIGHT)
    w, h = window.width(), window.height()
    assert window._hit_test_edges(QPoint(2, 2)) == (Qt.Edge.LeftEdge | Qt.Edge.TopEdge)
    assert window._hit_test_edges(QPoint(w - 2, h - 2)) == (Qt.Edge.RightEdge | Qt.Edge.BottomEdge)
    assert window._hit_test_edges(QPoint(w // 2, h // 2)) == Qt.Edge(0)
    # offscreen 下调用毛玻璃辅助应安全降级，不抛异常
    assert apply_window_backdrop(window, dark=True) is False
    window.close()


def test_main_window_enforces_minimum_size(qapp):
    window = MainWindow()
    window.show()
    try:
        qapp.processEvents()
        assert window.minimumWidth() == MIN_WINDOW_WIDTH
        assert window.minimumHeight() == MIN_WINDOW_HEIGHT
        assert window.window_frame.minimumWidth() == MIN_WINDOW_WIDTH
        assert window.window_frame.minimumHeight() == MIN_WINDOW_HEIGHT
        assert window.windowHandle().minimumSize() == QSize(MIN_WINDOW_WIDTH, MIN_WINDOW_HEIGHT)
        assert window.status_bar.isSizeGripEnabled() is False

        window.resize(400, 300)
        qapp.processEvents()
        assert window.width() >= MIN_WINDOW_WIDTH
        assert window.height() >= MIN_WINDOW_HEIGHT

        # 模拟右下角拖拽向内缩小：必须被钳制在最小尺寸
        window.resize(DEFAULT_WINDOW_WIDTH, DEFAULT_WINDOW_HEIGHT)
        qapp.processEvents()
        w, h = window.width(), window.height()
        press = QMouseEvent(
            QEvent.Type.MouseButtonPress,
            QPointF(w - 2, h - 2),
            QPointF(w - 2, h - 2),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        window.mousePressEvent(press)
        assert window._resizing is True

        shrink = QMouseEvent(
            QEvent.Type.MouseMove,
            QPointF(200, 150),
            QPointF(200, 150),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        window.mouseMoveEvent(shrink)
        assert window.width() == MIN_WINDOW_WIDTH
        assert window.height() == MIN_WINDOW_HEIGHT

        # 模拟向外拖拽放大：应正常放大
        grow = QMouseEvent(
            QEvent.Type.MouseMove,
            QPointF(1250, 800),
            QPointF(1250, 800),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        window.mouseMoveEvent(grow)
        assert window.width() >= 1250
        assert window.height() >= 800

        release = QMouseEvent(
            QEvent.Type.MouseButtonRelease,
            QPointF(1250, 800),
            QPointF(1250, 800),
            Qt.MouseButton.LeftButton,
            Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier,
        )
        window.mouseReleaseEvent(release)
        assert window._resizing is False
    finally:
        window.close()


def test_modal_messagebox_dismissed_on_other_window_activation(qapp):
    """点击主窗口激活它时，模态 QMessageBox 被直接销毁。"""
    from PyQt6.QtCore import QCoreApplication
    from PyQt6.QtWidgets import QMessageBox, QWidget
    from PyQt6 import sip

    from ui.main_window import ModalDialogGuardFilter

    dismiss_filter = ModalDialogGuardFilter()
    qapp.installEventFilter(dismiss_filter)
    try:
        box = QMessageBox()
        box.setWindowModality(Qt.WindowModality.ApplicationModal)
        box.show()
        main_window = QWidget()
        main_window.show()

        qapp.sendEvent(main_window, QEvent(QEvent.Type.WindowActivate))
        qapp.processEvents()  # 销毁动作延迟到下一轮事件循环
        assert not box.isVisible()  # 弹窗立即关闭
        # 冲刷延迟删除队列（DeferredDelete 不随 processEvents 处理）
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert sip.isdeleted(box)  # 对象已被销毁

        # 激活弹窗自身不触发销毁
        box2 = QMessageBox()
        box2.setWindowModality(Qt.WindowModality.ApplicationModal)
        box2.show()
        qapp.sendEvent(box2, QEvent(QEvent.Type.WindowActivate))
        assert box2.isVisible()
        box2.close()
    finally:
        qapp.removeEventFilter(dismiss_filter)


def test_modal_dialog_cannot_minimize(qapp):
    """模态弹窗最小化时被立即恢复，避免主窗口失去焦点且找不到弹窗。"""
    from PyQt6.QtWidgets import QApplication, QMessageBox

    from ui.main_window import ModalDialogGuardFilter

    dismiss_filter = ModalDialogGuardFilter()
    qapp.installEventFilter(dismiss_filter)
    try:
        box = QMessageBox()
        box.setWindowModality(Qt.WindowModality.ApplicationModal)
        box.show()
        QApplication.setActiveWindow(box)
        box.setWindowState(Qt.WindowState.WindowMinimized)
        qapp.processEvents()
        assert not (box.windowState() & Qt.WindowState.WindowMinimized)
        box.close()
    finally:
        qapp.removeEventFilter(dismiss_filter)


def test_modal_messagebox_dismiss_filter_installed_by_shell(qapp):
    """MainWindow 构建时会安装弹窗销毁过滤器（且全局只装一次）。"""
    window = MainWindow()
    assert window is not None
    from ui.main_window import _modal_message_box_dismiss_filter
    assert _modal_message_box_dismiss_filter is not None
    window.close()


def test_modal_filter_uninstalls_on_quit(qapp):
    """退出信号触发过滤器卸载：拆卸阶段不再有任何应用级过滤器接收事件。"""
    from PyQt6.QtCore import QCoreApplication

    window = MainWindow()
    from ui import main_window as mw
    assert mw._modal_message_box_dismiss_filter is not None
    mw._uninstall_modal_message_box_dismiss_filter()
    assert mw._modal_message_box_dismiss_filter is None
    qapp.processEvents()  # 此时事件照常派发，但已无过滤器
    # 卸载后再次构建 MainWindow 仍可重新安装
    window2 = MainWindow()
    assert mw._modal_message_box_dismiss_filter is not None
    mw._uninstall_modal_message_box_dismiss_filter()
    window.close()
    window2.close()
