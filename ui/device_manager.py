"""
执行单元管理页面 - 管理已发现的执行单元
"""
import os
import threading
from typing import Optional
from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
                               QLabel, QTableWidget, QTableWidgetItem,
                               QHeaderView, QMessageBox, QProgressBar,
                               QDialog, QDialogButtonBox, QScrollArea, QFrame, QGridLayout)
from PyQt6.QtCore import Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QPalette
from device import scan_devices, get_device_state_manager, DeviceStatus


from ui.theme import (
    CARD_GRID_SPACING,
    CARD_HEIGHT,
    CARD_PADDING,
    CARD_SPACING,
    ComboBox,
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
)


class ScanDevicesThread(QThread):
    """执行单元扫描线程（失败时发 None，避免误清空设备列表）"""
    finished = pyqtSignal(object)
    progress = pyqtSignal(str)

    def __init__(self):
        super().__init__()

    def run(self):
        try:
            self.progress.emit("正在扫描局域网设备...")
            devices = scan_devices()
            self.finished.emit(devices)
        except Exception:
            self.finished.emit(None)


class HealthCheckThread(QThread):
    """后台 TCP 探测线程：主动检测所有设备在线状态"""
    results = pyqtSignal(dict)  # {ip: bool}

    def __init__(self, device_manager):
        super().__init__()
        self.device_manager = device_manager
        self._running = True

    def run(self):
        while self._running:
            try:
                result = self.device_manager.health_check_all(timeout=0.5)
                self.results.emit(result)
            except Exception:
                pass
            # 每 5 秒探测一轮
            self.msleep(5000)

    def stop(self):
        self._running = False


