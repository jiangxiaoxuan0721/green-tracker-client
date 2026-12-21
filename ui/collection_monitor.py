"""
任务管理页面 - 显示多个任务同时采集状态
"""
import logging
import os
import time
import threading
from datetime import datetime
from typing import Dict
from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
                             QLabel, QFrame, QScrollArea, QGridLayout,
                             QInputDialog, QMessageBox)
from PyQt6.QtCore import Qt, pyqtSignal, QThread
from PyQt6.QtGui import QColor
from api import get_active_sessions
from device import get_task_manager
from inference.model_ref import format_key, parse_key

logger = logging.getLogger(__name__)


# 设计系统
from ui.theme import (
    CARD_GRID_SPACING,
    CARD_HEIGHT,
    CARD_PADDING,
    CARD_SPACING,
    ElidedLabel,
    LEGACY_COLORS as COLORS,
    PAGE_MARGINS,
    PAGE_SPACING,
    apply_card_bounds,
    badge_style,
    card_button_style,
    card_meta_style,
    card_style,
    card_title_style,
    page_title_style,
    reflow_card_grid,
    responsive_card_columns,
    tokens,
)


class FetchCloudTasksThread(QThread):
    finished = pyqtSignal(list)
    error = pyqtSignal(str)

    def run(self):
        try:
            self.finished.emit(get_active_sessions())
        except Exception as exc:
            self.error.emit(str(exc))


