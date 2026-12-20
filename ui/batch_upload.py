"""
批量上传页面 - 检测并上传未上传的数据
"""
import os
import csv
import json
import threading
from datetime import datetime
from pathlib import Path
from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
                             QLabel, QTextEdit, QProgressBar, QTableWidget,
                             QTableWidgetItem, QHeaderView, QMessageBox, QFrame)
from PyQt6.QtCore import pyqtSignal
from PyQt6.QtGui import QBrush, QColor

from api.cloud_state import get_cloud_state
from config import api_timeout
from inference.manifest import write_json
from inference.pipeline import pending_reports, report_image
from storage import paths


# 设计系统
from ui.theme import (
    CARD_PADDING,
    LEGACY_COLORS as COLORS,
    PAGE_MARGINS,
    PAGE_SPACING,
    card_button_style,
    card_meta_style,
    card_style,
    card_title_style,
    page_title_style,
)


class UploadWorker(threading.Thread):
    """上传工作线程"""

    def __init__(self, session_id: str, data_dir: str, progress_callback, finished_callback):
        super().__init__(daemon=True)
        self.session_id = session_id
        self.data_dir = data_dir
        self.progress_callback = progress_callback
        self.finished_callback = finished_callback
        self.running = True
        # 图片上传状态文件
        self.image_status_file = os.path.join(data_dir, "images_status.json")

    def _load_image_status(self) -> dict:
        """加载图片上传状态"""
        if os.path.exists(self.image_status_file):
            try:
                with open(self.image_status_file, 'r', encoding='utf-8') as f:
                    return json.load(f)
            except Exception as e:
                print(f"加载图片状态失败: {e}")
        return {}

    def _save_image_status(self, status: dict):
        """保存图片上传状态"""
        try:
            write_json(self.image_status_file, status)
        except Exception as e:
            print(f"保存图片状态失败: {e}")

    # CSV 标准表头
    _CSV_HEADER = 'timestamp,sensor_id,data_type,value,unit,is_uploaded'
    _CSV_FIELDNAMES = ['timestamp', 'sensor_id', 'data_type', 'value', 'unit', 'is_uploaded']

    def _read_csv_rows(self) -> list[dict]:
        """安全读取 CSV 行，自动修复缺失表头"""
        csv_file = os.path.join(self.data_dir, "data.csv")
        if not os.path.exists(csv_file):
            return []

        try:
            with open(csv_file, 'r', encoding='utf-8') as f:
                first_line = f.readline().strip()
                if not first_line:
                    return []
                # 检测第一行是否为标准表头
                has_header = (first_line.replace(' ', '') == self._CSV_HEADER.replace(' ', ''))
                if not has_header and not first_line.startswith('20'):
                    has_header = True  # 第一行看起来像表头（非时间戳开头）
                # 用 DictReader 解析
                f.seek(0)
                reader = csv.DictReader(f, fieldnames=self._CSV_FIELDNAMES if not has_header else None)
                rows = []
                for row in reader:
                    # 跳过被误读的表头行
                    if not has_header and row.get('timestamp') == self._CSV_FIELDNAMES[0] or \
                       (row.get('sensor_id') == 'sensor_id'):
                        continue
                    rows.append(row)
                return rows
        except Exception as e:
            print(f"读取CSV失败: {e}")
            return []

    def run(self):
        results = {"success": 0, "failed": 0, "details": []}
        csv_file = os.path.join(self.data_dir, "data.csv")

        # ---- 预扫描：统计所有待上传项（数值+文件），计算统一进度总量 ----
        all_rows = self._read_csv_rows()
        pending_rows = [r for r in all_rows
                        if r.get('is_uploaded', 'False').strip().lower() != 'true']

        # 扫描待上传图片
        images_dir = os.path.join(self.data_dir, "images")
        image_status = self._load_image_status()
        pending_images = []
        if os.path.exists(images_dir):
            image_files = [f for f in os.listdir(images_dir) if f.lower().endswith(('.jpg', '.png', '.jpeg'))]
            pending_images = [f for f in image_files if not image_status.get(f, {}).get("uploaded", False)]
        images_to_upload = set(pending_images)
        reports_to_retry = [image for image in pending_reports(self.session_id)
                            if image not in images_to_upload]

        # 统一总量 = 数值待上传 + 文件待上传
        total_numeric = len(pending_rows)
        total_files = len(pending_images)
        grand_total = total_numeric + total_files + len(reports_to_retry)

        if grand_total == 0:
            self.finished_callback(results)
            return

        current_global = 0  # 全局已处理计数

        # ---- 阶段1：上传数值数据 ----
        rows_to_write_back = []
        for row in all_rows:
            if not self.running:
                break

            is_uploaded = row.get('is_uploaded', 'False').strip().lower() == 'true'
            if is_uploaded:
                rows_to_write_back.append(row)
                continue  # 已上传的跳过，但仍保留用于回写

            try:
                from api.upload_numeric_data import upload_numeric_data
                sensor_id = row.get('sensor_id', '')
                value = row.get('value', '')
                if not sensor_id:
                    print(f"跳过无效行（缺少 sensor_id）: {row}")
                    rows_to_write_back.append(row)
                    current_global += 1
                    continue
                upload_numeric_data(
                    session_id=self.session_id,
                    data_subtype=sensor_id,
                    data_value=value,
                    location_geom=None,
                    altitude_m=None,
                    heading=None
                )
                results["success"] += 1
                results["details"].append({
                    "type": "numeric",
                    "sensor_id": sensor_id,
                    "value": value,
                    "status": "success",
                    "time": datetime.now().strftime("%H:%M:%S")
                })
                row['is_uploaded'] = 'True'

            except Exception as e:
                results["failed"] += 1
                results["details"].append({
                    "type": "numeric",
                    "sensor_id": row.get('sensor_id', '(缺失)'),
                    "value": row.get('value', '(缺失)'),
                    "status": "failed",
                    "error": str(e),
                    "time": datetime.now().strftime("%H:%M:%S")
                })

            current_global += 1
            latest_detail = results["details"][-1] if results["details"] else {}
            self.progress_callback(current_global, grand_total, results["success"], results["failed"], latest_detail)

            rows_to_write_back.append(row)

        # 回写CSV（更新is_uploaded标记，同时补全缺失表头）
        if rows_to_write_back and os.path.exists(csv_file):
            with open(csv_file, 'w', encoding='utf-8', newline='') as f:
                fieldnames = self._CSV_FIELDNAMES
                writer = csv.DictWriter(f, fieldnames=fieldnames)
                writer.writeheader()
                writer.writerows(rows_to_write_back)

        # ---- 阶段2：上传图片文件 ----
        if pending_images and self.running:
            for img_file in pending_images:
                if not self.running:
                    break
                try:
                    from api.upload_file_data import upload_file_data
                    img_path = os.path.join(images_dir, img_file)
                    subtype = "rgb"
                    if "nir" in img_file.lower():
                        subtype = "nir"
                    elif "thermal" in img_file.lower():
                        subtype = "thermal"
                    elif "multi" in img_file.lower():
                        subtype = "multispectral"

                    result = upload_file_data(
                        file_path=img_path,
                        session_id=self.session_id,
                        data_subtype=subtype,
                        description=img_file,
                        timeout=api_timeout(),
                    )
                    if isinstance(result, dict) and result.get("code", 200) != 200:
                        raise RuntimeError(result.get("message") or "图片上传失败")
                    results["success"] += 1
                    results["details"].append({
                        "type": "file",
                        "file": img_file,
                        "status": "success",
                        "time": datetime.now().strftime("%H:%M:%S")
                    })
                    image_status[img_file] = {
                        "uploaded": True,
                        "upload_time": datetime.now().isoformat()
                    }
                    self._save_image_status(image_status)
                except Exception as e:
                    results["failed"] += 1
                    results["details"].append({
                        "type": "file",
                        "file": img_file,
                        "status": "failed",
                        "error": str(e),
                        "time": datetime.now().strftime("%H:%M:%S")
                    })
                else:
                    data = result.get("data", result) if isinstance(result, dict) else {}
                    raw_data_id = data.get("data_id") if isinstance(data, dict) else None
                    if report_image(self.session_id, img_file, raw_data_id) is False:
                        results["details"][-1]["error"] = "推理结果上报失败，见本地推理记录"

                current_global += 1
                latest_detail = results["details"][-1] if results["details"] else {}
                self.progress_callback(current_global, grand_total, results["success"], results["failed"], latest_detail)

        # 先前已传的图片只重试推理结果，避免生成第二条原始数据。
        for image in reports_to_retry:
            if not self.running:
                break
            submitted = report_image(self.session_id, image)
            succeeded = submitted is not False
            results["success" if succeeded else "failed"] += 1
            detail = {"type": "inference", "file": image,
                      "status": "success" if succeeded else "failed",
                      "time": datetime.now().strftime("%H:%M:%S")}
            if not succeeded:
                detail["error"] = "推理结果上报失败，见本地推理记录"
            results["details"].append(detail)
            current_global += 1
            self.progress_callback(current_global, grand_total, results["success"], results["failed"], detail)

        self.finished_callback(results)

    def stop(self):
        self.running = False


