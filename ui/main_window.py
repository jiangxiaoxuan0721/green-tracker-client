import ctypes
import os
import sys

from PyQt6.QtCore import QDateTime, QEvent, QObject, QPoint, QRect, QSize, QTime, QTimer, Qt, pyqtSignal
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QLayout, QMenu, QMessageBox,
    QPushButton, QStackedWidget, QStatusBar, QToolButton, QVBoxLayout, QWidget,
)

import config
from device import get_task_manager
from device.runtime import init_data_sensor
from ui.theme import ThemeManager, apply, qss, tokens
from ui.title_bar import TitleBar
from ui.window_effects import apply_window_backdrop, supports_translucent_window


class ModalDialogGuardFilter(QObject):
    """模态弹窗守护：点击主窗口销毁 QMessageBox，禁止模态弹窗最小化。

    - 模态 QMessageBox 会阻塞主界面输入：点击主页只会把它拉到最前却无法
      操作。这里监听窗口激活：当活动窗口不是弹窗自身（即用户点击了主
      界面）时，关闭并销毁活动中 QMessageBox，界面立即恢复可用。
    - 模态弹窗被最小化后会同时失去焦点（Windows 原生行为）：主窗口被模
      态挡住无法激活，弹窗又缩进任务栏，应用陷入不可操作状态。这里在
      模态弹窗收到最小化状态时立即恢复，等效于禁用其最小化按钮。
    """

    def eventFilter(self, obj, event):
        event_type = event.type()
        if event_type == QEvent.Type.WindowActivate and isinstance(obj, QWidget):
            modal = QApplication.activeModalWidget()
            if isinstance(modal, QMessageBox) and obj.window() is not modal.window():
                # 延迟到下一轮事件循环销毁：不在原生激活事件的投递过程中
                # 直接关闭 exec() 中的对话框，规避个别平台的段错误。
                QTimer.singleShot(0, lambda: self._dismiss_box(modal))
        elif event_type == QEvent.Type.WindowStateChange and isinstance(obj, QWidget):
            window = obj.window()
            if QApplication.activeModalWidget() is window and \
                    window.windowState() & Qt.WindowState.WindowMinimized:
                window.setWindowState(Qt.WindowState.WindowNoState)
        return False

    @staticmethod
    def _dismiss_box(box) -> None:
        try:
            box.close()
            box.deleteLater()
        except RuntimeError:
            pass  # 包装的 C++ 对象已随 exec() 返回被销毁


_modal_message_box_dismiss_filter: ModalDialogGuardFilter | None = None


def _uninstall_modal_message_box_dismiss_filter() -> None:
    """程序退出时卸载过滤器。

    QApplication 拆卸阶段仍会派发少量事件；过滤器若还挂在上面对
    半销毁的对象调用 event.type() 会段错误（退出时崩溃）。
    """
    global _modal_message_box_dismiss_filter
    if _modal_message_box_dismiss_filter is not None:
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(_modal_message_box_dismiss_filter)
        _modal_message_box_dismiss_filter = None


def _install_modal_message_box_dismiss_filter() -> None:
    global _modal_message_box_dismiss_filter
    app = QApplication.instance()
    if _modal_message_box_dismiss_filter is None and app is not None:
        _modal_message_box_dismiss_filter = ModalDialogGuardFilter()
        app.installEventFilter(_modal_message_box_dismiss_filter)
        app.aboutToQuit.connect(_uninstall_modal_message_box_dismiss_filter)


NAV_ITEMS = [
    ("tasks", "任务"),
    ("units", "执行单元"),
    ("algorithms", "算法单元"),
    ("upload", "本地数据"),
    ("batch_upload", "批量上传"),
    ("mqtt", "MQTT"),
    ("config", "配置"),
]

_NAV_ICONS = {
    "tasks": "◫",
    "units": "◈",
    "algorithms": "◎",
    "upload": "⇡",
    "batch_upload": "⇉",
    "mqtt": "⇄",
    "config": "⚙",
}

_RESIZE_MARGIN = 6
_CORNER_MARGIN = 12
MIN_WINDOW_WIDTH = 980
MIN_WINDOW_HEIGHT = 640
DEFAULT_WINDOW_WIDTH = 1120
DEFAULT_WINDOW_HEIGHT = 720


