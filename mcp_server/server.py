"""MCP Server 构建 —— 工具列表与调用分发（低层 API，扁平参数 schema）。"""

from __future__ import annotations

import json
import logging
from typing import Any, Tuple

from mcp.server.lowlevel import Server
from mcp import types

from .tools import invoke, tool_specs

logger = logging.getLogger("mcp-server")


def _text_payload(payload: dict) -> list[types.TextContent]:
    return [types.TextContent(type="text", text=json.dumps(payload, ensure_ascii=False))]


def build_server(allowlist: Tuple[str, ...] | None = None,
                 exclude: Tuple[str, ...] = ()) -> Server:
    """构建 MCP Server：list_tools 暴露启用命令，call_tool 分发执行。"""
    server = Server("gtclient")

    @server.list_tools()
    async def list_tools() -> list[types.Tool]:
        return [
            types.Tool(name=spec["name"], description=spec["description"],
                       inputSchema=spec["inputSchema"])
            for spec in tool_specs(allowlist=allowlist, exclude=exclude)
        ]

    @server.call_tool()
    async def call_tool(name: str, arguments: dict[str, Any] | None) -> list[types.TextContent]:
        # CommandHandler.execute 是同步阻塞调用，放到工作线程避免卡住事件循环。
        import anyio

        payload = await anyio.to_thread.run_sync(invoke, name, arguments)
        if not payload.get("success"):
            logger.info("[mcp] 工具调用失败 %s: %s", name, payload.get("error"))
        return _text_payload(payload)

    return server


__all__ = ["build_server"]