class BatchUploadPage(QWidget):
    """批量上传页面"""

    # 定义信号
    progress_updated = pyqtSignal(int, int, int, int, dict)  # current, total, success, failed, latest_detail
    upload_finished = pyqtSignal(dict)  # results

    def __init__(self, task: dict, main_window):
        super().__init__()
        self.task = task
        self.main_window = main_window
        self.session_id = task.get("id", "")
        self.session_name = task.get("mission_name", "未命名")
        self.data_dir = paths.session_dir(self.session_id)
        self.worker = None

        # 连接信号
        self.progress_updated.connect(self._on_progress_signal)
        self.upload_finished.connect(self._on_finished_signal)

        self.init_ui()
        self.scan_pending()

    def init_ui(self):
        self.setObjectName("batchUploadPage")
        layout = QVBoxLayout()
        layout.setContentsMargins(*PAGE_MARGINS)
        layout.setSpacing(PAGE_SPACING)

        # 标题栏
        title_layout = QHBoxLayout()

        self.title_label = QLabel("批量上传")
        self.title_label.setObjectName("pageTitle")
        title_layout.addWidget(self.title_label)

        title_layout.addStretch()

        layout.addLayout(title_layout)

        # 扫描与进度摘要卡片
        self.summary_card = QFrame()
        self.summary_card.setObjectName("batchSummaryCard")
        summary_layout = QVBoxLayout(self.summary_card)
        summary_layout.setContentsMargins(*CARD_PADDING)
        summary_layout.setSpacing(10)

        self.info_label = QLabel("正在扫描...")
        self.info_label.setObjectName("cardTitle")
        summary_layout.addWidget(self.info_label)

        # 进度条
        self.progress_bar = QProgressBar()
        summary_layout.addWidget(self.progress_bar)

        # 进度信息
        self.progress_label = QLabel("")
        self.progress_label.setObjectName("cardMeta")
        summary_layout.addWidget(self.progress_label)

        # 操作按钮
        btn_layout = QHBoxLayout()
        btn_layout.setSpacing(8)

        self.btn_scan = QPushButton("重新扫描")
        self.btn_scan.setFixedHeight(32)
        self.btn_scan.setMinimumWidth(92)
        self.btn_scan.clicked.connect(self.scan_pending)
        btn_layout.addWidget(self.btn_scan)

        self.btn_upload = QPushButton("开始上传")
        self.btn_upload.setFixedHeight(32)
        self.btn_upload.setMinimumWidth(92)
        self.btn_upload.clicked.connect(self.start_upload)
        btn_layout.addWidget(self.btn_upload)

        self.btn_stop = QPushButton("停止")
        self.btn_stop.setFixedHeight(32)
        self.btn_stop.setMinimumWidth(76)
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self.stop_upload)
        btn_layout.addWidget(self.btn_stop)

        btn_layout.addStretch()
        summary_layout.addLayout(btn_layout)

        layout.addWidget(self.summary_card)

        # 详情卡片
        self.detail_card = QFrame()
        self.detail_card.setObjectName("batchDetailCard")
        detail_layout = QVBoxLayout(self.detail_card)
        detail_layout.setContentsMargins(*CARD_PADDING)
        detail_layout.setSpacing(8)

        self.detail_label = QLabel("上传详情")
        self.detail_label.setObjectName("cardTitle")
        detail_layout.addWidget(self.detail_label)

        self.detail_table = QTableWidget()
        self.detail_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.detail_table.setColumnCount(5)
        self.detail_table.setHorizontalHeaderLabels(["时间", "类型", "内容", "状态", "详情"])
        self.detail_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch) # type: ignore
        self.detail_table.setMaximumHeight(250)
        detail_layout.addWidget(self.detail_table)

        layout.addWidget(self.detail_card, 1)

        self.setLayout(layout)
        self._apply_styles()

    def _apply_styles(self):
        """按当前主题 token 生成全部局部样式（主题切换时可重复调用）。"""
        self.setStyleSheet("QWidget#batchUploadPage { background: transparent; }")
        self.title_label.setStyleSheet(page_title_style())
        self.summary_card.setStyleSheet(card_style("batchSummaryCard", hoverable=False))
        self.info_label.setStyleSheet(card_title_style())
        self.progress_label.setStyleSheet(card_meta_style())
        self.detail_card.setStyleSheet(card_style("batchDetailCard", hoverable=False))
        self.detail_label.setStyleSheet(card_title_style())
        self.btn_scan.setStyleSheet(card_button_style("secondary"))
        self.btn_upload.setStyleSheet(card_button_style("primary"))
        self.btn_stop.setStyleSheet(card_button_style("danger"))
        self.progress_bar.setStyleSheet(f"""
            QProgressBar {{
                border: 1px solid {COLORS['border']};
                background-color: {COLORS['surface_alt']};
                border-radius: 4px;
                height: 8px;
                text-align: center;
            }}
            QProgressBar::chunk {{
                background-color: {COLORS['accent']};
                border-radius: 3px;
            }}
        """)
        self.detail_table.setStyleSheet(f"""
            QTableWidget {{
                background-color: {COLORS['card']};
                border: 1px solid {COLORS['border']};
                border-radius: 7px;
                font-size: 12px;
                color: {COLORS['text_primary']};
            }}
            QTableWidget::item {{
                padding: 4px;
            }}
            QHeaderView::section {{
                background-color: {COLORS['surface_alt']};
                color: {COLORS['text_primary']};
                padding: 6px;
                border: none;
                font-weight: 600;
            }}
        """)

    def refresh_theme(self):
        """主题切换钩子：按新主题重新生成局部样式。"""
        self._apply_styles()

    def scan_pending(self):
        """扫描待上传数据"""
        self.detail_table.setRowCount(0)
        pending_numeric = 0
        pending_files = 0
        uploaded_numeric = 0
        uploaded_files = 0

        # 扫描CSV
        csv_file = os.path.join(self.data_dir, "data.csv")
        if os.path.exists(csv_file):
            with open(csv_file, 'r', encoding='utf-8') as f:
                reader = csv.DictReader(f)
                for row in reader:
                    is_uploaded = row.get('is_uploaded', 'False').strip().lower() == 'true'
                    if is_uploaded:
                        uploaded_numeric += 1
                    else:
                        pending_numeric += 1

        # 扫描图片
        images_dir = os.path.join(self.data_dir, "images")
        image_status_file = os.path.join(self.data_dir, "images_status.json")
        image_files = []
        image_status = {}
        if os.path.exists(images_dir):
            image_files = [f for f in os.listdir(images_dir) if f.lower().endswith(('.jpg', '.png', '.jpeg'))]

            # 加载图片上传状态
            if os.path.exists(image_status_file):
                try:
                    with open(image_status_file, 'r', encoding='utf-8') as f:
                        image_status = json.load(f)
                except Exception as e:
                    print(f"加载图片状态失败: {e}")

            # 统计待上传和已上传的图片
            for img_file in image_files:
                if image_status.get(img_file, {}).get("uploaded", False):
                    uploaded_files += 1
                else:
                    pending_files += 1

        pending_images = {image for image in image_files if not image_status.get(image, {}).get("uploaded", False)}
        pending_inference = sum(image not in pending_images for image in pending_reports(self.session_id))
        total_pending = pending_numeric + pending_files + pending_inference
        self.info_label.setText(
            f"待上传: {total_pending} 项 (数字数据: {pending_numeric}, 图片: {pending_files}, "
            f"推理结果: {pending_inference})\n"
            f"已上传: {uploaded_numeric + uploaded_files} 项"
        )
        self.btn_upload.setEnabled(total_pending > 0)

    def start_upload(self):
        if not os.path.exists(self.data_dir):
            QMessageBox.warning(self, "警告", "数据目录不存在")
            return

        # 权限由云端开关：未开放数据上传（或控制已被撤销）时静默降级
        state = get_cloud_state()
        if not state.can_upload():
            QMessageBox.warning(
                self, "无法上传",
                state.revoke_reason or "云端未向本设备开放数据上传能力")
            return

        self.btn_scan.setEnabled(False)
        self.btn_upload.setEnabled(False)
        self.btn_stop.setEnabled(True)
        self.progress_bar.setValue(0)
        self.detail_table.setRowCount(0)

        self.worker = UploadWorker(
            self.session_id,
            self.data_dir,
            self.on_progress,
            self.on_finished
        )
        self.worker.start()

    def stop_upload(self):
        if self.worker:
            self.worker.stop()
        self.btn_scan.setEnabled(True)
        self.btn_upload.setEnabled(True)
        self.btn_stop.setEnabled(False)

    def on_progress(self, current, total, success, failed, latest_detail=None):
        # 发射信号到主线程（捕获可能的异常）
        try:
            self.progress_updated.emit(current, total, success, failed, latest_detail or {})
        except RuntimeError as e:
            # 页面已被删除，忽略错误
            print(f"进度更新失败（页面已关闭）: {e}")

    def _on_progress_signal(self, current: int, total: int, success: int, failed: int, latest_detail: dict):
        """在主线程中更新进度"""
        if total > 0:
            pct = int(current * 100 / total)
            self.progress_bar.setValue(pct)
        self.progress_label.setText(f"进度: {current}/{total} | 成功: {success} | 失败: {failed}")

        # 实时显示详情
        if latest_detail:
            row = self.detail_table.rowCount()
            self.detail_table.insertRow(row)
            self.detail_table.setItem(row, 0, QTableWidgetItem(latest_detail.get("time", "")))
            self.detail_table.setItem(row, 1, QTableWidgetItem(latest_detail.get("type", "")))

            if latest_detail.get("type") == "numeric":
                content = f"{latest_detail.get('sensor_id', '')}: {latest_detail.get('value', '')}"
            else:
                content = latest_detail.get("file", "")
            self.detail_table.setItem(row, 2, QTableWidgetItem(content))

            status = latest_detail.get("status", "")
            status_item = QTableWidgetItem("成功" if status == "success" else "失败")
            if status == "success":
                status_item.setBackground(QBrush(QColor(COLORS['status_ok'])))
            else:
                status_item.setBackground(QBrush(QColor(COLORS['status_bad'])))
            self.detail_table.setItem(row, 3, status_item)

            error = latest_detail.get("error", "")
            self.detail_table.setItem(row, 4, QTableWidgetItem(error))

            # 自动滚动到底部
            self.detail_table.scrollToBottom()

    def on_finished(self, results):
        # 发射信号到主线程（捕获可能的异常）
        try:
            self.upload_finished.emit(results)
        except RuntimeError as e:
            # 页面已被删除，忽略错误
            print(f"完成信号发送失败（页面已关闭）: {e}")

    def _on_finished_signal(self, results: dict):
        """在主线程中更新UI"""
        self.btn_scan.setEnabled(True)
        self.btn_upload.setEnabled(True)
        self.btn_stop.setEnabled(False)

        # 显示详情
        self.detail_table.setRowCount(0)
        details = results.get("details", [])

        if not details:
            self.detail_table.insertRow(0)
            self.detail_table.setItem(0, 0, QTableWidgetItem(""))
            self.detail_table.setItem(0, 1, QTableWidgetItem("无"))
            self.detail_table.setItem(0, 2, QTableWidgetItem("没有待上传的数据"))
            self.detail_table.setItem(0, 3, QTableWidgetItem(""))
            self.detail_table.setItem(0, 4, QTableWidgetItem(""))

        for detail in details:
            row = self.detail_table.rowCount()
            self.detail_table.insertRow(row)
            self.detail_table.setItem(row, 0, QTableWidgetItem(detail.get("time", "")))
            self.detail_table.setItem(row, 1, QTableWidgetItem(detail.get("type", "")))

            if detail.get("type") == "numeric":
                content = f"{detail.get('sensor_id', '')}: {detail.get('value', '')}"
            else:
                content = detail.get("file", "")
            self.detail_table.setItem(row, 2, QTableWidgetItem(content))

            status = detail.get("status", "")
            status_item = QTableWidgetItem("成功" if status == "success" else "失败")
            if status == "success":
                status_item.setBackground(QBrush(QColor(COLORS['status_ok'])))
            else:
                status_item.setBackground(QBrush(QColor(COLORS['status_bad'])))
            self.detail_table.setItem(row, 3, status_item)

            error = detail.get("error", "")
            self.detail_table.setItem(row, 4, QTableWidgetItem(error))


