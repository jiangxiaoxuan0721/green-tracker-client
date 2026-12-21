"""应用生命周期 —— Ctrl+C/SIGTERM 优雅退出与后台服务统一清理。

背景：GUI 里若没有 SIGINT 处理器，Ctrl+C 会让 Python 在任意正在执行的
Qt 回调中抛 KeyboardInterrupt；PyQt 对虚函数/槽中未处理异常的策略是
qFatal → abort（表现为 `Fatal Python error: Aborted` + core dumped）。

方案：`signal.set_wakeup_fd` + `QSocketNotifier` 让 Qt 事件循环在信号到达时
立即唤醒并回到 Python，处理器再经事件循环投递退出请求：

  * 即时响应，无需轮询定时器；
  * 退出请求不在信号上下文里直接操作 Qt（先排空唤醒字节再走 closeAllWindows）；
  * 第二次 Ctrl+C 视为用户强杀，直接 `os._exit(130)`。

`shutdown_services()` 在 `app.exec()` 返回后调用：按序停止 MQTT（发布 offline）、
云端签到、虚拟传感器与 MCP 服务；幂等，单步失败不影响其余步骤。
"""

from __future__ import annotations

import logging
import os
import signal
import socket
import threading

logger = logging.getLogger("app-lifecycle")

_FORCE_EXIT_CODE = 130  # 128 + SIGINT(2)，与 shell 约定一致

# 守卫状态（进程内单例；notifier/socketpair 必须持有引用防止被垃圾回收）
_guard: dict = {
    "installed": False,
    "notifier": None,
    "read_fd": None,
    "write_fd": None,
    "old_int": None,
    "old_term": None,
    "quitting": False,
    "request_quit": None,
}


def install_ctrl_c_guard(request_quit) -> bool:
    """安装 Ctrl+C/SIGTERM 守卫（重复安装为空操作并返回 True）。

    Args:
        request_quit: 无参回调；信号到达后在主线程事件循环中被调用，
            实现应当完成「关闭窗口 / quit()」的退出请求。
    """
    if threading.current_thread() is not threading.main_thread():
        logger.warning("Ctrl+C 守卫只能在主线程安装，已跳过")
        return False
    if _guard["installed"]:
        return True

    from PyQt6.QtCore import QSocketNotifier, QTimer

    read_fd, write_fd = socket.socketpair()
    read_fd.setblocking(False)
    write_fd.setblocking(False)

    def on_signal(signum, frame):
        if _guard["quitting"]:
            # 优雅退出可能被卡住（如不可中断的 IO）：再次按下视为强杀
            logger.warning("再次收到退出信号，强制退出")
            os._exit(_FORCE_EXIT_CODE)
        _guard["quitting"] = True
        logger.info("收到退出信号 %s，正在优雅退出…", signum)
        request_quit = _guard["request_quit"]
        try:
            from PyQt6.QtCore import QTimer

            QTimer.singleShot(0, request_quit)
        except Exception as exc:  # Qt 已拆装等极端情况：不再尝试优雅退出
            logger.warning("优雅退出请求失败，直接退出: %s", exc)
            os._exit(_FORCE_EXIT_CODE)

    def drain():
        """排空唤醒字节；回到这里时解释器已执行挂起的信号处理器。"""
        try:
            while True:
                if not read_fd.recv(4096):
                    break
        except BlockingIOError:
            pass

    notifier = QSocketNotifier(read_fd.fileno(), QSocketNotifier.Type.Read)
    notifier.activated.connect(drain)

    old_int = signal.signal(signal.SIGINT, on_signal)
    old_term = signal.signal(signal.SIGTERM, on_signal)
    signal.set_wakeup_fd(write_fd.fileno())

    _guard.update(
        installed=True, notifier=notifier, read_fd=read_fd, write_fd=write_fd,
        old_int=old_int, old_term=old_term, quitting=False, request_quit=request_quit,
    )
    return True


def uninstall_ctrl_c_guard() -> None:
    """恢复原信号处理与 wakeup fd（测试或需要临时移除时使用）。"""
    if not _guard["installed"]:
        return
    signal.set_wakeup_fd(-1)
    if _guard["old_int"] is not None:
        signal.signal(signal.SIGINT, _guard["old_int"])
    if _guard["old_term"] is not None:
        signal.signal(signal.SIGTERM, _guard["old_term"])
    notifier = _guard["notifier"]
    if notifier is not None:
        try:
            notifier.activated.disconnect()
            notifier.setEnabled(False)
            notifier.deleteLater()
        except RuntimeError:
            pass  # Qt 对象已随应用拆装销毁
    for sock in (_guard["read_fd"], _guard["write_fd"]):
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass
    _guard.update(
        installed=False, notifier=None, read_fd=None, write_fd=None,
        old_int=None, old_term=None, quitting=False, request_quit=None,
    )


def shutdown_services() -> None:
    """停止全部后台服务（`app.exec()` 返回后调用；幂等，全程吞异常记日志）。"""
    _stop_mqtt()
    _stop_heartbeat()
    _stop_sensor()
    _stop_mcp()


def _stop_mqtt() -> None:
    try:
        from mqtt.manager import MQTTService

        service = MQTTService._instance
        if service is None or not service.is_running:
            return
        service.stop()
        logger.info("MQTT 服务已停止")
    except Exception as exc:
        logger.warning("MQTT 服务停止异常: %s", exc)


def _stop_heartbeat() -> None:
    try:
        from api.heartbeat import stop_heartbeat

        stop_heartbeat()
    except Exception as exc:
        logger.warning("云端签到停止异常: %s", exc)


def _stop_sensor() -> None:
    try:
        from device.runtime import reset_data_sensor

        reset_data_sensor()
    except Exception as exc:
        logger.warning("虚拟传感器停止异常: %s", exc)


def _stop_mcp() -> None:
    try:
        import mcp_server

        mcp_server.stop()
    except Exception as exc:
        logger.warning("MCP 服务停止异常: %s", exc)


__all__ = ["install_ctrl_c_guard", "shutdown_services", "uninstall_ctrl_c_guard"]