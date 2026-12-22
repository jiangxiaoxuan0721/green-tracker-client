#!/usr/bin/env python3
"""
MQTT 远程控制调试面板。

功能：
  - 实时连接状态指示
  - 心跳/状态上报日志
  - 命令收发历史
  - 手动执行测试命令（本地直调）
  - 设备信息展示
  - 已注册命令列表（含指令详情与参数表单）

模块化设计：可作为独立 QWidget 嵌入任何 QStackedWidget / QDockWidget。
"""

import json
from datetime import datetime

from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,
    QTextEdit, QLineEdit, QTabWidget,
    QSplitter, QFrame, QListWidgetItem, QListWidget, QSizePolicy,
    QFormLayout, QStackedWidget, QScrollArea,
)
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QColor, QTextOption

from api.cloud_state import get_cloud_state
from mqtt.manager import MQTTService


# ============================================================
# 样式常量
# ============================================================

from ui.theme import ComboBox, ElidedLabel, LEGACY_COLORS as C

def _panel_style() -> str:
    """根据当前主题 token 生成面板样式（主题切换后重新生成，避免颜色被固化）。"""
    return f"""
        QWidget#MqttPanel {{ background: transparent; }}
        QLabel {{ color: {C['text']}; font-size: 13px; }}
        QToolTip {{
            background-color: {C['card']};
            color: {C['text']};
            border: 1px solid {C['accent']};
            padding: 6px 10px;
        }}
        QLabel#pageTitle {{
            color: {C['text']};
            font-size: 20px;
            font-weight: 600;
        }}
        QLabel#cardTitle {{
            color: {C['text']};
            font-size: 15px;
            font-weight: 600;
        }}
        QLabel#fieldLabel {{
            color: {C['text_sub']};
            font-size: 13px;
            min-width: 88px;
        }}
        QLabel#infoValue {{
            color: {C['text']};
            font-weight: 500;
            background-color: transparent;
            border: none;
        }}
        QLabel#resultLabel {{
            color: {C['text_sub']};
            font-size: 13px;
            margin-top: 4px;
        }}
        QFrame#mqttCard {{
            background-color: {C['glass_card']};
            border: 1px solid {C['glass_border']};
            border-radius: 10px;
        }}
        QPushButton {{
            font-size: 13px;
            font-weight: 500;
            padding: 7px 16px;
            border-radius: 8px;
            border: 1px solid {C['border']};
            background-color: {C['card']};
            color: {C['text']};
        }}
        QPushButton:hover {{
            border-color: {C['accent']};
            background-color: {C['surface_alt']};
        }}
        QPushButton:pressed {{ background-color: {C['surface_alt']}; }}
        QPushButton[variant="primary"] {{
            background-color: {C['accent']};
            color: {C['text_on_accent']};
            border: 1px solid {C['accent']};
        }}
        QPushButton[variant="primary"]:hover {{
            background-color: {C['accent_hover']};
            border-color: {C['accent_hover']};
        }}
        QPushButton[variant="danger"] {{
            background-color: {C['danger']};
            color: {C['text_on_accent']};
            border: 1px solid {C['danger']};
        }}
        QPushButton[variant="danger"]:hover {{
            background-color: {C['danger']};
            border-color: {C['danger']};
        }}
        QLineEdit, QComboBox {{
            font-size: 13px;
            padding: 7px 10px;
            border: 1px solid {C['border']};
            border-radius: 8px;
            background-color: {C['card']};
            color: {C['text']};
        }}
        QLineEdit:focus, QComboBox:focus {{ border-color: {C['accent']}; }}
        /* 下拉列表是独立的弹出窗口，不会继承 QComboBox 自身的前景色。
           Windows 深色主题下 Qt 6.5+ 会给出白色前景，与这里的浅色卡片背景
           重合导致文字几乎不可见（Linux 桌面默认浅色，故不暴露），
           因此必须显式指定项的前景色与选中态。 */
        QComboBox QAbstractItemView {{
            background-color: {C['card']};
            color: {C['text']};
            selection-background-color: {C['accent']};
            selection-color: {C['text_on_accent']};
            border: 1px solid {C['border']};
            border-radius: 6px;
            outline: 0;
        }}
        QComboBox::item {{
            background-color: {C['card']};
            color: {C['text']};
            padding: 6px 8px;
        }}
        QComboBox::item:selected {{
            background-color: {C['accent']};
            color: {C['text_on_accent']};
        }}
        QTextEdit, QListWidget {{
            font-family: 'JetBrains Mono', 'Consolas', 'Monospace';
            font-size: 12px;
            border: 1px solid {C['border']};
            border-radius: 8px;
            background-color: {C['card']};
            color: {C['text']};
            padding: 6px;
        }}
        QTextEdit#resultView {{
            background-color: {C['log_bg']};
            color: {C['log_text']};
            border: 1px solid {C['log_border']};
            border-radius: 8px;
            padding: 8px;
        }}
        QListWidget::item {{ padding: 6px 8px; border-radius: 6px; }}
        QListWidget::item:hover {{ background-color: {C['surface_alt']}; }}
        QListWidget::item:selected {{
            background-color: {C['accent']};
            color: {C['text_on_accent']};
        }}
        QTabWidget::pane {{ border: none; background: transparent; }}
        QTabBar::tab {{
            background: transparent;
            color: {C['text_sub']};
            padding: 8px 18px;
            margin-right: 4px;
            border-radius: 8px;
            font-size: 13px;
            font-weight: 600;
        }}
        QTabBar::tab:hover {{
            color: {C['text']};
            background-color: {C['surface_alt']};
        }}
        QTabBar::tab:selected {{
            color: {C['accent']};
            background-color: {C['surface_alt']};
        }}
    """


