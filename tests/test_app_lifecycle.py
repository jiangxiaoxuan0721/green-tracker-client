"""Ctrl+C 退出守卫与后台服务统一清理测试。"""

import signal
import time

import pytest
from PyQt6.QtWidgets import QApplication


@pytest.fixture
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def restore_signals():
    """守卫安装后确保恢复原信号处理与 wakeup fd。"""
    yield
    import app_lifecycle

    app_lifecycle.uninstall_ctrl_c_guard()


def test_install_and_signal_triggers_quit_request(qapp):
    import app_lifecycle

    fired = []
    original_int = signal.getsignal(signal.SIGINT)
    original_term = signal.getsignal(signal.SIGTERM)

    assert app_lifecycle.install_ctrl_c_guard(lambda: fired.append("quit")) is True
    try:
        handler = signal.getsignal(signal.SIGINT)
        assert callable(handler)
        handler(signal.SIGINT, None)  # 模拟信号到达（不真实发信号）
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and not fired:
            QApplication.processEvents()
            time.sleep(0.01)
        assert fired == ["quit"]
    finally:
        app_lifecycle.uninstall_ctrl_c_guard()

    assert signal.getsignal(signal.SIGINT) is original_int
    assert signal.getsignal(signal.SIGTERM) is original_term


def test_install_is_idempotent(qapp):
    import app_lifecycle

    assert app_lifecycle.install_ctrl_c_guard(lambda: None) is True
    assert app_lifecycle.install_ctrl_c_guard(lambda: None) is True  # 幂等，不覆盖


def test_second_signal_force_exits(qapp, monkeypatch):
    import app_lifecycle

    exited = []
    monkeypatch.setattr(app_lifecycle.os, "_exit", lambda code: exited.append(code))
    assert app_lifecycle.install_ctrl_c_guard(lambda: None) is True
    try:
        handler = signal.getsignal(signal.SIGINT)
        handler(signal.SIGINT, None)  # 第一次：置 quitting 并请求优雅退出
        handler(signal.SIGINT, None)  # 第二次：视为强杀
        assert exited == [130]
    finally:
        app_lifecycle.uninstall_ctrl_c_guard()


def test_shutdown_services_safe_without_services(qapp):
    from app_lifecycle import shutdown_services

    shutdown_services()  # 无任何服务运行：全流程不抛异常
    shutdown_services()  # 幂等


def test_shutdown_services_stops_running_mqtt(qapp, monkeypatch):
    stopped = []

    class StubService:
        is_running = True

        def stop(self):
            stopped.append(True)

    import mqtt.manager as manager_mod

    monkeypatch.setattr(manager_mod.MQTTService, "_instance",
                        StubService(), raising=False)
    from app_lifecycle import shutdown_services

    shutdown_services()
    assert stopped == [True]