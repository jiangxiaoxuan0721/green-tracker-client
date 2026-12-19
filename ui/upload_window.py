import os

from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton, QLabel,
                             QComboBox, QLineEdit, QFileDialog, QTextEdit, QMessageBox,
                             QFrame, QInputDialog)
from PyQt6.QtCore import QThread, pyqtSignal
from api import upload_numeric_data, upload_file_data
from api.cloud_state import get_cloud_state
from inference.pipeline import annotation_state, report_image, save_algorithm_annotation, save_manual_annotation
from ui.annotation_dialog import _STATE_TEXT
from ui.theme import (
    CARD_PADDING,
    FORM_CARD_MAX_WIDTH,
    FORM_CARD_MIN_WIDTH,
    LEGACY_COLORS as COLORS,
    PAGE_MARGINS,
    PAGE_SPACING,
    card_button_style,
    card_meta_style,
    card_style,
    card_title_style,
    page_title_style,
)


class UploadDataThread(QThread):
    finished = pyqtSignal(dict)
    error = pyqtSignal(str)

    def __init__(self, data_type: str, **kwargs):
        super().__init__()
        self.data_type = data_type
        self.kwargs = kwargs

    def run(self):
        try:
            if self.data_type == "numeric":
                result = upload_numeric_data(**self.kwargs)
            else:
                session_id = self.kwargs["session_id"]
                file_path = self.kwargs["file_path"]
                image = os.path.basename(file_path)
                if annotation_state(session_id, image) == "missing":
                    save_algorithm_annotation(session_id, file_path)
                result = upload_file_data(**self.kwargs)
                data = result.get("data", result) if isinstance(result, dict) else {}
                raw_data_id = data.get("data_id") if isinstance(data, dict) else None
                report_image(session_id, image, raw_data_id)
            self.finished.emit(result)
        except Exception as e:
            self.error.emit(str(e))