STYLES = {
    "panel": _panel_style(),
}


# ============================================================
# 状态徽章组件
# ============================================================

class StatusBadge(QLabel):
    """连接状态圆角徽章。"""

    def __init__(self):
        super().__init__("未连接")
        self.setFixedSize(90, 26)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._set_disconnected()

    def _set_connected(self):
        self.setText("● 已连接")
        self.setStyleSheet(
            f"background-color: {C['success']}; color: {C['text_on_accent']}; "
            f"border-radius: 13px; font-weight: 600;"
        )

    def _set_connecting(self):
        self.setText("○ 连接中...")
        self.setStyleSheet(
            f"background-color: {C['warning']}; color: {C['text_on_accent']}; "
            f"border-radius: 13px; font-weight: 600;"
        )

    def _set_disconnected(self):
        self.setText("✕ 未连接")
        self.setStyleSheet(
            f"background-color: {C['muted']}; color: {C['text']}; "
            f"border-radius: 13px; font-weight: 600;"
        )

    def update_status(self, connected: bool):
        if connected:
            self._set_connected()
        else:
            self._set_disconnected()


class CloudBadge(QLabel):
    """云端受控状态徽章（与连接状态徽章同款）。

    状态只来自云端签到的 `capabilities`，设备不自行判断权限：
      * 同步中      —— 尚未完成首次签到
      * 未授权      —— 已签到，云端未开放控制能力
      * 已受控      —— 云端已开放控制能力
      * 已撤销      —— 收到 `revoke_control`，等待重新签到
    """

    _STATES = {
        "syncing": ("◌ 同步中", "warning", "text_on_accent"),
        "unauthorized": ("✕ 未授权", "muted", "text"),
        "controlled": ("● 已受控", "success", "text_on_accent"),
        "revoked": ("! 已撤销", "danger", "text_on_accent"),
    }

    def __init__(self):
        super().__init__()
        self.setFixedSize(96, 26)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.set_state("syncing")

    def set_state(self, name: str, tooltip: str = ""):
        text, bg_key, fg_key = self._STATES.get(name, self._STATES["syncing"])
        self.setText(text)
        self.setStyleSheet(
            f"background-color: {C[bg_key]}; color: {C[fg_key]}; "
            f"border-radius: 13px; font-weight: 600;")
        self.setToolTip(tooltip or text)


# ============================================================
# 日志查看器（带自动滚动 + 着色）
# ============================================================

class LogViewer(QTextEdit):
    """终端风格的日志输出区。"""

    MAX_LINES = 2000

    def __init__(self):
        super().__init__()
        self.setReadOnly(True)
        self.setMinimumHeight(160)
        self.setStyleSheet(f"""
            QTextEdit {{
                background-color: {C['log_bg']};
                color: {C['log_text']};
                border: 1px solid {C['log_border']};
                border-radius: 8px;
                padding: 8px;
                font-family: 'JetBrains Mono', 'Consolas', monospace;
                font-size: 12px;
            }}
        """)
        self._line_count = 0

    def append_log(self, level: str, message: str):
        """追加一条日志，带时间戳和级别着色。"""
        ts = datetime.now().strftime("%H:%M:%S")

        color_map = {
            "INFO": C["log_info"],
            "ERROR": C["log_error"],
            "WARN": C["log_warn"],
            "WARNING": C["log_warn"],
            "DEBUG": C["log_debug"],
            "CMD_IN": C["log_cmd_in"],
            "CMD_OUT": C["log_cmd_out"],
            "STATUS": C["log_status"],
            "SYSTEM": C["log_system"],
        }
        color = color_map.get(level.upper(), C["log_text"])

        formatted = (
            f'<span style="color:{C["log_time"]};">[{ts}]</span> '
            f'<span style="color:{color}; font-weight:bold;">'
            f'[{level}]</span> '
            f'{message}'
        )
        self.append(formatted)
        self._line_count += 1

        # 自动滚动到底部
        sb = self.verticalScrollBar()
        sb.setValue(sb.maximum())

        # 超过上限时清理
        if self._line_count > self.MAX_LINES:
            cursor = self.textCursor()
            cursor.movePosition(cursor.MoveOperation.Start)
            cursor.movePosition(cursor.MoveOperation.Down, cursor.MoveMode.KeepAnchor, int(self.MAX_LINES * 0.5))
            cursor.removeSelectedText()
            self._line_count = int(self.MAX_LINES * 0.5)

    def clear_log(self):
        self.clear()
        self._line_count = 0


# ============================================================
# 执行结果格式化
# ============================================================

def _scalar_text(value) -> str:
    """标量渲染：字符串原样，其余按 JSON 字面量（true / null / 数字）。"""
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False)


