"""GTClient MCP 工具服务 —— 把本机命令注册表以 MCP 工具形式开放给云平台/外部调用。

设计约束：
  * **默认关闭**（GT_MCP_ENABLED=0），且 `mcp` 依赖为懒导入 —— 缺失时只记日志，
    绝不影响客户端启动与 MQTT/UI 等既有功能；
  * 工具与 MQTT 命令同源同门控（见 mcp_server/tools.py）；
  * GUI 集成：`main.py` 调 `start()`（http 模式，后台线程承载）；
  * 本机 Agent 集成：`python -m mcp_server` 以 stdio 模式独立运行。
"""

from __future__ import annotations

import logging
import threading
import time

from .settings import MCPSettings, load_settings

logger = logging.getLogger("mcp")

_runner = None
_thread: threading.Thread | None = None
_lock = threading.Lock()

__all__ = ["current_settings", "is_enabled", "load_settings", "main", "start", "stop"]


def is_enabled() -> bool:
    """总开关（GT_MCP_ENABLED），配置非法时视为关闭并告警。"""
    try:
        return load_settings().enabled
    except ValueError as exc:
        logger.warning("MCP 配置非法，服务保持关闭: %s", exc)
        return False


def current_settings() -> MCPSettings:
    return load_settings()


def _server_started(runner) -> bool:
    server = getattr(runner, "_server", None)
    return bool(server is not None and getattr(server, "started", False))


def start() -> bool:
    """启动 MCP HTTP 服务（后台守护线程）。已在运行或未启用时为空操作。

    Returns:
        是否处于运行状态（新启动或原本已在运行）。
    """
    global _runner, _thread
    try:
        settings = load_settings()
    except ValueError as exc:
        logger.warning("MCP 配置非法，服务保持关闭: %s", exc)
        return False
    if not settings.enabled:
        return False
    if settings.transport != "http":
        logger.info("MCP transport=%s 请用 `python -m mcp_server` 启动，本次跳过", settings.transport)
        return False

    with _lock:
        if _thread is not None and _thread.is_alive():
            return True
        try:
            from .http_app import HttpRunner
        except ImportError as exc:  # mcp 依赖缺失：只记日志，不影响其他功能
            logger.warning("未安装 mcp 依赖，MCP 服务不可用（pip install mcp）: %s", exc)
            return False
        runner = HttpRunner(settings)
        thread = threading.Thread(target=runner.run_blocking, name="gtclient-mcp", daemon=True)
        thread.start()
        deadline = time.monotonic() + 5
        while thread.is_alive() and time.monotonic() < deadline and not _server_started(runner):
            time.sleep(0.05)
        if not _server_started(runner):
            logger.warning("MCP 服务启动失败或超时（端口 %s:%s 是否被占用？）",
                           settings.host, settings.port)
            return False
        _runner, _thread = runner, thread
        logger.info("MCP 服务已启动: %s（%d 个工具）", settings.url(), len(_tool_specs()))
        return True


def _tool_specs() -> list:
    from .tools import tool_specs

    settings = load_settings()
    return tool_specs(allowlist=settings.tool_allowlist, exclude=settings.exclude)


def stop() -> None:
    """停止 MCP HTTP 服务（未运行时空操作）。最多等待 8 秒优雅退出。"""
    global _runner, _thread
    with _lock:
        runner, thread = _runner, _thread
        _runner, _thread = None, None
    if runner is not None:
        runner.stop()
    if thread is not None and thread.is_alive():
        thread.join(timeout=8)
        logger.info("MCP 服务已停止")


def main() -> None:
    """`python -m mcp_server` 入口：http 模式前台运行，stdio 模式走标准输入输出。"""
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s [%(levelname)s] %(name)s - %(message)s")
    settings = load_settings()
    if not settings.enabled:
        logger.warning("MCP 未启用（GT_MCP_ENABLED=0），退出")
        return
    if settings.transport == "stdio":
        _run_stdio()
        return
    from .http_app import HttpRunner

    HttpRunner(settings).run_blocking()


def _run_stdio() -> None:
    import anyio

    from .server import build_server

    settings = load_settings()
    server = build_server(allowlist=settings.tool_allowlist, exclude=settings.exclude)

    async def run() -> None:
        from mcp.server.stdio import stdio_server

        async with stdio_server() as (read_stream, write_stream):
            await server.run(read_stream, write_stream,
                             server.create_initialization_options())

    anyio.run(run)


if __name__ == "__main__":
    main()