class _StatusPill(QLabel):
    """状态栏可交互状态项（保持 QLabel 类型兼容，支持点击直达对应页面）。"""

    clicked = pyqtSignal()

    def __init__(self, text: str = "", *, clickable: bool = False, parent: QWidget | None = None):
        super().__init__(text, parent)
        self._clickable = clickable
        self.setObjectName("statusPill")
        if clickable:
            self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if self._clickable and event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)


class MainWindow(QWidget):
    AUTO_CHECK_UPDATES = True

    def __init__(self):
        super().__init__()
        init_data_sensor()
        self._auto_start_mqtt()
        self._cloud_tasks: list[dict] = []
        self.nav_pages: dict[str, QWidget] = {}
        self.nav_buttons: dict[str, QPushButton] = {}
        self._status_labels: dict[str, QLabel] = {}
        self._status_dividers: list[QFrame] = []
        self._theme_actions: dict[str, object] = {}
        self._mqtt_connected = False
        self._backdrop_applied = False
        self._has_native_blur = False
        self._clamping_size = False
        self._available_release = None
        self._update_check_worker = None
        self._resize_edges = Qt.Edge(0)
        self._resizing = False
        self._resize_start_pos: QPoint | None = None
        self._resize_start_geo: QRect | None = None
        self._resize_local_offset: QPoint | None = None

        self._configure_window_flags()
        self._build_shell()
        self._bind_mqtt_signals()
        self.setWindowTitle(config.APP_DISPLAY_NAME)
        self.setMinimumSize(MIN_WINDOW_WIDTH, MIN_WINDOW_HEIGHT)
        self.resize(DEFAULT_WINDOW_WIDTH, DEFAULT_WINDOW_HEIGHT)
        self._schedule_update_check()

    def _configure_window_flags(self) -> None:
        flags = (
            Qt.WindowType.Window
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowMinMaxButtonsHint
            | Qt.WindowType.WindowSystemMenuHint
        )
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setMouseTracking(True)
        if supports_translucent_window():
            self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)

    def _build_shell(self) -> None:
        apply(QApplication.instance())
        _install_modal_message_box_dismiss_filter()

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        outer.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)

        self.window_frame = QFrame(self)
        self.window_frame.setObjectName("windowShell")
        self.window_frame.setMinimumSize(MIN_WINDOW_WIDTH, MIN_WINDOW_HEIGHT)
        outer.addWidget(self.window_frame)

        shell_layout = QVBoxLayout(self.window_frame)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(0)

        # 顶部 Windows 11 风格自定义毛玻璃标题栏（支持双击放大缩小与拖动）
        self.title_bar = TitleBar(self, config.APP_DISPLAY_NAME)
        shell_layout.addWidget(self.title_bar)

        # 中间主工作区：左侧毛玻璃导航栏 + 右侧页面栈
        body = QWidget(self.window_frame)
        body.setObjectName("shellBody")
        body.setStyleSheet("QWidget#shellBody { background: transparent; }")
        root = QHBoxLayout(body)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self.sidebar = QFrame(body)
        self.sidebar.setObjectName("navSidebar")
        self.sidebar.setFixedWidth(168)
        side_layout = QVBoxLayout(self.sidebar)
        side_layout.setContentsMargins(10, 12, 10, 12)
        side_layout.setSpacing(4)

        for key, label in NAV_ITEMS:
            icon = _NAV_ICONS.get(key, "")
            button = QPushButton(f" {icon}   {label}" if icon else label)
            button.setObjectName("navButton")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setProperty("navKey", key)
            button.clicked.connect(lambda _checked=False, k=key: self.show_page(k))
            self.nav_buttons[key] = button
            side_layout.addWidget(button)

        side_layout.addStretch()

        theme_button = QToolButton()
        theme_button.setCursor(Qt.CursorShape.PointingHandCursor)
        theme_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self._theme_button = theme_button
        theme_menu = QMenu(theme_button)
        for name, text in (
            ("light", "浅色"),
            ("dark_sidebar", "深色侧栏"),
            ("dark", "全深色"),
        ):
            action = theme_menu.addAction(text)
            action.setCheckable(True)
            action.setData(name)
            action.triggered.connect(
                lambda _checked=False, n=name: ThemeManager.instance().set(n)
            )
            self._theme_actions[name] = action
        theme_button.setMenu(theme_menu)
        ThemeManager.instance().theme_changed.connect(self._on_theme_changed)
        side_layout.addWidget(theme_button)
        root.addWidget(self.sidebar)

        self.stack = QStackedWidget(body)
        self.stack.setObjectName("contentStack")
        self.placeholder_page = QWidget()
        self.placeholder_page.setObjectName("placeholderPage")
        self.placeholder_page.setStyleSheet("QWidget#placeholderPage { background: transparent; }")
        self.stack.addWidget(self.placeholder_page)
        root.addWidget(self.stack, 1)
        shell_layout.addWidget(body, 1)

        # 底部 Windows 风格毛玻璃状态栏
        self._build_status_bar(shell_layout)

        self.status_timer = QTimer(self)
        self.status_timer.timeout.connect(self.refresh_status_bar)
        self.status_timer.start(1000)

        self._notice_timer = QTimer(self)
        self._notice_timer.setSingleShot(True)
        self._notice_timer.timeout.connect(self._clear_status_notice)

        self._update_check_timer = QTimer(self)
        self._update_check_timer.setSingleShot(True)
        self._update_check_timer.timeout.connect(
            lambda: self.check_updates_async(respect_ignored=True)
        )

        ThemeManager.instance().load()
        self._refresh_theme(ThemeManager.instance().name)
        self.refresh_status_bar()

    def _make_status_divider(self) -> QFrame:
        divider = QFrame()
        divider.setFixedSize(1, 13)
        self._status_dividers.append(divider)
        return divider

    def _build_status_bar(self, parent_layout: QVBoxLayout) -> None:
        self.status_bar = QStatusBar(self.window_frame)
        self.status_bar.setObjectName("mainStatusBar")
        self.status_bar.setFixedHeight(30)
        self.status_bar.setSizeGripEnabled(False)
        self.status_bar.setContentsMargins(6, 0, 4, 0)
        parent_layout.addWidget(self.status_bar)

        left_specs = (
            ("models", "algorithms", "查看已加载算法模型"),
            ("tasks", "tasks", "查看任务运行状态"),
            ("units", "units", "查看执行单元状态"),
        )
        for idx, (key, target_page, tip) in enumerate(left_specs):
            if idx > 0:
                self.status_bar.addWidget(self._make_status_divider())
            pill = _StatusPill(clickable=True)
            pill.setToolTip(tip)
            pill.clicked.connect(lambda p=target_page: self.show_page(p))
            self._status_labels[key] = pill
            self.status_bar.addWidget(pill)

        self._notice_label = QLabel("")
        self._notice_label.setObjectName("statusNotice")
        self._notice_label.hide()
        self.status_bar.addWidget(self._notice_label)

        self._update_pill = _StatusPill("", clickable=True)
        self._update_pill.setObjectName("updatePill")
        self._update_pill.setToolTip("发现新版本，点击查看更新详情")
        self._update_pill.clicked.connect(lambda: self.open_update_dialog())
        self._update_pill.hide()
        self.status_bar.addPermanentWidget(self._update_pill)

        right_specs = (
            ("memory", None, "当前客户端内存占用"),
            ("mqtt", "mqtt", "查看 MQTT 连接与控制面板"),
            ("clock", None, "当前系统时间"),
        )
        for idx, (key, target_page, tip) in enumerate(right_specs):
            if idx > 0:
                self.status_bar.addPermanentWidget(self._make_status_divider())
            pill = _StatusPill(clickable=target_page is not None)
            pill.setToolTip(tip)
            if target_page is not None:
                pill.clicked.connect(lambda p=target_page: self.show_page(p))
            self._status_labels[key] = pill
            self.status_bar.addPermanentWidget(pill)

    def _bind_mqtt_signals(self) -> None:
        try:
            from mqtt.manager import MQTTService

            service = MQTTService._instance
            if service is None:
                return
            self._mqtt_connected = bool(service.is_connected)
            signals = service.signals
            signals.connected.connect(self._on_mqtt_connected)
            signals.disconnected.connect(self._on_mqtt_disconnected)
            signals.connection_failed.connect(self._on_mqtt_disconnected)
        except Exception:
            pass

    def _on_mqtt_connected(self, _broker: str = "") -> None:
        self._mqtt_connected = True
        self.refresh_status_bar()

    def _on_mqtt_disconnected(self, _reason: str = "") -> None:
        self._mqtt_connected = False
        self.refresh_status_bar()

    def set_status_notice(self, text: str, timeout_ms: int = 3500) -> None:
        """在状态栏展示临时操作提示，超时后自动隐藏。"""
        cleaned = (text or "").strip()
        if not cleaned:
            self._clear_status_notice()
            return
        self._notice_label.setText(f"· {cleaned}")
        self._notice_label.show()
        self._notice_timer.start(max(500, timeout_ms))

    def _clear_status_notice(self) -> None:
        self._notice_label.clear()
        self._notice_label.hide()

    def setWindowTitle(self, title: str) -> None:
        super().setWindowTitle(title)
        if hasattr(self, "title_bar"):
            self.title_bar.set_title(title)

    def _current_page(self) -> str | None:
        widget = self.stack.currentWidget()
        for key, page in self.nav_pages.items():
            if page is widget:
                return key
        return None

    def _apply_shell_chrome(self) -> None:
        t = tokens()
        maximized = self.isMaximized()
        radius = 0 if maximized else 10
        border = "none" if maximized else f"1px solid {t.glass_border}"
        if self._backdrop_applied or self.isVisible():
            self._has_native_blur = apply_window_backdrop(
                self,
                dark=t.is_dark,
                mode="acrylic",
                rounded=not maximized,
            )
        shell_bg = t.window_bg if self._has_native_blur else t.mica_fallback_bg
        self.window_frame.setStyleSheet(
            f"QFrame#windowShell {{ background: {shell_bg}; "
            f"border: {border}; border-radius: {radius}px; }}"
        )
        self.sidebar.setStyleSheet(
            f"QFrame#navSidebar {{ background: {t.glass_sidebar}; "
            f"border-right: 1px solid {t.glass_border}; }}"
        )
        self.stack.setStyleSheet("QStackedWidget#contentStack { background: transparent; }")
        self.status_bar.setStyleSheet(
            f"QStatusBar#mainStatusBar {{ background: {t.glass_statusbar}; "
            f"color: {t.text_muted}; border-top: 1px solid {t.glass_border}; "
            f"border-bottom-left-radius: {radius}px; border-bottom-right-radius: {radius}px; }}"
            f"QStatusBar#mainStatusBar::item {{ border: none; }}"
        )
        for divider in self._status_dividers:
            divider.setStyleSheet(f"background: {t.glass_border}; border: none;")
        self._notice_label.setStyleSheet(
            f"QLabel#statusNotice {{ color: {t.accent}; font-size: 12px; padding: 0 8px; background: transparent; }}"
        )
        self.title_bar.set_maximized(maximized)
        self.title_bar.apply_theme()

    def _refresh_theme(self, name: str) -> None:
        apply(QApplication.instance())
        self.setStyleSheet(qss())
        t = tokens()
        current = self._current_page()
        self._apply_shell_chrome()

        nav_labels = dict(NAV_ITEMS)
        self.title_bar.set_page_title(nav_labels.get(current, "") if current else "")

        for key, button in self.nav_buttons.items():
            active = key == current
            if active:
                button.setStyleSheet(
                    f"QPushButton {{ background: {t.nav_active_bg}; color: {t.nav_active_text}; "
                    f"border: none; border-left: 3px solid {t.accent_hover}; "
                    f"border-radius: 7px; padding: 9px 12px; text-align: left; font-weight: 600; }}"
                )
            else:
                button.setStyleSheet(
                    f"QPushButton {{ background: transparent; color: {t.nav_text}; "
                    f"border: none; border-left: 3px solid transparent; "
                    f"border-radius: 7px; padding: 9px 12px; text-align: left; }}"
                    f"QPushButton:hover {{ background: {t.nav_hover_bg}; color: {t.nav_active_text if t.nav_bg != t.surface else t.text}; }}"
                )
        for theme_name, action in self._theme_actions.items():
            action.setChecked(theme_name == name)
        labels = {"light": "浅色", "dark_sidebar": "深色侧栏", "dark": "全深色"}
        self._theme_button.setText(f"主题: {labels.get(name, name)}")
        self._theme_button.setStyleSheet(
            f"QToolButton {{ background: {t.surface_alt}; color: {t.text}; "
            f"border: 1px solid {t.glass_border}; border-radius: 7px; padding: 7px 10px; "
            f"text-align: left; }}"
            f"QToolButton:hover {{ border-color: {t.accent}; color: {t.accent}; }}"
            f"QToolButton::menu-indicator {{ subcontrol-position: right center; right: 6px; }}"
        )
        self._style_status_pills()

    def _style_status_pills(self) -> None:
        t = tokens()
        for key, label in self._status_labels.items():
            if key == "mqtt":
                fg = t.success if self._mqtt_connected else t.text_muted
            elif key == "clock":
                fg = t.text
            else:
                fg = t.text_muted
            label.setStyleSheet(
                f"QLabel#statusPill {{ color: {fg}; font-size: 12px; "
                f"background: transparent; border-radius: 5px; padding: 2px 8px; }}"
                f"QLabel#statusPill:hover {{ background: {t.glass_hover}; color: {t.text}; }}"
            )

    def _on_theme_changed(self, name: str) -> None:
        current = self._current_page()
        for page in self.nav_pages.values():
            stop_all = getattr(page, "stop_all", None)
            if callable(stop_all):
                stop_all()
            self.stack.removeWidget(page)
            page.deleteLater()
        self.nav_pages.clear()
        # 二级页面（分配执行单元等）不随导航重建，通过 refresh_theme
        # 钩子按新主题重新生成局部样式，避免旧主题色值残留。
        for index in range(self.stack.count()):
            widget = self.stack.widget(index)
            refresh = getattr(widget, "refresh_theme", None)
            if callable(refresh):
                refresh()
        self._refresh_theme(name)
        if current:
            self.show_page(current)

    def show_page(self, name: str) -> None:
        if name not in dict(NAV_ITEMS):
            raise ValueError(f"未知页面: {name}")
        if name not in self.nav_pages:
            page = self._create_page(name)
            self.nav_pages[name] = page
            self.stack.addWidget(page)
        self.stack.setCurrentWidget(self.nav_pages[name])
        self._refresh_theme(ThemeManager.instance().name)
        self.on_page_enter(name)

    def _create_page(self, name: str) -> QWidget:
        if name == "tasks":
            from ui.collection_monitor import CollectionMonitorPage
            self.monitor_page = CollectionMonitorPage(self)
            return self.monitor_page
        if name == "units":
            from ui.device_manager import DeviceManagerPage
            self.device_manager_page = DeviceManagerPage(self)
            return self.device_manager_page
        if name == "algorithms":
            from ui.model_panel import ModelPanel
            self.model_panel_page = ModelPanel(self)
            return self.model_panel_page
        if name == "upload":
            from ui.local_data_page import LocalDataPage
            self.local_data_page = LocalDataPage(self)
            return self.local_data_page
        if name == "batch_upload":
            from ui.batch_upload import BatchUploadEntryPage
            self.batch_upload_entry_page = BatchUploadEntryPage(self)
            return self.batch_upload_entry_page
        if name == "config":
            from ui.env_panel import EnvironmentPanel
            self.env_panel = EnvironmentPanel(self)
            return self.env_panel
        from ui.mqtt_panel import MqttPanel
        self.mqtt_panel_page = MqttPanel(self)
        return self.mqtt_panel_page

    def on_page_enter(self, name: str) -> None:
        page = self.nav_pages.get(name)
        enter = getattr(page, "on_enter", None)
        if callable(enter):
            enter()

    def refresh_status_bar(self) -> None:
        from device import get_device_state_manager
        from inference import get_engine
        from inference.metrics import rss_snapshot

        try:
            from mqtt.manager import MQTTService

            service = MQTTService._instance
            if service is not None and service.is_running:
                self._mqtt_connected = bool(service.is_connected)
        except Exception:
            pass

        engine = get_engine()
        loaded = getattr(engine, "loaded_models", lambda: [])()
        cards = getattr(self.nav_pages.get("tasks"), "task_cards", {}) or {}
        tasks = [card for card in cards.values() if getattr(card, "is_running", False)]
        devices = [
            device for device in get_device_state_manager().get_all_devices()
            if not getattr(device, "is_virtual", False)
        ]
        current, peak = rss_snapshot()
        now = QDateTime.currentDateTime()

        values = {
            "models": f"◉ 模型 {len(loaded)} 已加载",
            "tasks": f"任务 {len(tasks)} 运行中",
            "units": f"单元 {len(devices)}",
            "memory": f"内存 {current:.0f} MiB",
            "mqtt": "● MQTT 已连接" if self._mqtt_connected else "○ MQTT 未连接",
            "clock": QTime.currentTime().toString("HH:mm"),
        }
        for key, label in self._status_labels.items():
            label.setText(values[key])

        if "memory" in self._status_labels:
            self._status_labels["memory"].setToolTip(
                f"当前常驻内存：{current:.1f} MiB · 峰值：{peak:.1f} MiB"
            )
        if "clock" in self._status_labels:
            self._status_labels["clock"].setToolTip(now.toString("yyyy-MM-dd HH:mm:ss"))
        self._style_status_pills()

    def _auto_start_mqtt(self) -> None:
        try:
            from mqtt.manager import MQTTService
            MQTTService.get_instance().start()
        except Exception as exc:
            print(f"[MQTT] 启动跳过: {exc}")

    def get_cloud_tasks(self) -> list[dict]:
        return list(self._cloud_tasks)

    def show_monitor_page(self) -> None:
        self.show_page("tasks")

    def show_device_manager_page(self) -> None:
        self.show_page("units")

    def show_mqtt_panel_page(self) -> None:
        self.show_page("mqtt")

    def show_model_panel_page(self) -> None:
        self.show_page("algorithms")

    def show_batch_upload_page(self, task: dict) -> None:
        from ui.batch_upload import BatchUploadPage
        page = BatchUploadPage(task, self)
        self.stack.addWidget(page)
        self.stack.setCurrentWidget(page)

    def show_device_assign_page(self, session_id: str, session_name: str,
                                return_to: str = "tasks") -> None:
        from ui.device_assign import DeviceAssignPage
        page = DeviceAssignPage(session_id, session_name, self, return_to=return_to)
        self.stack.addWidget(page)
        self.stack.setCurrentWidget(page)

    def show_cloud_download_page(self, return_to: str = "algorithms") -> None:
        from ui.cloud_download_page import CloudDownloadPage
        page = getattr(self, "cloud_download_page", None)
        if page is None:
            page = CloudDownloadPage(self, return_to=return_to)
            self.cloud_download_page = page
            self.stack.addWidget(page)
        self.stack.setCurrentWidget(page)
        page.on_enter()

    # -----------------------------------------------------------------
    # Windows 风格无边框边缘缩放与窗口状态联动
    # -----------------------------------------------------------------

    def _hit_test_edges(self, pos: QPoint) -> Qt.Edge:
        if self.isMaximized():
            return Qt.Edge(0)
        edges = Qt.Edge(0)
        x, y = pos.x(), pos.y()
        w, h = self.width(), self.height()
        m = _RESIZE_MARGIN
        cm = _CORNER_MARGIN
        if x <= m:
            edges |= Qt.Edge.LeftEdge
        elif x >= w - m:
            edges |= Qt.Edge.RightEdge
        if y <= m:
            edges |= Qt.Edge.TopEdge
        elif y >= h - m:
            edges |= Qt.Edge.BottomEdge
        # 四角放宽到 _CORNER_MARGIN，便于替代内置 QSizeGrip 轻松拖拽
        near_left = x <= cm
        near_right = x >= w - cm
        near_top = y <= cm
        near_bottom = y >= h - cm
        if (near_left or near_right) and (near_top or near_bottom):
            edges = Qt.Edge(0)
            edges |= Qt.Edge.LeftEdge if near_left else Qt.Edge.RightEdge
            edges |= Qt.Edge.TopEdge if near_top else Qt.Edge.BottomEdge
        return edges

    def _sync_window_min_size(self) -> None:
        handle = self.windowHandle()
        if handle is not None:
            handle.setMinimumSize(QSize(MIN_WINDOW_WIDTH, MIN_WINDOW_HEIGHT))

    def _enforce_minimum_size(self) -> None:
        if self._clamping_size or self.isMinimized() or self.isMaximized():
            return
        clamped_w = max(self.width(), MIN_WINDOW_WIDTH)
        clamped_h = max(self.height(), MIN_WINDOW_HEIGHT)
        if clamped_w != self.width() or clamped_h != self.height():
            self._clamping_size = True
            try:
                self.resize(clamped_w, clamped_h)
                handle = self.windowHandle()
                if handle is not None:
                    handle.resize(clamped_w, clamped_h)
            finally:
                self._clamping_size = False

    def _should_use_system_resize(self, edges: Qt.Edge) -> bool:
        if sys.platform == "win32":
            return True
        # 右/下/右下边直接用客户端本地坐标 resize，兼容 Wayland/WSLg/X11 且严格钳制最小尺寸
        if not (edges & (Qt.Edge.LeftEdge | Qt.Edge.TopEdge)):
            return False
        app = QApplication.instance()
        platform_name = (app.platformName() or "").lower() if app is not None else ""
        is_wsl = bool(os.getenv("WSL_DISTRO_NAME") or os.getenv("WSL_INTEROP"))
        if is_wsl and platform_name == "xcb":
            return False
        return True

    def _update_resize_cursor(self, edges: Qt.Edge) -> None:
        if edges in (
            Qt.Edge.LeftEdge | Qt.Edge.TopEdge,
            Qt.Edge.RightEdge | Qt.Edge.BottomEdge,
        ):
            self.setCursor(Qt.CursorShape.SizeFDiagCursor)
        elif edges in (
            Qt.Edge.RightEdge | Qt.Edge.TopEdge,
            Qt.Edge.LeftEdge | Qt.Edge.BottomEdge,
        ):
            self.setCursor(Qt.CursorShape.SizeBDiagCursor)
        elif edges & (Qt.Edge.LeftEdge | Qt.Edge.RightEdge):
            self.setCursor(Qt.CursorShape.SizeHorCursor)
        elif edges & (Qt.Edge.TopEdge | Qt.Edge.BottomEdge):
            self.setCursor(Qt.CursorShape.SizeVerCursor)
        else:
            self.unsetCursor()

    def event(self, event) -> bool:
        if event.type() == QEvent.Type.HoverMove and not self._resizing:
            pos = event.position().toPoint()
            self._update_resize_cursor(self._hit_test_edges(pos))
        return super().event(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            local = event.position().toPoint()
            edges = self._hit_test_edges(local)
            if edges:
                self._sync_window_min_size()
                if self._should_use_system_resize(edges):
                    handle = self.windowHandle()
                    if handle is not None and handle.startSystemResize(edges):
                        event.accept()
                        return
                self._resizing = True
                self._resize_edges = edges
                self._resize_start_pos = event.globalPosition().toPoint()
                self._resize_start_geo = self.geometry()
                self._resize_local_offset = QPoint(self.width() - local.x(), self.height() - local.y())
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._resizing:
            min_w = max(self.minimumWidth(), MIN_WINDOW_WIDTH)
            min_h = max(self.minimumHeight(), MIN_WINDOW_HEIGHT)
            if (
                not (self._resize_edges & (Qt.Edge.LeftEdge | Qt.Edge.TopEdge))
                and self._resize_local_offset is not None
            ):
                local = event.position().toPoint()
                new_w = (
                    max(min_w, local.x() + self._resize_local_offset.x())
                    if (self._resize_edges & Qt.Edge.RightEdge)
                    else self.width()
                )
                new_h = (
                    max(min_h, local.y() + self._resize_local_offset.y())
                    if (self._resize_edges & Qt.Edge.BottomEdge)
                    else self.height()
                )
                self.resize(new_w, new_h)
                event.accept()
                return
            if self._resize_start_pos is not None and self._resize_start_geo is not None:
                delta = event.globalPosition().toPoint() - self._resize_start_pos
                geo = QRect(self._resize_start_geo)
                if self._resize_edges & Qt.Edge.LeftEdge:
                    new_left = min(geo.right() - min_w + 1, geo.left() + delta.x())
                    geo.setLeft(new_left)
                if self._resize_edges & Qt.Edge.RightEdge:
                    geo.setWidth(max(min_w, self._resize_start_geo.width() + delta.x()))
                if self._resize_edges & Qt.Edge.TopEdge:
                    new_top = min(geo.bottom() - min_h + 1, geo.top() + delta.y())
                    geo.setTop(new_top)
                if self._resize_edges & Qt.Edge.BottomEdge:
                    geo.setHeight(max(min_h, self._resize_start_geo.height() + delta.y()))
                self.setGeometry(geo)
                event.accept()
                return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if self._resizing:
            self._resizing = False
            self._resize_edges = Qt.Edge(0)
            self._resize_start_pos = None
            self._resize_start_geo = None
            self._resize_local_offset = None
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def resizeEvent(self, event) -> None:
        if not self._clamping_size and not self.isMinimized() and not self.isMaximized():
            if self.width() < MIN_WINDOW_WIDTH or self.height() < MIN_WINDOW_HEIGHT:
                self._enforce_minimum_size()
                QTimer.singleShot(0, self._enforce_minimum_size)
                return
        super().resizeEvent(event)

    def nativeEvent(self, eventType, message):
        if sys.platform == "win32" and eventType == b"windows_generic_MSG":
            try:
                from ctypes import wintypes

                class _MINMAXINFO(ctypes.Structure):
                    _fields_ = [
                        ("ptReserved", wintypes.POINT),
                        ("ptMaxSize", wintypes.POINT),
                        ("ptMaxPosition", wintypes.POINT),
                        ("ptMinTrackSize", wintypes.POINT),
                        ("ptMaxTrackSize", wintypes.POINT),
                    ]

                class _MSG(ctypes.Structure):
                    _fields_ = [
                        ("hwnd", wintypes.HWND),
                        ("message", wintypes.UINT),
                        ("wParam", wintypes.WPARAM),
                        ("lParam", wintypes.LPARAM),
                        ("time", wintypes.DWORD),
                        ("pt", wintypes.POINT),
                    ]

                msg = _MSG.from_address(int(message))
                if msg.message == 0x0024:  # WM_GETMINMAXINFO
                    info = _MINMAXINFO.from_address(int(msg.lParam))
                    dpr = self.devicePixelRatioF() or 1.0
                    info.ptMinTrackSize.x = int(round(MIN_WINDOW_WIDTH * dpr))
                    info.ptMinTrackSize.y = int(round(MIN_WINDOW_HEIGHT * dpr))
                    return True, 0
            except Exception:
                pass
        return super().nativeEvent(eventType, message)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._sync_window_min_size()
        if not self._backdrop_applied:
            self._backdrop_applied = True
            self._apply_shell_chrome()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and hasattr(self, "title_bar"):
            self._apply_shell_chrome()

    def _schedule_update_check(self) -> None:
        if self.AUTO_CHECK_UPDATES and config.auto_update_check():
            self._update_check_timer.start(3000)

    def check_updates_async(self, *, respect_ignored: bool = True) -> None:
        from ui.update_dialog import UpdateCheckWorker

        if self._update_check_worker is not None and self._update_check_worker.isRunning():
            return
        worker = UpdateCheckWorker(respect_ignored=respect_ignored, parent=self)
        worker.finished.connect(self._on_auto_update_result)
        self._update_check_worker = worker
        worker.start()

    def _on_auto_update_result(self, result) -> None:
        t = tokens()
        if result.update_available and result.release is not None and not result.ignored:
            self._available_release = result.release
            self._update_pill.setText(f"↑ 新版本 v{result.release.version}")
            self._update_pill.setStyleSheet(
                f"QLabel#updatePill {{ color: {t.accent}; font-size: 12px; font-weight: 600; "
                f"background: transparent; border-radius: 5px; padding: 2px 8px; }}"
                f"QLabel#updatePill:hover {{ background: {t.glass_hover}; }}"
            )
            self._update_pill.setToolTip(
                f"发现新版本 v{result.release.version}（当前 v{result.current_version}），点击查看详情"
            )
            self._update_pill.show()
        else:
            self._update_pill.hide()

    def open_update_dialog(self, release=None) -> None:
        target = release or self._available_release
        if target is None:
            return
        from ui.update_dialog import UpdateDialog

        dialog = UpdateDialog(target, self)
        dialog.show()

    def closeEvent(self, event) -> None:
        try:
            ThemeManager.instance().theme_changed.disconnect(self._on_theme_changed)
        except Exception:
            pass
        if hasattr(self, "status_timer"):
            self.status_timer.stop()
        if hasattr(self, "_notice_timer"):
            self._notice_timer.stop()
        if hasattr(self, "_update_check_timer"):
            self._update_check_timer.stop()
        super().closeEvent(event)
