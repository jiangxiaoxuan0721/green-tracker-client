"""
执行单元分配页面 - 将执行单元分配给任务
"""
import threading
from PyQt6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
                               QLabel, QTableWidget, QTableWidgetItem,
                               QHeaderView, QMessageBox, QCheckBox)
from PyQt6.QtCore import Qt, QThread, pyqtSignal
from PyQt6.QtGui import QColor
from device import scan_devices, get_device_state_manager, DeviceStatus


from ui.theme import LEGACY_COLORS as COLORS, card_button_style


class ScanDevicesThread(QThread):
    """设备扫描线程（失败时发 None，避免误清空设备列表）"""
    finished = pyqtSignal(object)
    progress = pyqtSignal(str)

    def __init__(self):
        super().__init__()

    def run(self):
        try:
            self.progress.emit("正在扫描局域网执行单元...")
            devices = scan_devices()
            self.finished.emit(devices)
        except Exception:
            self.finished.emit(None)


class DeviceAssignPage(QWidget):
    """执行单元分配页面"""

    device_assigned = pyqtSignal(str, str)

    def __init__(self, session_id: str, session_name: str, main_window, return_to: str = "monitor"):
        super().__init__()
        self.session_id = session_id
        self.session_name = session_name
        self.main_window = main_window
        self.return_to = return_to  # "home" 或 "monitor"
        self.device_manager = get_device_state_manager()
        self.scanned_devices = []
        self.selected_devices: set[str] = set()
        self._is_destroyed = False  # 防止销毁后回调
        self.thread = None  # type: ignore
        self.init_ui()
        self.refresh_devices()

    def closeEvent(self, a0):
        """页面关闭时清理资源，防止 deleteLater 后的回调崩溃"""
        self._is_destroyed = True
        if self.thread and self.thread.isRunning(): # type: ignore
            self.thread.quit() # type: ignore
            self.thread.wait() # type: ignore
        a0.accept() # type: ignore
    
    def init_ui(self):
        self.setObjectName("deviceAssignPage")
        layout = QVBoxLayout()
        layout.setContentsMargins(20, 20, 20, 20)

        # 标题栏
        title_layout = QHBoxLayout()

        self.page_title = QLabel(f"分配执行单元 - {self.session_name}")
        title_layout.addWidget(self.page_title)

        title_layout.addStretch()

        layout.addLayout(title_layout)

        # 操作按钮栏
        btn_bar = QHBoxLayout()

        self.btn_scan = QPushButton("扫描执行单元")
        self.btn_scan.setFixedHeight(36)
        self.btn_scan.setMinimumWidth(100)
        self.btn_scan.clicked.connect(self.start_scan)
        btn_bar.addWidget(self.btn_scan)

        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.setFixedHeight(36)
        self.btn_refresh.setMinimumWidth(100)
        self.btn_refresh.clicked.connect(self.refresh_devices)
        btn_bar.addWidget(self.btn_refresh)

        btn_bar.addStretch()

        # 已分配统计
        self.assigned_label = QLabel("已分配执行单元: 0")
        btn_bar.addWidget(self.assigned_label)

        layout.addLayout(btn_bar)

        # 设备列表表格
        self.device_table = QTableWidget()
        self.device_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.device_table.setColumnCount(6)
        self.device_table.setHorizontalHeaderLabels([
            "选择", "标识", "单元类型", "状态", "分配任务", "操作"
        ])

        header = self.device_table.horizontalHeader()
        header.setStretchLastSection(False) # type: ignore
        header.setMinimumHeight(40) # type: ignore
        header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch) # type: ignore
        header.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents) # type: ignore

        self.device_table.setAlternatingRowColors(True)
        self.device_table.verticalHeader().setDefaultSectionSize(36)

        layout.addWidget(self.device_table)

        # 确认按钮
        confirm_layout = QHBoxLayout()
        confirm_layout.addStretch()

        self.btn_confirm = QPushButton("确认分配")
        self.btn_confirm.setFixedHeight(40)
        self.btn_confirm.setMinimumWidth(120)
        self.btn_confirm.clicked.connect(self.confirm_assignment)
        confirm_layout.addWidget(self.btn_confirm)

        layout.addLayout(confirm_layout)
        self.setLayout(layout)
        self._apply_styles()

    def _apply_styles(self):
        """按当前主题 token 生成全部局部样式（主题切换时可重复调用）。"""
        self.setStyleSheet("QWidget#deviceAssignPage { background: transparent; }")
        self.page_title.setStyleSheet(
            f"font-size: 20px; font-weight: 600; color: {COLORS['text_primary']};")
        self.assigned_label.setStyleSheet(
            f"font-size: 14px; color: {COLORS['text_secondary']};")
        self.btn_scan.setStyleSheet(f"""
            QPushButton {{
                font-size: 14px;
                padding: 8px 16px;
                background-color: {COLORS['accent']};
                color: {COLORS['text_on_accent']};
                border: 2px solid {COLORS['accent']};
                border-radius: 4px;
            }}
            QPushButton:hover {{ background-color: {COLORS['accent_hover']}; }}
            QPushButton:disabled {{ background-color: {COLORS['border']}; }}
        """)
        self.btn_refresh.setStyleSheet(f"""
            QPushButton {{
                font-size: 14px;
                padding: 8px 16px;
                background-color: {COLORS['card']};
                color: {COLORS['text_primary']};
                border: 2px solid {COLORS['border']};
                border-radius: 4px;
            }}
            QPushButton:hover {{ background-color: {COLORS['bg']}; border-color: {COLORS['accent']}; }}
        """)
        self.btn_confirm.setStyleSheet(f"""
            QPushButton {{
                font-size: 14px;
                font-weight: 600;
                padding: 10px 24px;
                background-color: {COLORS['success']};
                color: {COLORS['text_on_accent']};
                border: 2px solid {COLORS['success']};
                border-radius: 4px;
            }}
            QPushButton:hover {{ background-color: {COLORS['success']}; }}
        """)
        header = self.device_table.horizontalHeader()
        header.setStyleSheet( # type: ignore
            f"""QHeaderView::section {{
                background-color: {COLORS['card']};
                color: {COLORS['text_primary']};
                font-size: 14px;
                font-weight: 600;
                border: 2px solid {COLORS['border']};
                padding: 8px;
            }}
        """)

        self.device_table.setStyleSheet(f"""
            QTableWidget {{
                background-color: {COLORS['card']};
                border: 2px solid {COLORS['border']};
                border-radius: 4px;
                gridline-color: {COLORS['border']};
                color: {COLORS['text_primary']};
            }}
            QTableWidget::item {{
                padding: 8px;
                color: {COLORS['text_primary']};
            }}
            QTableWidget::item:alternate {{
                background-color: {COLORS['bg']};
            }}
        """)

    def refresh_theme(self):
        """主题切换钩子：重新生成局部样式并重绘状态列配色。"""
        if self._is_destroyed:
            return
        self._apply_styles()
        self.refresh_devices()

    def start_scan(self):
        """开始扫描执行单元"""
        self.btn_scan.setEnabled(False)

        self.thread = ScanDevicesThread() # type: ignore
        self.thread.progress.connect( # type: ignore
            lambda msg: None,
            Qt.ConnectionType.QueuedConnection
        ) # type: ignore
        self.thread.finished.connect( # type: ignore
            self.on_scan_finished,
            Qt.ConnectionType.QueuedConnection
        ) # type: ignore
        self.thread.start() # type: ignore
    
    def on_scan_finished(self, devices):
        """扫描完成"""
        self.btn_scan.setEnabled(True)
        if devices is None:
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
        self.device_manager.prune_discovered_devices(
            [device["ip"] for device in devices]
        )

        self.refresh_devices()
    
    def refresh_devices(self):
        """刷新执行单元列表"""
        # 页面已销毁时直接返回，避免访问已释放的 C++ 对象
        if self._is_destroyed:
            return

        # 确保虚拟单元已注册
        try:
            from device.runtime import get_data_sensor
            gen = get_data_sensor()
            if gen is not None:
                gen.ensure_registered()
        except Exception:
            pass
        # 如果有扫描线程正在运行，先不刷新
        if self.thread and self.thread.isRunning(): # type: ignore
            return

        # 只显示空闲执行单元
        devices = self.device_manager.get_all_devices(status_filter=DeviceStatus.IDLE)

        # 同时获取当前任务的已分配设备
        session_devices = self.device_manager.get_session_devices(self.session_id)
        assigned_ips = {d.ip for d in session_devices}

        # 合并显示：空闲执行单元 + 当前任务的已分配执行单元
        all_ips = {d.ip for d in devices} | assigned_ips
        all_devices = []
        for ip in all_ips:
            if ip in assigned_ips:
                # 已分配的执行单元
                for sd in session_devices:
                    if sd.ip == ip:
                        all_devices.append(sd)
                        break
            else:
                # 空闲设备
                for d in devices:
                    if d.ip == ip:
                        all_devices.append(d)
                        break

        # 清空表格以断开所有旧的信号连接
        self.device_table.clearContents()
        self.device_table.setRowCount(len(all_devices))
        # 已分配单元默认选中；保留用户手动勾选且仍在列表中的单元
        still_listed = {d.ip for d in all_devices}
        self.selected_devices = assigned_ips | (self.selected_devices & still_listed)

        for row, device in enumerate(all_devices):
            # 选择框
            checkbox = QCheckBox()
            checkbox.setChecked(device.ip in assigned_ips)
            # 已分配行保持可勾选（取消勾选 = 确认分配时取消分配）
            checkbox.setEnabled(device.status == DeviceStatus.IDLE
                                or device.ip in assigned_ips)
            checkbox.stateChanged.connect(
                lambda state, ip=device.ip: self.on_checkbox_changed(ip, state)
            )
            self.device_table.setCellWidget(row, 0, checkbox)
            
            # 标识（IP 或虚拟单元 ID）
            display_id = device.ip
            self.device_table.setItem(row, 1, QTableWidgetItem(display_id))
            
            # 设备类型
            self.device_table.setItem(row, 2, QTableWidgetItem(device.device_type))
            
            # 状态
            status_item = QTableWidgetItem()
            if device.ip in assigned_ips:
                status_item.setText("已分配")
                status_item.setBackground(QColor(COLORS['accent']))
                status_item.setForeground(QColor(COLORS['text_on_accent']))
            elif device.status == DeviceStatus.IDLE:
                status_item.setText("空闲")
                status_item.setBackground(QColor(COLORS['success']))
                status_item.setForeground(QColor(COLORS['text_on_accent']))
            else:
                status_item.setForeground(QColor(COLORS['text_primary']))
            self.device_table.setItem(row, 3, status_item)
            
            # 分配任务
            if device.assigned_session_id:
                self.device_table.setItem(row, 4, QTableWidgetItem(device.assigned_session_id))
            elif device.ip in assigned_ips:
                self.device_table.setItem(row, 4, QTableWidgetItem(self.session_name))
            else:
                self.device_table.setItem(row, 4, QTableWidgetItem("-"))

            # 操作：已分配的单元提供取消分配按钮（居中、留边距）
            if device.ip in assigned_ips:
                unassign_btn = QPushButton("取消分配")
                unassign_btn.setFixedHeight(26)
                unassign_btn.setFixedWidth(88)
                unassign_btn.setStyleSheet(card_button_style("danger"))
                unassign_btn.clicked.connect(
                    lambda checked=False, ip=device.ip: self.unassign_one(ip))
                wrapper = QWidget()
                wrapper_layout = QHBoxLayout(wrapper)
                wrapper_layout.setContentsMargins(8, 2, 8, 2)
                wrapper_layout.addWidget(unassign_btn)
                self.device_table.setCellWidget(row, 5, wrapper)
            else:
                self.device_table.removeCellWidget(row, 5)
        
        # 更新统计标签
        self.assigned_label.setText(f"已分配执行单元: {len(assigned_ips)}")
    
    def unassign_one(self, ip: str):
        """取消单个执行单元的分配。"""
        if self._is_destroyed:
            return
        success = self.device_manager.unassign_device(ip)
        if not success:
            QMessageBox.warning(self, "失败", f"执行单元 {ip} 取消分配失败")
            return
        self.selected_devices.discard(ip)
        self.assigned_label.setText(f"已分配执行单元: {len(self.selected_devices)}")
        self.refresh_devices()

    def on_checkbox_changed(self, ip: str, state: int):
        """复选框状态改变"""
        if self._is_destroyed:
            return
        if state == 2:  # 选中
            self.selected_devices.add(ip)
        else:  # 取消选中
            self.selected_devices.discard(ip)
        
        self.assigned_label.setText(f"已分配执行单元: {len(self.selected_devices)}")
    
    def confirm_assignment(self):
        """确认分配"""
        if not self.selected_devices:
            QMessageBox.warning(self, "提示", "请选择要分配的执行单元")
            return

        # 获取当前任务的已分配设备
        session_devices = self.device_manager.get_session_devices(self.session_id)
        current_assigned = {d.ip for d in session_devices}

        # 取消不再选中的设备
        for ip in current_assigned:
            if ip not in self.selected_devices:
                self.device_manager.unassign_device(ip)

        # 分配新选中的设备
        for ip in self.selected_devices:
            if ip not in current_assigned:
                success = self.device_manager.assign_device_to_session(
                    ip, self.session_id, self.session_name
                )
                if not success:
                    QMessageBox.warning(self, "错误", f"执行单元 {ip} 分配失败")

        QMessageBox.information(self, "成功", f"已分配 {len(self.selected_devices)} 个执行单元到任务")

        # 延迟刷新，使用安全回调避免页面销毁后访问已释放对象
        from PyQt6.QtCore import QTimer
        QTimer.singleShot(100, self._safe_refresh)

        # 发射信号通知其他页面
        for ip in self.selected_devices:
            self.device_assigned.emit(self.session_id, ip)

    def _safe_refresh(self):
        """安全的延迟刷新回调，防止页面销毁后访问已释放的 C++ 对象"""
        if not self._is_destroyed:
            self.refresh_devices()
