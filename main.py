import multiprocessing
import os
import sys

from dotenv import load_dotenv

# 先导入 config：它在导入期就把配置目录里的 .env 写进 os.environ，
# 后面的 ui / api / device 模块才能读到正确的 API_BASE_URL、SECRET_KEY 等。
import config  # noqa: F401
import version

# 原生崩溃（如段错误）时打印 Python 调用栈，便于定位 Qt 平台相关问题
import faulthandler
import logging

faulthandler.enable()

# Ctrl+C / SIGTERM 优雅退出守卫 + 后台服务统一清理
# （旧模型布局迁移见下方；MCP 服务在 app.exec 返回后由 shutdown_services 停止）
from app_lifecycle import install_ctrl_c_guard, shutdown_services  # noqa: E402

# 旧模型布局（models/{arch}/{precision}）→ 唯一对象布局
# （models/{algorithm_id}/{arch}/{precision}）的幂等迁移；失败只记日志，不阻断启动。
try:
    from storage.model_layout import migrate_legacy_models

    migrate_legacy_models()
except Exception as _exc:  # pragma: no cover - 迁移是尽力而为
    logging.getLogger(__name__).warning("旧模型目录迁移失败: %s", _exc)

from ui.main_window import MainWindow
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QStyleFactory
from PyQt6.QtGui import QFont, QGuiApplication, QPalette, QColor

# 应用统一为浅色主题，与 ui 各页面的 COLORS 保持一致
_LIGHT_PALETTE = {
    QPalette.ColorRole.Window: "#FAFAFA",
    QPalette.ColorRole.WindowText: "#2D2D2D",
    QPalette.ColorRole.Base: "#FFFFFF",
    QPalette.ColorRole.AlternateBase: "#F5F5F5",
    QPalette.ColorRole.Text: "#2D2D2D",
    QPalette.ColorRole.Button: "#FFFFFF",
    QPalette.ColorRole.ButtonText: "#2D2D2D",
    QPalette.ColorRole.ToolTipBase: "#FFFFFF",
    QPalette.ColorRole.ToolTipText: "#2D2D2D",
    QPalette.ColorRole.Highlight: "#4A90A4",
    QPalette.ColorRole.HighlightedText: "#FFFFFF",
}


def _apply_light_theme(app: QApplication) -> None:
    """固定 Fusion 风格 + 浅色调色板。

    Windows 深色主题下 Qt 6.5+ 会直接采用系统深色 palette（前景为白色），
    而自定义样式表只写了浅色背景、部分控件未指定前景，就会出现白字白底；
    Linux 桌面默认浅色，所以此前一切正常。这里显式钉住浅色 palette，
    让系统主题不再影响未显式着色的控件（下拉列表、Tooltip、系统对话框等）。
    """
    if "Fusion" in QStyleFactory.keys():
        app.setStyleSheet("")
        app.setStyle("Fusion")
    palette = app.palette()
    for role, color in _LIGHT_PALETTE.items():
        palette.setColor(role, QColor(color))
    app.setPalette(palette)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    if version.is_frozen():
        cfg_dir = config.ensure_user_config()
        load_dotenv(os.path.join(cfg_dir, ".env"))

    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)

    app.setApplicationName(config.APP_SHORT_NAME)
    app.setApplicationDisplayName(config.APP_DISPLAY_NAME)

    _apply_light_theme(app)

    font = QFont()
    font.setPointSizeF(10.0 if sys.platform == "win32" else 10.5)
    app.setFont(font)

    window = MainWindow()
    window.show_page("tasks")

    # MCP 工具服务（默认关闭；GT_MCP_ENABLED=1 时以后台线程承载，失败不影响主程序）
    try:
        import mcp_server

        mcp_server.start()
    except Exception as mcp_exc:  # pragma: no cover - MCP 是尽力而为的附加能力
        logging.getLogger(__name__).warning("MCP 服务启动失败: %s", mcp_exc)

    window.show()

    # Ctrl+C / SIGTERM 守卫：优雅退出（关闭全部窗口 → app.exec 返回 → 统一清理服务），
    # 而不是在 Qt 回调里抛 KeyboardInterrupt 触发 PyQt 的 qFatal → abort。
    def _request_quit():
        app.closeAllWindows()
        app.quit()

    try:
        install_ctrl_c_guard(_request_quit)
    except Exception as exc:  # pragma: no cover - 守卫失败不应阻断启动
        logging.getLogger(__name__).warning("Ctrl+C 退出守卫安装失败: %s", exc)

    code = app.exec()
    shutdown_services()
    sys.exit(code)