class UploadPage(QWidget):
    """上传数据页面"""
    def __init__(self, task: dict, main_window):
        super().__init__()
        self.task = task
        self.main_window = main_window
        self.thread = None # type: ignore
        self.selected_file = None
        self.label_file_path = None
        self.init_ui()

    def on_enter(self):
        self.refresh_pending()

    def refresh_pending(self):
        from storage import paths
        self.info_label.setText(f"待上传数据目录: {paths.data_root()}")

    def init_ui(self):
        self.setObjectName("uploadPage")
        # 下拉框与输入框样式 - 统一 1px 边框与圆角
        self.setStyleSheet(f"""
            QWidget#uploadPage {{ background: transparent; }}
            QComboBox {{
                background-color: {COLORS['card']};
                color: {COLORS['text_primary']};
                border: 1px solid {COLORS['border']};
                border-radius: 7px;
                padding: 5px 10px;
                font-size: 13px;
            }}
            QComboBox:hover {{
                border-color: {COLORS['accent']};
            }}
            QComboBox::drop-down {{
                border: none;
                width: 22px;
            }}
            QComboBox::down-arrow {{
                width: 12px;
                height: 12px;
            }}
            QComboBox QAbstractItemView {{
                background-color: {COLORS['card']};
                color: {COLORS['text_primary']};
                selection-background-color: {COLORS['accent']};
                selection-color: {COLORS['text_on_accent']};
                border: 1px solid {COLORS['border']};
                border-radius: 6px;
            }}
            QLineEdit {{
                background-color: {COLORS['card']};
                color: {COLORS['text_primary']};
                border: 1px solid {COLORS['border']};
                border-radius: 7px;
                padding: 5px 10px;
                font-size: 13px;
            }}
            QLineEdit:hover {{
                border-color: {COLORS['accent']};
            }}
            QLineEdit:focus {{
                border-color: {COLORS['accent']};
            }}
        """)

        layout = QVBoxLayout()
        layout.setContentsMargins(*PAGE_MARGINS)
        layout.setSpacing(PAGE_SPACING)

        # 标题栏
        title_layout = QHBoxLayout()

        page_title = QLabel("上传数据")
        page_title.setObjectName("pageTitle")
        page_title.setStyleSheet(page_title_style())
        title_layout.addWidget(page_title)

        title_layout.addStretch()

        layout.addLayout(title_layout)

        # 表单卡片
        form_card = QFrame()
        form_card.setObjectName("uploadFormCard")
        form_card.setMinimumWidth(FORM_CARD_MIN_WIDTH)
        form_card.setMaximumWidth(FORM_CARD_MAX_WIDTH)
        form_card.setStyleSheet(card_style("uploadFormCard", hoverable=False))
        form_layout = QVBoxLayout(form_card)
        form_layout.setContentsMargins(*CARD_PADDING)
        form_layout.setSpacing(10)

        self.info_label = QLabel()
        self.info_label.setObjectName("cardMeta")
        self.info_label.setStyleSheet(card_meta_style())
        form_layout.addWidget(self.info_label)

        # 选择数据类型
        type_layout = QHBoxLayout()
        type_label = QLabel("数据类型:")
        type_label.setObjectName("cardMeta")
        type_label.setStyleSheet(card_meta_style())
        type_layout.addWidget(type_label)
        self.combo_type = QComboBox()
        self.combo_type.setFixedHeight(34)
        self.combo_type.addItems(["数字数据", "文件数据"])
        self.combo_type.currentTextChanged.connect(self.on_type_changed)
        type_layout.addWidget(self.combo_type, 1)
        form_layout.addLayout(type_layout)

        # 数字数据选项
        self.numeric_widget = QWidget()
        self.numeric_widget.setObjectName("uploadNumericWrap")
        self.numeric_widget.setStyleSheet("QWidget#uploadNumericWrap { background: transparent; border: none; }")
        numeric_layout = QVBoxLayout()
        numeric_layout.setContentsMargins(0, 0, 0, 0)
        numeric_layout.setSpacing(8)

        subtype_layout = QHBoxLayout()
        subtype_label = QLabel("数据子类型:")
        subtype_label.setObjectName("cardMeta")
        subtype_label.setStyleSheet(card_meta_style())
        subtype_layout.addWidget(subtype_label)
        self.combo_subtype = QComboBox()
        self.combo_subtype.setFixedHeight(34)
        self.combo_subtype.addItems(["temperature", "humidity", "co2", "light", "pressure",
                                     "moisture", "ph", "ec", "temperature_soil"])
        subtype_layout.addWidget(self.combo_subtype, 1)
        numeric_layout.addLayout(subtype_layout)

        value_layout = QHBoxLayout()
        value_label = QLabel("数据值:")
        value_label.setObjectName("cardMeta")
        value_label.setStyleSheet(card_meta_style())
        value_layout.addWidget(value_label)
        self.edit_value = QLineEdit()
        self.edit_value.setPlaceholderText("输入数值")
        value_layout.addWidget(self.edit_value, 1)
        numeric_layout.addLayout(value_layout)

        self.numeric_widget.setLayout(numeric_layout)
        form_layout.addWidget(self.numeric_widget)

        # 文件数据选项
        self.file_widget = QWidget()
        self.file_widget.setObjectName("uploadFileWrap")
        self.file_widget.setStyleSheet("QWidget#uploadFileWrap { background: transparent; border: none; }")
        file_layout = QVBoxLayout()
        file_layout.setContentsMargins(0, 0, 0, 0)
        file_layout.setSpacing(8)

        file_btn_layout = QHBoxLayout()
        file_label = QLabel("选择文件:")
        file_label.setObjectName("cardMeta")
        file_label.setStyleSheet(card_meta_style())
        file_btn_layout.addWidget(file_label)
        self.btn_select_file = QPushButton("浏览...")
        self.btn_select_file.setFixedHeight(32)
        self.btn_select_file.setMinimumWidth(84)
        self.btn_select_file.setStyleSheet(card_button_style("secondary"))
        self.btn_select_file.clicked.connect(self.select_file)
        file_btn_layout.addWidget(self.btn_select_file)
        self.label_file_path = QLabel("未选择文件")
        self.label_file_path.setObjectName("cardMeta")
        self.label_file_path.setStyleSheet(card_meta_style())
        file_btn_layout.addWidget(self.label_file_path)
        file_btn_layout.addStretch()
        file_layout.addLayout(file_btn_layout)

        subtype_file_layout = QHBoxLayout()
        subtype_file_label = QLabel("数据子类型:")
        subtype_file_label.setObjectName("cardMeta")
        subtype_file_label.setStyleSheet(card_meta_style())
        subtype_file_layout.addWidget(subtype_file_label)
        self.combo_subtype_file = QComboBox()
        self.combo_subtype_file.setFixedHeight(34)
        self.combo_subtype_file.addItems(["rgb", "nir", "red_edge", "thermal", "multispectral", "video"])
        subtype_file_layout.addWidget(self.combo_subtype_file, 1)
        file_layout.addLayout(subtype_file_layout)

        annotate_layout = QHBoxLayout()
        annotate_label = QLabel("标注状态:")
        annotate_label.setObjectName("cardMeta")
        annotate_label.setStyleSheet(card_meta_style())
        annotate_layout.addWidget(annotate_label)
        self.label_annotation = QLabel("未选择文件")
        self.label_annotation.setObjectName("cardMeta")
        self.label_annotation.setStyleSheet(card_meta_style())
        annotate_layout.addWidget(self.label_annotation, 1)
        self.btn_annotate = QPushButton("补标")
        self.btn_annotate.setFixedHeight(30)
        self.btn_annotate.setStyleSheet(card_button_style("secondary"))
        self.btn_annotate.clicked.connect(self.annotate_selected)
        annotate_layout.addWidget(self.btn_annotate)
        file_layout.addLayout(annotate_layout)

        self.file_widget.setLayout(file_layout)
        self.file_widget.hide()
        form_layout.addWidget(self.file_widget)

        # 描述输入
        desc_layout = QHBoxLayout()
        desc_label = QLabel("描述:")
        desc_label.setObjectName("cardMeta")
        desc_label.setStyleSheet(card_meta_style())
        desc_layout.addWidget(desc_label)
        self.edit_desc = QLineEdit()
        self.edit_desc.setPlaceholderText("可选描述")
        desc_layout.addWidget(self.edit_desc, 1)
        form_layout.addLayout(desc_layout)

        # 上传按钮
        action_layout = QHBoxLayout()
        self.btn_upload = QPushButton("上传数据")
        self.btn_upload.setFixedHeight(34)
        self.btn_upload.setMinimumWidth(112)
        self.btn_upload.setStyleSheet(card_button_style("primary"))
        self.btn_upload.clicked.connect(self.upload_data)
        action_layout.addWidget(self.btn_upload)
        action_layout.addStretch()
        form_layout.addLayout(action_layout)

        layout.addWidget(form_card)

        # 日志卡片
        log_card = QFrame()
        log_card.setObjectName("uploadLogCard")
        log_card.setMinimumWidth(FORM_CARD_MIN_WIDTH)
        log_card.setMaximumWidth(FORM_CARD_MAX_WIDTH)
        log_card.setStyleSheet(card_style("uploadLogCard", hoverable=False))
        log_layout = QVBoxLayout(log_card)
        log_layout.setContentsMargins(*CARD_PADDING)
        log_layout.setSpacing(8)

        log_title = QLabel("上传日志")
        log_title.setObjectName("cardTitle")
        log_title.setStyleSheet(card_title_style())
        log_layout.addWidget(log_title)

        self.log_text = QTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setStyleSheet("font-size: 12px;")
        log_layout.addWidget(self.log_text)

        layout.addWidget(log_card, 1)

        self.setLayout(layout)
        self.on_type_changed("数字数据")
        self.update_task(self.task)

    def update_task(self, task):
        self.task = task
        task_name = task.get("mission_name", "未命名")
        task_id = task.get("id", "")
        self.info_label.setText(f"任务: {task_name}\nSession ID: {task_id}")

    def on_type_changed(self, text):
        if text == "数字数据":
            self.numeric_widget.show()
            self.file_widget.hide()
        else:
            self.numeric_widget.hide()
            self.file_widget.show()

    def select_file(self):
        file_path, _ = QFileDialog.getOpenFileName(self, "选择文件", "", "Images (*.png *.jpg *.jpeg *.bmp *.gif);;All Files (*)")
        if file_path:
            self.selected_file = file_path
            self.label_file_path.setText(file_path.split("/")[-1]) # type: ignore
            self.refresh_annotation()

    def _session_id(self) -> str:
        return self.task.get("id", "")

    def refresh_annotation(self):
        session = self._session_id()
        if not self.selected_file or not session:
            self.label_annotation.setText("未选择文件")
            return
        state = annotation_state(session, os.path.basename(self.selected_file))
        self.label_annotation.setText(_STATE_TEXT[state])

    def annotate_selected(self):
        session = self._session_id()
        if not self.selected_file or not session:
            QMessageBox.warning(self, "提示", "请先选择文件")
            return
        label, ok = QInputDialog.getText(
            self, "手动标注", f"输入 {os.path.basename(self.selected_file)} 的标签：")
        if not ok:
            return
        try:
            save_manual_annotation(session, self.selected_file, label)
        except ValueError as exc:
            QMessageBox.warning(self, "无法标注", str(exc))
            return
        self.refresh_annotation()

    def upload_data(self):
        # 权限由云端开关：未开放数据上传（或控制已被撤销）时静默降级
        state = get_cloud_state()
        if not state.can_upload():
            reason = state.revoke_reason or "云端未向本设备开放数据上传能力"
            self.log_text.append(f"[拒绝] {reason}")
            QMessageBox.warning(self, "无法上传", reason)
            return

        session_id = self.task.get("id", "")
        description = self.edit_desc.text() or None

        if self.combo_type.currentText() == "数字数据":
            data_subtype = self.combo_subtype.currentText()
            data_value = self.edit_value.text()

            if not data_value:
                QMessageBox.warning(self, "警告", "请输入数据值")
                return

            self.btn_upload.setEnabled(False)
            self.log_text.append(f"正在上传数字数据 ({data_subtype})...")

            self.thread = UploadDataThread(
                "numeric",
                session_id=session_id,
                data_subtype=data_subtype,
                data_value=data_value,
                description=description
            ) # type: ignore
        else:
            if not self.selected_file:
                QMessageBox.warning(self, "警告", "请选择文件")
                return

            data_subtype = self.combo_subtype_file.currentText()

            self.btn_upload.setEnabled(False)
            self.refresh_annotation()
            self.log_text.append(f"正在上传文件数据 ({data_subtype})...")

            self.thread = UploadDataThread(
                "file",
                file_path=self.selected_file,
                session_id=session_id,
                data_subtype=data_subtype,
                description=description
            ) # type: ignore

        self.thread.finished.connect(self.on_upload_finished) # type: ignore
        self.thread.error.connect(self.on_upload_error) # type: ignore
        self.thread.start() # type: ignore

    def on_upload_finished(self, result):
        self.btn_upload.setEnabled(True)
        self.log_text.append(f"上传成功: {result}")
        QMessageBox.information(self, "成功", "数据上传成功")

    def on_upload_error(self, error_msg):
        self.btn_upload.setEnabled(True)
        self.log_text.append(f"上传失败: {error_msg}")
        QMessageBox.critical(self, "错误", f"上传失败: {error_msg}")
