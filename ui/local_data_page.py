"""本地数据页面：浏览本地会话数据，支持手动添加/导入上传、状态筛选与数据管理清理。

数值数据通过 data.csv 展示（未上传行可编辑数值与单位）；
图片数据通过缩略图列表 + 详情面板展示，支持补跑/手动标注与单张上传。
所有标注读写经 inference/pipeline.py，上传逻辑在 QThread worker 中执行。
"""
import csv
import io
import json
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional

from PIL import Image
from PyQt6.QtCore import QSize, Qt, QThread, pyqtSignal
from PyQt6.QtGui import QIcon, QPixmap
from PyQt6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QPushButton, QStackedWidget, QTableWidget,
    QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from api import upload_file_data, upload_numeric_data
from api.cloud_state import get_cloud_state
from config import api_timeout
from device.models.data_types import SUBTYPE_UNIT_MAP, DataSubType
from inference import get_engine
from inference.manifest import write_json
from inference.pipeline import (
    annotation_state,
    read_annotation,
    report_image,
    save_algorithm_annotation,
    save_manual_annotation,
)
from storage import CleanupResult, cleanup_uploaded_data, inspect_storage, paths
from ui.annotation_dialog import _STATE_TEXT
from ui.theme import (
    CARD_PADDING,
    ComboBox,
    LEGACY_COLORS as COLORS,
    PAGE_MARGINS,
    PAGE_SPACING,
    badge_style,
    card_button_style,
    card_meta_style,
    card_style,
    card_title_style,
    page_title_style,
    tokens,
)

_CSV_FIELDNAMES = ["timestamp", "sensor_id", "data_type", "value", "unit", "is_uploaded"]
_CSV_HEADER = ",".join(_CSV_FIELDNAMES)
_IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png")
_THUMBNAIL_SIZE = 96
_PREVIEW_SIZE = 480
_SOIL_SUBTYPES = {"moisture", "ph", "ec", "temperature_soil"}
_PRESET_LABELS = {
    DataSubType.TEMPERATURE: ("温度 (temperature)", "environmental", "环境数据 (environmental)"),
    DataSubType.HUMIDITY: ("湿度 (humidity)", "environmental", "环境数据 (environmental)"),
    DataSubType.CO2: ("二氧化碳 (co2)", "environmental", "环境数据 (environmental)"),
    DataSubType.LIGHT: ("光照 (light)", "environmental", "环境数据 (environmental)"),
    DataSubType.PRESSURE: ("气压 (pressure)", "environmental", "环境数据 (environmental)"),
    DataSubType.MOISTURE: ("土壤湿度 (moisture)", "soil", "土壤数据 (soil)"),
    DataSubType.PH: ("土壤 pH (ph)", "soil", "土壤数据 (soil)"),
    DataSubType.EC: ("电导率 (ec)", "soil", "土壤数据 (soil)"),
    DataSubType.TEMPERATURE_SOIL: ("土壤温度 (temperature_soil)", "soil", "土壤数据 (soil)"),
}
_NUMERIC_PRESETS: dict[str, tuple[str, str, str, str]] = {
    subtype.value: (
        _PRESET_LABELS[subtype][0],
        _PRESET_LABELS[subtype][1],
        _PRESET_LABELS[subtype][2],
        SUBTYPE_UNIT_MAP[subtype].value,
    )
    for subtype in SUBTYPE_UNIT_MAP
}


def _resolve_display_unit(sensor_id: str, raw_unit: str | None) -> str:
    """历史 CSV 中 unit 为空或 '-' 时按预设子类型补全显示单位。"""
    cleaned = (raw_unit or "").strip()
    if cleaned and cleaned != "-":
        return cleaned
    preset = _NUMERIC_PRESETS.get((sensor_id or "").strip().lower())
    if preset is not None:
        return preset[3]
    return cleaned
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


def _format_bytes(size: int) -> str:
    if size <= 0:
        return "0 B"
    for divisor, unit in ((1024 ** 3, "GiB"), (1024 ** 2, "MiB"), (1024, "KiB")):
        if size >= divisor:
            return f"{size / divisor:.1f} {unit}"
    return f"{size} B"


