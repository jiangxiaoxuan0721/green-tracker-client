from PyQt6.QtWidgets import QApplication

from ui.main_window import MainWindow
from ui.theme import ThemeManager, THEMES


def test_theme_switch_updates_stylesheet(qapp):
    window = MainWindow()
    ThemeManager.instance().set("light")
    style = QApplication.instance().styleSheet()
    assert THEMES["light"].bg in style
    assert window._theme_button.text().endswith("浅色")
