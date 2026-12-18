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
        bg="#F5F5F5", surface="#FFFFFF", surface_alt="#EFF6F7", border="#BDBDBD",
        text="#2D2D2D", text_muted="#757575", text_on_accent="#FFFFFF",
        accent="#4A90A4", accent_hover="#3D7A8C", success="#66BB6A",
        warning="#FFA726", danger="#EF5350",
        nav_bg="#FFFFFF", nav_text="#2D2D2D", nav_active_bg="#4A90A4",
        nav_active_text="#FFFFFF", statusbar_bg="#FFFFFF",
        card_bg="#FFFFFF", card_border="#BDBDBD",
    ),
    "dark_sidebar": Theme(
        bg="#F5F5F5", surface="#FFFFFF", surface_alt="#EFF6F7", border="#BDBDBD",
        text="#2D2D2D", text_muted="#757575", text_on_accent="#FFFFFF",
        accent="#4A90A4", accent_hover="#3D7A8C", success="#66BB6A",
        warning="#FFA726", danger="#EF5350",
        nav_bg="#2D2D2D", nav_text="#CFD8DA", nav_active_bg="#4A90A4",
        nav_active_text="#FFFFFF", statusbar_bg="#FFFFFF",
        card_bg="#FFFFFF", card_border="#BDBDBD",
    ),
    "dark": Theme(
        bg="#1E2A2E", surface="#26363B", surface_alt="#314449", border="#3A4A4F",
        text="#E3EBEC", text_muted="#9FB1B5", text_on_accent="#FFFFFF",
        accent="#5BAFC6", accent_hover="#7FC4D6", success="#66BB6A",
        warning="#FFB74D", danger="#EF6B65",
        nav_bg="#171F22", nav_text="#CFD8DA", nav_active_bg="#4A90A4",
        nav_active_text="#FFFFFF", statusbar_bg="#26363B",
        card_bg="#26363B", card_border="#3A4A4F",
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
"""


def apply(app) -> None:
    app.setStyleSheet(qss())
