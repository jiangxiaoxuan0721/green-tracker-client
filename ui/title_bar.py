"""Windows 11 风格毛玻璃自定义标题栏：矢量窗口控制按钮、拖动贴边、双击放大缩小。"""
from __future__ import annotations

from PyQt6.QtCore import QPoint, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QMouseEvent, QPainter, QPen
from PyQt6.QtWidgets import QApplication, QHBoxLayout, QLabel, QPushButton, QWidget

from ui.theme import tokens


class _CaptionButton(QPushButton):
    """自绘 Windows 11 1px 矢量窗口控制按钮（最小化 / 最大化 / 还原 / 关闭）。"""

    def __init__(self, kind: str, parent: QWidget | None = None):
        super().__init__(parent)
        self._kind = kind
        self._hovered = False
        self._pressed = False
        self._rounded_top_right = False
        self.setFixedSize(46, 40)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.ArrowCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setStyleSheet("QPushButton { background: transparent; border: none; padding: 0; }")

    def set_kind(self, kind: str) -> None:
        self._kind = kind
        self.update()

    def set_rounded_top_right(self, enabled: bool) -> None:
        self._rounded_top_right = enabled
        self.update()

    def enterEvent(self, event) -> None:
        self._hovered = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:
        self._hovered = False
        self._pressed = False
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = True
            self.update()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._pressed = False
        self.update()
        super().mouseReleaseEvent(event)

    def _parse_color(self, value: str) -> QColor:
        text = value.strip()
        if text.startswith("rgba(") and text.endswith(")"):
            parts = [p.strip() for p in text[5:-1].split(",")]
            if len(parts) == 4:
                r, g, b = int(parts[0]), int(parts[1]), int(parts[2])
                a_raw = float(parts[3])
                a = int(a_raw * 255) if a_raw <= 1.0 else int(a_raw)
                return QColor(r, g, b, max(0, min(255, a)))
        return QColor(text)

    def paintEvent(self, event) -> None:
        t = tokens()
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = QRectF(self.rect())
        if self._hovered or self._pressed:
            if self._kind == "close":
                bg = QColor(t.close_hover_bg)
                if self._pressed:
                    bg = bg.darker(115)
            else:
                bg = self._parse_color(t.glass_hover)
                if self._pressed:
                    bg.setAlpha(min(255, bg.alpha() + 25))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(bg)
            if self._rounded_top_right:
                painter.drawRoundedRect(rect.adjusted(-10, 0, 0, 10), 10, 10)
            else:
                painter.drawRect(rect)

        fg = QColor(t.close_hover_text) if (self._kind == "close" and self._hovered) else QColor(t.text)
        pen = QPen(fg, 1.25)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
        painter.setPen(pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)

        cx = rect.center().x()
        cy = rect.center().y()

        if self._kind == "minimize":
            painter.drawLine(int(cx - 5), int(cy), int(cx + 5), int(cy))
        elif self._kind == "maximize":
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            painter.drawRect(QRectF(cx - 4.5, cy - 4.5, 9.0, 9.0))
        elif self._kind == "restore":
            painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
            # 前方小框
            painter.drawRect(QRectF(cx - 5.0, cy - 2.5, 7.5, 7.5))
            # 后方偏移上/右两折线
            painter.drawLine(int(cx - 2.5), int(cy - 5.0), int(cx + 5.0), int(cy - 5.0))
            painter.drawLine(int(cx + 5.0), int(cy - 5.0), int(cx + 5.0), int(cy + 2.5))
        elif self._kind == "close":
            d = 4.5
            painter.drawLine(int(cx - d), int(cy - d), int(cx + d), int(cy + d))
            painter.drawLine(int(cx + d), int(cy - d), int(cx - d), int(cy + d))


