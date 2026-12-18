"""全局主题系统：所有颜色从 token 取值，禁止在控件里写死色号。"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from PyQt6 import sip
from PyQt6.QtCore import QObject, pyqtSignal

from config import config_dir


@dataclass(frozen=True)
class Theme:
    bg: str
    surface: str
    surface_alt: str
    border: str
    text: str
    text_muted: str
    text_on_accent: str
    accent: str
    accent_hover: str
    success: str
    warning: str
    danger: str
    nav_bg: str
    nav_text: str
    nav_active_bg: str
    nav_active_text: str
    statusbar_bg: str
    card_bg: str
    card_border: str


THEMES = {
    "light": Theme(
        bg="#F2F6FA", surface="#FFFFFF", surface_alt="#EAF1F6", border="#D3DEE7",
        text="#1E2A35", text_muted="#5D6D7B", text_on_accent="#FFFFFF",
        accent="#2E7D8C", accent_hover="#246674", success="#2E9B6A",
        warning="#D98A2B", danger="#D95D5D",
        nav_bg="#FFFFFF", nav_text="#2B3945", nav_active_bg="#2E7D8C",
        nav_active_text="#FFFFFF", statusbar_bg="#FFFFFF",
        card_bg="#FFFFFF", card_border="#D3DEE7",
    ),
    "dark_sidebar": Theme(
        bg="#F2F6FA", surface="#FFFFFF", surface_alt="#EAF1F6", border="#D3DEE7",
        text="#1E2A35", text_muted="#5D6D7B", text_on_accent="#FFFFFF",
        accent="#2E7D8C", accent_hover="#246674", success="#2E9B6A",
        warning="#D98A2B", danger="#D95D5D",
        nav_bg="#16212B", nav_text="#C5D1DB", nav_active_bg="#2E7D8C",
        nav_active_text="#FFFFFF", statusbar_bg="#FFFFFF",
        card_bg="#FFFFFF", card_border="#D3DEE7",
    ),
    "dark": Theme(
        bg="#0F171F", surface="#17232D", surface_alt="#1F2E3A", border="#2C3E4D",
        text="#E6EEF3", text_muted="#9FB0BD", text_on_accent="#F8FCFD",
        accent="#48A9B8", accent_hover="#66C3D0", success="#4CAF7A",
        warning="#E6A84A", danger="#E06C6C",
        nav_bg="#0A1117", nav_text="#B7C6D1", nav_active_bg="#266E79",
        nav_active_text="#F8FCFD", statusbar_bg="#111A22",
        card_bg="#17232D", card_border="#2C3E4D",
    ),
}


class ThemeManager(QObject):
    theme_changed = pyqtSignal(str)

    def __init__(self):
        super().__init__()
        self.name = "dark"

    @classmethod
    def instance(cls) -> "ThemeManager":
        global _manager
        if _manager is None or sip.isdeleted(_manager):
            _manager = cls()
        return _manager

    def _config_path(self) -> Path:
        return Path(config_dir()) / "theme.json"

    def load(self) -> None:
        try:
            with open(self._config_path(), encoding="utf-8") as stream:
                value = json.load(stream).get("theme")
        except (OSError, ValueError):
            value = None
        self.name = value if value in THEMES else "dark"

    def set(self, name: str) -> None:
        if name not in THEMES:
            raise ValueError(f"未知主题: {name}")
        self.name = name
        path = self._config_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as stream:
            json.dump({"theme": name}, stream)
        self.theme_changed.emit(name)


_manager: ThemeManager | None = None


def tokens() -> Theme:
    return THEMES[ThemeManager.instance().name]


def qss() -> str:
    t = tokens()
    return f"""
QWidget {{ background: {t.bg}; color: {t.text}; }}
QPushButton {{
    background: {t.surface}; color: {t.text};
    border: 2px solid {t.border}; border-radius: 6px; padding: 6px 14px;
}}
QPushButton:hover {{ border-color: {t.accent}; }}
QPushButton:disabled {{ color: {t.text_muted}; background: {t.surface_alt}; }}
QLineEdit, QComboBox, QPlainTextEdit {{
    background: {t.surface}; color: {t.text};
    border: 1px solid {t.border}; border-radius: 4px; padding: 4px 8px;
}}
QStatusBar {{ background: {t.statusbar_bg}; color: {t.text}; }}
QToolTip {{ background: {t.surface}; color: {t.text}; border: 1px solid {t.border}; }}
QMenu {{ background: {t.surface}; color: {t.text}; border: 1px solid {t.border}; padding: 4px; }}
QMenu::item {{ padding: 6px 18px; border-radius: 4px; }}
QMenu::item:selected {{ background: {t.accent}; color: {t.text_on_accent}; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {t.border}; min-height: 30px; border-radius: 4px; }}
QScrollBar::handle:vertical:hover {{ background: {t.accent}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {t.border}; min-width: 30px; border-radius: 4px; }}
QScrollBar::handle:horizontal:hover {{ background: {t.accent}; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0px; }}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{ background: transparent; }}
"""


def apply(app) -> None:
    app.setStyleSheet(qss())


class LegacyPalette:
    """给尚未逐项迁移的页面提供动态 token 映射。"""

    def __getitem__(self, key: str) -> str:
        t = tokens()
        mapping = {
            "bg": t.bg,
            "card": t.card_bg,
            "text": t.text,
            "text_on_accent": t.text_on_accent,
            "text_primary": t.text,
            "text_secondary": t.text_muted,
            "text_sub": t.text_muted,
            "border": t.border,
            "accent": t.accent,
            "accent_hover": t.accent_hover,
            "success": t.success,
            "warning": t.warning,
            "danger": t.danger,
            "muted": t.border,
            "surface_alt": t.surface_alt,
            "hover_success": t.success,
            "hover_danger": t.danger,
            "warning_strong": t.warning,
            "warning_hover": t.warning,
            "log_bg": THEMES["dark"].nav_bg,
            "log_text": THEMES["dark"].text,
            "log_border": t.border,
            "log_time": t.text_muted,
            "log_info": "#4EC9B0",
            "log_error": "#F44747",
            "log_warn": "#DCDCAA",
            "log_debug": "#9CDCFE",
            "log_cmd_in": "#CE9178",
            "log_cmd_out": "#569CD6",
            "log_status": "#DCA600",
            "log_system": "#C586C0",
            "status_ok": "#c8e6c9",
            "status_bad": "#ffcdd2",
        }
        return mapping[key]

    def get(self, key: str, default=None):
        try:
            return self[key]
        except KeyError:
            return default


LEGACY_COLORS = LegacyPalette()
