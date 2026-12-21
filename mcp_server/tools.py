"""工具层 —— CommandHandler 注册表到 MCP 工具定义的唯一映射。

工具与 MQTT 命令**同源同门控**：
  * 列表 = `CommandHandler.describe_commands()` 中当前启用的命令（含本地策略
    文件 / 云端策略的开关结果），另可叠加允许/排除名单；
  * 调用 = `CommandHandler.execute(name, params)`，云端能力与撤销门控自动生效。

因此任何一条 `@CommandHandler.register` 的命令都会同时出现在
MQTT 下发、HTTP 轮询、面板调试与 MCP 工具四个入口。
"""

from __future__ import annotations

import logging
from typing import Any, Tuple

from mqtt.commands import DEFAULT_PARAMS_SCHEMA, CommandHandler

logger = logging.getLogger("mcp-tools")


def tool_specs(allowlist: Tuple[str, ...] | None = None,
               exclude: Tuple[str, ...] = ()) -> list[dict]:
    """当前可暴露的 MCP 工具定义列表（name / description / inputSchema）。"""
    specs = []
    for spec in CommandHandler.describe_commands():
        name = spec["name"]
        if not CommandHandler.is_enabled(name):
            continue
        if allowlist is not None and name not in allowlist:
            continue
        if name in exclude:
            continue
        specs.append({
            "name": name,
            "description": spec["description"] or name,
            "inputSchema": spec.get("parameters") or DEFAULT_PARAMS_SCHEMA,
        })
    return specs


def invoke(name: str, arguments: Any = None) -> dict:
    """执行一个工具调用，返回统一信封 {success, result|error}。"""
    if not isinstance(arguments, dict):
        arguments = {}
    outcome = CommandHandler.execute(name, dict(arguments))
    if outcome.get("success"):
        return {"success": True, "result": outcome.get("result")}
    return {"success": False, "error": outcome.get("error")}


__all__ = ["invoke", "tool_specs"]