"""用户环境变量配置页面。"""
from __future__ import annotations

import env_settings
from env_settings import COMMON_FIELDS, EnvField
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QScrollArea, QVBoxLayout, QWidget,
)

from ui.theme import tokens


class EnvironmentPanel(QWidget):
    """编辑用户 .env，保存后热应用到当前进程。"""

    def __init__(self, main_window):
        super().__init__()
        self.main_window = main_window
        self.inputs: dict[str, QLineEdit] = {}
        self.advanced_rows: list[tuple[QLineEdit, QLineEdit, QWidget]] = []
        self.tokens = tokens()
        self._build_ui()
        self.load_env()

    def _card_style(self) -> str:
        t = self.tokens
        return (
            f"QFrame {{ background: {t.surface}; border: 2px solid {t.border}; "
            f"border-radius: 10px; }}"
        )

    def _field_style(self) -> str:
        t = self.tokens
        return (
            f"QLineEdit {{ background: {t.surface_alt}; color: {t.text}; "
            f"border: 1px solid {t.border}; border-radius: 6px; padding: 7px 10px; }}"
            f"QLineEdit:focus {{ border-color: {t.accent}; }}"
        )

    def _button_style(self) -> str:
        t = self.tokens
        return (
            f"QPushButton {{ background: {t.surface_alt}; color: {t.text}; "
            f"border: 1px solid {t.border}; border-radius: 6px; padding: 7px 14px; }}"
            f"QPushButton:hover {{ border-color: {t.accent}; color: {t.accent}; }}"
        )

    def _build_ui(self) -> None:
        t = self.tokens
        outer = QVBoxLayout(self)
        outer.setContentsMargins(16, 14, 16, 14)
        outer.setSpacing(12)

        header = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(2)
        title = QLabel("配置")
        title.setStyleSheet(
            f"font-size: 22px; font-weight: 700; color: {t.text};"
        )
        subtitle = QLabel("用户环境变量 · 保存后立即热加载，无需重启客户端")
        subtitle.setStyleSheet(f"font-size: 12px; color: {t.text_muted};")
        title_box.addWidget(title)
        title_box.addWidget(subtitle)
        header.addLayout(title_box)
        header.addStretch()

        self.reload_button = QPushButton("重新加载")
        self.reload_button.setStyleSheet(self._button_style())
        self.reload_button.clicked.connect(self.load_env)
        self.save_button = QPushButton("保存并应用")
        self.save_button.setStyleSheet(
            f"QPushButton {{ background: {t.accent}; color: {t.text_on_accent}; "
            f"border: none; border-radius: 6px; padding: 8px 18px; font-weight: 600; }}"
            f"QPushButton:hover {{ background: {t.accent_hover}; }}"
            f"QPushButton:disabled {{ background: {t.surface_alt}; color: {t.text_muted}; }}"
        )
        self.save_button.clicked.connect(self.save)
        header.addWidget(self.reload_button)
        header.addWidget(self.save_button)
        outer.addLayout(header)

        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setStyleSheet(f"font-size: 12px; color: {t.text_muted};")
        outer.addWidget(self.message)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        holder = QWidget()
        holder.setStyleSheet("background: transparent;")
        self.body = QVBoxLayout(holder)
        self.body.setContentsMargins(2, 2, 8, 8)
        self.body.setSpacing(12)
        scroll.setWidget(holder)
        outer.addWidget(scroll, 1)

        groups: dict[str, list[EnvField]] = {}
        for field in COMMON_FIELDS:
            groups.setdefault(field.group, []).append(field)
        for group, fields in groups.items():
            self.body.addWidget(self._build_field_card(group, fields))

        self.body.addWidget(self._build_advanced_card())
        self.body.addStretch()

    def _build_field_card(self, title: str, fields: list[EnvField]) -> QFrame:
        t = self.tokens
        card = QFrame()
        card.setStyleSheet(self._card_style())
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 12, 16, 14)
        layout.setSpacing(8)

        heading = QLabel(title)
        heading.setStyleSheet(
            f"font-size: 14px; font-weight: 600; color: {t.accent};"
            f"border: none; background: transparent;"
        )
        layout.addWidget(heading)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(1, 1)
        for row, field in enumerate(fields):
            label = QLabel(field.label)
            label.setStyleSheet(
                f"font-size: 12px; color: {t.text_muted}; background: transparent; border: none;"
            )
            edit = QLineEdit()
            edit.setPlaceholderText(field.key)
            edit.setStyleSheet(self._field_style())
            if field.secret:
                edit.setEchoMode(QLineEdit.EchoMode.Password)
            edit.setAccessibleName(field.label)
            self.inputs[field.key] = edit
            grid.addWidget(label, row, 0)
            grid.addWidget(edit, row, 1)
        layout.addLayout(grid)
        return card

    def _build_advanced_card(self) -> QFrame:
        t = self.tokens
        card = QFrame()
        card.setStyleSheet(self._card_style())
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 12, 16, 14)
        layout.setSpacing(8)

        heading_row = QHBoxLayout()
        heading = QLabel("高级键值")
        heading.setStyleSheet(
            f"font-size: 14px; font-weight: 600; color: {t.accent};"
            f"border: none; background: transparent;"
        )
        heading_row.addWidget(heading)
        heading_row.addStretch()
        add_button = QPushButton("添加变量")
        add_button.setStyleSheet(self._button_style())
        add_button.clicked.connect(lambda: self.add_advanced("", ""))
        heading_row.addWidget(add_button)
        layout.addLayout(heading_row)

        hint = QLabel("自定义或 .env.example 里的其他键；变量名留空的行不会保存。")
        hint.setStyleSheet(
            f"font-size: 12px; color: {t.text_muted}; background: transparent; border: none;"
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.advanced_layout = QVBoxLayout()
        self.advanced_layout.setSpacing(6)
        layout.addLayout(self.advanced_layout)
        return card

    def add_advanced(self, key: str = "", value: str = "") -> None:
        row_widget = QWidget()
        row_widget.setStyleSheet("background: transparent;")
        row = QHBoxLayout(row_widget)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)

        key_edit = QLineEdit(key)
        key_edit.setPlaceholderText("变量名，例如 CUSTOM_FLAG")
        key_edit.setStyleSheet(self._field_style())
        value_edit = QLineEdit(value)
        value_edit.setPlaceholderText("变量值")
        value_edit.setStyleSheet(self._field_style())
        delete_button = QPushButton("删除")
        delete_button.setStyleSheet(self._button_style())

        def remove():
            self.advanced_rows = [
                item for item in self.advanced_rows if item[0] is not key_edit
            ]
            row_widget.setParent(None)
            row_widget.deleteLater()

        delete_button.clicked.connect(remove)
        row.addWidget(key_edit, 1)
        row.addWidget(value_edit, 2)
        row.addWidget(delete_button)
        self.advanced_layout.addWidget(row_widget)
        self.advanced_rows.append((key_edit, value_edit, row_widget))

    def _clear_advanced(self) -> None:
        for _key_edit, _value_edit, row_widget in self.advanced_rows:
            row_widget.setParent(None)
            row_widget.deleteLater()
        self.advanced_rows.clear()

    def _set_message(self, text: str, error: bool = False) -> None:
        t = self.tokens
        color = t.danger if error else t.success
        self.message.setStyleSheet(f"font-size: 12px; color: {color};")
        self.message.setText(text)

    def load_env(self) -> None:
        values = env_settings.read_user_env()
        known = {field.key for field in COMMON_FIELDS}
        for field in COMMON_FIELDS:
            self.inputs[field.key].setText(values.get(field.key, ""))
        self._clear_advanced()
        for key in sorted(set(values) - known):
            self.add_advanced(key, values[key])
        self._set_message("")

    def on_enter(self) -> None:
        self.load_env()

    def _collect_values(self) -> dict[str, str]:
        known = {field.key for field in COMMON_FIELDS}
        values: dict[str, str] = {}
        for field in COMMON_FIELDS:
            value = self.inputs[field.key].text().strip()
            if value:
                values[field.key] = value
        for key_edit, value_edit, _row_widget in self.advanced_rows:
            key = key_edit.text().strip()
            value = value_edit.text().strip()
            if not key and not value:
                continue
            if not key:
                raise ValueError("高级键值存在空的变量名")
            if key in known:
                raise ValueError(f"高级键值重复常用字段: {key}")
            values[key] = value
        return values

    def save(self) -> None:
        self.save_button.setEnabled(False)
        try:
            values = self._collect_values()
            result = env_settings.save_user_env(values)
            message = f"已保存并热加载：{result.path}"
            if result.restarted_services:
                message += f"（已重启：{', '.join(result.restarted_services)}）"
            if result.errors:
                message += "；" + "；".join(result.errors)
            self._set_message(message, error=bool(result.errors))
            self.load_env()
            self._set_message(message, error=bool(result.errors))
        except Exception as exc:
            self._set_message(f"保存失败：{exc}", error=True)
        finally:
            self.save_button.setEnabled(True)
