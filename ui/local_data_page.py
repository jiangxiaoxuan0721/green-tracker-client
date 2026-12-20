"""本地数据页面：浏览本地会话数据，对单条数值/图片数据编辑并上传。

数值数据通过 data.csv 展示（未上传行可编辑数值与单位）；
图片数据通过缩略图列表 + 详情面板展示，支持补跑/手动标注与单张上传。
所有标注读写经 inference/pipeline.py，上传逻辑在 QThread worker 中执行。
"""
import csv
import io
import json
import os
from datetime import datetime
from pathlib import Path

from PIL import Image
from PyQt6.QtCore import QSize, Qt, QThread, pyqtSignal
from PyQt6.QtGui import QIcon, QPixmap
from PyQt6.QtWidgets import (
    QFrame, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
    QListWidget, QListWidgetItem, QMessageBox, QPushButton, QTableWidget,
    QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from api import upload_file_data, upload_numeric_data
from api.cloud_state import get_cloud_state
from config import api_timeout
from inference import get_engine
from inference.manifest import write_json
from inference.pipeline import (
    annotation_state,
    read_annotation,
    report_image,
    save_algorithm_annotation,
    save_manual_annotation,
)
from storage import paths
from ui.annotation_dialog import _STATE_TEXT
from ui.theme import (
    CARD_PADDING,
    LEGACY_COLORS as COLORS,
    PAGE_MARGINS,
    PAGE_SPACING,
    badge_style,
    card_button_style,
    card_meta_style,
    card_style,
    card_title_style,
    page_title_style,
    ComboBox,
)

_CSV_FIELDNAMES = ["timestamp", "sensor_id", "data_type", "value", "unit", "is_uploaded"]
_CSV_HEADER = ",".join(_CSV_FIELDNAMES)
_IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png")
_THUMBNAIL_SIZE = 96
_PREVIEW_SIZE = 480
_ANNOTATION_STATE_TONE = {
    "missing": "warning", "local": "success", "pending": "accent",
}


def _read_csv_rows(csv_file: str) -> list[dict]:
    """安全读取 CSV 行，自动修复缺失表头（同批量上传页的解析规则）。"""
    if not os.path.exists(csv_file):
        return []
    try:
        with open(csv_file, "r", encoding="utf-8") as stream:
            first_line = stream.readline().strip()
            if not first_line:
                return []
            has_header = (first_line.replace(" ", "")
                          == _CSV_HEADER.replace(" ", ""))
            if not has_header and not first_line.startswith("20"):
                has_header = True  # 第一行看起来像表头（非时间戳开头）
            stream.seek(0)
            reader = csv.DictReader(
                stream, fieldnames=_CSV_FIELDNAMES if not has_header else None)
            rows = []
            for row in reader:
                if (not has_header and row.get("timestamp") == _CSV_FIELDNAMES[0]) \
                        or row.get("sensor_id") == "sensor_id":
                    continue
                rows.append(row)
            return rows
    except Exception as exc:
        print(f"读取CSV失败: {exc}")
        return []


def _image_subtype(image: str) -> str:
    """按文件名猜测图片子类型（同批量上传页阶段2）。"""
    lower = image.lower()
    if "nir" in lower:
        return "nir"
    if "thermal" in lower:
        return "thermal"
    if "multi" in lower:
        return "multispectral"
    return "rgb"


def _thumbnail_pixmap(image_path: str, size: int = _THUMBNAIL_SIZE) -> QPixmap:
    """用 PIL 生成缩略图并转为 QPixmap（不引入新依赖）。"""
    pixmap = QPixmap()
    try:
        with Image.open(image_path) as img:
            thumb = img.convert("RGB")
            thumb.thumbnail((size, size))
            buffer = io.BytesIO()
            thumb.save(buffer, format="PNG")
            pixmap.loadFromData(buffer.getvalue(), "PNG")
    except Exception as exc:
        print(f"生成缩略图失败 {image_path}: {exc}")
    return pixmap


class _NumericUploadWorker(QThread):
    """逐行上传数值数据，完成后发 completed(list[dict])。"""
    completed = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, session_id: str, rows: list[dict], parent=None):
        super().__init__(parent)
        self.session_id = session_id
        self.rows = rows

    def run(self):
        results = []
        try:
            for row in self.rows:
                item = dict(row)
                try:
                    upload_numeric_data(
                        session_id=self.session_id,
                        data_subtype=item.get("sensor_id", ""),
                        data_value=item.get("value", ""),
                    )
                    item["ok"] = True
                except Exception as exc:
                    item["ok"] = False
                    item["error"] = str(exc)
                results.append(item)
            self.completed.emit(results)
        except Exception as exc:  # pragma: no cover - 防御性
            self.failed.emit(str(exc))