class BatchUploadEntryPage(QWidget):
    """批量上传入口：列出本地会话与待上传数量，选择后进入批量上传页。"""

    def __init__(self, main_window):
        super().__init__()
        self.main_window = main_window
        self.setObjectName("batchUploadEntryPage")
        self.setStyleSheet("QWidget#batchUploadEntryPage { background: transparent; }")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(*PAGE_MARGINS)
        layout.setSpacing(PAGE_SPACING)

        title = QLabel("批量上传")
        title.setObjectName("pageTitle")
        title.setStyleSheet(page_title_style())
        layout.addWidget(title)

        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["会话", "任务名", "待上传", "操作"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)  # type: ignore
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.doubleClicked.connect(lambda _index: self.open_selected())
        layout.addWidget(self.table, 1)

        actions = QHBoxLayout()
        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.setFixedHeight(32)
        self.btn_refresh.setStyleSheet(card_button_style("secondary"))
        self.btn_refresh.clicked.connect(self.refresh_sessions)
        actions.addWidget(self.btn_refresh)
        self.btn_open = QPushButton("进入批量上传")
        self.btn_open.setFixedHeight(32)
        self.btn_open.setStyleSheet(card_button_style("primary"))
        self.btn_open.clicked.connect(self.open_selected)
        actions.addWidget(self.btn_open)
        actions.addStretch()
        layout.addLayout(actions)

        self.refresh_sessions()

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
            pending = self._pending_count(name)
            mission_name = name
            try:
                meta = json.loads(Path(paths.meta_json(name)).read_text(encoding="utf-8"))
                mission_name = meta.get("mission_name") or name
            except (OSError, ValueError):
                pass
            rows.append({"id": name, "name": mission_name, "pending": pending})
        return rows

    @staticmethod
    def _pending_count(session_id: str) -> int:
        pending = len(pending_reports(session_id))
        csv_file = paths.data_csv(session_id)
        if os.path.isfile(csv_file):
            try:
                with open(csv_file, "r", encoding="utf-8") as stream:
                    for row in csv.DictReader(stream):
                        if row.get("is_uploaded", "False").strip().lower() != "true":
                            pending += 1
            except OSError:
                pass
        images_dir = paths.images_dir(session_id)
        status_file = paths.images_status_json(session_id)
        status = {}
        try:
            status = json.loads(Path(status_file).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        if os.path.isdir(images_dir):
            for name in os.listdir(images_dir):
                if name.lower().endswith((".jpg", ".png", ".jpeg")) \
                        and not status.get(name, {}).get("uploaded", False):
                    pending += 1
        return pending

    def refresh_sessions(self):
        rows = self._session_rows()
        self.table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            self.table.setItem(row_index, 0, QTableWidgetItem(row["id"]))
            self.table.setItem(row_index, 1, QTableWidgetItem(row["name"]))
            self.table.setItem(row_index, 2, QTableWidgetItem(str(row["pending"])))
            self.table.setItem(row_index, 3, QTableWidgetItem("双击或点「进入批量上传」"))

    # 类级别别名：进入页面时（MainWindow.on_page_enter）自动刷新待传数量。
    on_enter = refresh_sessions

    def open_selected(self):
        row = self.table.currentRow()
        if row < 0 or self.main_window is None:
            return
        task = {"id": self.table.item(row, 0).text(),
                "mission_name": self.table.item(row, 1).text()}
        self.main_window.show_batch_upload_page(task)


