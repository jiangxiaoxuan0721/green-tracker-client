"""全局主题系统：所有颜色从 token 取值，禁止在控件里写死色号。"""
from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from PyQt6 import sip
from PyQt6.QtCore import QEvent, QObject, QPointF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QFontMetrics, QPainter, QPen
from PyQt6.QtWidgets import QComboBox, QLabel, QSizePolicy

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
    # Windows 11 Fluent / 毛玻璃层次 token
    is_dark: bool = False
    window_bg: str = "rgba(242, 246, 250, 232)"
    mica_fallback_bg: str = (
        "qlineargradient(x1:0, y1:0, x2:1, y2:1, "
        "stop:0 rgba(247, 250, 253, 250), stop:0.5 rgba(240, 246, 251, 250), stop:1 rgba(235, 243, 249, 250))"
    )
    glass_titlebar: str = "rgba(255, 255, 255, 215)"
    glass_sidebar: str = "rgba(248, 251, 255, 224)"
    glass_card: str = "rgba(255, 255, 255, 240)"
    glass_statusbar: str = "rgba(248, 251, 255, 235)"
    glass_border: str = "rgba(180, 198, 214, 150)"
    glass_hover: str = "rgba(46, 125, 140, 24)"
    nav_hover_bg: str = "rgba(46, 125, 140, 22)"
    close_hover_bg: str = "#C42B1C"
    close_hover_text: str = "#FFFFFF"


