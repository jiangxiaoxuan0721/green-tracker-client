"""云端下载二级页面：选择算法与精度，执行下载并展示进度详情。"""

import threading
from collections import deque
from math import ceil
from time import monotonic

from PyQt6.QtCore import QThread, QTimer, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QListView, QPlainTextEdit,
    QProgressBar, QPushButton, QStyledItemDelegate, QToolButton, QVBoxLayout,
    QWidget,
)

from inference.downloader import DownloadProgress, download_package
from inference.manifest import (
    deployed_model, fetch_edge_algorithms, fetch_manifest, select_model,
)
from storage import paths
from ui.theme import (
    CARD_PADDING,
    PAGE_MARGINS,
    PAGE_SPACING,
    card_button_style,
    card_meta_style,
    card_style,
    card_title_style,
    page_title_style,
    tokens,
    ComboBox,
)
from ui.model_panel import ModelOperation, _format_bytes, _format_duration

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


def _model_selector(accessible_name: str) -> ComboBox:
    selector = ComboBox()
    selector.setAccessibleName(accessible_name)
    view = QListView(selector)
    selector.setView(view)
    selector.setItemDelegate(QStyledItemDelegate(view))
    return selector


class CloudDownloadPage(QWidget):
    """云端下载页面：算法目录 → 清单精度 → 下载进度，全部在本页完成。"""

    AUTO_REFRESH = True

    def __init__(self, main_window, return_to: str = "algorithms"):
        super().__init__()
        self.main_window = main_window
        self.return_to = return_to
        self.manifest = {}
        self.rows = []
        self.worker = None
        self.download_queue: list[dict] = []
        self.cancel_event = threading.Event()
        self.download_stage = None
        self.download_variant = ""
        self.download_failed = False
        self._download_samples: deque[tuple[float, int]] = deque()
        self._download_total: int | None = None
        self._auto_refreshed = False
        self.setObjectName("cloudDownloadPage")
        self.setStyleSheet("QWidget#cloudDownloadPage { background: transparent; }")
        self._build_ui()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._refresh_download_rate)

    @property
    def busy(self) -> bool:
        return self.worker is not None

    # ------------------------------------------------------------------
    # UI 构建
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        t = tokens()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(*PAGE_MARGINS)
        layout.setSpacing(PAGE_SPACING)

        title_row = QHBoxLayout()
        back = QPushButton("← 返回算法中心")
        back.setFixedHeight(32)
        back.setStyleSheet(card_button_style("secondary"))
        back.clicked.connect(self._go_back)
        title_row.addWidget(back)
        title = QLabel("云端下载")
        title.setObjectName("pageTitle")
        title.setStyleSheet(page_title_style())
        title_row.addWidget(title, 1)
        layout.addLayout(title_row)

        # 步骤一：选择云端算法
        catalog_card = QFrame()
        catalog_card.setObjectName("cloudCatalogCard")
        catalog_card.setStyleSheet(card_style("cloudCatalogCard", hoverable=False))
        catalog_layout = QVBoxLayout(catalog_card)
        catalog_layout.setContentsMargins(*CARD_PADDING)
        catalog_layout.setSpacing(10)
        step1 = QLabel("第一步：选择云端算法")
        step1.setObjectName("cardTitle")
        step1.setStyleSheet(card_title_style())
        catalog_layout.addWidget(step1)
        self.cloud_algorithms = _model_selector("云端算法")
        self.cloud_algorithms.setPlaceholderText("选择云端算法")
        self.cloud_algorithms.activated.connect(self._select_cloud_algorithm)
        catalog_layout.addWidget(self.cloud_algorithms)
        self.catalog_hint = QLabel("选中算法后自动获取清单，进入精度选择。")
        self.catalog_hint.setObjectName("cardMeta")
        self.catalog_hint.setStyleSheet(card_meta_style())
        catalog_layout.addWidget(self.catalog_hint)
        layout.addWidget(catalog_card)

        # 步骤二：选择精度并下载
        precision_card = QFrame()
        precision_card.setObjectName("cloudPrecisionCard")
        precision_card.setStyleSheet(card_style("cloudPrecisionCard", hoverable=False))
        precision_layout = QVBoxLayout(precision_card)
        precision_layout.setContentsMargins(*CARD_PADDING)
        precision_layout.setSpacing(10)
        step2 = QLabel("第二步：选择精度并下载")
        step2.setObjectName("cardTitle")
        step2.setStyleSheet(card_title_style())
        precision_layout.addWidget(step2)
        self.precision_selector = _model_selector("模型精度")
        self.precision_selector.currentIndexChanged.connect(self._update_variant_label)
        precision_layout.addWidget(self.precision_selector)
        self.variant_label = QLabel("—")
        self.variant_label.setWordWrap(True)
        self.variant_label.setStyleSheet(f"color: {t.text_muted}; font-size: 12px;")
        precision_layout.addWidget(self.variant_label)
        buttons = QHBoxLayout()
        buttons.setSpacing(12)
        self.download_button = QPushButton("下载选中项")
        self.download_button.setFixedHeight(32)
        self.download_button.setStyleSheet(card_button_style("primary"))
        self.download_button.clicked.connect(self.download_selected)
        buttons.addWidget(self.download_button)
        self.cancel_button = QPushButton("取消下载")
        self.cancel_button.setFixedHeight(32)
        self.cancel_button.setEnabled(False)
        self.cancel_button.setStyleSheet(card_button_style("danger"))
        self.cancel_button.clicked.connect(self.cancel_download)
        buttons.addWidget(self.cancel_button)
        buttons.addStretch()
        precision_layout.addLayout(buttons)
        layout.addWidget(precision_card)

        # 下载进度与详情
        self.download_panel = QWidget()
        self.download_panel.setObjectName("cloudProgressCard")
        self.download_panel.setStyleSheet("QWidget#cloudProgressCard { background: transparent; }")
        progress_layout = QVBoxLayout(self.download_panel)
        progress_layout.setContentsMargins(0, 0, 0, 0)
        progress_layout.setSpacing(6)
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
        progress_layout.addLayout(bar_row)
        self.download_bar = QProgressBar()
        self.download_bar.setAccessibleName("模型下载进度")
        self.download_bar.setTextVisible(False)
        self.download_bar.setFixedHeight(8)
        self.download_bar.setStyleSheet(f"""
            QProgressBar {{ background: {t.surface_alt}; border: 1px solid {t.border}; border-radius: 4px; }}
            QProgressBar::chunk {{ background: {t.accent}; border-radius: 3px; }}
        """)
        progress_layout.addWidget(self.download_bar)
        self.download_rate_hint = QLabel()
        self.download_rate_hint.setWordWrap(True)
        self.download_rate_hint.hide()
        progress_layout.addWidget(self.download_rate_hint)
        self.download_details = QPlainTextEdit()
        self.download_details.setAccessibleName("模型下载诊断")
        self.download_details.setReadOnly(True)
        self.download_details.setMaximumHeight(160)
        self.download_details.hide()
        self.download_detail_toggle.toggled.connect(self._toggle_download_details)
        progress_layout.addWidget(self.download_details)
        self.download_panel.hide()
        layout.addWidget(self.download_panel)

        self.message = QLabel()
        self.message.setTextFormat(Qt.TextFormat.PlainText)
        self.message.setWordWrap(True)
        self.message.setStyleSheet(f"color: {t.text_muted}; font-size: 12px;")
        layout.addWidget(self.message)
        layout.addStretch()

    # ------------------------------------------------------------------
    # 页面进出
    # ------------------------------------------------------------------
    def on_enter(self) -> None:
        self.timer.start(1000)
        if self.AUTO_REFRESH and not self._auto_refreshed:
            self._auto_refreshed = True
            if not self.busy:
                self.refresh_catalog()

    def _go_back(self) -> None:
        """返回算法中心：页面与下载线程保留在后台，进度继续。"""
        self.timer.stop()
        self.main_window.show_page(self.return_to)

    def closeEvent(self, event) -> None:
        """应用退出时的兜底：下载仍在进行则先取消并限时等待，避免销毁运行中的线程。"""
        if self.worker is not None and self.worker.isRunning():
            self.cancel_event.set()
            self.worker.wait(5000)
        self.timer.stop()
        super().closeEvent(event)

    # ------------------------------------------------------------------
    # 云端目录与清单
    # ------------------------------------------------------------------
    def refresh_catalog(self) -> None:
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
            self.catalog_hint.setText("请选择云端算法" if items else "云端暂无算法")
            return None

        self._start(fetch_edge_algorithms, "正在获取云端算法…", use_catalog)

    def _select_cloud_algorithm(self, index: int) -> None:
        algorithm_id = self.cloud_algorithms.itemData(index)
        if algorithm_id:
            self.refresh_manifest(algorithm_id)

    def refresh_manifest(self, algorithm_id: str | None = None) -> None:
        algorithm_id = (algorithm_id or self.cloud_algorithms.currentData() or "").strip()
        if not algorithm_id:
            self.message.setText("请先选择云端算法")
            return

        def use_manifest(manifest):
            if not manifest:
                return "平台清单版本不受支持"
            self.manifest = manifest
            self._fill_precision_rows()
            name = manifest.get("name")
            if name:
                self.catalog_hint.setText(f"已选择：{name}（{manifest['algorithm_id']}）")
            return "清单已刷新"

        self._start(lambda: fetch_manifest(algorithm_id), "正在获取清单…", use_manifest)

    def _fill_precision_rows(self) -> None:
        target = deployed_model(self.manifest)
        deployed_key = (target["arch"], target["precision"]) if target else None
        entries = [select_model(self.manifest, arch, precision)
                   for arch in paths.MODEL_ARCHES for precision in paths.MODEL_PRECISIONS]
        self.rows = [entry for entry in entries if entry]
        distinguish_arch = len({entry["arch"] for entry in self.rows}) > 1
        self.precision_selector.clear()
        for entry in self.rows:
            label = entry["precision"].upper()
            if distinguish_arch:
                label = f"{entry['arch']} / {label}"
            if (entry["arch"], entry["precision"]) == deployed_key:
                label += "（云端默认）"
            self.precision_selector.addItem(label, entry)
        self._update_variant_label()

    def _update_variant_label(self) -> None:
        entry = self.precision_selector.currentData()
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

    # ------------------------------------------------------------------
    # 下载
    # ------------------------------------------------------------------
    def download_selected(self) -> None:
        entry = self.precision_selector.currentData()
        if not entry or not self.download_button.isEnabled():
            return
        self.download_queue.append(entry)
        if len(self.download_queue) == 1:
            self._run_next_download()

    def _run_next_download(self) -> None:
        if not self.download_queue or self.busy:
            return
        entry = self.download_queue[0]
        arch, precision = entry["arch"], entry["precision"]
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
            self.message.setText(completed)
            self._run_next_download()

        self._start(action, "", done, download_variant=f"{arch}/{precision}")

    def cancel_download(self) -> None:
        self.cancel_event.set()
        self.message.setText("下载取消中…")

    def _start(self, action, message, finished, *, download_variant=None) -> None:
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
                result = finished(worker.value)
                if result is not None:
                    self.message.setText(result)
            self._update_controls()
            worker.deleteLater()

        worker.finished.connect(complete)
        worker.start()

    def _update_controls(self) -> None:
        busy = self.busy
        self.cloud_algorithms.setEnabled(not busy)
        self.download_button.setEnabled(not busy and self.precision_selector.currentData() is not None)
        self.cancel_button.setEnabled(busy and bool(self.download_queue))
        self.precision_selector.setEnabled(not busy and self.precision_selector.count() > 0)

    # ------------------------------------------------------------------
    # 进度展示
    # ------------------------------------------------------------------
    def _toggle_download_details(self, expanded: bool) -> None:
        self.download_details.setVisible(expanded)
        self.download_detail_toggle.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)

    def _refresh_download_rate(self) -> None:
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

    def _show_download_progress(self, progress: DownloadProgress) -> None:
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
