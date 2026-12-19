"""边缘模型清单、安装和活动模型状态。"""

import threading
from collections import deque
from math import ceil
from time import monotonic

import requests
from PyQt6.QtCore import QSignalBlocker, QThread, QTimer, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QFrame, QGridLayout, QHeaderView, QHBoxLayout,
    QLabel, QLineEdit, QListView, QMessageBox, QPlainTextEdit, QProgressBar,
    QPushButton, QScrollArea, QStackedWidget, QStyledItemDelegate, QTableWidget,
    QTableWidgetItem, QToolButton, QVBoxLayout, QWidget,
)

import config
from inference import get_engine
from inference.downloader import (
    DownloadProgress, download_package, installed_models, remove_installed_model,
)
from inference.manifest import deployed_model, fetch_edge_algorithms, fetch_manifest, load_cached_manifest, select_model
from inference.metrics import rss_snapshot
from storage import paths
from ui.theme import (
    CARD_GRID_SPACING,
    CARD_HEIGHT,
    CARD_PADDING,
    CARD_SPACING,
    ElidedLabel,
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


def _model_selector_style() -> str:
    t = tokens()
    return f"""
QComboBox {{
    color: {t.text};
    background-color: {t.surface};
    border: 1px solid {t.border};
    border-radius: 4px;
    padding: 4px 10px;
    min-height: 22px;
}}
QComboBox:hover, QComboBox:focus {{ border-color: {t.accent}; }}
QComboBox:disabled {{ color: {t.text_muted}; background-color: {t.surface_alt}; }}
QComboBox QAbstractItemView {{
    color: {t.text}; background-color: {t.surface};
    selection-color: {t.text}; selection-background-color: {t.surface_alt};
    border: 1px solid {t.border};
}}
QComboBox QListView::item {{ color: {t.text}; background-color: {t.surface}; padding: 4px 8px; }}
QComboBox QListView::item:selected {{ color: {t.text}; background-color: {t.surface_alt}; }}
"""
_DOWNLOAD_STAGES = {
    "prepare": "检查清单与本地缓存",
    "connect": "连接平台",
    "receive": "接收模型文件",
    "retry": "等待重试",
    "resume": "请求断点续传",
    "restart": "从头重新下载",
    "verify": "校验文件大小与 SHA-256",
    "extract": "检查模型 ZIP",
    "install": "安装模型包",
    "complete": "下载并安装完成",
    "cached": "已使用本地已校验的模型包",
}
_DOWNLOAD_RATE_WINDOW = 10.0
_DOWNLOAD_IDLE_THRESHOLD = 10.0


def _model_selector(accessible_name: str) -> QComboBox:
    selector = QComboBox()
    selector.setAccessibleName(accessible_name)
    view = QListView(selector)
    selector.setView(view)
    selector.setItemDelegate(QStyledItemDelegate(view))
    return selector


def _display(value, format_spec=".1f", suffix="") -> str:
    return "—" if value is None else f"{value:{format_spec}}{suffix}"


def _format_bytes(size: int) -> str:
    for divisor, unit in ((1024 ** 3, "GiB"), (1024 ** 2, "MiB"), (1024, "KiB")):
        if size >= divisor:
            return f"{size / divisor:.1f} {unit}"
    return f"{size} B"


def _format_duration(seconds: float) -> str:
    minutes, seconds = divmod(ceil(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours} 小时 {minutes} 分"
    if minutes:
        return f"{minutes} 分 {seconds} 秒"
    return f"{seconds} 秒"


class ModelOperation(QThread):
    download_progress = pyqtSignal(object)

    def __init__(self, action, parent, *, track_download=False):
        super().__init__(parent)
        self.action = action
        self.track_download = track_download
        self.value = None
        self.error = None

    def run(self):
        try:
            self.value = self.action(self.download_progress.emit) if self.track_download else self.action()
        except Exception as exc:
            self.error = str(exc)


class ModelPanel(QWidget):
    AUTO_REFRESH = True

    def __init__(self, main_window):
        super().__init__()
        self.engine = get_engine()
        self.main_window = main_window
        self.manifest = load_cached_manifest()
        self.worker = None
        self.rows = []
        self.local = {}
        self.download_stage = None
        self.download_variant = ""
        self.download_failed = False
        self._download_samples: deque[tuple[float, int]] = deque()
        self._download_total: int | None = None
        self.cancel_event = threading.Event()
        self.download_queue: list[dict] = []
        self._auto_refreshed = False
        self.cards: dict[tuple[str, str], QFrame] = {}
        self.setObjectName("modelPanel")
        self.setStyleSheet(
            "QWidget#modelPanel { background: transparent; }\n" + _model_selector_style()
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(*PAGE_MARGINS)
        layout.setSpacing(PAGE_SPACING)

        # 顶部工具条：标题 + 算法 ID + 刷新清单 + 云端下载
        t = tokens()
        toolbar = QHBoxLayout()
        toolbar.setSpacing(12)
        title = QLabel("算法中心")
        title.setObjectName("pageTitle")
        title.setStyleSheet(page_title_style())
        toolbar.addWidget(title)
        toolbar.addStretch()
        algorithm_label = QLabel("算法 ID")
        algorithm_label.setObjectName("cardMeta")
        algorithm_label.setStyleSheet(card_meta_style())
        toolbar.addWidget(algorithm_label)
        self.algorithm_id = QLineEdit(
            self.manifest.get("algorithm_id", "") or config.edge_algorithm_id()
        )
        self.algorithm_id.setFixedWidth(200)
        toolbar.addWidget(self.algorithm_id)
        self.refresh_button = QPushButton("刷新清单")
        self.refresh_button.setFixedHeight(32)
        self.refresh_button.setStyleSheet(card_button_style("secondary"))
        self.refresh_button.clicked.connect(self.refresh_manifest)
        self.algorithm_id.returnPressed.connect(self.refresh_manifest)
        toolbar.addWidget(self.refresh_button)
        self.cloud_button = QPushButton("云端下载")
        self.cloud_button.setFixedHeight(32)
        self.cloud_button.setStyleSheet(card_button_style("primary"))
        self.cloud_button.clicked.connect(self._open_cloud_dialog)
        toolbar.addWidget(self.cloud_button)
        self.annotate_button = QPushButton("批量标注")
        self.annotate_button.setFixedHeight(32)
        self.annotate_button.setStyleSheet(card_button_style("secondary"))
        self.annotate_button.clicked.connect(self._open_annotation_dialog)
        toolbar.addWidget(self.annotate_button)
        layout.addLayout(toolbar)

        # 隐藏表格仅保留给旧测试/旧调用读取，界面不再展示列表形式。
        self.table = QTableWidget(0, 8)
        self.table.setHorizontalHeaderLabels(
            ["模型架构", "精度", "格式", "大小", "Top-1", "参考延迟", "本地安装", "云端部署"]
        )
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.itemSelectionChanged.connect(self._sync_precision_to_table)
        self.table.hide()

        # 本地算法卡片网格（两列）
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        holder = QWidget()
        holder.setObjectName("modelCardsHolder")
        holder.setStyleSheet("QWidget#modelCardsHolder { background: transparent; }")
        self.cards_grid = QGridLayout(holder)
        self.cards_grid.setContentsMargins(0, 0, 0, 0)
        self.cards_grid.setHorizontalSpacing(12)
        self.cards_grid.setVerticalSpacing(12)
        self.cards_grid.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.cards_grid.setColumnStretch(0, 1)
        self.cards_grid.setColumnStretch(1, 1)
        scroll.setWidget(holder)
        self._scroll = scroll
        self._grid_cols = 2
        layout.addWidget(scroll, 1)

        self._build_empty_state()
        self._build_cloud_dialog()

        # 旧加载/卸载按钮保留给旧测试与旧调用，界面改由卡片内按钮承担。
        self.load_button = QPushButton("加载选中项")
        self.load_button.clicked.connect(self.load_selected)
        self.load_button.hide()
        self.unload_button = QPushButton("卸载当前模型")
        self.unload_button.clicked.connect(self.unload)
        self.unload_button.hide()

        # 底部紧凑下载状态条：状态 + 细进度条 + 详情入口
        self.download_panel = QWidget()
        self.download_panel.setObjectName("modelDownloadPanel")
        self.download_panel.setStyleSheet("QWidget#modelDownloadPanel { background: transparent; }")
        download_layout = QVBoxLayout(self.download_panel)
        download_layout.setContentsMargins(0, 0, 0, 0)
        download_layout.setSpacing(6)
        bar_row = QHBoxLayout()
        bar_row.setSpacing(12)
        self.download_status = QLabel()
        self.download_status.setTextFormat(Qt.TextFormat.PlainText)
        bar_row.addWidget(self.download_status, 1)
        self.download_detail_toggle = QToolButton()
        self.download_detail_toggle.setText("下载详情")
        self.download_detail_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.download_detail_toggle.setArrowType(Qt.ArrowType.RightArrow)
        self.download_detail_toggle.setCheckable(True)
        bar_row.addWidget(self.download_detail_toggle)
        download_layout.addLayout(bar_row)
        self.download_bar = QProgressBar()
        self.download_bar.setAccessibleName("模型下载进度")
        self.download_bar.setTextVisible(False)
        self.download_bar.setFixedHeight(8)
        self.download_bar.setStyleSheet(f"""
            QProgressBar {{ background: {t.surface_alt}; border: 1px solid {t.border}; border-radius: 4px; }}
            QProgressBar::chunk {{ background: {t.accent}; border-radius: 3px; }}
        """)
        download_layout.addWidget(self.download_bar)
        self.download_rate_hint = QLabel()
        self.download_rate_hint.setWordWrap(True)
        self.download_rate_hint.hide()
        download_layout.addWidget(self.download_rate_hint)
        self.download_details = QPlainTextEdit()
        self.download_details.setAccessibleName("模型下载诊断")
        self.download_details.setReadOnly(True)
        self.download_details.setMaximumHeight(120)
        self.download_details.hide()
        self.download_detail_toggle.toggled.connect(self._toggle_download_details)
        download_layout.addWidget(self.download_details)
        self.download_panel.hide()
        layout.addWidget(self.download_panel)

        self.message = QLabel()
        self.status = QLabel()
        for label in (self.message, self.status):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
            label.setStyleSheet(f"color: {t.text_muted}; font-size: 12px;")
            layout.addWidget(label)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh_status)
        self.timer.timeout.connect(self._refresh_download_rate)
        self.algorithm_id.textChanged.connect(self._update_controls)
        self._populate()

    def _build_empty_state(self):
        t = tokens()
        self.empty_state = QWidget()
        self.empty_state.setObjectName("modelEmptyState")
        self.empty_state.setStyleSheet("QWidget#modelEmptyState { background: transparent; }")
        empty_layout = QVBoxLayout(self.empty_state)
        empty_layout.setSpacing(8)
        empty_layout.addStretch()
        hint = QLabel("暂无本地模型")
        hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hint.setStyleSheet(f"font-size: 16px; color: {t.text_muted};")
        empty_layout.addWidget(hint)
        sub = QLabel("从云端下载并安装算法模型后，会显示在这里。")
        sub.setAlignment(Qt.AlignmentFlag.AlignCenter)
        sub.setStyleSheet(f"color: {t.text_muted}; font-size: 12px;")
        empty_layout.addWidget(sub)
        button_row = QHBoxLayout()
        button_row.addStretch()
        open_cloud = QPushButton("打开云端下载")
        open_cloud.clicked.connect(self._open_cloud_dialog)
        button_row.addWidget(open_cloud)
        button_row.addStretch()
        empty_layout.addLayout(button_row)
        empty_layout.addStretch()
        self.empty_state.hide()

    def _build_cloud_dialog(self):
        """云端下载对话框：非模态、引导式两步（选算法 → 选精度并下载）。"""
        t = tokens()
        dialog = QDialog(self)
        dialog.setWindowTitle("云端下载")
        dialog.setModal(False)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(16)

        self.cloud_stack = QStackedWidget()

        # 第一步：选择云端算法
        step1 = QWidget()
        step1_layout = QVBoxLayout(step1)
        step1_layout.setSpacing(12)
        heading1 = QLabel("第一步：从云端选择算法")
        heading1.setStyleSheet(f"font-size: 16px; font-weight: 600; color: {t.text};")
        step1_layout.addWidget(heading1)
        catalog_label = QLabel("云端算法")
        catalog_label.setStyleSheet(f"color: {t.text_muted};")
        step1_layout.addWidget(catalog_label)
        self.cloud_algorithms = _model_selector("云端算法")
        self.cloud_algorithms.setPlaceholderText("选择云端算法")
        self.cloud_algorithms.activated.connect(self._select_cloud_algorithm)
        step1_layout.addWidget(self.cloud_algorithms)
        note1 = QLabel("选中算法后会自动列出可下载的精度版本。")
        note1.setWordWrap(True)
        note1.setStyleSheet(f"color: {t.text_muted}; font-size: 12px;")
        step1_layout.addWidget(note1)
        step1_layout.addStretch()
        self.cloud_stack.addWidget(step1)

        # 第二步：选择精度并下载
        step2 = QWidget()
        step2_layout = QVBoxLayout(step2)
        step2_layout.setSpacing(12)
        heading2 = QLabel("第二步：选择精度并下载")
        heading2.setStyleSheet(f"font-size: 16px; font-weight: 600; color: {t.text};")
        step2_layout.addWidget(heading2)
        precision_label = QLabel("模型精度")
        precision_label.setStyleSheet(f"color: {t.text_muted};")
        self.precision_selector = _model_selector(precision_label.text())
        self.precision_selector.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.precision_selector.currentIndexChanged.connect(self._select_precision)
        precision_label.setBuddy(self.precision_selector)
        step2_layout.addWidget(precision_label)
        step2_layout.addWidget(self.precision_selector)
        self.variant_label = QLabel("—")
        self.variant_label.setWordWrap(True)
        self.variant_label.setStyleSheet(f"color: {t.text_muted}; font-size: 12px;")
        step2_layout.addWidget(self.variant_label)
        self.download_button = QPushButton("下载选中项")
        self.download_button.clicked.connect(self.download_selected)
        self.cancel_button = QPushButton("取消下载")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.cancel_download)
        self.back_button = QPushButton("返回")
        self.back_button.clicked.connect(lambda: self.cloud_stack.setCurrentIndex(0))
        close_button = QPushButton("关闭")
        close_button.clicked.connect(dialog.close)
        buttons = QHBoxLayout()
        buttons.setSpacing(12)
        buttons.addWidget(self.download_button)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.back_button)
        buttons.addStretch()
        buttons.addWidget(close_button)
        step2_layout.addLayout(buttons)
        note2 = QLabel("一次只下载一个模型；下载进度与详情显示在主页面底部状态条。")
        note2.setWordWrap(True)
        note2.setStyleSheet(f"color: {t.text_muted}; font-size: 12px;")
        step2_layout.addWidget(note2)
        step2_layout.addStretch()
        self.cloud_stack.addWidget(step2)

        layout.addWidget(self.cloud_stack)
        self.cloud_dialog = dialog

    def _open_cloud_dialog(self):
        self.cloud_dialog.show()
        self.cloud_dialog.raise_()
        self.cloud_dialog.activateWindow()
        self.refresh_cloud_algorithms()

    @property
    def busy(self):
        return self.worker is not None

    def on_enter(self):
        if not self.algorithm_id.text().strip():
            configured = config.edge_algorithm_id()
            if configured:
                self.algorithm_id.setText(configured)
        if self.AUTO_REFRESH and not self._auto_refreshed:
            self._auto_refreshed = True
            if not self.busy:
                self.refresh_cloud_algorithms()
            if self.algorithm_id.text().strip() and not self.manifest:
                self.refresh_manifest()
        self._populate()

    def _available_grid_width(self) -> int:
        scroll = getattr(self, "_scroll", None)
        if scroll is not None:
            vw = scroll.viewport().width()
            if vw > 0:
                return vw
        return max(0, self.width() - 40)

    def _relayout_cards(self) -> None:
        cards = list(self.cards.values())
        self._grid_cols = reflow_card_grid(
            self.cards_grid, cards, self._available_grid_width()
        )
        if not cards:
            self.cards_grid.removeWidget(self.empty_state)
            self.cards_grid.addWidget(self.empty_state, 0, 0, 1, self._grid_cols)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "cards_grid"):
            cols = responsive_card_columns(self._available_grid_width())
            if cols != getattr(self, "_grid_cols", 2):
                self._relayout_cards()

    def _refresh_cards(self):
        t = tokens()
        grid = self.cards_grid
        while grid.count():
            item = grid.takeAt(0)
            widget = item.widget()
            if widget and widget is not self.empty_state:
                widget.deleteLater()
        self.cards.clear()

        loaded = {tuple(item["key"]) for item in self.engine.loaded_models()}
        entries = sorted(self.local.items(), key=lambda item: (item[0][0], item[0][1]))
        self.empty_state.setVisible(not entries)
        if not entries:
            cols = responsive_card_columns(self._available_grid_width())
            self._grid_cols = cols
            for col in range(max(grid.columnCount(), cols)):
                grid.setColumnStretch(col, 1 if col < cols else 0)
            grid.addWidget(self.empty_state, 0, 0, 1, cols)
            return
        for key, entry in entries:
            card = self._create_model_card(key, entry, key in loaded, t)
            self.cards[key] = card
        self._grid_cols = reflow_card_grid(
            grid, list(self.cards.values()), self._available_grid_width()
        )

    def _create_model_card(self, key, entry, is_loaded, t):
        card = QFrame()
        card.setFrameStyle(QFrame.Shape.NoFrame)
        apply_card_bounds(card)
        card.setObjectName("modelCard")
        card.setStyleSheet(card_style("modelCard"))
        layout = QVBoxLayout(card)
        layout.setContentsMargins(*CARD_PADDING)
        layout.setSpacing(CARD_SPACING)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(8)
        title = ElidedLabel(f"{key[0]} / {key[1].upper()}")
        title.setObjectName("cardTitle")
        title.setStyleSheet(card_title_style())
        title_row.addWidget(title, 1)
        badge = QLabel("已加载" if is_loaded else "已安装")
        badge.setObjectName("cardBadge")
        badge.setStyleSheet(badge_style("success" if is_loaded else "muted"))
        title_row.addWidget(badge)
        layout.addLayout(title_row)

        meta = []
        size = entry.get("file_size")
        if size:
            meta.append(_format_bytes(size))
        if entry.get("top1") is not None:
            meta.append(f"Top-1 {entry['top1']:.1%}")
        if entry.get("latency_ms_ref") is not None:
            meta.append(f"参考延迟 {entry['latency_ms_ref']:.0f} ms")
        meta_label = ElidedLabel(" · ".join(meta) if meta else "本地已安装")
        meta_label.setObjectName("cardMeta")
        meta_label.setStyleSheet(card_meta_style())
        layout.addWidget(meta_label)

        layout.addStretch()

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        load = QPushButton("加载")
        load.setStyleSheet(card_button_style("primary" if not is_loaded else "secondary"))
        load.clicked.connect(lambda _checked=False, k=key: self._load_from_card(k))
        unload = QPushButton("卸载")
        unload.setStyleSheet(card_button_style("secondary"))
        unload.clicked.connect(lambda _checked=False, k=key: self._unload_from_card(k))
        delete = QPushButton("删除")
        delete.setStyleSheet(card_button_style("secondary"))
        delete.clicked.connect(lambda _checked=False, k=key: self.delete_selected(k))
        for button in (load, unload, delete):
            button.setFixedHeight(30)
            actions.addWidget(button)
        actions.addStretch()
        layout.addLayout(actions)
        return card

    def _load_from_card(self, key):
        self.engine.load_model(key)
        self._refresh_cards()
        self.refresh_status()

    def _unload_from_card(self, key):
        self.engine.unload_model(key)
        self._refresh_cards()
        self.refresh_status()

    def delete_selected(self, key: tuple[str, str]):
        if key in {tuple(item["key"]) for item in self.engine.loaded_models()}:
            raise RuntimeError("请先卸载模型再删除")
        answer = QMessageBox.question(
            self, "确认删除", f"删除本地模型 {key[0]}/{key[1]}？此操作不可恢复。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        remove_installed_model(*key)
        self._populate()

    def cancel_download(self):
        self.cancel_event.set()
        self.message.setText("下载取消中…")

    def showEvent(self, event):
        super().showEvent(event)
        self._populate()
        self.timer.start(1000)

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    @staticmethod
    def _key(entry):
        return entry["arch"], entry["precision"]

    def _selected(self):
        row = self.table.currentRow()
        return self.rows[row] if self.table.selectedItems() and 0 <= row < len(self.rows) else None

    def _select_precision(self, index):
        if 0 <= index < len(self.rows):
            self.table.selectRow(index)
        else:
            self.table.clearSelection()
        self._update_variant_label()

    def _sync_precision_to_table(self):
        index = self.table.currentRow() if self._selected() else -1
        with QSignalBlocker(self.precision_selector):
            self.precision_selector.setCurrentIndex(index)
        self._update_controls()

    def _matches_algorithm(self):
        return self.manifest.get("algorithm_id", "") == self.algorithm_id.text().strip()

    def _populate(self):
        algorithm_id = self.algorithm_id.text().strip()
        matches = self._matches_algorithm()
        manifest = self.manifest if matches else {}
        selected = self._selected() if matches else None
        target = deployed_model(manifest)
        deployed_key = self._key(target) if target else None
        self.local = {self._key(entry): entry for entry in installed_models(manifest)}
        remote = [select_model(manifest, arch, precision)
                  for arch in paths.MODEL_ARCHES for precision in paths.MODEL_PRECISIONS]
        self.rows = [entry for entry in remote if entry]
        if not manifest and not algorithm_id:
            self.rows.extend(self.local.values())
        keys = [self._key(entry) for entry in self.rows]
        selected_key = self._key(selected) if selected else None
        if selected_key not in keys:
            selected_key = deployed_key or (keys[0] if len(keys) == 1 else None)
        distinguish_arch = len({entry["arch"] for entry in self.rows}) > 1
        with QSignalBlocker(self.table), QSignalBlocker(self.precision_selector):
            self.table.clearSelection()
            self.table.clearContents()
            self.table.setRowCount(len(self.rows))
            self.precision_selector.clear()
            self.precision_selector.setPlaceholderText("选择精度" if keys else "暂无可用精度")
            selected_index = -1
            for index, entry in enumerate(self.rows):
                key = self._key(entry)
                self._populate_variant_row(index, entry, key == deployed_key)
                label = entry["precision"].upper()
                if distinguish_arch:
                    label = f"{entry['arch']} / {label}"
                if key == deployed_key:
                    label += "（云端默认）"
                self.precision_selector.addItem(label, key)
                if key == selected_key:
                    selected_index = index
            if selected_index >= 0:
                self.table.selectRow(selected_index)
            self.precision_selector.setCurrentIndex(selected_index)
        self._update_variant_label()
        self._refresh_cards()
        self.refresh_status()

    def _update_variant_label(self):
        if not hasattr(self, "variant_label"):
            return
        entry = self._selected() if self._matches_algorithm() else None
        if not entry:
            self.variant_label.setText("—")
            return
        parts = []
        if entry.get("file_size"):
            parts.append(f"大小 {_format_bytes(entry['file_size'])}")
        if entry.get("top1") is not None:
            parts.append(f"Top-1 {entry['top1']:.1%}")
        if entry.get("latency_ms_ref") is not None:
            parts.append(f"参考延迟 {entry['latency_ms_ref']:.0f} ms")
        parts.append(f"{entry.get('format') or '未知格式'} / {entry.get('backend') or '未知后端'}")
        self.variant_label.setText(" · ".join(parts))

    def _populate_variant_row(self, index, entry, deployed):
        local = self.local.get(self._key(entry))
        if not local:
            installation = "未安装"
        elif local["verified"] or not entry.get("download_url"):
            installation = "已校验 ZIP" if local["format"] == "pth" else "已安装"
        else:
            installation = "与清单不一致"
        size = entry.get("file_size")
        values = (
            entry["arch"], entry["precision"], entry.get("format") or "—",
            _display(size / 1024**2 if size is not None else None, suffix=" MiB"),
            _display(entry.get("top1"), ".1%"),
            _display(entry.get("latency_ms_ref"), suffix=" ms"), installation,
            "已部署" if deployed else "—",
        )
        for column, value in enumerate(values):
            self.table.setItem(index, column, QTableWidgetItem(value))

    def _update_controls(self):
        matches = self._matches_algorithm()
        entry = self._selected() if matches else None
        local = self.local.get(self._key(entry)) if entry else None
        remote = bool(entry and entry.get("download_url"))
        inferable = entry and entry.get("format") == "onnx" and entry.get("backend") == "cpu"
        self.algorithm_id.setEnabled(not self.busy)
        self.refresh_button.setEnabled(not self.busy)
        self.cloud_button.setEnabled(not self.busy)
        self.cloud_algorithms.setEnabled(not self.busy and self.cloud_algorithms.count() > 0)
        self.precision_selector.setEnabled(not self.busy and matches and self.precision_selector.count() > 1)
        self.table.setEnabled(matches)
        self.download_button.setEnabled(not self.busy and remote)
        self.load_button.setEnabled(not self.busy and bool(inferable and local and (local["verified"] or not remote)))
        self.load_button.setToolTip("客户端推理需要 ONNX CPU 模型" if entry and not inferable else "")
        self.unload_button.setEnabled(not self.busy and self.engine.active is not None)

    def _toggle_download_details(self, expanded: bool):
        self.download_details.setVisible(expanded)
        self.download_detail_toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)

    def _refresh_download_rate(self):
        hint = ""
        if self._download_samples:
            last_time, received = self._download_samples[-1]
            first_time, initial = self._download_samples[0]
            idle = monotonic() - last_time
            if idle >= _DOWNLOAD_IDLE_THRESHOLD:
                hint = f"已连续 {int(idle)} 秒无新数据写入"
            elif last_time - first_time >= 0.5:
                rate = (received - initial) / (last_time - first_time)
                hint = f"下载速度 {_format_bytes(max(1, round(rate)))}/s"
                if self._download_total is not None and received < self._download_total:
                    hint += f" · 预计剩余 {_format_duration((self._download_total - received) / rate)}"
        self.download_rate_hint.setText(hint)
        self.download_rate_hint.setVisible(bool(hint))

    def _show_download_progress(self, progress: DownloadProgress):
        stage = _DOWNLOAD_STAGES[progress.stage]
        size = _format_bytes(progress.received)
        summary = f"{self.download_variant} · {stage}"
        if progress.failed:
            summary = f"{self.download_variant} · 下载失败（{stage}）"
            self.download_failed = True
        if progress.stage == "cached":
            percent = 100
        elif progress.total is None:
            percent = 0 if progress.failed else None
            if progress.received:
                summary += f" · 已接收 {size}"
        else:
            percent = min(100, progress.received * 100 // max(progress.total, 1))
            summary += f" · {percent}% · {size} / {_format_bytes(progress.total)}"

        self.download_bar.setRange(0, 0 if percent is None else 100)
        if percent is not None:
            self.download_bar.setValue(percent)
        self.download_status.setText(summary)

        self._download_total = progress.total
        samples = self._download_samples
        if progress.stage == "receive" and not progress.failed:
            now = monotonic()
            if not samples or progress.received > samples[-1][1]:
                if samples and now - samples[-1][0] >= _DOWNLOAD_IDLE_THRESHOLD:
                    samples.clear()
                samples.append((now, progress.received))
                while len(samples) > 2 and now - samples[1][0] >= _DOWNLOAD_RATE_WINDOW:
                    samples.popleft()
        else:
            samples.clear()
        self._refresh_download_rate()

        if self.download_stage != progress.stage and not progress.failed:
            self.download_details.appendPlainText(stage)
        if progress.failed or (progress.stage == "verify" and self.download_stage != "verify"):
            received = f"已接收 {progress.received:,} 字节"
            if progress.total is not None:
                received += f"，预期 {progress.total:,} 字节"
            self.download_details.appendPlainText(received)
        if progress.detail:
            detail = f"失败原因（{stage}）：{progress.detail}" if progress.failed else progress.detail
            self.download_details.appendPlainText(detail)
        if progress.failed:
            self.download_detail_toggle.setChecked(True)
            scrollbar = self.download_details.verticalScrollBar()
            scrollbar.setValue(scrollbar.maximum())
        self.download_stage = progress.stage

    def _start(self, action, message, finished, *, download_variant=None):
        if self.busy:
            return
        worker = ModelOperation(action, self, track_download=download_variant is not None)
        self.worker = worker
        self.message.setText(message)
        if download_variant is not None:
            self.cancel_event = threading.Event()
            self.cancel_button.setEnabled(True)
            self.download_variant = download_variant
            self.download_stage = None
            self.download_failed = False
            self.download_details.clear()
            self._show_download_progress(DownloadProgress("prepare", 0, None))
            self.download_panel.show()
            worker.download_progress.connect(self._show_download_progress)
        self._update_controls()

        def complete():
            self.worker = None
            self.cancel_button.setEnabled(False)
            if worker.error is not None:
                self.message.setText("" if worker.track_download and self.download_failed else worker.error)
            else:
                message = finished(worker.value)
                if message is not None:
                    self.message.setText(message)
            self._populate()
            worker.deleteLater()

        worker.finished.connect(complete)
        worker.start()

    def start_deployment(self, algorithm_id: str):
        """启动时更新清单，只安装并加载平台明确指定的默认版本。"""
        cached = self.manifest if self.manifest.get("algorithm_id") == algorithm_id else {}
        self.manifest = cached
        self.algorithm_id.setText(algorithm_id)

        def fetch_for_startup():
            try:
                fresh = fetch_manifest(algorithm_id)
            except (requests.ConnectionError, requests.Timeout):
                return cached, False
            except requests.HTTPError as exc:
                if exc.response is not None and exc.response.status_code >= 500:
                    return cached, False
                raise
            return (fresh, True) if fresh else (cached, False)

        def use_deployment(response):
            self.table.clearSelection()
            self.manifest, online = response
            if not self.manifest:
                return "无法获取云端部署清单"
            target = deployed_model(self.manifest)
            if target is None:
                return self._manifest_message("清单没有可用的部署版本")
            arch, precision = self._key(target)
            if target.get("format") != "onnx" or target.get("backend") != "cpu":
                format_name = target.get("format") or "未知格式"
                return f"云端默认版本为 {arch}/{precision}（{format_name}）。客户端推理需要 ONNX CPU 模型。"
            if not online and not any(item["verified"] and self._key(item) == (arch, precision)
                                      for item in installed_models(self.manifest)):
                return "无法连接平台，缓存中的部署版本未在本地通过校验"

            def load_deployment(on_progress=None):
                if online:
                    download_package(algorithm_id, arch, precision, target, on_progress=on_progress)
                return self.engine.load_startup_model(arch, precision)

            def finish_loading(result):
                if result is None:
                    return "已保留当前的本地模型操作"
                source = "云端" if online else "缓存的云端"
                return f"已加载{source}部署版本 {arch}/{precision}"

            self._start(load_deployment, f"正在准备云端部署版本 {arch}/{precision}…", finish_loading,
                        download_variant=f"{arch}/{precision}" if online else None)
            return None

        self._start(fetch_for_startup, "正在获取云端部署版本…", use_deployment)

    def _manifest_message(self, default):
        if "deployed_model" in self.manifest and self.manifest["deployed_model"] is None:
            return "云端未部署任何边缘版本"
        return default

    def refresh_cloud_algorithms(self):
        def use_catalog(items):
            self.cloud_algorithms.clear()
            for item in items:
                name = item["name"]
                if item.get("version"):
                    name += f" · {item['version']}"
                if isinstance(item.get("edge_package_count"), int):
                    name += f" · {item['edge_package_count']} 个精度"
                self.cloud_algorithms.addItem(name, item["id"])
                details = f"算法 ID {item['id']}"
                if item.get("status"):
                    details += f" · 状态 {item['status']}"
                self.cloud_algorithms.setItemData(
                    self.cloud_algorithms.count() - 1, details, Qt.ItemDataRole.ToolTipRole
                )
            self._show_catalog_selection()
            return "请选择云端算法" if items else "云端暂无算法"

        self._start(fetch_edge_algorithms, "正在获取云端算法…", use_catalog)

    def _show_catalog_selection(self):
        index = self.cloud_algorithms.findData(self.algorithm_id.text().strip())
        self.cloud_algorithms.setCurrentIndex(index)

    def _select_cloud_algorithm(self, index):
        algorithm_id = self.cloud_algorithms.itemData(index)
        if algorithm_id:
            self.algorithm_id.setText(algorithm_id)
            self.cloud_stack.setCurrentIndex(1)
            self.refresh_manifest()

    def refresh_manifest(self):
        algorithm_id = self.algorithm_id.text().strip()
        if not algorithm_id:
            self.message.setText("请输入算法 ID")
            return

        def use_manifest(manifest):
            if not manifest:
                return "平台清单版本不受支持"
            if self.manifest.get("algorithm_id") != algorithm_id:
                self.table.clearSelection()
            self.manifest = manifest
            self._show_catalog_selection()
            return self._manifest_message("清单已刷新")

        self._start(lambda: fetch_manifest(algorithm_id), "正在刷新清单…", use_manifest)

    def download_selected(self, entry=None):
        entry = entry or self._selected()
        if not entry or not self.download_button.isEnabled():
            return
        self.download_queue.append(entry)
        if len(self.download_queue) == 1:
            self._run_next_download()

    def _run_next_download(self):
        if not self.download_queue or self.busy:
            return
        entry = self.download_queue[0]
        arch, precision = self._key(entry)
        algorithm = self.manifest["algorithm_id"]
        completed = (
            "已校验并保存 PyTorch 算法包。客户端推理需要 ONNX 权重。"
            if entry.get("format") == "pth" else "模型已安装"
        )

        def action(progress):
            return download_package(
                algorithm, arch, precision, entry,
                on_progress=progress, cancel_event=self.cancel_event,
            )

        def done(_result):
            self.download_queue.pop(0)
            self._populate()
            self._run_next_download()

        self._start(action, "", done, download_variant=f"{arch}/{precision}")

    def load_selected(self):
        entry = self._selected()
        if entry and self.load_button.isEnabled():
            self._start(lambda: self.engine.load(*self._key(entry), backend=None),
                        "正在加载模型…", lambda _: "模型已加载")

    def unload(self):
        self._start(self.engine.unload, "正在卸载模型…", lambda _: "模型已卸载")

    def refresh_status(self):
        load = self.engine.load_info
        stats = self.engine.stats()
        current, _ = rss_snapshot()
        active = f"{load['arch']}/{load['precision']}（{load['backend']}）" if load else "未加载"
        last = stats["last"]
        last_result = f"{last['image']} · {last['label']} · {last['confidence']:.1%}" if last else "—"
        if last and self.engine.last_alert:
            last_result += " · 已触发告警"
        self.status.setText(
            f"当前模型：{active}   加载：{_display(load['load_ms'] if load else None, suffix=' ms')}   "
            f"进程内存：{_display(current, suffix=' MiB')}\n"
            f"推理：{stats['total']} 次   平均延迟：{stats['mean_latency_ms']:.1f} ms   "
            f"告警：{stats['alert_count']} 次\n最近结果：{last_result}"
        )
        self._update_controls()

    def _open_annotation_dialog(self):
        from ui.annotation_dialog import AnnotationDialog

        dialog = AnnotationDialog(self.main_window, parent=self)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