THEMES = {
    "light": Theme(
        bg="#F2F6FA", surface="#FFFFFF", surface_alt="#E8F0F6", border="#C9D7E2",
        text="#1E2A35", text_muted="#546575", text_on_accent="#FFFFFF",
        accent="#2E7D8C", accent_hover="#246674", success="#2E9B6A",
        warning="#C97A1E", danger="#D95D5D",
        nav_bg="#FFFFFF", nav_text="#2B3945", nav_active_bg="#2E7D8C",
        nav_active_text="#FFFFFF", statusbar_bg="#FFFFFF",
        card_bg="#FFFFFF", card_border="#C9D7E2",
        is_dark=False,
        window_bg="rgba(242, 246, 250, 232)",
        mica_fallback_bg=(
            "qlineargradient(x1:0, y1:0, x2:1, y2:1, "
            "stop:0 rgba(247, 250, 253, 250), stop:0.5 rgba(241, 246, 251, 250), stop:1 rgba(235, 243, 249, 250))"
        ),
        glass_titlebar="rgba(255, 255, 255, 220)",
        glass_sidebar="rgba(249, 252, 255, 230)",
        glass_card="rgba(255, 255, 255, 244)",
        glass_statusbar="rgba(248, 251, 255, 236)",
        glass_border="rgba(182, 199, 214, 155)",
        glass_hover="rgba(30, 42, 53, 18)",
        nav_hover_bg="rgba(46, 125, 140, 24)",
    ),
    "dark_sidebar": Theme(
        bg="#F2F6FA", surface="#FFFFFF", surface_alt="#E8F0F6", border="#C9D7E2",
        text="#1E2A35", text_muted="#546575", text_on_accent="#FFFFFF",
        accent="#2E7D8C", accent_hover="#246674", success="#2E9B6A",
        warning="#C97A1E", danger="#D95D5D",
        nav_bg="#16212B", nav_text="#C5D1DB", nav_active_bg="#2E7D8C",
        nav_active_text="#FFFFFF", statusbar_bg="#FFFFFF",
        card_bg="#FFFFFF", card_border="#C9D7E2",
        is_dark=False,
        window_bg="rgba(242, 246, 250, 234)",
        mica_fallback_bg=(
            "qlineargradient(x1:0, y1:0, x2:1, y2:1, "
            "stop:0 rgba(247, 250, 253, 250), stop:0.5 rgba(241, 246, 251, 250), stop:1 rgba(235, 243, 249, 250))"
        ),
        glass_titlebar="rgba(248, 251, 255, 228)",
        glass_sidebar="rgba(20, 31, 41, 240)",
        glass_card="rgba(255, 255, 255, 244)",
        glass_statusbar="rgba(248, 251, 255, 236)",
        glass_border="rgba(182, 199, 214, 155)",
        glass_hover="rgba(30, 42, 53, 18)",
        nav_hover_bg="rgba(255, 255, 255, 34)",
    ),
    "dark": Theme(
        bg="#0F171F", surface="#1B2B37", surface_alt="#243745", border="#3E566B",
        text="#EDF4F8", text_muted="#B3C4D0", text_on_accent="#0B1319",
        accent="#5EC4D4", accent_hover="#7DD5E2", success="#55C08B",
        warning="#F0B75F", danger="#EC7E7E",
        nav_bg="#0A1117", nav_text="#C7D6E0", nav_active_bg="#2B7F8D",
        nav_active_text="#FFFFFF", statusbar_bg="#111A22",
        card_bg="#16242F", card_border="#3A5165",
        is_dark=True,
        window_bg="rgba(15, 23, 31, 226)",
        mica_fallback_bg=(
            "qlineargradient(x1:0, y1:0, x2:1, y2:1, "
            "stop:0 rgba(16, 25, 34, 248), stop:0.5 rgba(15, 23, 31, 248), stop:1 rgba(19, 31, 42, 248))"
        ),
        glass_titlebar="rgba(12, 19, 26, 228)",
        glass_sidebar="rgba(10, 17, 23, 232)",
        glass_card="rgba(24, 38, 49, 236)",
        glass_statusbar="rgba(14, 22, 30, 236)",
        glass_border="rgba(98, 128, 152, 95)",
        glass_hover="rgba(255, 255, 255, 28)",
        nav_hover_bg="rgba(94, 196, 212, 38)",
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


def _checkbox_check_icon() -> str:
    """勾选指示器用的白色对勾图标（缓存到配置目录），返回 QSS 可用的路径。"""
    path = Path(config_dir()) / "cache" / "checkbox-check-14.png"
    if not path.exists():
        try:
            import io

            from PIL import Image, ImageDraw

            img = Image.new("RGBA", (14, 14), (0, 0, 0, 0))
            draw = ImageDraw.Draw(img)
            draw.line([(3, 7.5), (6, 10.5), (11, 3.5)], fill=(255, 255, 255, 255),
                      width=2, joint="curve")
            path.parent.mkdir(parents=True, exist_ok=True)
            img.save(path)
        except Exception:
            return ""
    return path.as_posix()


def qss() -> str:
    t = tokens()
    return f"""
QWidget {{
    background: {t.bg};
    color: {t.text};
    font-family: "Segoe UI Variable", "Segoe UI", "Microsoft YaHei UI", "PingFang SC", "Noto Sans CJK SC", sans-serif;
}}
QLabel {{
    background: transparent;
}}
QDialog {{
    background: {t.bg};
    color: {t.text};
}}
QPushButton {{
    background: {t.surface}; color: {t.text};
    border: 1px solid {t.border}; border-radius: 7px; padding: 6px 14px;
}}
QPushButton:hover {{ border-color: {t.accent}; background: {t.surface_alt}; }}
QPushButton:pressed {{ background: {t.surface_alt}; border-color: {t.accent}; }}
QPushButton:disabled {{ color: {t.text_muted}; background: {t.surface_alt}; border-color: {t.border}; }}
QLineEdit, QComboBox, QPlainTextEdit, QTextEdit, QListWidget {{
    background: {t.surface}; color: {t.text};
    border: 1px solid {t.border}; border-radius: 7px; padding: 6px 10px;
    selection-background-color: {t.accent}; selection-color: {t.text_on_accent};
}}
QLineEdit:hover, QComboBox:hover {{ border-color: {t.accent}; }}
QLineEdit:focus, QComboBox:focus, QPlainTextEdit:focus, QTextEdit:focus {{
    border-color: {t.accent};
}}
QComboBox {{ padding-right: 26px; }}
QComboBox::drop-down {{ border: none; width: 24px; }}
QComboBox QAbstractItemView {{
    background: {t.surface}; color: {t.text};
    border: 1px solid {t.border}; border-radius: 8px;
    selection-background-color: {t.accent}; selection-color: {t.text_on_accent};
    outline: 0;
    padding: 4px;
}}
QCheckBox {{
    background: transparent; color: {t.text}; spacing: 6px;
}}
QCheckBox::indicator {{
    width: 16px; height: 16px;
    border: 1px solid {t.border}; border-radius: 4px;
    background: {t.surface};
}}
QCheckBox::indicator:hover {{ border-color: {t.accent}; }}
QCheckBox::indicator:checked {{
    background: {t.accent}; border-color: {t.accent};
    image: url("{_checkbox_check_icon()}");
}}
QCheckBox::indicator:disabled {{
    background: {t.surface_alt}; border-color: {t.border};
}}
QListWidget {{ padding: 4px; }}
QListWidget::item {{ padding: 6px 8px; border-radius: 6px; }}
QListWidget::item:hover {{ background: {t.surface_alt}; }}
QListWidget::item:selected {{ background: {t.accent}; color: {t.text_on_accent}; }}
QTabWidget::pane {{
    border: 1px solid {t.glass_border}; border-radius: 10px;
    background: {t.card_bg}; top: 2px;
}}
QTabBar::tab {{
    background: transparent; color: {t.text_muted};
    border: none; border-radius: 7px;
    padding: 7px 16px; margin-right: 4px; font-weight: 600;
}}
QTabBar::tab:hover {{ color: {t.text}; background: {t.surface_alt}; }}
QTabBar::tab:selected {{ color: {t.accent}; background: {t.surface_alt}; }}
QGroupBox {{
    background: {t.card_bg}; color: {t.text};
    border: 1px solid {t.card_border}; border-radius: 10px;
    margin-top: 12px; padding: 16px 14px 14px 14px;
    font-weight: 600;
}}
QGroupBox::title {{
    subcontrol-origin: margin; subcontrol-position: top left;
    left: 14px; padding: 0 6px; color: {t.text_muted};
}}
QScrollArea {{ border: none; background: transparent; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QStatusBar {{
    background: {t.glass_statusbar};
    color: {t.text};
    border-top: 1px solid {t.glass_border};
}}
QStatusBar::item {{ border: none; }}
QToolTip, QLabel#qtooltip_label {{
    background-color: {t.surface};
    color: {t.text};
    border: 1px solid {t.accent};
    padding: 6px 10px;
    font-size: 12px;
    opacity: 255;
}}
QMenu {{
    background: {t.surface}; color: {t.text};
    border: 1px solid {t.border}; border-radius: 8px; padding: 4px;
}}
QMenu::item {{ padding: 6px 18px; border-radius: 6px; }}
QMenu::item:selected {{ background: {t.accent}; color: {t.text_on_accent}; }}
QScrollBar:vertical {{ background: transparent; width: 8px; margin: 2px; }}
QScrollBar::handle:vertical {{ background: {t.border}; min-height: 30px; border-radius: 4px; }}
QScrollBar::handle:vertical:hover {{ background: {t.accent}; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0px; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: transparent; }}
QScrollBar:horizontal {{ background: transparent; height: 8px; margin: 2px; }}
QScrollBar::handle:horizontal {{ background: {t.border}; min-width: 30px; border-radius: 4px; }}
QScrollBar::handle:horizontal:hover {{ background: {t.accent}; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0px; }}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{ background: transparent; }}
"""


def apply(app) -> None:
    if app is None:
        return
    t = tokens()
    # 样式表内容未变化时跳过重刷：offscreen 环境下反复 setStyleSheet
    # 会触发 Qt 样式系统段错误，且重复 polish 全部控件代价高昂。
    if app.styleSheet() != qss():
        try:
            from PyQt6.QtGui import QColor, QPalette

            palette = app.palette()
            palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(t.surface))
            palette.setColor(QPalette.ColorRole.ToolTipText, QColor(t.text))
            app.setPalette(palette)
        except Exception:
            pass
        app.setStyleSheet(qss())


class ComboBox(QComboBox):
    """统一下拉框：弹出列表容器去原生窗框，避免圆角列表外露方形边缘。

    QSS 将 `QComboBox QAbstractItemView` 画成圆角，但弹出容器本身仍是
    带窗框的不透明矩形窗口，圆角外会露出一圈方形边缘。这里把容器改成
    无边框 + 半透明背景，由圆角列表自身铺满整个弹出窗口。
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._polish_popup()

    def showPopup(self) -> None:
        self._polish_popup()
        super().showPopup()

    def _polish_popup(self) -> None:
        container = self.view().window()
        if container.windowFlags() & Qt.WindowType.FramelessWindowHint:
            return
        container.setWindowFlags(
            Qt.WindowType.Popup
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.NoDropShadowWindowHint
        )
        container.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        color = QColor(tokens().text_muted if self.isEnabled() else tokens().border)
        pen = QPen(color, 1.5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        painter.setPen(pen)
        cx = self.width() - 14.0
        cy = self.height() / 2.0
        painter.drawPolyline([
            QPointF(cx - 4.0, cy - 2.0),
            QPointF(cx, cy + 2.0),
            QPointF(cx + 4.0, cy - 2.0),
        ])


# ============================================================
# 统一卡片设计规范（所有页面卡片共用尺寸、字体、圆角与配色）
# ============================================================

PAGE_MARGINS = (20, 20, 20, 20)
PAGE_SPACING = 16
CARD_PADDING = (16, 16, 16, 16)
CARD_SPACING = 8
CARD_GRID_SPACING = 12
CARD_MIN_WIDTH = 340
CARD_MAX_WIDTH = 460
CARD_HEIGHT = 136
CARD_RADIUS = 10
FORM_CARD_MIN_WIDTH = 520
FORM_CARD_MAX_WIDTH = 960


def apply_card_bounds(card) -> None:
    """统一网格卡片的最小/最大宽度与固定高度，防止大屏拉伸或小屏压扁。"""
    card.setMinimumWidth(CARD_MIN_WIDTH)
    card.setMaximumWidth(CARD_MAX_WIDTH)
    card.setFixedHeight(CARD_HEIGHT)


def responsive_card_columns(
    available_width: int,
    *,
    min_card_width: int = CARD_MIN_WIDTH,
    spacing: int = CARD_GRID_SPACING,
    min_cols: int = 2,
) -> int:
    """根据可用像素宽度计算卡片网格列数（至少保留 min_cols 列）。"""
    if available_width <= 0:
        return min_cols
    return max(min_cols, (available_width + spacing) // (min_card_width + spacing))


def reflow_card_grid(
    grid,
    cards,
    available_width: int,
    *,
    min_card_width: int = CARD_MIN_WIDTH,
    spacing: int = CARD_GRID_SPACING,
    min_cols: int = 2,
) -> int:
    """按可用宽度重排网格中的卡片（仅重新定位，不销毁卡片实例与运行状态）。"""
    cols = responsive_card_columns(
        available_width,
        min_card_width=min_card_width,
        spacing=spacing,
        min_cols=min_cols,
    )
    items = list(cards)
    for card in items:
        grid.removeWidget(card)
    for col in range(max(grid.columnCount(), cols)):
        grid.setColumnStretch(col, 1 if col < cols else 0)
    for index, card in enumerate(items):
        grid.addWidget(card, index // cols, index % cols)
    return cols


def page_title_style(object_name: str = "pageTitle") -> str:
    t = tokens()
    return (
        f"QLabel#{object_name} {{ font-size: 20px; font-weight: 600; "
        f"color: {t.text}; background: transparent; border: none; }}"
    )


def card_style(object_name: str, *, hoverable: bool = True) -> str:
    t = tokens()
    hover = (
        f" QFrame#{object_name}:hover {{ border-color: {t.accent}; }}"
        if hoverable
        else ""
    )
    return (
        f"QFrame#{object_name} {{ background: {t.glass_card}; "
        f"border: 1px solid {t.glass_border}; border-radius: {CARD_RADIUS}px; }}"
        f"{hover}"
    )


def card_title_style(object_name: str = "cardTitle") -> str:
    t = tokens()
    return (
        f"QLabel#{object_name} {{ font-size: 15px; font-weight: 600; "
        f"color: {t.text}; background: transparent; border: none; }}"
    )


def card_meta_style(object_name: str = "cardMeta") -> str:
    t = tokens()
    return (
        f"QLabel#{object_name} {{ font-size: 12px; color: {t.text_muted}; "
        f"background: transparent; border: none; }}"
    )


def badge_style(tone: str = "muted", *, object_name: str = "cardBadge") -> str:
    t = tokens()
    tone_map = {
        "success": (t.success, t.success),
        "accent": (t.accent, t.accent),
        "warning": (t.warning, t.warning),
        "danger": (t.danger, t.danger),
        "muted": (t.text_muted, t.border),
    }
    fg, border = tone_map.get(tone, (t.text_muted, t.border))
    return (
        f"QLabel#{object_name} {{ font-size: 11px; font-weight: 600; color: {fg}; "
        f"background: {t.surface_alt}; border: 1px solid {border}; "
        f"border-radius: 5px; padding: 2px 9px; }}"
    )


def card_button_style(variant: str = "secondary") -> str:
    t = tokens()
    if variant == "primary":
        return (
            f"QPushButton {{ font-size: 12px; font-weight: 600; padding: 4px 14px; "
            f"background: {t.accent}; color: {t.text_on_accent}; "
            f"border: 1px solid {t.accent}; border-radius: 7px; }}"
            f"QPushButton:hover {{ background: {t.accent_hover}; border-color: {t.accent_hover}; }}"
            f"QPushButton:disabled {{ background: {t.surface_alt}; color: {t.text_muted}; border-color: {t.border}; }}"
        )
    if variant == "success":
        return (
            f"QPushButton {{ font-size: 12px; font-weight: 600; padding: 4px 14px; "
            f"background: {t.success}; color: {t.text_on_accent}; "
            f"border: 1px solid {t.success}; border-radius: 7px; }}"
            f"QPushButton:hover {{ border-color: {t.text}; }}"
            f"QPushButton:disabled {{ background: {t.surface_alt}; color: {t.text_muted}; border-color: {t.border}; }}"
        )
    if variant == "danger":
        return (
            f"QPushButton {{ font-size: 12px; font-weight: 600; padding: 4px 14px; "
            f"background: {t.danger}; color: {t.text_on_accent}; "
            f"border: 1px solid {t.danger}; border-radius: 7px; }}"
            f"QPushButton:hover {{ border-color: {t.text}; }}"
            f"QPushButton:disabled {{ background: {t.surface_alt}; color: {t.text_muted}; border-color: {t.border}; }}"
        )
    return (
        f"QPushButton {{ font-size: 12px; font-weight: 500; padding: 4px 12px; "
        f"background: {t.surface}; color: {t.text}; "
        f"border: 1px solid {t.border}; border-radius: 7px; }}"
        f"QPushButton:hover {{ background: {t.surface_alt}; border-color: {t.accent}; color: {t.accent}; }}"
        f"QPushButton:disabled {{ background: {t.surface_alt}; color: {t.text_muted}; border-color: {t.border}; }}"
    )


class ElidedLabel(QLabel):
    """按实际像素宽度动态省略的标签：空间充足时完整显示，仅在确实放不下时才省略并提示全文。"""

    def __init__(
        self,
        text: str = "",
        parent=None,
        *,
        elide_mode: Qt.TextElideMode = Qt.TextElideMode.ElideRight,
        auto_tooltip: bool = True,
    ):
        super().__init__("", parent)
        self._full_text = "" if text is None else str(text)
        self._elide_mode = elide_mode
        self._auto_tooltip = auto_tooltip
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self._refresh_elide()

    def full_text(self) -> str:
        return self._full_text

    def setText(self, text: str | None) -> None:
        self._full_text = "" if text is None else str(text)
        self._refresh_elide()

    def sizeHint(self) -> QSize:
        fm = QFontMetrics(self.font())
        margins = self.contentsMargins()
        width = fm.horizontalAdvance(self._full_text) + margins.left() + margins.right()
        return QSize(width, super().sizeHint().height())

    def minimumSizeHint(self) -> QSize:
        return QSize(min(self.sizeHint().width(), 48), super().minimumSizeHint().height())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._refresh_elide()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event is not None and event.type() in (
            QEvent.Type.FontChange,
            QEvent.Type.StyleChange,
        ):
            self._refresh_elide()

    def _refresh_elide(self) -> None:
        avail = self.contentsRect().width()
        if avail <= 0 or not self._full_text:
            elided = self._full_text
        else:
            elided = QFontMetrics(self.font()).elidedText(
                self._full_text, self._elide_mode, avail
            )
        super().setText(elided)
        if self._auto_tooltip:
            self.setToolTip(self._full_text if elided != self._full_text else "")


class LegacyPalette:
    """给尚未逐项迁移的页面提供动态 token 映射。"""

    def __getitem__(self, key: str) -> str:
        t = tokens()
        mapping = {
            "bg": t.bg,
            "card": t.card_bg,
            "glass_card": t.glass_card,
            "glass_border": t.glass_border,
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
            "log_border": "#2A3B4A",
            "log_time": "#8FA3B5",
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
