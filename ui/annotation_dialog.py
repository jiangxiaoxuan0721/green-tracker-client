"""批量标注对话框：对会话图片补跑算法标注或手动标注。"""

import os

from PyQt6.QtCore import QThread, pyqtSignal, Qt
from PyQt6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QLabel,
    QMessageBox, QPushButton, QInputDialog, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from inference import get_engine
from inference.pipeline import (
    annotation_state, save_algorithm_annotation, save_manual_annotation,
)
from storage import paths
from ui.theme import tokens

_STATE_TEXT = {
    "missing": "未标注", "local": "本地已标注", "pending": "待上报",
    "reported": "已上报", "failed": "上报失败",
}
_IMAGE_EXTENSIONS = (".jpg", ".jpeg", ".png")


def _images_in(session_id: str) -> list[str]:
    directory = paths.images_dir(session_id)
    if not os.path.isdir(directory):
        return []
    return sorted(name for name in os.listdir(directory)
                  if name.lower().endswith(_IMAGE_EXTENSIONS))


class _BatchWorker(QThread):
    """逐张补跑算法标注，完成后发 finished；progress(current, total) 用于状态文案。"""
    progress = pyqtSignal(int, int)
    finished = pyqtSignal(int, int)  # succeeded, failed

    def __init__(self, session_id: str, images: list[str], model_key, parent=None):
        super().__init__(parent)
        self.session_id = session_id
        self.images = images
        self.model_key = model_key
        self.running = True

    def run(self):
        succeeded = failed = 0
        for index, image in enumerate(self.images, start=1):
            if not self.running:
                break
            try:
                result = save_algorithm_annotation(
                    self.session_id, os.path.join(paths.images_dir(self.session_id), image),
                    self.model_key,
                )
                if result is not None and "result" in result:
                    succeeded += 1
                else:
                    failed += 1
            except Exception:
                failed += 1
            self.progress.emit(index, len(self.images))
        self.finished.emit(succeeded, failed)