def _render_lines(value, indent: int = 0) -> list:
    """把 dict / list / 标量递归渲染为 YAML 风格的行列表。

    * 字典字段 → ``key: value``（嵌套结构 ``key:`` 换行缩进）
    * 列表条目 → ``- `` 引导；条目为字典时后续字段对齐
    * 多行字符串 → ``key: |`` 后逐行缩进
    """
    pad = "  " * indent

    if isinstance(value, dict):
        lines = []
        for key, item in value.items():
            if isinstance(item, (dict, list)) and item:
                lines.append(f"{pad}{key}:")
                lines.extend(_render_lines(item, indent + 1))
            elif isinstance(item, str) and ("\n" in item or "\r" in item):
                lines.append(f"{pad}{key}: |")
                text = item.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")
                for ln in text.split("\n"):
                    lines.append(f"{pad}  {ln}")
            else:
                lines.append(f"{pad}{key}: {_scalar_text(item)}")
        return lines

    if isinstance(value, list):
        lines = []
        for item in value:
            if isinstance(item, dict) and item:
                sub = _render_lines(item, indent + 1)
                sub[0] = f"{pad}- {sub[0].lstrip()}"
                lines.extend(sub)
            elif isinstance(item, list) and item:
                lines.append(f"{pad}-")
                lines.extend(_render_lines(item, indent + 1))
            elif isinstance(item, str) and ("\n" in item or "\r" in item):
                lines.append(f"{pad}- |")
                text = item.replace("\r\n", "\n").replace("\r", "\n").rstrip("\n")
                for ln in text.split("\n"):
                    lines.append(f"{pad}  {ln}")
            else:
                lines.append(f"{pad}- {_scalar_text(item)}")
        return lines

    return [f"{pad}{_scalar_text(value)}"]


def _format_result(success: bool, result, error: str = "") -> str:
    """把命令执行结果渲染为可读的 YAML 风格文本。

    * 标量 → ``key: value``（字符串原样；true / null / 数字按 JSON 字面）
    * 字典 → 缩进展开，保持返回时的字段顺序
    * 列表 → 每项 ``- `` 引导；条目为字典时后续字段对齐
    * 多行字符串 → ``key: |`` 后逐行缩进
    """
    lines = [f"状态: {'成功' if success else '失败'}"]
    if error:
        lines.append(f"错误: {error}")

    if isinstance(result, dict):
        lines.extend(_render_lines(result, 0))
    elif isinstance(result, list):
        lines.extend(_render_lines(result, 0))
    elif result is not None:
        lines.append(_scalar_text(result))

    return "\n".join(lines)


# ============================================================
# 参数表单：按指令的参数 JSON Schema 自动生成（MCP 说明的可视化）
# ============================================================

class _ParamForm(QWidget):
    """按参数 JSON Schema 自动生成的输入表单。

    * 每个参数一行：标签 + 单行输入（说明作 placeholder）
    * boolean 用文本 true / false（留空跳过）；数值留空跳过、非法时报错
    * 必填项标签带 *，执行时 build_params() 校验必填与取值

    实现：**固定行控件池**（预建行，set_schema 只改标签/占位符/可见性）——
    不动态增删 QFormLayout 的行，彻底绕开 PyQt6 布局行销毁相关的段错误。
    """

    _POOL_ROWS = 8

    def __init__(self):
        super().__init__()
        self.setMaximumHeight(200)
        self._fields = []  # (name, required, widget_input, ptype)
        layout = QFormLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        self._rows = []
        for _ in range(self._POOL_ROWS):
            label = QLabel()
            label.setObjectName("fieldLabel")
            widget_input = QLineEdit()
            layout.addRow(label, widget_input)
            self._rows.append((label, widget_input))
        self._hide_rows()

    def _hide_rows(self):
        for label, widget_input in self._rows:
            label.hide()
            widget_input.hide()
            widget_input.setReadOnly(False)
            widget_input.clear()

    def set_schema(self, schema):
        """按 schema 配置固定行池。

        声明了参数 → 显示参数行；声明为空（无参数指令）→ 显示只读提示行
        「参数 | 该指令无需参数，直接执行即可」，保持「参数名在前」的统一形式。
        """
        self._fields = []
        self._hide_rows()

        required = set(schema.get("required") or []) if schema else set()
        properties = schema.get("properties") or {} if schema else {}
        rows = iter(self._rows)
        for name, prop in properties.items():
            try:
                label, widget_input = next(rows)
            except StopIteration:  # 池行用尽（命令参数多于池容量）
                break
            prop = prop if isinstance(prop, dict) else {"type": "any"}
            is_required = name in required
            ptype = prop.get("type", "any")
            description = prop.get("description", "")

            label.setText(name + (" *" if is_required else ""))
            label.setToolTip(description or name)
            if ptype == "boolean":
                widget_input.setPlaceholderText(
                    "true / false（必填）" if is_required else "true / false（留空跳过）")
            else:
                widget_input.setPlaceholderText(
                    ("(必填) " if is_required else "") + (description or ""))
            label.show()
            widget_input.show()

            self._fields.append((name, is_required, widget_input, ptype))

        if not self._fields and self._rows:
            # 无参数指令：显示只读提示行，保持「参数名在前」的统一形式
            hint_label, hint_input = self._rows[0]
            hint_label.setText("参数")
            hint_label.setToolTip("该指令不需要参数")
            hint_input.setPlaceholderText("该指令无需参数，直接执行即可")
            hint_input.setReadOnly(True)
            hint_label.show()
            hint_input.show()

    def build_params(self) -> dict:
        """把表单内容组装成 params 字典；必填缺失或取值非法时抛 ValueError。"""
        params: dict = {}
        for name, required, widget_input, ptype in self._fields:
            text = widget_input.text().strip()
            if not text:
                if required:
                    raise ValueError(f"缺少必填参数: {name}")
                continue
            if ptype == "boolean":
                lowered = text.lower()
                if lowered in ("true", "false"):
                    params[name] = lowered == "true"
                else:
                    raise ValueError(f"参数 {name} 必须是 true 或 false")
            elif ptype == "integer":
                try:
                    params[name] = int(text)
                except ValueError as exc:
                    raise ValueError(f"参数 {name} 必须是整数") from exc
            elif ptype == "number":
                try:
                    params[name] = float(text)
                except ValueError as exc:
                    raise ValueError(f"参数 {name} 必须是数字") from exc
            elif ptype in ("object", "array"):
                try:
                    params[name] = json.loads(text)
                except json.JSONDecodeError as exc:
                    raise ValueError(f"参数 {name} 不是合法 JSON") from exc
            else:
                params[name] = text
        return params