class TaskCard(QFrame):
    """单个任务卡片"""
    status_changed = pyqtSignal(str, bool)  # session_id, is_running
    assign_device = pyqtSignal(str, str)  # session_id, session_name

    def __init__(self, session_id: str, session_name: str, data_dir: str, parent=None):
        super().__init__(parent)
        self.session_id = session_id
        self.session_name = session_name
        self.data_dir = data_dir
        self.is_running = False
        self.collected_count = 0
        self.thread = None # type: ignore
        self.stop_event = threading.Event()
        # 采集图片实时打标使用的模型唯一对象 (algorithm_id, arch, precision)；None = 用活动模型
        self.model_key = None
        self.init_ui()
        self.restore_model_key()

    def init_ui(self):
        t = tokens()
        self.setFrameStyle(QFrame.Shape.NoFrame)
        self.setObjectName("taskCard")
        apply_card_bounds(self)
        self.setStyleSheet(card_style("taskCard"))

        layout = QVBoxLayout()
        layout.setContentsMargins(*CARD_PADDING)
        layout.setSpacing(CARD_SPACING)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        # 第一行：任务名称 + 状态徽章
        title_layout = QHBoxLayout()
        title_layout.setContentsMargins(0, 0, 0, 0)
        title_layout.setSpacing(8)

        name_label = ElidedLabel(self.session_name)
        name_label.setObjectName("cardTitle")
        name_label.setStyleSheet(card_title_style())
        title_layout.addWidget(name_label, 1)

        self.status_label = QLabel("已停止")
        self.status_label.setObjectName("cardBadge")
        self.status_label.setStyleSheet(badge_style("muted"))
        title_layout.addWidget(self.status_label)
        layout.addLayout(title_layout)

        # 第二行：Session ID + 数据计数
        info_layout = QHBoxLayout()
        info_layout.setContentsMargins(0, 0, 0, 0)
        info_layout.setSpacing(8)

        id_label = ElidedLabel(f"ID: {self.session_id}")
        id_label.setObjectName("cardMeta")
        id_label.setStyleSheet(card_meta_style())
        info_layout.addWidget(id_label, 1)

        self.count_label = QLabel("0")
        self.count_label.setObjectName("taskCount")
        self.count_label.setStyleSheet(
            f"QLabel#taskCount {{ font-size: 13px; font-weight: 700; "
            f"color: {t.accent}; background: transparent; border: none; }}"
        )
        info_layout.addWidget(self.count_label)
        layout.addLayout(info_layout)

        layout.addStretch()

        # 第三行：操作按钮
        bottom_layout = QHBoxLayout()
        bottom_layout.setContentsMargins(0, 0, 0, 0)
        bottom_layout.setSpacing(8)

        self.btn_assign = QPushButton("分配单元")
        self.btn_assign.setFixedHeight(30)
        self.btn_assign.setMinimumWidth(76)
        self.btn_assign.setStyleSheet(card_button_style("secondary"))
        self.btn_assign.clicked.connect(self.on_assign_device)
        bottom_layout.addWidget(self.btn_assign)

        self.btn_model = QPushButton("分配标注模型")
        self.btn_model.setFixedHeight(30)
        self.btn_model.setMinimumWidth(96)
        self.btn_model.setToolTip("从已加载模型中选一个，采集图片时用它实时打标")
        self.btn_model.setStyleSheet(card_button_style("secondary"))
        self.btn_model.clicked.connect(self.on_assign_model)
        bottom_layout.addWidget(self.btn_model)

        self.btn_toggle = QPushButton("开始")
        self.btn_toggle.setFixedHeight(30)
        self.btn_toggle.setMinimumWidth(72)
        self.btn_toggle.setStyleSheet(card_button_style("success"))
        self.btn_toggle.clicked.connect(self.toggle)
        bottom_layout.addWidget(self.btn_toggle)

        bottom_layout.addStretch()
        layout.addLayout(bottom_layout)
        self.setLayout(layout)

    def on_assign_device(self):
        """点击分配设备按钮"""
        self.assign_device.emit(self.session_id, self.session_name)

    def on_assign_model(self):
        """分配实时图片处理模型 —— 在已加载模型中选择（运行中也可切换）。"""
        from inference.engine import get_engine
        from inference.manifest import algorithm_name

        loaded = get_engine().loaded_models()
        if not loaded:
            QMessageBox.warning(self, "无法分配",
                                "尚未加载任何模型，请先到「算法单元」页加载模型。")
            return

        keys = [None] + [tuple(item["key"]) for item in loaded]
        labels = ["不指定（使用当前活动模型）"] + [
            f"{algorithm_name(item['algorithm_id'])}"
            f"({item['arch']}/{item['precision'].upper()})"
            for item in loaded
        ]
        try:
            preselect = keys.index(tuple(self.model_key)) if self.model_key else 0
        except ValueError:
            preselect = 0
        selected, ok = QInputDialog.getItem(
            self, "分配标注模型", "选择采集图片实时打标使用的模型：",
            labels, preselect, False)
        if not ok:
            return
        self.set_model_key(keys[labels.index(selected)], persist=True)

    def set_model_key(self, key, persist: bool = False):
        """设置采集图片实时打标使用的模型唯一对象（3 元组，None=用活动模型）。"""
        self.model_key = key
        self._update_model_button()
        if persist:
            self._persist_model_key(key)

    def _update_model_button(self):
        from inference.manifest import algorithm_name

        if self.model_key is None:
            self.btn_model.setText("分配标注模型")
            self.btn_model.setToolTip("从已加载模型中选一个，采集图片时用它实时打标")
            return
        algorithm_id, arch, precision = self.model_key
        self.btn_model.setText(f"{algorithm_name(algorithm_id)}({arch}/{precision.upper()})")
        self.btn_model.setToolTip("点击更换实时打标模型；采集图片将使用它进行标注")

    def _persist_model_key(self, key):
        """把分配写入会话 meta.json（重启后保留）。"""
        from storage.batch import SessionStore

        store = SessionStore(self.session_id, self.session_name)
        store.ensure()
        meta = store.read_meta()
        if key is None:
            meta.pop("annotate_model", None)
        else:
            meta["annotate_model"] = format_key(key)
        store.write_meta(meta)

    def restore_model_key(self):
        """从会话 meta.json 恢复已分配的实时打标模型（无效分配安全忽略）。"""
        from storage.batch import SessionStore

        meta = SessionStore(self.session_id, self.session_name).read_meta()
        raw = meta.get("annotate_model")
        if not isinstance(raw, str) or not raw.strip():
            return
        try:
            self.set_model_key(parse_key(raw))
        except ValueError:
            print(f"[任务] 忽略无效的标注模型分配: {raw}")

    def toggle(self):
        if self.is_running:
            self.stop()
        else:
            self.start()

    def start(self):
        if self.is_running:
            return

        self.is_running = True
        self.stop_event.clear()
        self.collected_count = 0

        self.btn_toggle.setText("停止")
        self.btn_toggle.setFixedHeight(30)
        self.btn_toggle.setMinimumWidth(72)
        self.btn_toggle.setStyleSheet(card_button_style("danger"))
        self.status_label.setText("采集中")
        self.status_label.setStyleSheet(badge_style("success"))

        # 创建目录
        os.makedirs(self.data_dir, exist_ok=True)
        csv_file = os.path.join(self.data_dir, "data.csv")
        if not os.path.exists(csv_file):
            with open(csv_file, 'w', encoding='utf-8') as f:
                f.write("timestamp,sensor_id,data_type,value,unit,is_uploaded\n")

        # 启动采集线程
        self.thread = threading.Thread(target=self._collect_loop, daemon=True) # type: ignore
        self.thread.start() # type: ignore

        self.status_changed.emit(self.session_id, True)

    def stop(self):
        if not self.is_running:
            return

        self.is_running = False
        self.stop_event.set()

        self.btn_toggle.setText("开始")
        self.btn_toggle.setFixedHeight(30)
        self.btn_toggle.setMinimumWidth(72)
        self.btn_toggle.setStyleSheet(card_button_style("success"))
        self.status_label.setText("已停止")
        self.status_label.setStyleSheet(badge_style("muted"))

        if self.thread:
            self.thread.join(timeout=2) # type: ignore

        self.status_changed.emit(self.session_id, False)

    def _collect_loop(self):
        """采集循环 — 统一走 SessionCollector，让图片进入推理链路。"""
        from device.collector import SessionCollector
        from device.models.data_types import DataSubType

        collector = SessionCollector(
            session_id=self.session_id,
            session_name=self.session_name,
            file_subtype=DataSubType.RGB,
        )
        collector.prepare()

        while self.is_running and not self.stop_event.is_set():
            try:
                round_count = collector.collect_once(model_key=self.model_key)
                self.collected_count += round_count
                self.count_label.setText(f"{self.collected_count} 条")
            except Exception as exc:
                logger.warning("采集错误: %s", exc)
            time.sleep(1.0)