class _ImageUploadWorker(QThread):
    """上传单张图片并上报推理结果，完成后发 completed(dict)。"""
    completed = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, session_id: str, image: str, image_path: str, parent=None):
        super().__init__(parent)
        self.session_id = session_id
        self.image = image
        self.image_path = image_path

    def run(self):
        info = {"image": self.image, "ok": False}
        try:
            result = upload_file_data(
                file_path=self.image_path,
                session_id=self.session_id,
                data_subtype=_image_subtype(self.image),
                description=self.image,
                timeout=api_timeout(),
            )
            if isinstance(result, dict) and result.get("code", 200) != 200:
                raise RuntimeError(result.get("message") or "图片上传失败")
            data = result.get("data", result) if isinstance(result, dict) else {}
            raw_data_id = data.get("data_id") if isinstance(data, dict) else None
            reported = report_image(self.session_id, self.image, raw_data_id)
            info.update(ok=True, raw_data_id=raw_data_id,
                        reported=reported is not False)
            self.completed.emit(info)
        except Exception as exc:
            info["error"] = str(exc)
            info["ok"] = False
            self.completed.emit(info)


class LocalDataPage(QWidget):
    """本地数据页面：会话选择 + 数值/图片双视图，单条编辑与上传。"""

    def __init__(self, main_window):
        super().__init__()
        self.main_window = main_window
        self._worker = None  # type: ignore
        self._busy = False
        self._rows: list[dict] = []
        self._image_status: dict = {}
        self._build_ui()
        self.refresh_sessions()

    # ------------------------------------------------------------------
    # UI 构建
    # ------------------------------------------------------------------
    def _build_ui(self):
        self.setObjectName("localDataPage")
        self.setStyleSheet("QWidget#localDataPage { background: transparent; }")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(*PAGE_MARGINS)
        layout.setSpacing(PAGE_SPACING)

        title = QLabel("本地数据")
        title.setObjectName("pageTitle")
        title.setStyleSheet(page_title_style())
        layout.addWidget(title)

        selector_row = QHBoxLayout()
        selector_label = QLabel("会话:")
        selector_label.setObjectName("cardMeta")
        selector_label.setStyleSheet(card_meta_style())
        selector_row.addWidget(selector_label)
        self.session_selector = ComboBox()
        self.session_selector.setFixedHeight(34)
        self.session_selector.currentIndexChanged.connect(self._on_session_changed)
        selector_row.addWidget(self.session_selector, 1)
        layout.addLayout(selector_row)

        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_numeric_tab(), "数值数据")
        self.images_tab = self._build_images_tab()
        self.tabs.addTab(self.images_tab, "图片数据")
        layout.addWidget(self.tabs, 1)

        self.status_label = QLabel("")
        self.status_label.setObjectName("cardMeta")
        self.status_label.setStyleSheet(card_meta_style())
        layout.addWidget(self.status_label)

    def _build_numeric_tab(self) -> QWidget:
        card = QFrame()
        card.setObjectName("localNumericCard")
        card.setStyleSheet(card_style("localNumericCard", hoverable=False))
        layout = QVBoxLayout(card)
        layout.setContentsMargins(*CARD_PADDING)
        layout.setSpacing(8)

        self.numeric_table = QTableWidget(0, 5)
        self.numeric_table.setHorizontalHeaderLabels(
            ["时间", "传感器", "数值", "单位", "状态"])
        self.numeric_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch)  # type: ignore
        self.numeric_table.setEditTriggers(QTableWidget.EditTrigger.DoubleClicked)
        self.numeric_table.setStyleSheet(f"""
            QTableWidget {{
                background-color: {COLORS['card']};
                border: 1px solid {COLORS['border']};
                border-radius: 7px;
                font-size: 12px;
            }}
            QHeaderView::section {{
                background-color: {COLORS['surface_alt']};
                color: {COLORS['text_primary']};
                padding: 6px;
                border: none;
                font-weight: 600;
            }}
        """)
        layout.addWidget(self.numeric_table, 1)

        buttons = QHBoxLayout()
        self.btn_upload_selected = QPushButton("上传选中")
        self.btn_upload_selected.setFixedHeight(32)
        self.btn_upload_selected.setStyleSheet(card_button_style("secondary"))
        self.btn_upload_selected.clicked.connect(self.upload_selected_numeric)
        buttons.addWidget(self.btn_upload_selected)

        self.btn_upload_all = QPushButton("上传全部")
        self.btn_upload_all.setFixedHeight(32)
        self.btn_upload_all.setStyleSheet(card_button_style("primary"))
        self.btn_upload_all.clicked.connect(self.upload_all_numeric)
        buttons.addWidget(self.btn_upload_all)
        buttons.addStretch()
        layout.addLayout(buttons)
        return card

    def _build_images_tab(self) -> QWidget:
        card = QFrame()
        card.setObjectName("localImageCard")
        card.setStyleSheet(card_style("localImageCard", hoverable=False))
        layout = QVBoxLayout(card)
        layout.setContentsMargins(*CARD_PADDING)
        layout.setSpacing(8)

        body = QHBoxLayout()
        body.setSpacing(16)

        # 左侧：缩略图选择网格（固定网格、禁止拖动，文件名只放 tooltip）
        self.image_list = QListWidget()
        self.image_list.setViewMode(QListWidget.ViewMode.IconMode)
        self.image_list.setMovement(QListWidget.Movement.Static)
        self.image_list.setIconSize(QSize(_THUMBNAIL_SIZE, _THUMBNAIL_SIZE))
        self.image_list.setGridSize(
            QSize(_THUMBNAIL_SIZE + 16, _THUMBNAIL_SIZE + 16))
        self.image_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.image_list.setSelectionMode(
            QListWidget.SelectionMode.SingleSelection)
        self.image_list.setFixedWidth(_THUMBNAIL_SIZE + 44)
        self.image_list.setStyleSheet(f"""
            QListWidget {{
                background: transparent; border: none; outline: 0; padding: 0 2px;
            }}
            QListWidget::item {{ border: 2px solid transparent; border-radius: 8px; }}
            QListWidget::item:hover {{ border-color: {COLORS['border']}; }}
            QListWidget::item:selected {{
                border-color: {COLORS['accent']}; background: {COLORS['surface_alt']};
            }}
        """)
        self.image_list.currentRowChanged.connect(self._update_detail)
        body.addWidget(self.image_list)

        # 右侧：大图预览 + 结构化信息
        detail = QVBoxLayout()
        detail.setSpacing(10)

        self.detail_name = QLabel("未选择图片")
        self.detail_name.setObjectName("cardTitle")
        self.detail_name.setStyleSheet(card_title_style())
        self.detail_name.setWordWrap(True)
        detail.addWidget(self.detail_name)

        badges = QHBoxLayout()
        badges.setSpacing(8)
        self.badge_upload = QLabel("未上传")
        self.badge_upload.setStyleSheet(badge_style("muted"))
        badges.addWidget(self.badge_upload)
        self.badge_annotation = QLabel("未标注")
        self.badge_annotation.setStyleSheet(badge_style("muted"))
        badges.addWidget(self.badge_annotation)
        badges.addStretch()
        detail.addLayout(badges)

        self.image_preview = QLabel("—")
        self.image_preview.setObjectName("imagePreview")
        self.image_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.image_preview.setMinimumHeight(240)
        self.image_preview.setStyleSheet(f"""
            QLabel#imagePreview {{
                background: {COLORS['card']}; color: {COLORS['text_secondary']};
                border: 1px solid {COLORS['border']}; border-radius: 10px;
            }}
        """)
        detail.addWidget(self.image_preview, 1)

        self.annotation_caption = QLabel("标注内容")
        self.annotation_caption.setStyleSheet(card_meta_style())
        detail.addWidget(self.annotation_caption)
        self.detail_annotation_content = QLabel("—")
        self.detail_annotation_content.setWordWrap(True)
        self.detail_annotation_content.setStyleSheet(
            f"QLabel {{ font-size: 15px; font-weight: 600; "
            f"color: {COLORS['text_primary']}; background: transparent; border: none; }}")
        detail.addWidget(self.detail_annotation_content)

        detail_buttons = QHBoxLayout()
        self.btn_reannotate = QPushButton("补跑标注")
        self.btn_reannotate.setFixedHeight(30)
        self.btn_reannotate.setStyleSheet(card_button_style("secondary"))
        self.btn_reannotate.clicked.connect(self.reannotate_selected)
        detail_buttons.addWidget(self.btn_reannotate)

        self.btn_manual = QPushButton("手动标注")
        self.btn_manual.setFixedHeight(30)
        self.btn_manual.setStyleSheet(card_button_style("secondary"))
        self.btn_manual.clicked.connect(self.manual_annotate_selected)
        detail_buttons.addWidget(self.btn_manual)

        self.btn_upload_image = QPushButton("上传")
        self.btn_upload_image.setFixedHeight(30)
        self.btn_upload_image.setStyleSheet(card_button_style("primary"))
        self.btn_upload_image.clicked.connect(self.upload_selected_image)
        detail_buttons.addWidget(self.btn_upload_image)
        detail.addLayout(detail_buttons)

        body.addLayout(detail, 1)
        layout.addLayout(body)
        return card

    # ------------------------------------------------------------------
    # 会话
    # ------------------------------------------------------------------
    def _session_rows(self) -> list[dict]:
        root = paths.data_root()
        if not os.path.isdir(root):
            return []
        rows = []
        for name in sorted(os.listdir(root)):
            directory = os.path.join(root, name)
            if not os.path.isdir(directory):
                continue
            has_images = os.path.isdir(paths.images_dir(name))
            has_csv = os.path.isfile(paths.data_csv(name))
            if not (has_images or has_csv):
                continue
            mission_name = name
            try:
                meta = json.loads(Path(paths.meta_json(name)).read_text(encoding="utf-8"))
                mission_name = meta.get("mission_name") or name
            except (OSError, ValueError):
                pass
            rows.append({"id": name, "name": mission_name})
        return rows

    def _current_session(self) -> str:
        return self.session_selector.currentData() or ""

    def _on_session_changed(self, _index: int) -> None:
        self.refresh_data()

    def refresh_sessions(self):
        rows = self._session_rows()
        current = self.session_selector.currentData()
        self.session_selector.blockSignals(True)
        self.session_selector.clear()
        for row in rows:
            self.session_selector.addItem(row["name"], row["id"])
        if current is not None:
            index = self.session_selector.findData(current)
            if index >= 0:
                self.session_selector.setCurrentIndex(index)
        self.session_selector.blockSignals(False)
        self.refresh_data()

    # 类级别别名：进入页面时（MainWindow.on_page_enter）自动刷新。
    on_enter = refresh_sessions

    def refresh_data(self):
        self._refresh_numeric_table()
        self._refresh_images()

    # ------------------------------------------------------------------
    # 数值数据
    # ------------------------------------------------------------------
    def _refresh_numeric_table(self):
        session = self._current_session()
        rows = _read_csv_rows(paths.data_csv(session)) if session else []
        self._rows = rows
        table = self.numeric_table
        table.setRowCount(len(rows))
        has_pending = False
        for index, row in enumerate(rows):
            uploaded = (row.get("is_uploaded") or "False").strip().lower() == "true"
            texts = [
                row.get("timestamp", "") or "",
                row.get("sensor_id", "") or "",
                row.get("value", "") or "",
                row.get("unit", "") or "",
                "已上传" if uploaded else "未上传",
            ]
            for col, text in enumerate(texts):
                item = QTableWidgetItem(text)
                if uploaded or col not in (2, 3):
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                table.setItem(index, col, item)
            if not uploaded:
                has_pending = True
        self.btn_upload_all.setEnabled(has_pending)
        self.btn_upload_selected.setEnabled(has_pending)

    def _selected_pending_rows(self) -> list[dict]:
        """取选中行中的未上传行，并以单元格当前文本为准同步数值/单位。"""
        selected = sorted({index.row()
                           for index in self.numeric_table.selectionModel().selectedRows()})
        pending = []
        for row_index in selected:
            row = dict(self._rows[row_index])
            if (row.get("is_uploaded") or "False").strip().lower() == "true":
                continue
            value_item = self.numeric_table.item(row_index, 2)
            unit_item = self.numeric_table.item(row_index, 3)
            if value_item is not None:
                row["value"] = value_item.text()
            if unit_item is not None:
                row["unit"] = unit_item.text()
            row["_index"] = row_index
            pending.append(row)
        return pending

    def _collect_pending_rows(self, selected_only: bool) -> list[dict]:
        if selected_only:
            pending = self._selected_pending_rows()
            if not pending:
                QMessageBox.information(self, "提示", "请先选中未上传的数据行")
            return pending
        pending = []
        for row_index, row in enumerate(self._rows):
            if (row.get("is_uploaded") or "False").strip().lower() == "true":
                continue
            row = dict(row)
            value_item = self.numeric_table.item(row_index, 2)
            unit_item = self.numeric_table.item(row_index, 3)
            if value_item is not None:
                row["value"] = value_item.text()
            if unit_item is not None:
                row["unit"] = unit_item.text()
            row["_index"] = row_index
            pending.append(row)
        return pending

    def upload_selected_numeric(self):
        self._start_numeric_upload(self._collect_pending_rows(selected_only=True))

    def upload_all_numeric(self):
        self._start_numeric_upload(self._collect_pending_rows(selected_only=False))

    def _start_numeric_upload(self, pending: list[dict]):
        session = self._current_session()
        if not session or not pending:
            return
        if not self._check_permission():
            return
        self._set_busy(True)
        self.status_label.setText(f"正在上传 {len(pending)} 条数值数据…")
        self._worker = _NumericUploadWorker(session, pending, parent=self)
        self._worker.completed.connect(self._on_numeric_finished)
        self._worker.failed.connect(self._on_worker_error)
        self._worker.start()

    def _on_numeric_finished(self, results: list):
        self._worker = None
        session = self._current_session()
        succeeded = failed = 0
        for result in results:
            row_index = result.get("_index")
            if result.get("ok"):
                succeeded += 1
                if isinstance(row_index, int) and 0 <= row_index < len(self._rows):
                    self._rows[row_index]["is_uploaded"] = "True"
                    if result.get("value") is not None:
                        self._rows[row_index]["value"] = result["value"]
                    if result.get("unit") is not None:
                        self._rows[row_index]["unit"] = result["unit"]
            else:
                failed += 1
        if session:
            self._write_csv_rows(paths.data_csv(session), self._rows)
        self._set_busy(False)
        self._refresh_numeric_table()
        if failed:
            first_error = next((r.get("error", "") for r in results if not r.get("ok")), "")
            self.status_label.setText(
                f"数值上传完成：成功 {succeeded}，失败 {failed}（{first_error}）")
        else:
            self.status_label.setText(f"数值上传完成：成功 {succeeded}，失败 {failed}")

    @staticmethod
    def _write_csv_rows(csv_file: str, rows: list[dict]):
        try:
            with open(csv_file, "w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=_CSV_FIELDNAMES,
                                        extrasaction="ignore")
                writer.writeheader()
                writer.writerows(rows)
        except OSError as exc:
            print(f"回写CSV失败: {exc}")

    # ------------------------------------------------------------------
    # 图片数据
    # ------------------------------------------------------------------
    @staticmethod
    def _load_image_status(session_id: str) -> dict:
        try:
            return json.loads(
                Path(paths.images_status_json(session_id)).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _refresh_images(self):
        session = self._current_session()
        self.image_list.clear()
        self._image_status = self._load_image_status(session) if session else {}
        if not session:
            self._clear_detail()
            return
        directory = paths.images_dir(session)
        names = []
        if os.path.isdir(directory):
            names = sorted(name for name in os.listdir(directory)
                           if name.lower().endswith(_IMAGE_EXTENSIONS))
        for name in names:
            item = QListWidgetItem()
            item.setIcon(QIcon(_thumbnail_pixmap(os.path.join(directory, name))))
            item.setData(Qt.ItemDataRole.UserRole, name)
            item.setToolTip(name)
            self.image_list.addItem(item)
        if names:
            self.image_list.setCurrentRow(0)
        else:
            self._clear_detail()

    def _current_image(self) -> str:
        item = self.image_list.currentItem()
        if item is None:
            return ""
        return str(item.data(Qt.ItemDataRole.UserRole) or "")

    def _clear_detail(self):
        self.detail_name.setText("未选择图片")
        self.badge_upload.setText("未上传")
        self.badge_upload.setStyleSheet(badge_style("muted"))
        self.badge_annotation.setText("未标注")
        self.badge_annotation.setStyleSheet(badge_style("muted"))
        self.image_preview.setText("—")
        self.image_preview.setPixmap(QPixmap())
        self.detail_annotation_content.setText("—")
        self.btn_upload_image.setEnabled(False)

    def _update_detail(self, *_args):
        session = self._current_session()
        image = self._current_image()
        if not session or not image:
            self._clear_detail()
            return
        uploaded = bool(self._image_status.get(image, {}).get("uploaded", False))
        self.detail_name.setText(image)
        if uploaded:
            self.badge_upload.setText("已上传")
            self.badge_upload.setStyleSheet(badge_style("success"))
        else:
            self.badge_upload.setText("未上传")
            self.badge_upload.setStyleSheet(badge_style("muted"))
        state = annotation_state(session, image)
        state_text = _STATE_TEXT.get(state, state)
        self.badge_annotation.setText(state_text)
        self.badge_annotation.setStyleSheet(badge_style(
            _ANNOTATION_STATE_TONE.get(state, "muted")))
        image_path = os.path.join(paths.images_dir(session), image)
        self.image_preview.setText("")
        self.image_preview.setPixmap(_thumbnail_pixmap(image_path, _PREVIEW_SIZE))
        saved = read_annotation(session, image) or {}
        result = saved.get("result") or {}
        label = result.get("label_zh") or result.get("label") or "—"
        confidence = result.get("confidence")
        if isinstance(confidence, (int, float)):
            content = f"{label}（置信度 {confidence:.1%}）"
        else:
            content = label
        self.detail_annotation_content.setText(content)
        self.btn_upload_image.setEnabled(not uploaded)

    def reannotate_selected(self):
        session = self._current_session()
        image = self._current_image()
        if not session or not image:
            self.status_label.setText("请先选择图片")
            return
        engine = get_engine()
        if getattr(engine, "active", None) is None:
            QMessageBox.information(
                self, "无法补跑",
                "未加载任何模型，请先在算法页加载模型，或使用手动标注。")
            return
        image_path = os.path.join(paths.images_dir(session), image)
        try:
            saved = save_algorithm_annotation(session, image_path)
        except Exception as exc:
            QMessageBox.warning(self, "补跑失败", str(exc))
            return
        if saved is None:
            QMessageBox.warning(self, "补跑失败", "未加载任何模型，无法补跑标注。")
            return
        self.status_label.setText(f"{image} 已补跑算法标注")
        self._update_detail()

    def manual_annotate_selected(self):
        session = self._current_session()
        image = self._current_image()
        if not session or not image:
            self.status_label.setText("请先选择图片")
            return
        label, ok = QInputDialog.getText(self, "手动标注", f"输入 {image} 的标签：")
        if not ok:
            return
        try:
            save_manual_annotation(session, os.path.join(paths.images_dir(session), image),
                                   label)
        except ValueError as exc:
            QMessageBox.warning(self, "无法标注", str(exc))
            return
        self.status_label.setText(f"{image} 已保存手动标注")
        self._update_detail()

    def upload_selected_image(self):
        session = self._current_session()
        image = self._current_image()
        if not session or not image:
            self.status_label.setText("请先选择图片")
            return
        if self._image_status.get(image, {}).get("uploaded", False):
            return
        if not self._check_permission():
            return
        image_path = os.path.join(paths.images_dir(session), image)
        self._set_busy(True)
        self.status_label.setText(f"正在上传 {image} …")
        self._worker = _ImageUploadWorker(session, image, image_path, parent=self)
        self._worker.completed.connect(self._on_image_finished)
        self._worker.failed.connect(self._on_worker_error)
        self._worker.start()

    def _on_image_finished(self, info: dict):
        self._worker = None
        session = self._current_session()
        image = info.get("image", "")
        if info.get("ok") and session:
            status = self._load_image_status(session)
            status[image] = {
                "uploaded": True,
                "upload_time": datetime.now().isoformat(),
            }
            write_json(paths.images_status_json(session), status)
            if info.get("reported") is False:
                self.status_label.setText(f"{image} 上传成功，但推理结果上报失败")
            else:
                self.status_label.setText(f"{image} 上传成功")
        else:
            self.status_label.setText(f"{image} 上传失败：{info.get('error', '')}")
        self._image_status = self._load_image_status(session) if session else {}
        self._set_busy(False)
        self._update_detail()

    # ------------------------------------------------------------------
    # 公共
    # ------------------------------------------------------------------
    def _check_permission(self) -> bool:
        state = get_cloud_state()
        if not state.can_upload():
            reason = state.revoke_reason or "云端未向本设备开放数据上传能力"
            QMessageBox.warning(self, "无法上传", reason)
            return False
        return True

    def _on_worker_error(self, message: str):
        self._worker = None
        self._set_busy(False)
        self._refresh_numeric_table()
        self._image_status = self._load_image_status(self._current_session()) \
            if self._current_session() else {}
        self._update_detail()
        self.status_label.setText(f"上传失败：{message}")

    def _set_busy(self, busy: bool):
        # busy 只在结果槽执行后清除，保证调用方（含测试轮询）能看到回写完成。
        self._busy = busy
        for button in (self.btn_upload_selected, self.btn_upload_all,
                       self.btn_reannotate, self.btn_manual, self.btn_upload_image):
            button.setEnabled(not busy)
        if busy:
            self.status_label.setText("上传中…")

    @property
    def busy(self) -> bool:
        return self._busy