# ============================================================
# 主面板
# ============================================================

class MqttPanel(QWidget):
    """
    MQTT 远程控制调试面板。

    使用方式：
        panel = MqttPanel()           # 自动绑定全局 MQTTService
        stack.addWidget(panel)         # 或放入任意布局
    """

    objectName = "MqttPanel"

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("MqttPanel")
        self.service = MQTTService.get_instance()

        # 云端能力状态：签到线程在后台写入，UI 只在定时器里读取
        self._cloud_state = get_cloud_state()
        self._cloud_events: list = []
        self._cloud_state.add_listener(self._on_cloud_state_changed)

        # 最近一次渲染的命令签名，用于判断是否需要重建命令列表
        self._cmd_signature: tuple = ()
        # 命令元数据快照（供指令详情 / 参数表单使用）
        self._specs: dict = {}
        # 左右联动期间的抑制标志（列表选中 → 回填 combo 时避免反向递归）
        self._syncing = False

        self._init_ui()
        self._connect_signals()

        # 定时器：定期刷新命令列表和设备信息
        self._refresh_timer = QTimer(self)
        self._refresh_timer.timeout.connect(self._refresh_info)
        self._refresh_timer.start(10000)

        # 定时器：命令的启用状态可能在运行时被改变（云端下发策略、本地策略文件改盘），
        # 定期比对「命令签名」，只在真的变了才重建列表，避免频繁刷新干扰下拉框输入
        self._cmd_poll_timer = QTimer(self)
        self._cmd_poll_timer.timeout.connect(self._refresh_commands_if_changed)
        self._cmd_poll_timer.start(2000)

        # 定时器：定期轮询连接状态（解决无网络→有网络后状态不同步的问题）
        self._status_poll_timer = QTimer(self)
        self._status_poll_timer.timeout.connect(self._poll_connection_status)
        self._status_poll_timer.start(3000)  # 每3秒轮询一次

        # 同步当前连接状态（面板可能晚于信号创建，需要补偿初始状态）
        self._sync_initial_state()

        # 延迟刷新命令列表，确保 QComboBox 完全初始化
        QTimer.singleShot(100, self._refresh_commands)

    def on_enter(self):
        self._refresh_info()
        self._poll_connection_status()

    # -----------------------------------------------------------------
    # UI 构建
    # -----------------------------------------------------------------

    def _build_card(self):
        """创建统一样式的卡片容器。"""
        card = QFrame()
        card.setObjectName("mqttCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)
        return card, layout

    @staticmethod
    def _set_button_variant(button: QPushButton, variant: str):
        """切换按钮语义样式（primary / danger），并刷新动态属性对应的 QSS。"""
        button.setProperty("variant", variant)
        style = button.style()
        style.unpolish(button)
        style.polish(button)
        button.update()

    def _init_ui(self):
        self.setStyleSheet(_panel_style())

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(20, 20, 20, 20)
        main_layout.setSpacing(16)

        # ===== 顶部工具栏 =====
        toolbar = QHBoxLayout()
        toolbar.setSpacing(12)

        # 标题（左侧，与其他页面一致）
        title_label = QLabel("MQTT 控制台")
        title_label.setObjectName("pageTitle")
        toolbar.addWidget(title_label)

        toolbar.addStretch()

        # 云端受控徽章 + 连接状态徽章（右侧）
        self.cloud_badge = CloudBadge()
        toolbar.addWidget(self.cloud_badge)

        self.status_badge = StatusBadge()
        toolbar.addWidget(self.status_badge)

        # 启动/停止按钮
        self.btn_toggle = QPushButton("启动 MQTT")
        self.btn_toggle.setFixedHeight(36)
        self.btn_toggle.setMinimumWidth(112)
        self.btn_toggle.clicked.connect(self._on_toggle_clicked)
        toolbar.addWidget(self.btn_toggle)

        main_layout.addLayout(toolbar)

        # ===== 分割布局：左（信息 / 命令 / 日志 Tab）| 右（命令调试卡片）=====
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setHandleWidth(10)
        splitter.setChildrenCollapsible(False)

        # 左侧：设备信息 + 已注册命令 + 消息日志，用 Tab 收纳降低拥挤感
        left_panel = QWidget()
        left_panel.setMinimumWidth(380)
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(0)

        self.tabs = QTabWidget()
        self.tabs.setObjectName("mqttTabs")
        self.tabs.setUsesScrollButtons(False)
        self.tabs.setContentsMargins(0, 0, 0, 0)

        # --- Tab 1：设备信息 ---
        info_card, info_layout = self._build_card()
        info_title = QLabel("客户端信息")
        info_title.setObjectName("cardTitle")
        info_layout.addWidget(info_title)

        self.info_labels: dict[str, QLabel] = {}
        for key, label_text in [
            ("device_id", "设备 ID"),
            ("broker", "Broker"),
            ("client_id", "客户端 ID"),
            ("ip", "本地 IP"),
            ("uptime", "运行时长"),
        ]:
            row = QHBoxLayout()
            row.setSpacing(12)
            name_lbl = QLabel(f"{label_text}:")
            name_lbl.setObjectName("fieldLabel")
            val_lbl = ElidedLabel("--")
            val_lbl.setObjectName("infoValue")
            val_lbl.setTextFormat(Qt.TextFormat.PlainText)
            val_lbl.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
            )
            row.addWidget(name_lbl)
            row.addWidget(val_lbl, 1)
            info_layout.addLayout(row)
            self.info_labels[key] = val_lbl
        info_layout.addStretch()
        self.tabs.addTab(info_card, "设备信息")

        # --- Tab 2：已注册命令 ---
        cmd_card, cmd_layout = self._build_card()
        cmd_title = QLabel("已注册命令")
        cmd_title.setObjectName("cardTitle")
        cmd_layout.addWidget(cmd_title)

        cmd_hint = QLabel("禁用的命令会置灰保留，便于排查策略配置")
        cmd_hint.setStyleSheet(f"color: {C['text_sub']}; font-size: 12px;")
        cmd_layout.addWidget(cmd_hint)

        self.cmd_list = QListWidget()
        self.cmd_list.setMinimumHeight(160)
        self.cmd_list.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        cmd_layout.addWidget(self.cmd_list, 3)

        detail_title = QLabel("指令详情")
        detail_title.setObjectName("cardMeta")
        cmd_layout.addWidget(detail_title)

        self.detail_view = QTextEdit()
        self.detail_view.setObjectName("detailView")
        self.detail_view.setReadOnly(True)
        self.detail_view.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        cmd_layout.addWidget(self.detail_view, 2)
        self.tabs.addTab(cmd_card, "命令")

        # --- Tab 3：消息日志 ---
        log_card, log_layout = self._build_card()
        log_header = QHBoxLayout()
        log_header.setSpacing(12)
        log_title = QLabel("消息日志")
        log_title.setObjectName("cardTitle")
        log_header.addWidget(log_title)
        log_header.addStretch()

        self.btn_clear_log = QPushButton("清空日志")
        self.btn_clear_log.setMinimumHeight(32)
        self.btn_clear_log.setMinimumWidth(92)
        self.btn_clear_log.clicked.connect(lambda: self.log_viewer.clear_log())
        log_header.addWidget(self.btn_clear_log)
        log_layout.addLayout(log_header)

        self.log_viewer = LogViewer()
        log_layout.addWidget(self.log_viewer, 1)
        self.tabs.addTab(log_card, "日志")

        left_layout.addWidget(self.tabs)
        splitter.addWidget(left_panel)

        # 右侧：手动命令发送
        right_card, send_layout = self._build_card()
        right_card.setMinimumWidth(360)
        send_title = QLabel("命令调试")
        send_title.setObjectName("cardTitle")
        send_layout.addWidget(send_title)

        # 命令选择
        sel_row = QHBoxLayout()
        sel_row.setSpacing(10)
        cmd_label = QLabel("命令:")
        cmd_label.setObjectName("fieldLabel")
        sel_row.addWidget(cmd_label)
        self.combo_command = ComboBox()
        self.combo_command.setEditable(True)
        self.combo_command.setPlaceholderText("输入或选择命令...")
        self.combo_command.setMinimumHeight(34)
        sel_row.addWidget(self.combo_command, 1)
        send_layout.addLayout(sel_row)

        # 参数输入：按指令 schema 自动生成表单；未声明 schema 的命令回退 JSON 单行框
        self.param_form = _ParamForm()
        self.input_params = QLineEdit()
        self.input_params.setPlaceholderText('{"key":"value"} (可选)')
        self.input_params.setMinimumHeight(34)

        self.param_stack = QStackedWidget()
        self.param_stack.addWidget(self.param_form)          # 页 0：schema 表单
        self.param_stack.addWidget(self.input_params)        # 页 1：JSON 单行框
        send_layout.addWidget(self.param_stack)

        # 执行按钮
        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)

        self.btn_execute = QPushButton("执行指令")
        self.btn_execute.setMinimumHeight(36)
        self.btn_execute.setMinimumWidth(96)
        self._set_button_variant(self.btn_execute, "primary")
        self.btn_execute.clicked.connect(self._on_execute)
        btn_row.addWidget(self.btn_execute)

        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.setMinimumHeight(36)
        self.btn_refresh.setMinimumWidth(96)
        self.btn_refresh.clicked.connect(self._refresh_commands)
        btn_row.addWidget(self.btn_refresh)
        btn_row.addStretch()
        send_layout.addLayout(btn_row)

        # 结果显示：剩余空间全部给结果面板
        self.result_label = QLabel("执行结果:")
        self.result_label.setObjectName("resultLabel")
        send_layout.addWidget(self.result_label)

        self.result_view = QTextEdit()
        self.result_view.setObjectName("resultView")
        self.result_view.setReadOnly(True)
        # 按控件宽度换行：优先在词边界断开，超长无空格行（JSON / base64）直接硬断，
        # 保证结果始终落在可视宽度内，不出现横向滚动条
        self.result_view.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.result_view.setWordWrapMode(
            QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        self.result_view.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        send_layout.addWidget(self.result_view, 1)

        splitter.addWidget(right_card)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 1)

        # 左右初始宽度比例
        splitter.setSizes([540, 580])

        main_layout.addWidget(splitter, 1)

        # 初始化按钮状态与首屏指令详情/参数表单
        self._update_toggle_button()
        self._apply_command_context(self.combo_command.currentText().strip())

    # -----------------------------------------------------------------
    # 信号连接
    # -----------------------------------------------------------------

    def _connect_signals(self):
        sigs = self.service.signals

        sigs.connected.connect(self._on_connected)
        sigs.disconnected.connect(self._on_disconnected)
        sigs.connection_failed.connect(self._on_connection_failed)
        sigs.ready.connect(self._on_ready)
        sigs.status_published.connect(self._on_status_published)
        sigs.command_received.connect(self._on_command_received)
        sigs.response_sent.connect(self._on_response_sent)
        sigs.log_message.connect(self._on_log_message)

        # 左右联动：列表选中 ↔ 命令框
        self.cmd_list.currentItemChanged.connect(self._on_list_selection)
        self.combo_command.currentTextChanged.connect(self._on_combo_changed)

    # -----------------------------------------------------------------
    # 事件处理
    # -----------------------------------------------------------------

    def _on_connected(self, broker_addr: str):
        self.log_viewer.append_log("SYSTEM", f"已连接至 Broker: <b>{broker_addr}</b>")
        self.status_badge.update_status(True)
        self.info_labels["broker"].setText(broker_addr)
        self._update_toggle_button()

    def _on_disconnected(self, reason: str):
        self.log_viewer.append_log("WARN", f"连接断开: {reason}")
        self.status_badge.update_status(False)
        self._update_toggle_button()

    def _on_connection_failed(self, error: str):
        self.log_viewer.append_log("ERROR", f"连接失败: {error}")
        self.status_badge.update_status(False)
        self._update_toggle_button()

    def _on_ready(self):
        self._refresh_info()
        self.log_viewer.append_log("SYSTEM", "MQTT 服务就绪")

    def _on_status_published(self, status_dict: dict):
        status = status_dict.get("status", "?")
        ts = status_dict.get("timestamp", "")[:19]
        ip = status_dict.get("ip", "")
        self.info_labels["ip"].setText(ip)
        self.log_viewer.append_log("STATUS", f"[{status}] ip={ip} time={ts}")

    def _on_command_received(self, cmd_msg: dict):
        command = cmd_msg.get("command", "?")
        params = cmd_msg.get("params", {})
        cmd_id = cmd_msg.get("command_id", "?")
        source = cmd_msg.get("_source", "remote")
        source_tag = "[本地]" if source == "local" else "[远程]"

        self.log_viewer.append_log(
            "CMD_IN",
            f"{source_tag} <b>{command}</b>(id={cmd_id}) "
            f'params={json.dumps(params, ensure_ascii=False)}'
        )

    def _on_response_sent(self, resp: dict):
        success = resp.get("success", False)
        command = resp.get("command", "?")
        error = resp.get("error", "")
        icon = "+" if success else "-"
        detail = "ok" if success else f"err={error}"
        self.log_viewer.append_log("CMD_OUT", f"{icon} 响应: <b>{command}</b> -> {detail}")

    def _on_log_message(self, level: str, msg: str):
        self.log_viewer.append_log(level, msg)

    # -----------------------------------------------------------------
    # 用户操作
    # -----------------------------------------------------------------

    def _on_toggle_clicked(self):
        """启动/停止按钮点击。"""
        if self.service.is_running:
            self.service.stop()
        else:
            self.service.start()
        self._update_toggle_button()

    def _update_toggle_button(self):
        """更新启停按钮状态。"""
        running = self.service.is_running
        self.btn_toggle.setText("停止 MQTT" if running else "启动 MQTT")
        self._set_button_variant(self.btn_toggle,
                                 "danger" if running else "primary")

    def _on_execute(self):
        """本地执行当前命令（直调 CommandHandler，不经 Broker）。"""
        cmd = self.combo_command.currentText().strip()
        if not cmd:
            return

        try:
            params = self._collect_params()
        except ValueError as e:
            self._show_result(False, None, str(e))
            return

        result = self.service.send_command_to_self(cmd, params)
        self._show_result(result.get("success", False), result.get("result"), result.get("error"))

    def _collect_params(self) -> dict:
        """按当前参数区（schema 表单 / JSON 框）收集 params；非法输入抛 ValueError。"""
        if self.param_stack.currentWidget() is not self.param_form:
            text = self.input_params.text().strip()
            if not text:
                return {}
            try:
                params = json.loads(text)
            except json.JSONDecodeError as e:
                raise ValueError(f"JSON 解析错误: {e}") from e
            if not isinstance(params, dict):
                raise ValueError("参数必须是 JSON 对象")
            return params
        return self.param_form.build_params()

    def _on_list_selection(self, current, _previous):
        """左侧列表选中 → 同步右侧命令框并刷新详情/参数表单。"""
        if current is None:
            return
        name = current.data(Qt.ItemDataRole.UserRole)
        if not name:
            return
        self._syncing = True
        try:
            self.combo_command.setEditText(name)
        finally:
            self._syncing = False
        self._apply_command_context(name)

    def _on_combo_changed(self, text):
        """右侧命令框变化 → 反向高亮左列表同名项并刷新详情/参数表单。"""
        if getattr(self, "_syncing", False):
            return
        name = text.strip()
        for row in range(self.cmd_list.count()):
            if self.cmd_list.item(row).data(Qt.ItemDataRole.UserRole) == name:
                self.cmd_list.blockSignals(True)
                self.cmd_list.setCurrentRow(row)
                self.cmd_list.blockSignals(False)
                break
        else:
            self.cmd_list.blockSignals(True)
            self.cmd_list.setCurrentRow(-1)
            self.cmd_list.blockSignals(False)
        self._apply_command_context(name)

    def _apply_command_context(self, name: str):
        """按命令名刷新「指令详情」与参数输入区（schema 表单 / JSON 框）。

        只要指令声明了 Schema（即使无参数）就使用表单；只有**未声明**
        Schema 的命令（第三方拓展等）才回退 JSON 单行框。
        """
        spec = self._specs.get(name)
        schema = spec.get("parameters") if spec else None
        if isinstance(schema, dict):
            self.param_form.set_schema(schema)
            self.param_stack.setCurrentWidget(self.param_form)
        else:
            self.param_stack.setCurrentWidget(self.input_params)
        self._render_command_details(name, spec)

    def _render_command_details(self, name: str, spec: dict | None):
        """把指令元数据渲染成「指令详情」可读文本（含 MCP 参数说明）。"""
        lines = [f"指令: {name}"]
        if not spec:
            lines.append("（未知命令：不在已注册命令表中，参数将原样下发）")
            self.detail_view.setPlainText("\n".join(lines))
            return

        tag = "公有" if spec.get("visibility") == "public" else "拓展"
        enabled = spec.get("enabled", True)
        source_map = {"default": "预设", "cloud": "云端策略", "file": "本地策略文件"}
        source = source_map.get(spec.get("source"), spec.get("source"))
        lines.append(f"分类: {tag} · {'已启用' if enabled else '已禁用'}（来源: {source}）")
        if spec.get("description"):
            lines.append(f"描述: {spec['description']}")

        schema = spec.get("parameters")
        if not isinstance(schema, dict):
            lines.append("参数: 未声明 schema（接受任意 JSON 对象）")
        else:
            properties = schema.get("properties") or {}
            required = set(schema.get("required") or [])
            if properties:
                lines.append("参数:")
                for pname, prop in properties.items():
                    prop = prop if isinstance(prop, dict) else {"type": "any"}
                    ptype = prop.get("type", "any")
                    req = "必填" if pname in required else "可选"
                    desc = prop.get("description", "")
                    suffix = f" —— {desc}" if desc else ""
                    lines.append(f"  · {pname}  {ptype}  {req}{suffix}")
            else:
                lines.append("参数: 无")
        self.detail_view.setPlainText("\n".join(lines))

    def _show_result(self, success: bool, result, error: str = ""):
        """在结果区域显示执行结果（多行内容按真实换行渲染）。"""
        self.result_view.setPlainText(_format_result(success, result, error))
        self.result_view.moveCursor(self.result_view.textCursor().MoveOperation.Start)

    # -----------------------------------------------------------------
    # 刷新辅助
    # -----------------------------------------------------------------

    def _command_signature(self) -> tuple:
        """当前命令表的快照签名 —— 用于判断是否需要重建列表。

        启用状态可能在运行时被改变：云端下发策略、本地策略文件被改盘。
        签名包含 visibility / enabled / source，任一变化都会触发重建。
        """
        return tuple(
            (s["name"], s["visibility"], s["enabled"], s["source"])
            for s in self.service.describe_commands()
        )

    def _refresh_commands_if_changed(self):
        """只在命令签名变化时刷新，避免无谓重建干扰用户输入。"""
        try:
            signature = self._command_signature()
        except Exception:  # 防御：服务未就绪时不做任何事
            return
        if signature != self._cmd_signature:
            self._refresh_commands()

    def _refresh_commands(self):
        """刷新已注册命令列表。

        下拉框只给**当前启用**的命令；左侧清单列出全部，并标注
        公有 / 拓展 与 是否已启用（禁用的置灰）。
        """
        commands = self.service.list_available_commands()
        specs = {s["name"]: s for s in self.service.describe_commands()}
        all_commands = self.service.list_available_commands(include_disabled=True)
        self._specs = specs

        # 保存用户输入
        current = self.combo_command.currentText().strip() if self.combo_command.count() > 0 else ""

        # 完全重建（比 clear+addItems 更可靠）
        self.combo_command.blockSignals(True)
        self.cmd_list.blockSignals(True)
        try:
            # 移除所有项
            while self.combo_command.count() > 0:
                self.combo_command.removeItem(0)
            for cmd in commands:
                self.combo_command.addItem(cmd)

            # 恢复用户输入（仅当输入不在选项中时才设置）
            if current and not any(self.combo_command.itemText(i) == current for i in range(self.combo_command.count())):
                self.combo_command.setEditText(current)
            elif current:
                idx = self.combo_command.findText(current)
                if idx >= 0:
                    self.combo_command.setCurrentIndex(idx)
                else:
                    self.combo_command.setEditText(current)

            # 刷新左侧命令列表（含已禁用的，便于排查配置）
            self.cmd_list.clear()
            for cmd_name in all_commands:
                spec = specs.get(cmd_name, {})
                enabled = spec.get("enabled", True)
                visibility = spec.get("visibility", "extension")
                tag = "公有" if visibility == "public" else "拓展"
                label = f"{cmd_name}  [{tag}]" + ("" if enabled else "  [已禁用]")
                item = QListWidgetItem(label)
                item.setForeground(QColor(C["accent"] if enabled else C["text_sub"]))
                item.setData(Qt.ItemDataRole.UserRole, cmd_name)
                item.setToolTip(spec.get("description", ""))
                self.cmd_list.addItem(item)
        finally:
            self.combo_command.blockSignals(False)
            self.cmd_list.blockSignals(False)

        # 记录本次渲染的签名，供定时轮询比对
        self._cmd_signature = self._command_signature()
        # 注意：这里**不要**调用 _apply_command_context 重建参数表单——
        # 定时器可能在窗口 resize / 布局重算过程中触发本方法，同步重建
        # QFormLayout 的行会重入布局导致段错误；表单刷新由用户交互
        # （列表选中 / 命令框变化）与构造时的初始调用驱动。

    def _refresh_info(self):
        """刷新设备信息显示。"""
        svc = self.service
        client = svc.client

        if client:
            self._set_info("device_id", client.device_id)
            self._set_info("broker", f"{client.broker_host}:{client.broker_port}")
            self._set_info("client_id", client.client_id)

            import time as _time
            from mqtt.commands import _start_time
            uptime_sec = int(_time.time() - _start_time)
            mins, secs = divmod(uptime_sec, 60)
            hours, mins = divmod(mins, 60)
            self._set_info("uptime", f"{hours}h{mins:02d}m{secs:02d}s")

    def _on_cloud_state_changed(self, state):
        """能力变更回调（来自签到线程）——只入队，由 UI 定时器消费。"""
        self._cloud_events.append(state.snapshot())

    def _update_cloud_badge(self):
        """按云端能力刷新受控徽章，并落一条变更日志。"""
        snap = self._cloud_state.snapshot()
        caps = snap["capabilities"]

        if snap["revoked"]:
            name = "revoked"
            tip = f"控制权限已被撤销：{snap['revoke_reason']}（等待重新签到）"
        elif snap["last_heartbeat_at"] is None:
            name = "syncing"
            tip = "尚未完成云端签到"
        elif caps["receive_commands"]:
            name = "controlled"
            tip = (f"云端已开放控制能力（通道: {snap['command_channel']}）\n"
                   f"上传数据: {caps['upload_data']}")
        else:
            name = "unauthorized"
            tip = "云端未向本设备开放控制能力，等下次签到结果变化"

        self.cloud_badge.set_state(name, tip)

        while self._cloud_events:
            self._append_cloud_event(self._cloud_events.pop(0))

    def _append_cloud_event(self, snap: dict):
        caps = snap["capabilities"]
        if snap["revoked"]:
            self.log_viewer.append_log(
                "ERROR",
                f"控制权限已撤销：{snap['revoke_reason']}，正在重新签到")
            return

        self.log_viewer.append_log(
            "SYSTEM",
            f"云端能力更新: 受控={caps['receive_commands']} "
            f"上传={caps['upload_data']} "
            f"通道={snap['command_channel'] or '无'}")

    def _sync_initial_state(self):
        """面板创建时同步 MQTT 当前状态（补偿信号时序问题）。"""
        svc = self.service

        # 同步连接状态徽章
        if svc.is_connected:
            client = svc.client
            broker = f"{client.broker_host}:{client.broker_port}" if client else ""
            self.status_badge.update_status(True)
            self.info_labels["broker"].setText(broker)
            self._update_toggle_button()
            self.log_viewer.append_log("SYSTEM", "面板已加载，当前状态：已连接")
        elif svc.is_running:
            self.log_viewer.append_log("SYSTEM", "面板已加载，MQTT 运行中但未连接")
        else:
            self.log_viewer.append_log("SYSTEM", "面板已加载，MQTT 未启动")

        # 刷新云端受控徽章与设备信息
        self._update_cloud_badge()
        self._refresh_info()

    def _poll_connection_status(self):
        """定期轮询连接状态，确保 UI 与实际 MQTT 状态一致。

        解决场景：启动时无网络 → 后续有网络，paho 自动重连成功，
        但信号可能因时序问题未被 UI 正确接收。
        """
        svc = self.service
        self._update_cloud_badge()
        current_ui_connected = self.status_badge.text().startswith("● 已连接")
        actual_connected = svc.is_connected

        if actual_connected != current_ui_connected:
            if actual_connected:
                # 从未连接变为已连接
                client = svc.client
                broker = f"{client.broker_host}:{client.broker_port}" if client else ""
                self.status_badge.update_status(True)
                self.info_labels["broker"].setText(broker)
                self._update_toggle_button()
                self.log_viewer.append_log(
                    "SYSTEM",
                    f"检测到连接恢复: <b>{broker}</b>"
                )
            else:
                # 从已连接变为断开
                self.status_badge.update_status(False)
                self._update_toggle_button()

    def _set_info(self, key: str, text: str, max_chars: int | None = None):
        """设置信息标签文本：交由 ElidedLabel 按实际像素宽度动态省略。"""
        label = self.info_labels.get(key)
        if not label:
            return
        label.setText(str(text))
