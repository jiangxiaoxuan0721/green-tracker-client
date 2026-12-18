from ui.main_window import MainWindow, NAV_ITEMS


def test_shell_has_five_navigation_buttons(qapp):
    window = MainWindow()
    assert window.nav_buttons.keys() == {
        "tasks", "units", "algorithms", "upload", "mqtt"
    }
    assert "home" not in window.nav_buttons
    assert [key for key, _label in NAV_ITEMS] == [
        "tasks", "units", "algorithms", "upload", "mqtt"
    ]


def test_show_page_activates_stack_and_calls_enter(qapp, monkeypatch):
    window = MainWindow()
    entered = []
    monkeypatch.setattr(window, "on_page_enter", entered.append)
    window.show_page("algorithms")
    assert window.stack.currentWidget() is window.nav_pages["algorithms"]
    assert entered == ["algorithms"]
