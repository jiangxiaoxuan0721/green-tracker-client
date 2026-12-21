"""边缘模型清单、本地算法卡片与推理状态。"""

from PyQt6.QtCore import QThread, QTimer, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

import config
from inference import get_engine
from inference.downloader import installed_models, remove_installed_model
from inference.manifest import fetch_manifest, load_cached_manifest
from inference.metrics import rss_snapshot
from inference.model_ref import format_key
from ui.theme import (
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


def _format_bytes(size: int) -> str:
    for divisor, unit in ((1024 ** 3, "GiB"), (1024 ** 2, "MiB"), (1024, "KiB")):
        if size >= divisor:
            return f"{size / divisor:.1f} {unit}"
    return f"{size} B"


def _format_duration(seconds: float) -> str:
    from math import ceil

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
    """算法中心主页：本地算法卡片 + 清单刷新；下载在二级页面完成。"""

    AUTO_REFRESH = True

    def __init__(self, main_window):
        super().__init__()
        self.engine = get_engine()
        self.main_window = main_window
        self.manifest = load_cached_manifest()
        self.worker = None
        self.local = {}
        self._auto_refreshed = False
        self.cards: dict[tuple[str, str, str], QFrame] = {}
        self.setObjectName("modelPanel")
        self.setStyleSheet("QWidget#modelPanel { background: transparent; }")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(*PAGE_MARGINS)
        layout.setSpacing(PAGE_SPACING)

        # 顶部工具条：标题 + 算法 ID（刷新/云端下载目标） + 刷新 + 云端下载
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
        self.refresh_button = QPushButton("刷新")
        self.refresh_button.setFixedHeight(32)
        self.refresh_button.setToolTip("从云端刷新该算法清单，并同步本地已安装模型状态")
        self.refresh_button.setStyleSheet(card_button_style("secondary"))
        self.refresh_button.clicked.connect(self.refresh_manifest)
        self.algorithm_id.returnPressed.connect(self.refresh_manifest)
        toolbar.addWidget(self.refresh_button)
        self.cloud_button = QPushButton("云端下载")
        self.cloud_button.setFixedHeight(32)
        self.cloud_button.setStyleSheet(card_button_style("primary"))
        self.cloud_button.clicked.connect(self._open_cloud_download)
        toolbar.addWidget(self.cloud_button)
        layout.addLayout(toolbar)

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

        # 底部状态徽章条：空闲（无已加载模型且无推理记录）时整条隐藏
        self.status_strip = QWidget()
        self.status_strip.setObjectName("modelStatusStrip")
        self.status_strip.setStyleSheet("QWidget#modelStatusStrip { background: transparent; }")
        status_row = QHBoxLayout(self.status_strip)
        status_row.setContentsMargins(0, 0, 0, 0)
        status_row.setSpacing(8)
        self.status_chips: list[QLabel] = []
        for _ in range(6):
            chip = QLabel()
            chip.setTextFormat(Qt.TextFormat.PlainText)
            self.status_chips.append(chip)
            status_row.addWidget(chip)
        status_row.addStretch()
        self.status_strip.hide()
        layout.addWidget(self.status_strip)

        self.message = QLabel()
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setWordWrap(True)
        self.message.setStyleSheet(f"color: {t.text_muted}; font-size: 12px;")
        layout.addWidget(self.message)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh_status)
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
        open_cloud.clicked.connect(self._open_cloud_download)
        button_row.addWidget(open_cloud)
        button_row.addStretch()
        empty_layout.addLayout(button_row)
        empty_layout.addStretch()
        self.empty_state.hide()

    def _open_cloud_download(self):
        self.main_window.show_cloud_download_page()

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
            if not self.busy and self.algorithm_id.text().strip() and not self.manifest:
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
        entries = sorted(self.local.items(),
                         key=lambda item: (item[0][0], item[0][1], item[0][2]))
        self.empty_state.setVisible(not entries)
        if not entries:
            cols = responsive_card_columns(self._available_grid_width())
            self._grid_cols = cols
            for col in range(max(grid.columnCount(), cols)):
                grid.setColumnStretch(col, 1 if col < cols else 0)
            grid.addWidget(self.empty_state, 0, 0, 1, cols)
            return
        for key, entry in entries:
            card = self._create_model_card(key, entry, key in loaded, t,
                                           entry.get("algorithm_name"))
            self.cards[key] = card
        self._grid_cols = reflow_card_grid(
            grid, list(self.cards.values()), self._available_grid_width()
        )

    def _create_model_card(self, key, entry, is_loaded, t, algorithm_name=None):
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
        title_text = (f"{algorithm_name} · {key[1]}/{key[2].upper()}"
                      if algorithm_name else f"{key[1]} / {key[2].upper()}")
        title = ElidedLabel(title_text)
        title.setObjectName("cardTitle")
        title.setStyleSheet(card_title_style())
        title_row.addWidget(title, 1)
        badge = QLabel("已加载" if is_loaded else "已安装")
        badge.setObjectName("cardBadge")
        badge.setStyleSheet(badge_style("success" if is_loaded else "muted"))
        title_row.addWidget(badge)
        layout.addLayout(title_row)

        meta = ["算法ID " + entry.get("algorithm_id", key[0])]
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
        meta_label.setToolTip(format_key(key))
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
        annotate = QPushButton("用此算法标注")
        annotate.setToolTip(f"使用 {format_key(key)} 对本地图片进行批量标注")
        annotate.setStyleSheet(card_button_style("secondary"))
        annotate.clicked.connect(lambda _checked=False, k=key: self._annotate_with_model(k))
        for button in (load, unload, delete, annotate):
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

    def delete_selected(self, key: tuple[str, str, str]):
        if key in {tuple(item["key"]) for item in self.engine.loaded_models()}:
            raise RuntimeError("请先卸载模型再删除")
        answer = QMessageBox.question(
            self, "确认删除", f"删除本地模型 {key[1]}/{key[2]}？此操作不可恢复。",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        remove_installed_model(key)
        self._populate()

    def showEvent(self, event):
        super().showEvent(event)
        self._populate()
        self.timer.start(1000)

    def hideEvent(self, event):
        self.timer.stop()
        super().hideEvent(event)

    @staticmethod
    def _key(entry):
        return entry["algorithm_id"], entry["arch"], entry["precision"]

    def _populate(self):
        # 卡片列表 = 本地全部已安装模型（跨算法）；刷新只更新清单与 verified 标记
        self.local = {self._key(entry): entry for entry in installed_models()}
        self._refresh_cards()
        self.refresh_status()

    def _update_controls(self):
        self.algorithm_id.setEnabled(not self.busy)
        self.refresh_button.setEnabled(not self.busy)

    def _start(self, action, message, finished):
        if self.busy:
            return
        worker = ModelOperation(action, self)
        self.worker = worker
        self.message.setText(message)
        self._update_controls()

        def complete():
            self.worker = None
            if worker.error is not None:
                self.message.setText(worker.error)
            else:
                result = finished(worker.value)
                if result is not None:
                    self.message.setText(result)
            self._populate()
            worker.deleteLater()

        worker.finished.connect(complete)
        worker.start()

    def refresh_manifest(self):
        algorithm_id = self.algorithm_id.text().strip()
        if not algorithm_id:
            self.message.setText("请输入算法 ID")
            return

        def use_manifest(manifest):
            if not manifest:
                return "平台清单版本不受支持"
            self.manifest = manifest
            return self._manifest_message("清单已刷新")

        self._start(lambda: fetch_manifest(algorithm_id), "正在刷新清单…", use_manifest)

    def _manifest_message(self, default):
        if "deployed_model" in self.manifest and self.manifest["deployed_model"] is None:
            return "云端未部署任何边缘版本"
        return default

    def refresh_status(self):
        load = self.engine.load_info
        stats = self.engine.stats()
        current, _ = rss_snapshot()
        last = stats["last"]
        last_result = (
            f"最近结果 {last['image']} · {last['label']} · {last['confidence']:.1%}"
            if last else "最近结果 —"
        )
        visible = load is not None or stats["total"] > 0
        self.status_strip.setVisible(visible)
        if not visible:
            return
        chips = [
            (f"当前模型 {load['arch']}/{load['precision'].upper()}（{load['backend']}）"
             if load else "当前模型 未加载", "success" if load else "muted"),
            (f"推理 {stats['total']} 次", "muted"),
            (f"平均延迟 {stats['mean_latency_ms']:.1f} ms", "muted"),
            (f"告警 {stats['alert_count']} 次", "danger" if stats["alert_count"] else "muted"),
            (last_result, "muted"),
            (f"内存 {current:.0f} MiB", "muted"),
        ]
        for chip, (text, tone) in zip(self.status_chips, chips):
            chip.setText(text)
            chip.setStyleSheet(badge_style(tone))

    def _annotate_with_model(self, key):
        """用此算法标注：未加载时先加载，再打开批量标注对话框并预选该模型。"""
        loaded_keys = {tuple(item["key"]) for item in self.engine.loaded_models()}
        if key not in loaded_keys:
            try:
                self.engine.load_model(key)
            except Exception as exc:
                self.message.setText(f"加载模型失败: {exc}")
                return
            self._refresh_cards()
        from ui.annotation_dialog import AnnotationDialog

        dialog = AnnotationDialog(self.main_window, parent=self, initial_model_key=key)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()