class DeviceManagerPage(QWidget):
    """执行单元管理页面（TCP 主动探测 + MQTT 信号辅助）"""

    def __init__(self, main_window):
        super().__init__()
        self.main_window = main_window
        self.device_manager = get_device_state_manager()
        self.scanned_devices = []
        self._unit_cards: list[QFrame] = []
        self._grid_cols = 2
        self.thread = None  # type: ignore
        self._health_thread: Optional[HealthCheckThread] = None
        self.init_ui()

        # ===== MQTT 信号（辅助：其他设备通过 MQTT 上报时立即感知）=====
        try:
            from mqtt import MQTTService
            svc = MQTTService.get_instance()
            svc.signals.device_heartbeat.connect(self._on_peer_heartbeat)
            svc.signals.device_offline.connect(self._on_peer_offline)
        except Exception:
            pass

        # 初始加载
        self.refresh_devices()

        # ===== 核心：TCP 探测后台线程 =====
        self._health_thread = HealthCheckThread(self.device_manager)
        self._health_thread.results.connect(self._on_health_results)
        self._health_thread.start()

    def closeEvent(self, a0):
        """页面关闭时清理资源"""
        # 停止 TCP 探测线程
        if self._health_thread and self._health_thread.isRunning():
            self._health_thread.stop()
            self._health_thread.wait(3000)
        # 停止扫描线程
        if self.thread and self.thread.isRunning():  # type: ignore
            self.thread.quit()  # type: ignore
            self.thread.wait()  # type: ignore
        a0.accept()  # type: ignore
    
    def init_ui(self):
        self.setObjectName("deviceManagerPage")
        self.setStyleSheet("QWidget#deviceManagerPage { background: transparent; }")
        layout = QVBoxLayout()
        layout.setContentsMargins(*PAGE_MARGINS)
        layout.setSpacing(PAGE_SPACING)

        # 标题栏
        title_layout = QHBoxLayout()

        page_title = QLabel("执行单元管理")
        page_title.setObjectName("pageTitle")
        page_title.setStyleSheet(page_title_style())
        title_layout.addWidget(page_title)

        title_layout.addStretch()

        layout.addLayout(title_layout)

        # 操作按钮栏
        btn_bar = QHBoxLayout()
        btn_bar.setSpacing(8)

        self.btn_scan = QPushButton("扫描执行单元")
        self.btn_scan.setFixedHeight(32)
        self.btn_scan.setMinimumWidth(100)
        self.btn_scan.setStyleSheet(card_button_style("primary"))
        self.btn_scan.clicked.connect(self.start_scan)
        btn_bar.addWidget(self.btn_scan)

        self.btn_refresh = QPushButton("刷新状态")
        self.btn_refresh.setFixedHeight(32)
        self.btn_refresh.setMinimumWidth(92)
        self.btn_refresh.setStyleSheet(card_button_style("secondary"))
        self.btn_refresh.clicked.connect(self.refresh_devices)
        btn_bar.addWidget(self.btn_refresh)

        btn_bar.addStretch()

        # 执行单元统计
        self.stats_label = QLabel("执行单元总数: 0 | 空闲: 0 | 忙碌: 0")
        self.stats_label.setObjectName("cardMeta")
        self.stats_label.setStyleSheet(card_meta_style())
        btn_bar.addWidget(self.stats_label)

        layout.addLayout(btn_bar)

        # 进度条
        self.progress_bar = QProgressBar()
        self.progress_bar.setVisible(False)
        self.progress_bar.setStyleSheet(f"""
            QProgressBar {{
                border: 1px solid {COLORS['border']};
                border-radius: 4px;
                text-align: center;
                height: 8px;
            }}
            QProgressBar::chunk {{
                background-color: {COLORS['accent']};
                border-radius: 3px;
            }}
        """)
        layout.addWidget(self.progress_bar)

        # 滚动区域
        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setStyleSheet(
            "QScrollArea { background-color: transparent; border: none; }"
        )

        # 卡片容器
        self.cards_container = QWidget()
        self.cards_container.setObjectName("cardContainer")
        self.cards_container.setStyleSheet(
            "QWidget#cardContainer { background-color: transparent; }"
        )

        # 使用 Grid 布局，每行 2 列，从左上到右下排列
        self.cards_grid = QGridLayout()
        self.cards_grid.setSpacing(CARD_GRID_SPACING)
        self.cards_grid.setContentsMargins(0, 0, 0, 0)
        # 设置列均匀分配
        self.cards_grid.setColumnStretch(0, 1)
        self.cards_grid.setColumnStretch(1, 1)
        self.cards_grid.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.cards_container.setLayout(self.cards_grid)
        self.scroll_area.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.scroll_area.setWidget(self.cards_container)
        layout.addWidget(self.scroll_area)
        self.setLayout(layout)
    
    def _on_peer_heartbeat(self, device_id: str, status_dict: dict):
        """MQTT 信号：其他设备上线心跳 → 立即注册/更新 + 刷新 UI"""
        ip = status_dict.get("ip", device_id)
        # 注册或更新设备（写内存缓存，O(1)）
        self.device_manager.register_device(
            ip=ip,
            device_type=status_dict.get("device_type", "MQTT Device"),
        )
        self.refresh_devices()

    def _on_peer_offline(self, device_id: str):
        """MQTT 信号：其他设备 LWT 离线 → 从内存缓存移除 + 刷新 UI"""
        data = self.device_manager._cache
        # 查找匹配的设备（按 ip 或 device_id 字段）
        target_ip = None
        for ip, d in data.get("devices", {}).items():
            if ip == device_id or d.get("device_id") == device_id:
                target_ip = ip
                break

        if target_ip:
            session_id = data["devices"][target_ip].get("assigned_session_id")
            if session_id and session_id in data.get("sessions", {}):
                data["sessions"][session_id]["devices"] = [
                    d for d in data["sessions"][session_id].get("devices", [])
                    if d != target_ip
                ]
            del data["devices"][target_ip]
            print(f"[设备离线] 已移除: {target_ip} (device_id={device_id})")

        self.refresh_devices()

    def _on_health_results(self, results: dict):
        """TCP 探测结果：立即处理离线/上线状态变化"""
        data = self.device_manager._cache
        changed = False

        for ip, online in results.items():
            device = data.get("devices", {}).get(ip)
            if not device:
                continue
            if online:
                # 设备在线：确保在缓存中（如果之前被移除则重新注册）
                if ip not in data["devices"]:
                    self.device_manager.register_device(
                        ip=ip,
                        device_type=device.get("device_type", "Unknown Device"),
                    )
                    changed = True
            else:
                # 设备离线：从缓存中移除
                session_id = device.get("assigned_session_id")
                if session_id and session_id in data.get("sessions", {}):
                    data["sessions"][session_id]["devices"] = [
                        d for d in data["sessions"][session_id].get("devices", [])
                        if d != ip
                    ]
                del data["devices"][ip]
                changed = True

        # 仅在有变化时刷新 UI（避免不必要的重绘）
        if changed:
            self.refresh_devices()

    def on_enter(self):
        self.on_page_show()

    def on_page_show(self):
        """页面显示时刷新执行单元状态"""
        self.refresh_devices()
    
    def start_scan(self):
        """开始扫描执行单元"""
        self.btn_scan.setEnabled(False)
        self.progress_bar.setVisible(True)
        self.progress_bar.setRange(0, 0)  # 不确定进度

        self.thread = ScanDevicesThread() # type: ignore
        self.thread.finished.connect(self.on_scan_finished) # type: ignore
        # 使用 Qt.ConnectionType.BlockingQueuedConnection 确保信号安全
        self.thread.progress.connect( # type: ignore
            self.on_scan_progress,
            Qt.ConnectionType.QueuedConnection
        ) # type: ignore
        self.thread.start() # type: ignore
    
    def on_scan_progress(self, message):
        self.progress_bar.setFormat(message)
    
    def on_scan_finished(self, devices):
        """扫描完成"""
        self.btn_scan.setEnabled(True)
        self.progress_bar.setVisible(False)
        if devices is None:
            self.on_scan_progress("扫描失败，保留已有执行单元")
            return

        self.scanned_devices = devices

        # 注册发现的设备
        for device in devices:
            self.device_manager.register_device(
                ip=device["ip"],
                device_type=device.get("type", "Unknown Device"),
                mac=device.get("mac"),
                hostname=device.get("hostname")
            )

        # 清理上次扫描残留、本次未发现且未分配的执行单元
        removed = self.device_manager.prune_discovered_devices(
            [device["ip"] for device in devices]
        )
        if removed:
            print(f"[扫描器] 清理未再发现的执行单元: {removed}")

        # 扫描完成后自动刷新状态
        self.refresh_devices()
        
    def build_unit_cards(self):
        """按统一卡片样式重绘执行单元列表。"""
        from ui.theme import tokens
        t = tokens()
        try:
            grid = self.cards_grid
        except Exception:
            holder = QWidget()
            grid = QGridLayout(holder)
            self.cards_grid = grid

        while self.cards_grid.count():
            item = self.cards_grid.takeAt(0)
            widget = item.widget()
            if widget:
                widget.deleteLater()

        try:
            manager = self.device_manager
        except Exception:
            manager = get_device_state_manager()
        devices = manager.get_all_devices()
        for index, device in enumerate(devices):
            status = getattr(device.status, "value", device.status)
            card = QFrame()
            card.setObjectName("deviceCard")
            apply_card_bounds(card)
            card.setStyleSheet(card_style("deviceCard"))
            layout = QVBoxLayout(card)
            layout.setContentsMargins(*CARD_PADDING)
            layout.setSpacing(CARD_SPACING)
            title = QLabel(device.ip)
            title.setObjectName("cardTitle")
            title.setStyleSheet(card_title_style())
            meta = QLabel(device.device_type or "Unknown Device")
            meta.setObjectName("cardMeta")
            meta.setStyleSheet(card_meta_style())
            badge = QLabel(str(status))
            badge.setObjectName("cardBadge")
            badge.setStyleSheet(badge_style("muted"))
            layout.addWidget(title)
            layout.addWidget(meta)
            layout.addWidget(badge)
            self.cards_grid.addWidget(card, index // 2, index % 2)

    def _available_grid_width(self) -> int:
        scroll = getattr(self, "scroll_area", None)
        if scroll is not None:
            vw = scroll.viewport().width()
            if vw > 0:
                return vw
        return max(0, self.width() - 40)

    def _relayout_cards(self) -> None:
        cards = getattr(self, "_unit_cards", None)
        if cards is None or not hasattr(self, "cards_grid"):
            return
        self._grid_cols = reflow_card_grid(
            self.cards_grid, cards, self._available_grid_width()
        )

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "cards_grid") and getattr(self, "_unit_cards", None) is not None:
            cols = responsive_card_columns(self._available_grid_width())
            if cols != getattr(self, "_grid_cols", 2):
                self._relayout_cards()

    def _refresh_devices_immediate(self):
        """立即刷新执行单元列表（读内存缓存，无磁盘 I/O）"""
        devices = self.device_manager.get_all_devices()

        # 清理超时设备
        cleaned = self.device_manager.cleanup_stale_devices(offline_threshold_hours=24)
        if cleaned > 0:
            devices = self.device_manager.get_all_devices()

        # 清空卡片网格
        while self.cards_grid.count():
            item = self.cards_grid.takeAt(0)
            widget = item.widget() # type: ignore
            if widget:
                widget.deleteLater()

        # 统计数据
        idle_count = 0
        busy_count = 0
        assigned_count = 0

        self._unit_cards = []
        for device in devices:
            card = self._create_device_card(device)
            self._unit_cards.append(card)

            # 统计
            if device.status == DeviceStatus.IDLE:
                idle_count += 1
            elif device.status == DeviceStatus.BUSY:
                busy_count += 1
            else:
                assigned_count += 1

        self._grid_cols = reflow_card_grid(
            self.cards_grid, self._unit_cards, self._available_grid_width()
        )

        # 更新统计标签
        self.stats_label.setText(
            f"执行单元总数: {len(devices)} | 空闲: {idle_count} | 已分配: {assigned_count} | 忙碌: {busy_count}"
        )

    def _create_device_card(self, device):
        """创建执行单元卡片"""
        is_virtual = getattr(device, 'is_virtual', False)

        card = QFrame()
        card.setFrameStyle(QFrame.Shape.NoFrame)
        apply_card_bounds(card)
        object_name = "virtualUnitCard" if is_virtual else "deviceCard"
        card.setObjectName(object_name)
        card.setStyleSheet(card_style(object_name))

        layout = QVBoxLayout()
        layout.setContentsMargins(*CARD_PADDING)
        layout.setSpacing(CARD_SPACING)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)

        # 状态语义
        if device.status == DeviceStatus.IDLE:
            status_tone = "success"
            status_text = "空闲"
        elif device.status == DeviceStatus.BUSY:
            status_tone = "warning"
            status_text = "忙碌"
        else:
            status_tone = "accent"
            status_text = "已分配"

        # 第一行：标识 + 状态徽章
        title_layout = QHBoxLayout()
        title_layout.setContentsMargins(0, 0, 0, 0)
        title_layout.setSpacing(8)

        ip_label = ElidedLabel(device.ip)
        ip_label.setObjectName("cardTitle")
        ip_label.setStyleSheet(card_title_style())
        title_layout.addWidget(ip_label, 1)

        status_badge = QLabel(status_text)
        status_badge.setObjectName("cardBadge")
        status_badge.setStyleSheet(badge_style(status_tone))
        title_layout.addWidget(status_badge)

        layout.addLayout(title_layout)

        # 第二行：单元类型 + 分配任务（单行元信息，与任务/算法卡一致）
        meta_parts = [device.device_type or "Unknown Device"]
        if device.assigned_session_id:
            meta_parts.append(f"任务: {device.assigned_session_id}")
        meta_label = ElidedLabel(" · ".join(meta_parts))
        meta_label.setObjectName("cardMeta")
        meta_label.setStyleSheet(card_meta_style())
        layout.addWidget(meta_label)

        layout.addStretch()

        # 第三行：操作按钮栏
        btn_layout = QHBoxLayout()
        btn_layout.setContentsMargins(0, 0, 0, 0)
        btn_layout.setSpacing(8)

        if device.status == DeviceStatus.IDLE or device.status == DeviceStatus.ASSIGNED:
            btn_switch = QPushButton("切换任务")
            btn_switch.setFixedHeight(30)
            btn_switch.setMinimumWidth(76)
            btn_switch.setStyleSheet(card_button_style("secondary"))
            btn_switch.clicked.connect(
                lambda checked, ip=device.ip: self.switch_task_for_device(ip)
            )
            btn_layout.addWidget(btn_switch)

        if device.assigned_session_id and device.status != DeviceStatus.BUSY:
            btn_unassign = QPushButton("取消分配")
            btn_unassign.setFixedHeight(30)
            btn_unassign.setMinimumWidth(76)
            btn_unassign.setStyleSheet(card_button_style("secondary"))
            btn_unassign.clicked.connect(
                lambda checked, ip=device.ip: self.unassign_device(ip)
            )
            btn_layout.addWidget(btn_unassign)

        btn_layout.addStretch()
        layout.addLayout(btn_layout)

        card.setLayout(layout)
        return card

    def refresh_devices(self):
        """刷新执行单元列表"""
        # 如果有扫描线程正在运行，先不刷新
        if self.thread and self.thread.isRunning(): # type: ignore
            return

        # 确保虚拟执行单元已注册
        try:
            from device.runtime import get_data_sensor
            gen = get_data_sensor()
            if gen is not None:
                gen.ensure_registered()
        except Exception:
            pass

        self._refresh_devices_immediate()
    
    def unassign_device(self, ip: str):
        """取消执行单元分配"""
        reply = QMessageBox.question(
            self,
            "确认取消分配",
            f"确定要取消执行单元 {ip} 的任务分配吗？",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
        )

        if reply == QMessageBox.StandardButton.Yes:
            success = self.device_manager.unassign_device(ip)
            if success:
                QMessageBox.information(self, "成功", f"执行单元 {ip} 已取消分配")
                # 延迟刷新，避免在消息框显示时刷新
                from PyQt6.QtCore import QTimer
                QTimer.singleShot(100, self.refresh_devices)
            else:
                QMessageBox.warning(self, "失败", f"取消分配失败")

    def switch_task_for_device(self, ip: str):
        """为执行单元切换任务（仅允许选择云端API返回的真实任务）"""
        # 从 MainWindow 获取云端缓存的实时任务列表
        cloud_tasks = self.main_window.get_cloud_tasks()

        if not cloud_tasks:
            QMessageBox.information(
                self, "提示",
                "当前没有可用的云端任务，请先在主页点击「获取可用任务」联网同步。"
            )
            return

        # 构建 {session_id: session_name} 映射
        cloud_task_map = {
            t.get("id", ""): t.get("mission_name", "未命名")
            for t in cloud_tasks if t.get("id")
        }

        # 创建任务选择对话框
        dialog = QDialog(self)
        dialog.setWindowTitle(f"切换任务 - {ip}")
        dialog.setWindowFlags(
            Qt.WindowType.Dialog
            | Qt.WindowType.CustomizeWindowHint
            | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowCloseButtonHint  # 不提供最小化，避免模态卡死
        )
        dialog.setModal(True)
        dialog.setMinimumWidth(400)

        layout = QVBoxLayout()
        layout.setSpacing(12)
        layout.setContentsMargins(20, 20, 20, 20)

        # 当前执行单元信息
        device = self.device_manager.get_device(ip)
        current_task = device.assigned_session_id if device else None

        info_label = QLabel()
        if current_task:
            session_name = cloud_task_map.get(current_task, current_task)
            info_label.setText(f"当前任务: {session_name}")
        else:
            info_label.setText("当前状态: 空闲")
        info_label.setStyleSheet(f"font-size: 14px; font-weight: 600; color: {COLORS['text_primary']}; margin-bottom: 4px;")
        layout.addWidget(info_label)

        prompt_label = QLabel("选择要分配的任务:")
        prompt_label.setStyleSheet(f"font-size: 13px; color: {COLORS['text_secondary']};")
        layout.addWidget(prompt_label)

        # 任务下拉框
        combo = ComboBox()
        combo.setFixedHeight(38)
        combo.setStyleSheet(f"""
            QComboBox {{
                font-size: 14px;
                background-color: {COLORS['card']};
                color: {COLORS['text_primary']};
                border: 2px solid {COLORS['border']};
                border-radius: 6px;
                padding: 6px 10px;
            }}
            QComboBox:hover {{
                border-color: {COLORS['accent']};
            }}
            QComboBox:focus {{
                border-color: {COLORS['accent']};
            }}
            QComboBox::drop-down {{
                border: none;
            }}
            QComboBox QAbstractItemView {{
                background-color: {COLORS['card']};
                color: {COLORS['text_primary']};
                border: 1px solid {COLORS['border']};
                border-radius: 6px;
                outline: 0;
                selection-background-color: {COLORS['accent']};
                selection-color: {COLORS['text_on_accent']};
                font-size: 14px;
            }}
        """)
        for session_id, session_name in cloud_task_map.items():
            combo.addItem(f"{session_name} ({session_id})", session_id)
        layout.addWidget(combo)

        # 如果设备已分配，选中当前任务
        if current_task:
            index = combo.findData(current_task)
            if index >= 0:
                combo.setCurrentIndex(index)

        # 按钮栏
        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.setStyleSheet(f"""
            QDialogButtonBox QPushButton {{
                font-size: 13px;
                font-weight: 500;
                padding: 4px 16px;
                background-color: {COLORS['card']};
                color: {COLORS['text_primary']};
                border: 2px solid {COLORS['border']};
                border-radius: 6px;
            }}
            QDialogButtonBox QPushButton:hover {{
                background-color: {COLORS['bg']};
                border-color: {COLORS['accent']};
            }}
        """)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)

        dialog.setLayout(layout)

        # 显示对话框
        if dialog.exec() == QDialog.DialogCode.Accepted:
            new_session_id = combo.currentData()
            if not new_session_id:
                QMessageBox.warning(self, "错误", "请选择一个任务")
                return

            # 取消原有分配
            if current_task:
                self.device_manager.unassign_device(ip)

            # 分配到新任务（使用云端任务信息）
            session_name = cloud_task_map.get(new_session_id, new_session_id)
            success = self.device_manager.assign_device_to_session(ip, new_session_id, session_name)

            if success:
                QMessageBox.information(self, "成功", f"执行单元 {ip} 已切换到任务 {session_name}")
                from PyQt6.QtCore import QTimer
                QTimer.singleShot(100, self.refresh_devices)
            else:
                QMessageBox.warning(self, "失败", f"切换任务失败，执行单元可能正忙碌")