class CollectionMonitorPage(QWidget):
    """任务管理页面 - 同时显示多个任务"""

    AUTO_FETCH_CLOUD = True

    def __init__(self, main_window):
        super().__init__()
        self.main_window = main_window
        self.task_cards: Dict[str, TaskCard] = {}
        self.scanned_devices = []  # 扫描到的设备列表
        self._fetch_thread = None  # type: ignore
        self.init_ui()

    def init_ui(self):
        self.setObjectName("collectionMonitorPage")
        self.setStyleSheet("QWidget#collectionMonitorPage { background: transparent; }")
        layout = QVBoxLayout()
        layout.setContentsMargins(*PAGE_MARGINS)
        layout.setSpacing(PAGE_SPACING)

        # 标题栏
        title_layout = QHBoxLayout()
        title = QLabel("任务管理")
        title.setObjectName("pageTitle")
        title.setStyleSheet(page_title_style())
        title_layout.addWidget(title)

        title_layout.addStretch()
        self.btn_fetch_cloud = QPushButton("获取云端任务")
        self.btn_fetch_cloud.setFixedHeight(32)
        self.btn_fetch_cloud.setStyleSheet(card_button_style("primary"))
        self.btn_fetch_cloud.clicked.connect(self.fetch_cloud_tasks)
        title_layout.addWidget(self.btn_fetch_cloud)

        layout.addLayout(title_layout)

        # 说明
        info_label = QLabel("点击「开始」按钮启动采集")
        info_label.setObjectName("cardMeta")
        info_label.setStyleSheet(card_meta_style())
        layout.addWidget(info_label)

        # 云端同步状态反馈：获取任务失败时显示错误与时间，成功后清除
        self.message = QLabel()
        self.message.setObjectName("cardMeta")
        self.message.setStyleSheet(card_meta_style())
        self.message.setWordWrap(True)
        layout.addWidget(self.message)

        # 滚动区域 - 紧凑的 Grid 布局
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet(
            "QScrollArea { background-color: transparent; border: none; }"
        )

        # 父容器 - 卡片区域背景
        self.card_container = QWidget()
        self.card_container.setObjectName("cardContainer")
        self.card_container.setStyleSheet(
            "QWidget#cardContainer { background-color: transparent; }"
        )

        # 使用 Grid 布局，每行 2 列，从左上到右下排列
        self.card_layout = QGridLayout()
        self.card_layout.setSpacing(CARD_GRID_SPACING)
        self.card_layout.setContentsMargins(0, 0, 0, 0)
        # 设置列均匀分配
        self.card_layout.setColumnStretch(0, 1)
        self.card_layout.setColumnStretch(1, 1)
        self.card_layout.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)

        # 无任务占位提示
        self.empty_label = QLabel("无任务")
        self.empty_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_label.setStyleSheet(f"""
            font-size: 16px; color: {COLORS['text_secondary']};
            padding: 60px 0px;
        """)
        self.card_layout.addWidget(self.empty_label, 0, 0, 1, 2, Qt.AlignmentFlag.AlignCenter)

        self.card_container.setLayout(self.card_layout)
        scroll.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        scroll.setWidget(self.card_container)
        self._scroll = scroll
        self._grid_cols = 2
        layout.addWidget(scroll)

        self.setLayout(layout)

    def _available_grid_width(self) -> int:
        scroll = getattr(self, "_scroll", None)
        if scroll is not None:
            vw = scroll.viewport().width()
            if vw > 0:
                return vw
        return max(0, self.width() - 40)

    def _relayout_cards(self) -> None:
        cards = list(self.task_cards.values())
        self._grid_cols = reflow_card_grid(
            self.card_layout, cards, self._available_grid_width()
        )
        if not cards:
            self.card_layout.removeWidget(self.empty_label)
            self.card_layout.addWidget(
                self.empty_label, 0, 0, 1, self._grid_cols, Qt.AlignmentFlag.AlignCenter
            )

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "card_layout"):
            cols = responsive_card_columns(self._available_grid_width())
            if cols != getattr(self, "_grid_cols", 2):
                self._relayout_cards()

    def stop_all(self):
        for card in self.task_cards.values():
            card.stop()

    def on_enter(self):
        self.refresh_tasks()
        if self.AUTO_FETCH_CLOUD:
            self.fetch_cloud_tasks()

    def fetch_cloud_tasks(self):
        """恢复原主页能力：获取云端任务并同步到本地任务管理器。"""
        if self._fetch_thread is not None and self._fetch_thread.isRunning():
            return
        self.btn_fetch_cloud.setEnabled(False)
        self.btn_fetch_cloud.setText("获取中...")
        self._fetch_thread = FetchCloudTasksThread()
        self._fetch_thread.finished.connect(self._on_cloud_tasks)
        self._fetch_thread.error.connect(self._on_cloud_tasks_error)
        self._fetch_thread.start()

    def _on_cloud_tasks(self, tasks):
        from device import get_task_manager

        manager = get_task_manager()
        base_dir = os.path.expanduser("~/green_tracker_data")
        for task in tasks:
            session_id = task.get("id", "")
            if not session_id:
                continue
            manager.create_task(session_id, task.get("mission_name", "未命名"), base_dir)
            self.add_task(session_id, task.get("mission_name", "未命名"), base_dir)
        self.main_window._cloud_tasks = list(tasks)
        self.btn_fetch_cloud.setEnabled(True)
        self.btn_fetch_cloud.setText("获取云端任务")
        self.message.clear()  # 成功后清除上一次的失败提示
        self.refresh_tasks()

    def _on_cloud_tasks_error(self, error):
        self.btn_fetch_cloud.setEnabled(True)
        self.btn_fetch_cloud.setText("获取云端任务")
        logger.warning("获取云端任务失败: %s", error)
        stamp = datetime.now().strftime("%H:%M:%S")
        self.message.setText(f"云端不可达：{error}（{stamp}），请稍后重试")

    def refresh_tasks(self):
        from device import get_task_manager

        tasks = get_task_manager().get_all_tasks()
        base_dir = os.path.expanduser("~/green_tracker_data")
        for session_id, task in tasks.items():
            if session_id not in self.task_cards:
                self.add_task(session_id, task.session_name, base_dir)

    def add_task(self, session_id: str, session_name: str, base_dir: str):
        """添加任务卡片"""
        if session_id in self.task_cards:
            return

        data_dir = os.path.join(base_dir, session_id)
        card = TaskCard(session_id, session_name, data_dir)
        card.status_changed.connect(self.on_task_status_changed)
        card.assign_device.connect(self.on_assign_device)
        self.task_cards[session_id] = card
        self.empty_label.hide()
        self._relayout_cards()

    def on_assign_device(self, session_id: str, session_name: str):
        """处理设备分配点击"""
        self.main_window.show_device_assign_page(session_id, session_name)

    def remove_task(self, session_id: str):
        """移除任务卡片"""
        if session_id in self.task_cards:
            card = self.task_cards[session_id]
            card.stop()
            self.card_layout.removeWidget(card)
            card.deleteLater()
            del self.task_cards[session_id]
        if not self.task_cards:
            self.empty_label.show()
        self._relayout_cards()

    def on_task_status_changed(self, session_id: str, is_running: bool):
        """任务状态变化回调"""
        # 同步更新设备状态
        from device import get_device_state_manager
        device_manager = get_device_state_manager()
        status = "running" if is_running else "stopped"
        device_manager.set_session_status(session_id, status)


class CollectionMonitorThread(QThread):
    """后台管理线程 - 监听新任务"""
    new_task = pyqtSignal(str, str)  # session_id, session_name

    def __init__(self, monitor_page):
        super().__init__()
        self.monitor_page = monitor_page
        self.running = True

    def run(self):
        task_manager = get_task_manager()
        while self.running:
            tasks = task_manager.get_all_tasks()
            for session_id, task in tasks.items():
                if session_id not in self.monitor_page.task_cards:
                    self.new_task.emit(session_id, task.session_name)
            time.sleep(1)

    def stop(self):
        self.running = False