def _open_local_directory(path: str) -> tuple[bool, str]:
    """跨平台打开本地目录（兼容 Windows / macOS / WSL / 原生 Linux），避免 WSLg 无 launcher 报错。"""
    target = paths.ensure_dir(path)
    try:
        if sys.platform == "win32":
            os.startfile(target)  # type: ignore[attr-defined]
            return True, f"已打开目录：{target}"

        if sys.platform == "darwin":
            subprocess.Popen(
                ["open", target],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True, f"已打开目录：{target}"

        # WSL 环境优先转为 Windows 路径并用 explorer.exe 打开
        if os.getenv("WSL_DISTRO_NAME") or os.getenv("WSL_INTEROP"):
            wslpath = shutil.which("wslpath")
            explorer = shutil.which("explorer.exe")
            if wslpath and explorer:
                res = subprocess.run(
                    [wslpath, "-w", target],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                win_path = (res.stdout or "").strip()
                if res.returncode == 0 and win_path:
                    subprocess.Popen(
                        [explorer, win_path],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    return True, f"已在资源管理器中打开：{win_path}"

        # 原生 Linux 桌面
        has_display = bool(os.getenv("DISPLAY") or os.getenv("WAYLAND_DISPLAY"))
        if has_display:
            xdg = shutil.which("xdg-open")
            if xdg:
                subprocess.Popen(
                    [xdg, target],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return True, f"已打开目录：{target}"
    except Exception:
        pass

    app = QApplication.instance()
    if app is not None and app.clipboard() is not None:
        app.clipboard().setText(target)
    return False, f"未检测到系统文件管理器，已复制目录路径到剪贴板：{target}"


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

    def __init__(
        self,
        session_id: str,
        image: str,
        image_path: str,
        *,
        data_subtype: str = "auto",
        parent=None,
    ):
        super().__init__(parent)
        self.session_id = session_id
        self.image = image
        self.image_path = image_path
        self.data_subtype = data_subtype

    def run(self):
        info = {"image": self.image, "ok": False}
        subtype = (
            _image_subtype(self.image)
            if not self.data_subtype or self.data_subtype == "auto"
            else self.data_subtype
        )
        try:
            result = upload_file_data(
                file_path=self.image_path,
                session_id=self.session_id,
                data_subtype=subtype,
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


class _BatchImagesUploadWorker(QThread):
    """逐张上传导入的多张图片并上报推理结果，完成后发 completed(list[dict])。"""
    completed = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(
        self,
        session_id: str,
        items: list[tuple[str, str]],
        *,
        data_subtype: str = "auto",
        parent=None,
    ):
        super().__init__(parent)
        self.session_id = session_id
        self.items = items
        self.data_subtype = data_subtype

    def run(self):
        results = []
        try:
            for image, image_path in self.items:
                info = {"image": image, "ok": False}
                subtype = (
                    _image_subtype(image)
                    if not self.data_subtype or self.data_subtype == "auto"
                    else self.data_subtype
                )
                try:
                    result = upload_file_data(
                        file_path=image_path,
                        session_id=self.session_id,
                        data_subtype=subtype,
                        description=image,
                        timeout=api_timeout(),
                    )
                    if isinstance(result, dict) and result.get("code", 200) != 200:
                        raise RuntimeError(result.get("message") or "图片上传失败")
                    data = result.get("data", result) if isinstance(result, dict) else {}
                    raw_data_id = data.get("data_id") if isinstance(data, dict) else None
                    reported = report_image(self.session_id, image, raw_data_id)
                    info.update(ok=True, raw_data_id=raw_data_id,
                                reported=reported is not False)
                except Exception as exc:
                    info["error"] = str(exc)
                    info["ok"] = False
                results.append(info)
            self.completed.emit(results)
        except Exception as exc:  # pragma: no cover - 防御性
            self.failed.emit(str(exc))


class _AddNumericDialog(QDialog):
    """手动添加数值数据对话框。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.upload_now = False
        self.setWindowTitle("添加数值数据")
        self.setMinimumWidth(420)
        self._build_ui()

    def _build_ui(self):
        t = tokens()
        self.setObjectName("addNumericDialog")
        self.setStyleSheet(f"QDialog#addNumericDialog {{ background: {t.bg}; color: {t.text}; }}")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 20, 20, 20)
        outer.setSpacing(14)

        card = QFrame()
        card.setObjectName("addNumericCard")
        card.setStyleSheet(card_style("addNumericCard", hoverable=False))
        grid = QGridLayout(card)
        grid.setContentsMargins(*CARD_PADDING)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(10)
        grid.setColumnStretch(1, 1)

        readonly_style = (
            f"QLineEdit {{ background: {t.surface_alt}; color: {t.text_muted}; "
            f"border: 1px solid {t.border}; border-radius: 7px; padding: 6px 10px; }}"
        )

        lbl_sensor = QLabel("传感器/子类型:")
        lbl_sensor.setStyleSheet(card_meta_style())
        self.sensor_combo = ComboBox()
        self.sensor_combo.setEditable(False)
        self.sensor_combo.setFixedHeight(34)
        for subtype_key, (display_label, _dtype, _dtype_label, _unit) in _NUMERIC_PRESETS.items():
            self.sensor_combo.addItem(display_label, subtype_key)
        self.sensor_combo.currentIndexChanged.connect(self._sync_preset_fields)

        lbl_type = QLabel("数据类型:")
        lbl_type.setStyleSheet(card_meta_style())
        self.type_edit = QLineEdit()
        self.type_edit.setReadOnly(True)
        self.type_edit.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.type_edit.setFixedHeight(34)
        self.type_edit.setStyleSheet(readonly_style)

        lbl_value = QLabel("数值:")
        lbl_value.setStyleSheet(card_meta_style())
        self.value_edit = QLineEdit()
        self.value_edit.setPlaceholderText("例如 25.6")
        self.value_edit.setFixedHeight(34)

        lbl_unit = QLabel("单位:")
        lbl_unit.setStyleSheet(card_meta_style())
        self.unit_edit = QLineEdit()
        self.unit_edit.setReadOnly(True)
        self.unit_edit.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.unit_edit.setFixedHeight(34)
        self.unit_edit.setStyleSheet(readonly_style)

        grid.addWidget(lbl_sensor, 0, 0)
        grid.addWidget(self.sensor_combo, 0, 1)
        grid.addWidget(lbl_type, 1, 0)
        grid.addWidget(self.type_edit, 1, 1)
        grid.addWidget(lbl_value, 2, 0)
        grid.addWidget(self.value_edit, 2, 1)
        grid.addWidget(lbl_unit, 3, 0)
        grid.addWidget(self.unit_edit, 3, 1)
        outer.addWidget(card)

        self._sync_preset_fields()

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addStretch()
        btn_cancel = QPushButton("取消")
        btn_cancel.setFixedHeight(32)
        btn_cancel.setStyleSheet(card_button_style("secondary"))
        btn_cancel.clicked.connect(self.reject)
        buttons.addWidget(btn_cancel)

        self.btn_save_local = QPushButton("仅保存本地")
        self.btn_save_local.setFixedHeight(32)
        self.btn_save_local.setStyleSheet(card_button_style("secondary"))
        self.btn_save_local.clicked.connect(lambda: self._submit(upload_now=False))
        buttons.addWidget(self.btn_save_local)

        self.btn_save_upload = QPushButton("保存并立即上传")
        self.btn_save_upload.setFixedHeight(32)
        self.btn_save_upload.setStyleSheet(card_button_style("primary"))
        self.btn_save_upload.clicked.connect(lambda: self._submit(upload_now=True))
        buttons.addWidget(self.btn_save_upload)
        outer.addLayout(buttons)

    def _sync_preset_fields(self, *_args) -> None:
        key = str(self.sensor_combo.currentData() or "").strip().lower()
        preset = _NUMERIC_PRESETS.get(key)
        if preset is None:
            self.type_edit.setText("")
            self.unit_edit.setText("")
            return
        _display_label, _dtype, dtype_label, unit = preset
        self.type_edit.setText(dtype_label)
        self.unit_edit.setText(unit)

    def _submit(self, *, upload_now: bool) -> None:
        key = str(self.sensor_combo.currentData() or "").strip().lower()
        value = self.value_edit.text().strip()
        if key not in _NUMERIC_PRESETS:
            QMessageBox.warning(self, "输入无效", "请从下拉菜单中选择预设传感器/子类型")
            return
        if not value:
            QMessageBox.warning(self, "输入无效", "请填写数值")
            return
        try:
            float(value)
        except ValueError:
            QMessageBox.warning(self, "输入无效", "数值必须是有效的数字")
            return
        self.upload_now = upload_now
        self.accept()

    def values(self) -> tuple[str, str, str, bool]:
        key = str(self.sensor_combo.currentData() or "").strip().lower()
        preset = _NUMERIC_PRESETS.get(key)
        bound_unit = preset[3] if preset is not None else ""
        return (
            key,
            self.value_edit.text().strip(),
            bound_unit,
            self.upload_now,
        )


class _AddImageDialog(QDialog):
    """手动选择本地图片导入/上传对话框。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.upload_now = False
        self.selected_files: list[str] = []
        self.setWindowTitle("选择图片导入 / 上传")
        self.setMinimumWidth(480)
        self._build_ui()

    def _build_ui(self):
        t = tokens()
        self.setObjectName("addImageDialog")
        self.setStyleSheet(f"QDialog#addImageDialog {{ background: {t.bg}; color: {t.text}; }}")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(20, 20, 20, 20)
        outer.setSpacing(14)

        card = QFrame()
        card.setObjectName("addImageCard")
        card.setStyleSheet(card_style("addImageCard", hoverable=False))
        layout = QVBoxLayout(card)
        layout.setContentsMargins(*CARD_PADDING)
        layout.setSpacing(10)

        pick_row = QHBoxLayout()
        pick_row.setSpacing(8)
        self.btn_pick = QPushButton("选择图片文件…")
        self.btn_pick.setFixedHeight(32)
        self.btn_pick.setStyleSheet(card_button_style("secondary"))
        self.btn_pick.clicked.connect(self._pick_files)
        pick_row.addWidget(self.btn_pick)
        self.pick_count_label = QLabel("未选择图片")
        self.pick_count_label.setStyleSheet(card_meta_style())
        pick_row.addWidget(self.pick_count_label, 1)
        layout.addLayout(pick_row)

        self.file_list = QListWidget()
        self.file_list.setMinimumHeight(110)
        layout.addWidget(self.file_list)

        subtype_row = QHBoxLayout()
        subtype_row.setSpacing(8)
        subtype_lbl = QLabel("图片子类型:")
        subtype_lbl.setStyleSheet(card_meta_style())
        subtype_row.addWidget(subtype_lbl)
        self.subtype_combo = ComboBox()
        self.subtype_combo.setFixedHeight(32)
        for text, code in (
            ("自动识别（按文件名）", "auto"),
            ("rgb", "rgb"),
            ("nir", "nir"),
            ("red_edge", "red_edge"),
            ("thermal", "thermal"),
            ("multispectral", "multispectral"),
        ):
            self.subtype_combo.addItem(text, code)
        subtype_row.addWidget(self.subtype_combo, 1)
        layout.addLayout(subtype_row)

        outer.addWidget(card)

        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addStretch()
        btn_cancel = QPushButton("取消")
        btn_cancel.setFixedHeight(32)
        btn_cancel.setStyleSheet(card_button_style("secondary"))
        btn_cancel.clicked.connect(self.reject)
        buttons.addWidget(btn_cancel)

        self.btn_import_local = QPushButton("仅导入本地")
        self.btn_import_local.setFixedHeight(32)
        self.btn_import_local.setStyleSheet(card_button_style("secondary"))
        self.btn_import_local.clicked.connect(lambda: self._submit(upload_now=False))
        buttons.addWidget(self.btn_import_local)

        self.btn_import_upload = QPushButton("导入并立即上传")
        self.btn_import_upload.setFixedHeight(32)
        self.btn_import_upload.setStyleSheet(card_button_style("primary"))
        self.btn_import_upload.clicked.connect(lambda: self._submit(upload_now=True))
        buttons.addWidget(self.btn_import_upload)
        outer.addLayout(buttons)

    def _pick_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "选择图片",
            "",
            "图片文件 (*.jpg *.jpeg *.png)",
        )
        if not files:
            return
        self.selected_files = list(files)
        self.file_list.clear()
        for path in self.selected_files:
            self.file_list.addItem(path)
        self.pick_count_label.setText(f"已选择 {len(self.selected_files)} 张图片")

    def _submit(self, *, upload_now: bool) -> None:
        if not self.selected_files:
            QMessageBox.information(self, "提示", "请先选择至少一张图片文件")
            return
        self.upload_now = upload_now
        self.accept()

    def values(self) -> tuple[list[str], str, bool]:
        return (
            list(self.selected_files),
            str(self.subtype_combo.currentData() or "auto"),
            self.upload_now,
        )


class DataManagementView(QWidget):
    """内嵌式本地数据存储管理与一键清理视图（仅显示有数据的会话）。"""

    def __init__(self, page: "LocalDataPage", parent=None):
        super().__init__(parent or page)
        self.page = page
        self.setObjectName("dataManageView")
        self.setStyleSheet("QWidget#dataManageView { background: transparent; }")
        self._build_ui()

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(*PAGE_MARGINS)
        outer.setSpacing(PAGE_SPACING)

        # 顶部导航栏：返回 + 标题 + 打开数据目录
        top_bar = QHBoxLayout()
        top_bar.setSpacing(10)
        self.btn_back = QPushButton("← 返回")
        self.btn_back.setFixedHeight(32)
        self.btn_back.setStyleSheet(card_button_style("secondary"))
        self.btn_back.clicked.connect(self.page.show_browse_view)
        top_bar.addWidget(self.btn_back)

        page_title = QLabel("数据管理")
        page_title.setObjectName("pageTitle")
        page_title.setStyleSheet(page_title_style())
        top_bar.addWidget(page_title)
        top_bar.addStretch()

        self.btn_open_dir = QPushButton("打开数据目录")
        self.btn_open_dir.setFixedHeight(32)
        self.btn_open_dir.setStyleSheet(card_button_style("secondary"))
        self.btn_open_dir.clicked.connect(self._open_data_dir)
        top_bar.addWidget(self.btn_open_dir)
        outer.addLayout(top_bar)

        card = QFrame()
        card.setObjectName("dataManageCard")
        card.setStyleSheet(card_style("dataManageCard", hoverable=False))
        layout = QVBoxLayout(card)
        layout.setContentsMargins(*CARD_PADDING)
        layout.setSpacing(12)

        header = QHBoxLayout()
        title = QLabel("本地数据存储概览")
        title.setObjectName("cardTitle")
        title.setStyleSheet(card_title_style())
        header.addWidget(title)
        header.addStretch()
        self.summary_badge = QLabel("可释放 0 B")
        self.summary_badge.setObjectName("cardBadge")
        self.summary_badge.setStyleSheet(badge_style("accent"))
        header.addWidget(self.summary_badge)
        layout.addLayout(header)

        self.summary_label = QLabel("")
        self.summary_label.setObjectName("cardMeta")
        self.summary_label.setWordWrap(True)
        self.summary_label.setStyleSheet(card_meta_style())
        layout.addWidget(self.summary_label)

        self.stats_table = QTableWidget(0, 4)
        self.stats_table.setHorizontalHeaderLabels(
            ["会话", "数值（已上传/总计）", "图片（已上传/总计）", "可释放空间"]
        )
        self.stats_table.verticalHeader().setVisible(False)
        hdr = self.stats_table.horizontalHeader()
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)  # type: ignore
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)  # type: ignore
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)  # type: ignore
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)  # type: ignore
        self.stats_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.stats_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.stats_table.setStyleSheet(f"""
            QTableWidget {{
                background-color: {COLORS['card']};
                border: 1px solid {COLORS['border']};
                border-radius: 7px;
                font-size: 12px;
            }}
            QTableWidget::item {{
                padding: 6px 10px;
            }}
            QHeaderView::section {{
                background-color: {COLORS['surface_alt']};
                color: {COLORS['text_primary']};
                padding: 8px 12px;
                border: none;
                font-weight: 600;
            }}
        """)
        layout.addWidget(self.stats_table, 1)

        self.chk_remove_empty = QCheckBox("同时移除清理后的空会话目录")
        self.chk_remove_empty.setChecked(False)
        layout.addWidget(self.chk_remove_empty)

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.setFixedHeight(32)
        self.btn_refresh.setStyleSheet(card_button_style("secondary"))
        self.btn_refresh.clicked.connect(self.refresh)
        actions.addWidget(self.btn_refresh)
        actions.addStretch()

        self.btn_clean_current = QPushButton("清理当前会话已上传")
        self.btn_clean_current.setFixedHeight(32)
        self.btn_clean_current.setStyleSheet(card_button_style("secondary"))
        self.btn_clean_current.clicked.connect(self._clean_current)
        actions.addWidget(self.btn_clean_current)

        self.btn_clean_all = QPushButton("一键清理全部已上传")
        self.btn_clean_all.setFixedHeight(32)
        self.btn_clean_all.setStyleSheet(card_button_style("primary"))
        self.btn_clean_all.clicked.connect(self._clean_all)
        actions.addWidget(self.btn_clean_all)
        layout.addLayout(actions)

        outer.addWidget(card, 1)

        self.status_label = QLabel("")
        self.status_label.setObjectName("cardMeta")
        self.status_label.setStyleSheet(card_meta_style())
        outer.addWidget(self.status_label)

    def refresh(self) -> None:
        all_stats = inspect_storage(include_empty=False)
        self.stats_table.setRowCount(len(all_stats))
        total_up_num = sum(s.uploaded_numeric for s in all_stats)
        total_up_img = sum(s.uploaded_images for s in all_stats)
        total_up_bytes = sum(s.uploaded_bytes for s in all_stats)
        current_sid = self.page._current_session()
        current_has_uploaded = False

        for row, st in enumerate(all_stats):
            self.stats_table.setItem(row, 0, QTableWidgetItem(st.mission_name))
            self.stats_table.setItem(
                row, 1, QTableWidgetItem(f"{st.uploaded_numeric} / {st.total_numeric}")
            )
            self.stats_table.setItem(
                row, 2, QTableWidgetItem(f"{st.uploaded_images} / {st.total_images}")
            )
            self.stats_table.setItem(
                row, 3, QTableWidgetItem(_format_bytes(st.uploaded_bytes))
            )
            if st.session_id == current_sid and (st.uploaded_numeric or st.uploaded_images):
                current_has_uploaded = True

        self.summary_badge.setText(f"可释放 {_format_bytes(total_up_bytes)}")
        if not all_stats:
            self.summary_label.setText("当前没有包含数据的会话目录（空目录已自动隐藏）。")
        else:
            self.summary_label.setText(
                f"共 {len(all_stats)} 个有数据的会话 · 已上传数值 {total_up_num} 条 · "
                f"已上传图片 {total_up_img} 张（清理操作仅删除已上传内容，未上传数据会完整保留）"
            )
        self.btn_clean_all.setEnabled(bool(total_up_num or total_up_img))
        self.btn_clean_current.setEnabled(current_has_uploaded)

    def _clean_current(self) -> None:
        sid = self.page._current_session()
        if not sid:
            return
        res = self.page.cleanup_uploaded_data_ui(
            session_id=sid,
            remove_empty_sessions=self.chk_remove_empty.isChecked(),
            confirm=True,
        )
        if res is not None:
            self.refresh()
            self.status_label.setText(self.page.status_label.text())

    def _clean_all(self) -> None:
        res = self.page.cleanup_uploaded_data_ui(
            session_id=None,
            remove_empty_sessions=self.chk_remove_empty.isChecked(),
            confirm=True,
        )
        if res is not None:
            self.refresh()
            self.status_label.setText(self.page.status_label.text())

    def _open_data_dir(self) -> None:
        ok, msg = _open_local_directory(paths.data_root())
        self.status_label.setText(msg)
        if not ok:
            QMessageBox.information(self, "打开数据目录", msg)


