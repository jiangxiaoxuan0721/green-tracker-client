"""用户环境变量配置页面。"""
from __future__ import annotations

import config
import env_settings
import version
from env_settings import COMMON_FIELDS, EnvEntry, EnvField
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QScrollArea, QVBoxLayout, QWidget,
)

from ui.theme import (
    CARD_GRID_SPACING,
    CARD_PADDING,
    ElidedLabel,
    FORM_CARD_MAX_WIDTH,
    FORM_CARD_MIN_WIDTH,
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


def _mask_secret(value: str) -> str:
    if not value:
        return "（空）"
    if len(value) <= 4:
        return "••••"
    return f"{value[:2]}••••{value[-2:]}"


class EnvironmentPanel(QWidget):
    """编辑用户 .env，加载配置值与当前进程现有值，保存后热应用到当前进程。"""

    def __init__(self, main_window):
        super().__init__()
        self.main_window = main_window
        self.inputs: dict[str, QLineEdit] = {}
        self.source_badges: dict[str, QLabel] = {}
        self._secret_toggles: dict[str, QPushButton] = {}
        self._loaded_entries: dict[str, EnvEntry] = {}
        self.advanced_rows: list[tuple[QLineEdit, QLineEdit, QWidget]] = []
        self._advanced_meta: dict[int, tuple[str, str, str]] = {}
        self.tokens = tokens()
        self._build_ui()
        self.load_env()

    def _card_style(self) -> str:
        return card_style("envCard", hoverable=False)

    def _field_style(self) -> str:
        t = self.tokens
        return (
            f"QLineEdit {{ background: {t.surface}; color: {t.text}; "
            f"border: 1px solid {t.border}; border-radius: 7px; padding: 7px 10px; }}"
            f"QLineEdit:hover {{ border-color: {t.accent}; }}"
            f"QLineEdit:focus {{ border: 1.5px solid {t.accent}; }}"
        )

    def _button_style(self) -> str:
        return card_button_style("secondary")

    def _badge_style(self, kind: str) -> str:
        tone_map = {
            "user": "success",
            "env": "accent",
            "project": "accent",
            "diff": "warning",
        }
        return badge_style(tone_map.get(kind, "muted"), object_name="envBadge")

    def _build_ui(self) -> None:
        t = self.tokens
        outer = QVBoxLayout(self)
        outer.setContentsMargins(*PAGE_MARGINS)
        outer.setSpacing(PAGE_SPACING)

        header = QHBoxLayout()
        title_box = QVBoxLayout()
        title_box.setSpacing(3)
        title = QLabel("环境配置")
        title.setObjectName("envTitle")
        title.setStyleSheet(page_title_style("envTitle"))
        self.subtitle = ElidedLabel("已自动载入配置文件与当前进程现有值 · 保存后立即热加载，无需重启")
        self.subtitle.setObjectName("envSubtitle")
        self.subtitle.setStyleSheet(card_meta_style("envSubtitle"))
        title_box.addWidget(title)
        title_box.addWidget(self.subtitle)
        header.addLayout(title_box, 1)

        self.reload_button = QPushButton("重新加载")
        self.reload_button.setFixedHeight(32)
        self.reload_button.setStyleSheet(card_button_style("secondary"))
        self.reload_button.clicked.connect(self.load_env)
        self.save_button = QPushButton("保存并应用")
        self.save_button.setFixedHeight(32)
        self.save_button.setStyleSheet(card_button_style("primary"))
        self.save_button.clicked.connect(self.save)
        header.addWidget(self.reload_button)
        header.addWidget(self.save_button)
        outer.addLayout(header)

        self.message = QLabel()
        self.message.setObjectName("envMessage")
        self.message.setWordWrap(True)
        self.message.setStyleSheet(
            f"QLabel#envMessage {{ font-size: 12px; color: {t.text_muted}; background: transparent; }}"
        )
        outer.addWidget(self.message)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        holder = QWidget()
        holder.setObjectName("envScrollHolder")
        holder.setStyleSheet("QWidget#envScrollHolder { background: transparent; }")
        self.body = QVBoxLayout(holder)
        self.body.setContentsMargins(0, 0, 6, 6)
        self.body.setSpacing(CARD_GRID_SPACING)
        scroll.setWidget(holder)
        outer.addWidget(scroll, 1)

        self.body.addWidget(self._build_update_card())
        groups: dict[str, list[EnvField]] = {}
        for field in COMMON_FIELDS:
            groups.setdefault(field.group, []).append(field)
        for group, fields in groups.items():
            self.body.addWidget(self._build_field_card(group, fields))

        self.body.addWidget(self._build_advanced_card())
        self.body.addStretch()

    def _build_update_card(self) -> QFrame:
        card = QFrame()
        card.setObjectName("envCard")
        card.setMinimumWidth(FORM_CARD_MIN_WIDTH)
        card.setMaximumWidth(FORM_CARD_MAX_WIDTH)
        card.setStyleSheet(self._card_style())
        layout = QVBoxLayout(card)
        layout.setContentsMargins(*CARD_PADDING)
        layout.setSpacing(8)

        header = QHBoxLayout()
        header.setSpacing(8)
        heading = QLabel("应用版本与更新")
        heading.setObjectName("envCardHeading")
        heading.setStyleSheet(card_title_style("envCardHeading"))
        header.addWidget(heading)
        header.addStretch()

        mode_text = "独立应用" if version.is_frozen() else "源码运行"
        version_badge = QLabel(f"v{config.APP_VERSION} · {mode_text}")
        version_badge.setObjectName("envBadge")
        version_badge.setStyleSheet(badge_style("accent", object_name="envBadge"))
        header.addWidget(version_badge)

        self.check_update_button = QPushButton("检查更新")
        self.check_update_button.setFixedHeight(30)
        self.check_update_button.setStyleSheet(card_button_style("secondary"))
        self.check_update_button.clicked.connect(self.check_for_updates)
        header.addWidget(self.check_update_button)
        layout.addLayout(header)

        self.update_status_label = QLabel(
            f"更新源：GitHub Releases（{config.update_repo()} · {config.update_channel()}）"
        )
        self.update_status_label.setObjectName("envHint")
        self.update_status_label.setWordWrap(True)
        self.update_status_label.setStyleSheet(card_meta_style("envHint"))
        layout.addWidget(self.update_status_label)
        return card

    def check_for_updates(self) -> None:
        from ui.update_dialog import UpdateCheckWorker

        if getattr(self, "_update_worker", None) is not None and self._update_worker.isRunning():
            return
        self.check_update_button.setEnabled(False)
        self.update_status_label.setText("正在检查 GitHub Releases 更新…")
        worker = UpdateCheckWorker(respect_ignored=False, parent=self)
        worker.finished.connect(self._on_update_check_done)
        self._update_worker = worker
        worker.start()

    def _on_update_check_done(self, result) -> None:
        self.check_update_button.setEnabled(True)
        if result.error:
            self.update_status_label.setText(f"检查更新失败：{result.error}")
            return
        if result.update_available and result.release is not None:
            self.update_status_label.setText(
                f"发现新版本 v{result.release.version}（当前 v{result.current_version}）"
            )
            if self.main_window is not None and hasattr(self.main_window, "open_update_dialog"):
                self.main_window.open_update_dialog(result.release)
            else:
                from ui.update_dialog import UpdateDialog

                dialog = UpdateDialog(result.release, self)
                dialog.show()
            return
        self.update_status_label.setText(f"当前已是最新版本（v{result.current_version}）")

    def _build_field_card(self, title: str, fields: list[EnvField]) -> QFrame:
        t = self.tokens
        card = QFrame()
        card.setObjectName("envCard")
        card.setMinimumWidth(FORM_CARD_MIN_WIDTH)
        card.setMaximumWidth(FORM_CARD_MAX_WIDTH)
        card.setStyleSheet(self._card_style())
        layout = QVBoxLayout(card)
        layout.setContentsMargins(*CARD_PADDING)
        layout.setSpacing(10)

        heading = QLabel(title)
        heading.setObjectName("envCardHeading")
        heading.setStyleSheet(card_title_style("envCardHeading"))
        layout.addWidget(heading)

        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(9)
        grid.setColumnStretch(1, 1)
        for row, field in enumerate(fields):
            label = QLabel(field.label)
            label.setObjectName("envFieldLabel")
            label.setToolTip(field.key)
            label.setStyleSheet(
                f"QLabel#envFieldLabel {{ font-size: 12px; color: {t.text_muted}; "
                f"background: transparent; border: none; }}"
            )

            input_wrap = QWidget()
            input_wrap.setObjectName("envInputWrap")
            input_wrap.setStyleSheet("QWidget#envInputWrap { background: transparent; border: none; }")
            input_row = QHBoxLayout(input_wrap)
            input_row.setContentsMargins(0, 0, 0, 0)
            input_row.setSpacing(6)

            edit = QLineEdit()
            placeholder = f"{field.key}（默认：{field.default}）" if field.default else field.key
            edit.setPlaceholderText(placeholder)
            edit.setStyleSheet(self._field_style())
            if field.secret:
                edit.setEchoMode(QLineEdit.EchoMode.Password)
            edit.setAccessibleName(field.label)
            self.inputs[field.key] = edit
            input_row.addWidget(edit, 1)

            if field.secret:
                toggle = QPushButton("显示")
                toggle.setCheckable(True)
                toggle.setFixedWidth(54)
                toggle.setStyleSheet(self._button_style())

                def _toggle_echo(checked: bool, target=edit, btn=toggle) -> None:
                    target.setEchoMode(
                        QLineEdit.EchoMode.Normal if checked else QLineEdit.EchoMode.Password
                    )
                    btn.setText("隐藏" if checked else "显示")

                toggle.toggled.connect(_toggle_echo)
                self._secret_toggles[field.key] = toggle
                input_row.addWidget(toggle)

            badge = QLabel()
            badge.setObjectName("envBadge")
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            badge.setStyleSheet(self._badge_style("unset"))
            self.source_badges[field.key] = badge

            grid.addWidget(label, row, 0)
            grid.addWidget(input_wrap, row, 1)
            grid.addWidget(badge, row, 2)
        layout.addLayout(grid)
        return card

    def _build_advanced_card(self) -> QFrame:
        t = self.tokens
        card = QFrame()
        card.setObjectName("envCard")
        card.setMinimumWidth(FORM_CARD_MIN_WIDTH)
        card.setMaximumWidth(FORM_CARD_MAX_WIDTH)
        card.setStyleSheet(self._card_style())
        layout = QVBoxLayout(card)
        layout.setContentsMargins(*CARD_PADDING)
        layout.setSpacing(8)

        heading_row = QHBoxLayout()
        heading = QLabel("高级键值")
        heading.setObjectName("envCardHeading")
        heading.setStyleSheet(card_title_style("envCardHeading"))
        heading_row.addWidget(heading)
        heading_row.addStretch()
        add_button = QPushButton("添加变量")
        add_button.setFixedHeight(30)
        add_button.setStyleSheet(self._button_style())
        add_button.clicked.connect(lambda: self.add_advanced("", ""))
        heading_row.addWidget(add_button)
        layout.addLayout(heading_row)

        hint = QLabel("已自动加载自定义 .env 与客户端环境变量；变量名留空的行不会保存。")
        hint.setObjectName("envHint")
        hint.setStyleSheet(card_meta_style("envHint"))
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.advanced_layout = QVBoxLayout()
        self.advanced_layout.setSpacing(6)
        layout.addLayout(self.advanced_layout)
        return card

    def add_advanced(self, key: str = "", value: str = "", *, source: str = "custom") -> None:
        row_widget = QWidget()
        row_widget.setObjectName("envAdvRow")
        row_widget.setStyleSheet("QWidget#envAdvRow { background: transparent; border: none; }")
        row = QHBoxLayout(row_widget)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)

        key_edit = QLineEdit(key)
        key_edit.setPlaceholderText("变量名，例如 CUSTOM_FLAG")
        key_edit.setStyleSheet(self._field_style())
        value_edit = QLineEdit(value)
        value_edit.setPlaceholderText("变量值")
        value_edit.setStyleSheet(self._field_style())

        source_names = {
            "user": "用户配置",
            "env": "当前环境",
            "project": "项目 .env",
            "custom": "新增",
        }
        badge = QLabel(source_names.get(source, "自定义"))
        badge.setObjectName("envBadge")
        badge.setStyleSheet(self._badge_style(source if source in ("user", "env", "project") else "unset"))

        delete_button = QPushButton("删除")
        delete_button.setStyleSheet(self._button_style())

        def remove():
            self.advanced_rows = [
                item for item in self.advanced_rows if item[0] is not key_edit
            ]
            self._advanced_meta.pop(id(key_edit), None)
            row_widget.setParent(None)
            row_widget.deleteLater()

        delete_button.clicked.connect(remove)
        row.addWidget(key_edit, 1)
        row.addWidget(value_edit, 2)
        row.addWidget(badge)
        row.addWidget(delete_button)
        self.advanced_layout.addWidget(row_widget)
        self.advanced_rows.append((key_edit, value_edit, row_widget))
        self._advanced_meta[id(key_edit)] = (source, key, value)

    def _clear_advanced(self) -> None:
        for _key_edit, _value_edit, row_widget in self.advanced_rows:
            row_widget.setParent(None)
            row_widget.deleteLater()
        self.advanced_rows.clear()
        self._advanced_meta.clear()

    def _set_message(self, text: str, error: bool = False) -> None:
        t = self.tokens
        color = t.danger if error else t.success
        self.message.setStyleSheet(
            f"QLabel#envMessage {{ font-size: 12px; color: {color}; background: transparent; }}"
        )
        self.message.setText(text)

    def _format_badge(self, field: EnvField, entry: EnvEntry) -> tuple[str, str, str]:
        """返回 (标签文本, 样式类型, tooltip)。"""
        fmt = _mask_secret if field.secret else (lambda v: v if v else "（空）")
        tooltip_parts = [f"变量名：{field.key}"]
        if entry.configured is not None:
            tooltip_parts.append(f"配置值（用户 .env）：{fmt(entry.configured)}")
        if entry.project is not None:
            tooltip_parts.append(f"项目 .env：{fmt(entry.project)}")
        if entry.current is not None:
            tooltip_parts.append(f"现有值（当前进程）：{fmt(entry.current)}")
        if entry.default:
            tooltip_parts.append(f"内置默认值：{fmt(entry.default)}")
        tooltip = "\n".join(tooltip_parts)

        if entry.configured is not None and entry.current is not None and entry.configured != entry.current:
            current_preview = fmt(entry.current)
            if len(current_preview) > 18:
                current_preview = current_preview[:15] + "..."
            return f"已配置 · 现有: {current_preview}", "diff", tooltip

        labels = {
            "user": ("用户配置", "user"),
            "env": ("当前环境", "env"),
            "project": ("项目 .env", "project"),
            "default": ("默认值", "default"),
            "unset": ("未配置", "unset"),
        }
        text, kind = labels[entry.source]
        return text, kind, tooltip

    def load_env(self) -> None:
        entries = env_settings.read_effective_env()
        self._loaded_entries = entries
        known = {field.key for field in COMMON_FIELDS}

        counts = {"user": 0, "env": 0, "project": 0, "default": 0}
        for field in COMMON_FIELDS:
            entry = entries[field.key]
            edit = self.inputs[field.key]
            edit.setText(entry.effective_value)
            text, kind, tooltip = self._format_badge(field, entry)
            badge = self.source_badges[field.key]
            badge.setText(text)
            badge.setStyleSheet(self._badge_style(kind))
            badge.setToolTip(tooltip)
            edit.setToolTip(tooltip)
            if entry.source in counts:
                counts[entry.source] += 1

        self._clear_advanced()
        for key in sorted(set(entries) - known):
            entry = entries[key]
            self.add_advanced(key, entry.effective_value, source=entry.source)

        path = env_settings.user_env_path()
        self.subtitle.setText(
            f"配置文件：{path} · 用户配置 {counts['user']} / 进程环境 {counts['env'] + counts['project']} / 默认 {counts['default']}"
        )
        self._set_message("")

    def on_enter(self) -> None:
        self.load_env()

    def _collect_values(self) -> dict[str, str]:
        known = {field.key for field in COMMON_FIELDS}
        values: dict[str, str] = {}
        for field in COMMON_FIELDS:
            value = self.inputs[field.key].text().strip()
            entry = self._loaded_entries.get(field.key)
            # 未被用户改动过的内置默认值不强制写入 .env，避免多余配置与无效重启
            if entry and entry.source == "default" and value == entry.default:
                continue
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
            meta = self._advanced_meta.get(id(key_edit))
            if meta and meta[0] == "env" and key == meta[1] and value == meta[2]:
                continue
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
            self.load_env()
            self._set_message(message, error=bool(result.errors))
            if self.main_window is not None:
                notify = getattr(self.main_window, "set_status_notice", None)
                if callable(notify):
                    notify(message)
                refresh = getattr(self.main_window, "refresh_status_bar", None)
                if callable(refresh):
                    refresh()
        except Exception as exc:
            self._set_message(f"保存失败：{exc}", error=True)
        finally:
            self.save_button.setEnabled(True)
