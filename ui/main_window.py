import sys
from PyQt6.QtCore import QTime, QTimer
from PyQt6.QtWidgets import (
    QApplication, QFrame, QHBoxLayout, QLabel, QMenu, QPushButton,
    QStackedWidget, QStatusBar, QToolButton, QVBoxLayout, QWidget,
)

import config
from device import get_task_manager
from device.runtime import init_data_sensor
from ui.theme import ThemeManager, apply, qss, tokens


NAV_ITEMS = [
    ("tasks", "任务"),
    ("units", "执行单元"),
    ("algorithms", "算法"),
    ("upload", "上传"),
    ("mqtt", "MQTT"),
    ("config", "配置"),
]


class MainWindow(QWidget):
    def __init__(self):
        super().__init__()
        init_data_sensor()
        self._auto_start_mqtt()
        self._cloud_tasks: list[dict] = []
        self.nav_pages: dict[str, QWidget] = {}
        self.nav_buttons: dict[str, QPushButton] = {}
        self._status_labels: dict[str, QLabel] = {}
        self._theme_actions: dict[str, object] = {}
        self._mqtt_connected = False
        self._build_shell()
        self.setWindowTitle(config.APP_DISPLAY_NAME)
        self.resize(900, 600)
        self._start_edge_deployment()

    def _build_shell(self) -> None:
        apply(QApplication.instance())
        outer = QVBoxLayout(self)

        root = QHBoxLayout()
        sidebar = QFrame()
        sidebar.setFixedWidth(150)
        side_layout = QVBoxLayout(sidebar)
        side_layout.setContentsMargins(8, 12, 8, 12)

        for key, label in NAV_ITEMS:
            button = QPushButton(label)
            button.setObjectName("navButton")
            button.clicked.connect(lambda _checked=False, k=key: self.show_page(k))
            self.nav_buttons[key] = button
            side_layout.addWidget(button)

        side_layout.addStretch()
        theme_button = QToolButton()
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
        root.addWidget(sidebar)

        self.stack = QStackedWidget()
        self.placeholder_page = QWidget()
        self.stack.addWidget(self.placeholder_page)
        root.addWidget(self.stack, 1)
        outer.addLayout(root)

        self.status_bar = QStatusBar()
        outer.addWidget(self.status_bar)
        for key in ("models", "tasks", "units", "memory", "mqtt", "clock"):
            label = QLabel()
            self._status_labels[key] = label
            self.status_bar.addWidget(label)

        self.status_timer = QTimer(self)
        self.status_timer.timeout.connect(self.refresh_status_bar)
        self.status_timer.start(1000)
        ThemeManager.instance().load()
        self._refresh_theme(ThemeManager.instance().name)

    def _current_page(self) -> str | None:
        widget = self.stack.currentWidget()
        for key, page in self.nav_pages.items():
            if page is widget:
                return key
        return None

    def _refresh_theme(self, name: str) -> None:
        apply(QApplication.instance())
        self.setStyleSheet(qss())
        t = tokens()
        current = self._current_page()
        for key, button in self.nav_buttons.items():
            active = key == current
            button.setStyleSheet(
                f"QPushButton {{ background: {t.nav_active_bg if active else t.nav_bg}; "
                f"color: {t.nav_active_text if active else t.nav_text}; "
                f"border: none; padding: 10px; text-align: left; }}"
            )
        for theme_name, action in self._theme_actions.items():
            action.setChecked(theme_name == name)
        labels = {"light": "浅色", "dark_sidebar": "深色侧栏", "dark": "全深色"}
        self._theme_button.setText(f"主题: {labels.get(name, name)}")
        self._theme_button.setStyleSheet(
            f"QToolButton {{ background: {t.surface_alt}; color: {t.text}; "
            f"border: 1px solid {t.border}; border-radius: 6px; padding: 8px 10px; "
            f"text-align: left; }}"
            f"QToolButton:hover {{ border-color: {t.accent}; color: {t.accent}; }}"
            f"QToolButton::menu-indicator {{ subcontrol-position: right center; right: 6px; }}"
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
            from ui.upload_window import UploadPage
            return UploadPage({}, self)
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

        engine = get_engine()
        loaded = getattr(engine, "loaded_models", lambda: [])()
        cards = getattr(self.nav_pages.get("tasks"), "task_cards", {}) or {}
        tasks = [card for card in cards.values() if getattr(card, "is_running", False)]
        devices = [
            device for device in get_device_state_manager().get_all_devices()
            if not getattr(device, "is_virtual", False)
        ]
        current, _ = rss_snapshot()
        values = {
            "models": f"◉ 模型 {len(loaded)} 已加载",
            "tasks": f"任务 {len(tasks)} 运行中",
            "units": f"单元 {len(devices)}",
            "memory": f"内存 {current:.0f} MiB",
            "mqtt": "MQTT 已连接" if self._mqtt_connected else "MQTT 未连接",
            "clock": QTime.currentTime().toString("HH:mm"),
        }
        for key, label in self._status_labels.items():
            label.setText(values[key])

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

    def show_upload_page(self, task: dict) -> None:
        from ui.upload_window import UploadPage
        page = UploadPage(task, self)
        self.stack.addWidget(page)
        self.stack.setCurrentWidget(page)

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

    def _get_model_panel(self):
        if "algorithms" not in self.nav_pages:
            page = self._create_page("algorithms")
            self.nav_pages["algorithms"] = page
            self.stack.addWidget(page)
        return self.nav_pages["algorithms"]

    def _start_edge_deployment(self) -> None:
        from inference.manifest import load_cached_manifest
        cached = load_cached_manifest()
        algorithm_id = config.edge_algorithm_id() or cached.get("algorithm_id")
        if algorithm_id:
            self._get_model_panel().start_deployment(algorithm_id)

    def closeEvent(self, event) -> None:
        super().closeEvent(event)