class LocalDataPage(QWidget):
    """本地数据页面：会话选择 + 数值/图片双视图，筛选、手动添加/导入与一键清理。"""

    def __init__(self, main_window):
        super().__init__()
        self.main_window = main_window
        self._worker = None  # type: ignore
        self._busy = False
        self._rows: list[dict] = []
        self._visible_row_indices: list[int] = []
        self._image_status: dict = {}
        self._build_ui()
        self.refresh_sessions()

    # ------------------------------------------------------------------
    # UI 构建
    # ------------------------------------------------------------------
    def _build_ui(self):
        self.setObjectName("localDataPage")
        self.setStyleSheet("QWidget#localDataPage { background: transparent; }")

        root_layout = QVBoxLayout(self)
        root_layout.setContentsMargins(0, 0, 0, 0)
        root_layout.setSpacing(0)

        self.view_stack = QStackedWidget(self)
        self.view_stack.setObjectName("localDataStack")
        self.view_stack.setStyleSheet("QStackedWidget#localDataStack { background: transparent; }")
        root_layout.addWidget(self.view_stack)

        # 视图 0：本地数据浏览
        self.browse_view = QWidget(self)
        self.browse_view.setObjectName("localBrowseView")
        self.browse_view.setStyleSheet("QWidget#localBrowseView { background: transparent; }")
        layout = QVBoxLayout(self.browse_view)
        layout.setContentsMargins(*PAGE_MARGINS)
        layout.setSpacing(PAGE_SPACING)

        # 顶部标题栏 + 右上角数据管理 / 一键清理已上传
        header_row = QHBoxLayout()
        header_row.setSpacing(8)
        title = QLabel("本地数据")
        title.setObjectName("pageTitle")
        title.setStyleSheet(page_title_style())
        header_row.addWidget(title)
        header_row.addStretch()

        self.btn_cleanup_uploaded = QPushButton("一键清理已上传")
        self.btn_cleanup_uploaded.setFixedHeight(32)
        self.btn_cleanup_uploaded.setStyleSheet(card_button_style("secondary"))
        self.btn_cleanup_uploaded.clicked.connect(
            lambda: self.cleanup_uploaded_data_ui(session_id=None, confirm=True)
        )
        header_row.addWidget(self.btn_cleanup_uploaded)

        self.btn_data_manage = QPushButton("数据管理")
        self.btn_data_manage.setFixedHeight(32)
        self.btn_data_manage.setStyleSheet(card_button_style("primary"))
        self.btn_data_manage.clicked.connect(self.open_data_management_dialog)
        header_row.addWidget(self.btn_data_manage)
        layout.addLayout(header_row)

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

        # 标签页右上角：筛选（全部/已上传/未上传）+ 手动添加数据 / 选择图片上传
        corner = QWidget()
        corner.setObjectName("localTabCorner")
        corner.setStyleSheet("QWidget#localTabCorner { background: transparent; border: none; }")
        corner_layout = QHBoxLayout(corner)
        corner_layout.setContentsMargins(0, 0, 0, 4)
        corner_layout.setSpacing(8)

        filter_label = QLabel("显示:")
        filter_label.setObjectName("cardMeta")
        filter_label.setStyleSheet(card_meta_style())
        corner_layout.addWidget(filter_label)

        self.filter_selector = ComboBox()
        self.filter_selector.setFixedHeight(30)
        self.filter_selector.setMinimumWidth(96)
        for text, mode in (("全部", "all"), ("已上传", "uploaded"), ("未上传", "pending")):
            self.filter_selector.addItem(text, mode)
        self.filter_selector.currentIndexChanged.connect(self._on_filter_changed)
        corner_layout.addWidget(self.filter_selector)

        self.btn_add_numeric = QPushButton("添加数据")
        self.btn_add_numeric.setFixedHeight(30)
        self.btn_add_numeric.setStyleSheet(card_button_style("secondary"))
        self.btn_add_numeric.clicked.connect(self.open_add_numeric_dialog)
        corner_layout.addWidget(self.btn_add_numeric)

        self.btn_add_image = QPushButton("选择图片")
        self.btn_add_image.setFixedHeight(30)
        self.btn_add_image.setStyleSheet(card_button_style("primary"))
        self.btn_add_image.clicked.connect(self.open_add_image_dialog)
        corner_layout.addWidget(self.btn_add_image)

        self.tabs.setCornerWidget(corner, Qt.Corner.TopRightCorner)
        layout.addWidget(self.tabs, 1)

        self.status_label = QLabel("")
        self.status_label.setObjectName("cardMeta")
        self.status_label.setStyleSheet(card_meta_style())
        layout.addWidget(self.status_label)

        self.view_stack.addWidget(self.browse_view)

        # 视图 1：内嵌式数据管理
        self.manage_view = DataManagementView(self, self)
        self.view_stack.addWidget(self.manage_view)
        self.view_stack.setCurrentWidget(self.browse_view)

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
    # 会话与筛选
    # ------------------------------------------------------------------
    def _session_rows(self) -> list[dict]:
        """仅返回有实际数据（数值 > 0 或图片 > 0）的会话，隐藏空目录。"""
        return [
            {"id": st.session_id, "name": st.mission_name}
            for st in inspect_storage(include_empty=False)
        ]

    def _current_session(self) -> str:
        return self.session_selector.currentData() or ""

    def _ensure_active_session(self) -> str:
        session = self._current_session()
        if session:
            return session
        session = "manual"
        paths.ensure_dir(paths.session_dir(session))
        meta_path = Path(paths.meta_json(session))
        if not meta_path.exists():
            meta_path.write_text(
                json.dumps({"mission_name": "手动数据"}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        paths.ensure_dir(paths.images_dir(session))
        return session

    def _select_or_refresh_session(self, session: str) -> None:
        self.refresh_sessions()
        idx = self.session_selector.findData(session)
        if idx >= 0 and self.session_selector.currentIndex() != idx:
            self.session_selector.setCurrentIndex(idx)

    def _current_filter(self) -> str:
        selector = getattr(self, "filter_selector", None)
        if selector is None:
            return "all"
        return str(selector.currentData() or "all")

    @staticmethod
    def _matches_filter(uploaded: bool, filter_mode: str) -> bool:
        if filter_mode == "uploaded":
            return uploaded
        if filter_mode == "pending":
            return not uploaded
        return True

    def _on_session_changed(self, _index: int) -> None:
        self.refresh_data()

    def _on_filter_changed(self, _index: int) -> None:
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

    def on_enter(self):
        self.view_stack.setCurrentWidget(self.browse_view)
        self.refresh_sessions()

    def refresh_data(self):
        self._refresh_numeric_table()
        self._refresh_images()

    # ------------------------------------------------------------------
    # 手动添加数值 / 手动导入图片
    # ------------------------------------------------------------------
    def open_add_numeric_dialog(self) -> None:
        dialog = _AddNumericDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        sensor_id, value, unit, upload_now = dialog.values()
        self.add_numeric_record(sensor_id, value, unit, upload_now=upload_now)

    def add_numeric_record(
        self,
        sensor_id: str,
        value: str,
        unit: str = "",
        *,
        data_type: str = "",
        upload_now: bool = False,
    ) -> dict:
        clean_sensor = sensor_id.strip().lower()
        clean_value = str(value).strip()
        if not clean_sensor or not clean_value:
            raise ValueError("传感器名称与数值不能为空")
        preset = _NUMERIC_PRESETS.get(clean_sensor)
        if preset is None:
            raise ValueError(f"不支持的传感器子类型: {sensor_id}")
        _display_label, resolved_type, _dtype_label, resolved_unit = preset
        session = self._ensure_active_session()

        new_row = {
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "sensor_id": clean_sensor,
            "data_type": resolved_type,
            "value": clean_value,
            "unit": resolved_unit,
            "is_uploaded": "False",
        }
        csv_path = paths.data_csv(session)
        rows = _read_csv_rows(csv_path)
        rows.append(new_row)
        self._write_csv_rows(csv_path, rows)

        self.tabs.setCurrentIndex(0)
        self._select_or_refresh_session(session)
        self.status_label.setText(
            f"已添加数值数据：{clean_sensor} = {clean_value} {resolved_unit}".strip()
        )

        if upload_now:
            pending_item = dict(new_row)
            pending_item["_index"] = len(self._rows) - 1
            self._start_numeric_upload([pending_item])
        return new_row

    def open_add_image_dialog(self) -> None:
        dialog = _AddImageDialog(self)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        file_paths, subtype, upload_now = dialog.values()
        self.import_images(file_paths, subtype=subtype, upload_now=upload_now)

    def _unique_image_name(self, directory: str, filename: str) -> str:
        base = os.path.basename(filename)
        stem, ext = os.path.splitext(base)
        if ext.lower() not in _IMAGE_EXTENSIONS:
            ext = ".jpg"
        candidate = f"{stem}{ext}"
        if not os.path.exists(os.path.join(directory, candidate)):
            return candidate
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        candidate = f"{stem}_{stamp}{ext}"
        counter = 1
        while os.path.exists(os.path.join(directory, candidate)):
            candidate = f"{stem}_{stamp}_{counter}{ext}"
            counter += 1
        return candidate

    def import_images(
        self,
        file_paths: list[str],
        *,
        subtype: str = "auto",
        upload_now: bool = False,
    ) -> list[str]:
        session = self._ensure_active_session()
        target_dir = paths.ensure_dir(paths.images_dir(session))
        imported: list[tuple[str, str]] = []
        for raw_path in file_paths:
            src = Path(raw_path)
            if not src.is_file():
                continue
            dest_name = self._unique_image_name(target_dir, src.name)
            dest_path = os.path.join(target_dir, dest_name)
            shutil.copy2(src, dest_path)
            imported.append((dest_name, dest_path))

        if not imported:
            self.status_label.setText("未导入任何有效图片文件")
            return []

        self.tabs.setCurrentWidget(self.images_tab)
        self._select_or_refresh_session(session)
        self._refresh_images(select_name=imported[0][0])
        self.status_label.setText(f"已导入 {len(imported)} 张图片")

        if upload_now and self._check_permission():
            self._set_busy(True)
            self.status_label.setText(f"正在上传 {len(imported)} 张图片…")
            worker = _BatchImagesUploadWorker(
                session, imported, data_subtype=subtype, parent=self
            )
            worker.completed.connect(self._on_batch_images_finished)
            worker.failed.connect(self._on_worker_error)
            self._worker = worker
            worker.start()

        return [name for name, _path in imported]

    # ------------------------------------------------------------------
    # 数据管理与一键清理已上传
    # ------------------------------------------------------------------
    def show_browse_view(self) -> None:
        self.view_stack.setCurrentWidget(self.browse_view)
        self.refresh_sessions()

    def open_data_management_dialog(self) -> None:
        """切换到内嵌式数据管理视图（不再弹出独立窗口）。"""
        self.manage_view.refresh()
        self.view_stack.setCurrentWidget(self.manage_view)

    def cleanup_uploaded_data_ui(
        self,
        *,
        session_id: Optional[str] = None,
        remove_empty_sessions: bool = False,
        confirm: bool = True,
    ) -> Optional[CleanupResult]:
        if self._busy:
            QMessageBox.information(self, "提示", "当前正在上传数据，请等待上传完成后再清理。")
            return None

        stats = inspect_storage(session_id=session_id)
        up_num = sum(s.uploaded_numeric for s in stats)
        up_img = sum(s.uploaded_images for s in stats)
        up_bytes = sum(s.uploaded_bytes for s in stats)
        if up_num == 0 and up_img == 0:
            self.status_label.setText("当前没有可清理的已上传数据")
            if confirm:
                QMessageBox.information(self, "提示", "当前没有可清理的已上传数据。")
            return CleanupResult()

        if confirm:
            scope = "当前会话" if session_id else f"全部 {len(stats)} 个会话"
            answer = QMessageBox.question(
                self,
                "确认清理已上传数据",
                f"将清理{scope}中的：\n"
                f"  • 已上传数值记录：{up_num} 条\n"
                f"  • 已上传图片文件：{up_img} 张\n"
                f"  • 预计释放空间：{_format_bytes(up_bytes)}\n\n"
                "未上传的数据不会被删除。确认继续？",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return None

        result = cleanup_uploaded_data(
            session_id=session_id, remove_empty_sessions=remove_empty_sessions
        )
        self.refresh_sessions()
        msg = (
            f"已清理：数值 {result.removed_numeric} 条，"
            f"图片 {result.removed_images} 张，"
            f"释放 {_format_bytes(result.freed_bytes)}"
        )
        if result.skipped_pending_inference:
            msg += f"（保留待上报推理 {result.skipped_pending_inference} 条）"
        self.status_label.setText(msg)
        if self.main_window is not None:
            notify = getattr(self.main_window, "set_status_notice", None)
            if callable(notify):
                notify(msg)
        return result

    # ------------------------------------------------------------------
    # 数值数据
    # ------------------------------------------------------------------
    def _refresh_numeric_table(self):
        session = self._current_session()
        rows = _read_csv_rows(paths.data_csv(session)) if session else []
        self._rows = rows
        filter_mode = self._current_filter()

        self._visible_row_indices = [
            idx
            for idx, row in enumerate(rows)
            if self._matches_filter(
                (row.get("is_uploaded") or "False").strip().lower() == "true",
                filter_mode,
            )
        ]

        table = self.numeric_table
        table.setRowCount(len(self._visible_row_indices))
        has_pending = False
        for display_row, orig_idx in enumerate(self._visible_row_indices):
            row = rows[orig_idx]
            uploaded = (row.get("is_uploaded") or "False").strip().lower() == "true"
            texts = [
                row.get("timestamp", "") or "",
                row.get("sensor_id", "") or "",
                row.get("value", "") or "",
                _resolve_display_unit(row.get("sensor_id", ""), row.get("unit", "")),
                "已上传" if uploaded else "未上传",
            ]
            for col, text in enumerate(texts):
                item = QTableWidgetItem(text)
                if uploaded or col not in (2, 3):
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                table.setItem(display_row, col, item)
            if not uploaded:
                has_pending = True
        self.btn_upload_all.setEnabled(has_pending and not self._busy)
        self.btn_upload_selected.setEnabled(has_pending and not self._busy)

    def _selected_pending_rows(self) -> list[dict]:
        """取选中行中的未上传行，并以单元格当前文本为准同步数值/单位。"""
        selected = sorted({index.row()
                           for index in self.numeric_table.selectionModel().selectedRows()})
        pending = []
        for display_row in selected:
            if not (0 <= display_row < len(self._visible_row_indices)):
                continue
            orig_idx = self._visible_row_indices[display_row]
            row = dict(self._rows[orig_idx])
            if (row.get("is_uploaded") or "False").strip().lower() == "true":
                continue
            value_item = self.numeric_table.item(display_row, 2)
            unit_item = self.numeric_table.item(display_row, 3)
            if value_item is not None:
                row["value"] = value_item.text()
            if unit_item is not None:
                row["unit"] = unit_item.text()
            row["_index"] = orig_idx
            pending.append(row)
        return pending

    def _collect_pending_rows(self, selected_only: bool) -> list[dict]:
        if selected_only:
            pending = self._selected_pending_rows()
            if not pending:
                QMessageBox.information(self, "提示", "请先选中未上传的数据行")
            return pending
        pending = []
        for display_row, orig_idx in enumerate(self._visible_row_indices):
            row = self._rows[orig_idx]
            if (row.get("is_uploaded") or "False").strip().lower() == "true":
                continue
            item = dict(row)
            value_item = self.numeric_table.item(display_row, 2)
            unit_item = self.numeric_table.item(display_row, 3)
            if value_item is not None:
                item["value"] = value_item.text()
            if unit_item is not None:
                item["unit"] = unit_item.text()
            item["_index"] = orig_idx
            pending.append(item)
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
            paths.ensure_dir(os.path.dirname(csv_file))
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

    def _refresh_images(self, select_name: str = ""):
        session = self._current_session()
        self.image_list.clear()
        self._image_status = self._load_image_status(session) if session else {}
        if not session:
            self._clear_detail()
            return
        filter_mode = self._current_filter()
        directory = paths.images_dir(session)
        names = []
        if os.path.isdir(directory):
            for name in sorted(os.listdir(directory)):
                if not name.lower().endswith(_IMAGE_EXTENSIONS):
                    continue
                uploaded = bool(self._image_status.get(name, {}).get("uploaded", False))
                if self._matches_filter(uploaded, filter_mode):
                    names.append(name)
        for name in names:
            item = QListWidgetItem()
            item.setIcon(QIcon(_thumbnail_pixmap(os.path.join(directory, name))))
            item.setData(Qt.ItemDataRole.UserRole, name)
            item.setToolTip(name)
            self.image_list.addItem(item)
        if names:
            target_row = names.index(select_name) if select_name in names else 0
            self.image_list.setCurrentRow(target_row)
            self._update_detail()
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
        self.btn_upload_image.setEnabled(not uploaded and not self._busy)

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
        self._set_busy(False)
        self._refresh_images(select_name=image)

    def _on_batch_images_finished(self, results: list):
        self._worker = None
        session = self._current_session()
        succeeded = failed = 0
        last_image = ""
        if session:
            status = self._load_image_status(session)
            for info in results:
                image = info.get("image", "")
                if image:
                    last_image = image
                if info.get("ok"):
                    succeeded += 1
                    status[image] = {
                        "uploaded": True,
                        "upload_time": datetime.now().isoformat(),
                    }
                else:
                    failed += 1
            write_json(paths.images_status_json(session), status)
        self._set_busy(False)
        self._refresh_images(select_name=last_image)
        if failed:
            first_error = next((r.get("error", "") for r in results if not r.get("ok")), "")
            self.status_label.setText(
                f"图片上传完成：成功 {succeeded}，失败 {failed}（{first_error}）"
            )
        else:
            self.status_label.setText(f"图片上传完成：成功 {succeeded}，失败 {failed}")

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
        self._refresh_images(select_name=self._current_image())
        self.status_label.setText(f"上传失败：{message}")

    def _set_busy(self, busy: bool):
        # busy 只在结果槽执行后清除，保证调用方（含测试轮询）能看到回写完成。
        self._busy = busy
        for button in (
            self.btn_upload_selected,
            self.btn_upload_all,
            self.btn_reannotate,
            self.btn_manual,
            self.btn_upload_image,
            self.btn_add_numeric,
            self.btn_add_image,
            self.btn_cleanup_uploaded,
            self.btn_data_manage,
        ):
            button.setEnabled(not busy)
        if busy:
            self.status_label.setText("上传中…")

    @property
    def busy(self) -> bool:
        return self._busy