class TitleBar(QWidget):
    """自定义毛玻璃标题栏：支持拖拽移动、双击放大/还原以及 Windows 风格窗口按钮。"""

    maximize_toggled = pyqtSignal(bool)

    def __init__(self, target_window: QWidget, title: str = ""):
        super().__init__(target_window)
        self._window = target_window
        self._press_pos: QPoint | None = None
        self._drag_offset: QPoint | None = None
        self._dragging = False
        self._maximized = False

        self.setObjectName("titleBar")
        self.setFixedHeight(40)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(14, 0, 0, 0)
        layout.setSpacing(8)

        self.brand_dot = QLabel("●")
        self.brand_dot.setObjectName("brandDot")
        self.brand_dot.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(self.brand_dot)

        self.title_label = QLabel(title)
        self.title_label.setObjectName("titleBarTitle")
        self.title_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(self.title_label)

        self.sep_label = QLabel("/")
        self.sep_label.setObjectName("titleBarSep")
        self.sep_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.sep_label.hide()
        layout.addWidget(self.sep_label)

        self.page_label = QLabel("")
        self.page_label.setObjectName("titleBarPage")
        self.page_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.page_label.hide()
        layout.addWidget(self.page_label)

        layout.addStretch(1)

        self.min_button = _CaptionButton("minimize", self)
        self.min_button.setObjectName("captionMinButton")
        self.min_button.setToolTip("最小化")
        self.min_button.clicked.connect(self._window.showMinimized)

        self.max_button = _CaptionButton("maximize", self)
        self.max_button.setObjectName("captionMaxButton")
        self.max_button.setToolTip("最大化")
        self.max_button.clicked.connect(self.toggle_maximize)

        self.close_button = _CaptionButton("close", self)
        self.close_button.setObjectName("captionCloseButton")
        self.close_button.setToolTip("关闭")
        self.close_button.clicked.connect(self._window.close)

        layout.addWidget(self.min_button)
        layout.addWidget(self.max_button)
        layout.addWidget(self.close_button)

        self.apply_theme()

    def set_title(self, text: str) -> None:
        self.title_label.setText(text)

    def set_page_title(self, text: str) -> None:
        cleaned = (text or "").strip()
        if cleaned:
            self.page_label.setText(cleaned)
            self.sep_label.show()
            self.page_label.show()
        else:
            self.page_label.setText("")
            self.sep_label.hide()
            self.page_label.hide()

    def set_maximized(self, maximized: bool) -> None:
        self._maximized = maximized
        self.max_button.set_kind("restore" if maximized else "maximize")
        self.max_button.setToolTip("向下还原" if maximized else "最大化")
        self.close_button.set_rounded_top_right(not maximized)

    def toggle_maximize(self) -> None:
        if self._window.isMaximized():
            self._window.showNormal()
            self.set_maximized(False)
            self.maximize_toggled.emit(False)
        else:
            self._window.showMaximized()
            self.set_maximized(True)
            self.maximize_toggled.emit(True)

    def apply_theme(self) -> None:
        t = tokens()
        self.setStyleSheet(
            f"QWidget#titleBar {{ background: {t.glass_titlebar}; "
            f"border-bottom: 1px solid {t.glass_border}; }}"
        )
        self.brand_dot.setStyleSheet(
            f"QLabel#brandDot {{ color: {t.accent}; font-size: 12px; background: transparent; border: none; }}"
        )
        self.title_label.setStyleSheet(
            f"QLabel#titleBarTitle {{ color: {t.text}; font-size: 13px; font-weight: 600; "
            f"background: transparent; border: none; }}"
        )
        self.sep_label.setStyleSheet(
            f"QLabel#titleBarSep {{ color: {t.text_muted}; font-size: 12px; background: transparent; border: none; }}"
        )
        self.page_label.setStyleSheet(
            f"QLabel#titleBarPage {{ color: {t.text_muted}; font-size: 12px; font-weight: 500; "
            f"background: transparent; border: none; }}"
        )
        self.close_button.set_rounded_top_right(not self._maximized)
        self.min_button.update()
        self.max_button.update()
        self.close_button.update()

    def _is_on_caption_button(self, pos: QPoint) -> bool:
        child = self.childAt(pos)
        return isinstance(child, QPushButton)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and not self._is_on_caption_button(event.pos()):
            self._press_pos = event.globalPosition().toPoint()
            self._drag_offset = self._press_pos - self._window.frameGeometry().topLeft()
            self._dragging = False
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if not (event.buttons() & Qt.MouseButton.LeftButton) or self._press_pos is None:
            super().mouseMoveEvent(event)
            return

        current = event.globalPosition().toPoint()
        if not self._dragging:
            if (current - self._press_pos).manhattanLength() < QApplication.startDragDistance():
                return
            self._dragging = True

            # 最大化状态下拖拽标题栏：像 Windows 一样先还原并按比例定位到鼠标下方
            if self._window.isMaximized():
                ratio = event.pos().x() / max(1, self.width())
                self._window.showNormal()
                self.set_maximized(False)
                new_x = int(current.x() - self._window.width() * ratio)
                new_y = max(0, current.y() - self.height() // 2)
                self._window.move(new_x, new_y)
                self._drag_offset = current - self._window.frameGeometry().topLeft()

            handle = self._window.windowHandle()
            if handle is not None and handle.startSystemMove():
                self._press_pos = None
                self._drag_offset = None
                self._dragging = False
                event.accept()
                return

        if self._drag_offset is not None:
            self._window.move(current - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        self._press_pos = None
        self._drag_offset = None
        self._dragging = False
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and not self._is_on_caption_button(event.pos()):
            self._press_pos = None
            self._drag_offset = None
            self._dragging = False
            self.toggle_maximize()
            event.accept()
            return
        super().mouseDoubleClickEvent(event)