class AnnotationDialog(QDialog):
    """统一标注入口：选择会话与已加载模型，批量补跑或手动标注。"""

    def __init__(self, main_window, parent=None):
        super().__init__(parent)
        self.main_window = main_window
        self.worker = None
        self.setWindowTitle("批量标注")
        self.setModal(False)
        self.resize(560, 420)

        t = tokens()
        layout = QVBoxLayout(self)
        layout.setSpacing(10)

        title = QLabel("图片标注")
        title.setStyleSheet(f"font-size: 16px; font-weight: 600; color: {t.text};")
        layout.addWidget(title)

        selector_row = QHBoxLayout()
        selector_row.addWidget(QLabel("会话:"))
        self.session_selector = QComboBox()
        for name in self._sessions():
            self.session_selector.addItem(name)
        selector_row.addWidget(self.session_selector, 1)
        self.model_selector = QComboBox()
        self._reload_models()
        selector_row.addWidget(QLabel("模型:"))
        selector_row.addWidget(self.model_selector, 1)
        layout.addLayout(selector_row)

        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["文件", "标注", "置信度", "来源", "状态"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)  # type: ignore
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        layout.addWidget(self.table, 1)

        self.message = QLabel()
        self.message.setStyleSheet(f"color: {t.text_muted}; font-size: 12px;")
        layout.addWidget(self.message)

        buttons = QHBoxLayout()
        self.btn_rescan = QPushButton("刷新")
        self.btn_rescan.clicked.connect(self.refresh_table)
        self.btn_batch = QPushButton("批量补跑标注")
        self.btn_batch.clicked.connect(self.batch_annotate)
        self.btn_manual = QPushButton("手动标注选中项")
        self.btn_manual.clicked.connect(self.manual_annotate)
        close = QPushButton("关闭")
        close.clicked.connect(self.close)
        for button in (self.btn_rescan, self.btn_batch, self.btn_manual):
            buttons.addWidget(button)
        buttons.addStretch()
        buttons.addWidget(close)
        layout.addLayout(buttons)

        self.session_selector.currentIndexChanged.connect(self.refresh_table)
        self.refresh_table()

    # ---- 数据 ----
    def _sessions(self) -> list[str]:
        root = paths.data_root()
        if not os.path.isdir(root):
            return []
        return sorted(
            name for name in os.listdir(root)
            if os.path.isdir(os.path.join(root, name))
            and (_images_in(name) or os.path.isfile(paths.data_csv(name)))
        )

    def _current_session(self) -> str:
        return self.session_selector.currentText() or ""

    def _reload_models(self):
        self.model_selector.clear()
        self.model_selector.addItem("当前活动模型", None)
        loaded = get_engine().loaded_models()
        for item in loaded:
            self.model_selector.addItem(
                f"{item['arch']}/{item['precision']}", tuple(item["key"]))
        self.model_selector.setEnabled(bool(loaded))

    # ---- 表格 ----
    def refresh_table(self):
        session = self._current_session()
        images = _images_in(session)
        self.table.setRowCount(len(images))
        for row, image in enumerate(images):
            saved = self._saved(session, image)
            result = (saved or {}).get("result") or {}
            state = annotation_state(session, image)
            self.table.setItem(row, 0, QTableWidgetItem(image))
            self.table.setItem(row, 1, QTableWidgetItem(result.get("label_zh") or result.get("label") or "—"))
            confidence = result.get("confidence")
            self.table.setItem(row, 2, QTableWidgetItem(
                f"{confidence:.1%}" if isinstance(confidence, (int, float)) else "—"))
            source = {"algorithm": "算法", "manual": "手动"}.get((saved or {}).get("source"), "—")
            self.table.setItem(row, 3, QTableWidgetItem(source))
            self.table.setItem(row, 4, QTableWidgetItem(_STATE_TEXT[state]))

    @staticmethod
    def _saved(session_id: str, image: str) -> dict | None:
        from inference.manifest import read_json
        try:
            return read_json(paths.inference_json(session_id, image))
        except FileNotFoundError:
            return None

    # ---- 操作 ----
    def batch_annotate(self):
        if self.worker is not None and self.worker.isRunning():
            QMessageBox.information(self, "提示", "批量标注正在进行中")
            return
        session = self._current_session()
        if not session:
            return
        if get_engine().active is None and self.model_selector.currentData() is None:
            self.message.setText("未加载任何模型，无法批量补跑；可先在算法页加载模型，或使用手动标注。")
            return
        model_key = self.model_selector.currentData()
        images = _images_in(session)
        if not images:
            self.message.setText("该会话没有图片")
            return
        self.btn_batch.setEnabled(False)
        self.message.setText("批量标注进行中…")

        self.worker = _BatchWorker(session, images, model_key, parent=self)
        self.worker.progress.connect(
            lambda done, total: self.message.setText(f"批量标注进行中… {done}/{total}"))
        self.worker.finished.connect(self._batch_finished)
        self.worker.start()

    def _batch_finished(self, succeeded: int, failed: int):
        self.btn_batch.setEnabled(True)
        self.message.setText(f"批量标注完成：成功 {succeeded}，失败 {failed}")
        self.refresh_table()
        self.worker = None

    def manual_annotate(self):
        session = self._current_session()
        row = self.table.currentRow()
        if not session or row < 0:
            self.message.setText("请先选择会话并选中一行图片")
            return
        image = self.table.item(row, 0).text()
        image_path = os.path.join(paths.images_dir(session), image)
        label, ok = QInputDialog.getText(self, "手动标注", f"输入 {image} 的标签：")
        if not ok:
            return
        try:
            save_manual_annotation(session, image_path, label)
        except ValueError as exc:
            QMessageBox.warning(self, "无法标注", str(exc))
            return
        self.refresh_table()

    def closeEvent(self, event):
        if self.worker is not None and self.worker.isRunning():
            self.worker.running = False
            self.worker.wait(5000)
        super().closeEvent(event)
