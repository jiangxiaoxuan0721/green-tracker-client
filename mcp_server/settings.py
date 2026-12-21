"""MCP 服务配置 —— 全部来自环境变量，默认关闭。

| 变量 | 默认 | 说明 |
|------|------|------|
| GT_MCP_ENABLED  | 0     | 总开关（默认关闭，不影响既有部署） |
| GT_MCP_TRANSPORT| http  | `http`（Streamable HTTP）/ `stdio`（python -m mcp_server） |
| GT_MCP_HOST     | 127.0.0.1 | 仅 http；绑定非回环地址时必须配置 GT_MCP_TOKEN |
| GT_MCP_PORT     | 8765  | 仅 http |
| GT_MCP_PATH     | /mcp  | 仅 http |
| GT_MCP_TOKEN    | 空    | Bearer 令牌；非回环绑定时必填 |
| GT_MCP_COMMANDS | 空    | 逗号分隔工具允许名单；空 = 全部启用命令 |
| GT_MCP_EXCLUDE  | 空    | 逗号分隔排除名单，优先于允许名单 |
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Tuple

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _flag(name: str, default: str = "0") -> bool:
    return os.getenv(name, default).strip().lower() not in ("", "0", "false", "no", "off")


def _names(name: str) -> Tuple[str, ...]:
    raw = os.getenv(name, "").strip()
    if not raw:
        return ()
    return tuple(sorted({item.strip() for item in raw.split(",") if item.strip()}))


@dataclass(frozen=True)
class MCPSettings:
    """MCP 服务配置快照。"""

    enabled: bool = False
    transport: str = "http"
    host: str = "127.0.0.1"
    port: int = 8765
    path: str = "/mcp"
    token: str = ""
    allowlist: Tuple[str, ...] = field(default_factory=tuple)
    exclude: Tuple[str, ...] = field(default_factory=tuple)

    @property
    def loopback(self) -> bool:
        return self.host in _LOOPBACK_HOSTS

    @property
    def tool_allowlist(self) -> Tuple[str, ...] | None:
        """None 表示不限制（全部启用命令）。"""
        return self.allowlist or None

    def url(self) -> str:
        return f"http://{self.host}:{self.port}{self.path}"


def load_settings() -> MCPSettings:
    """从环境变量读取配置并做一致性校验，非法组合抛 ValueError。"""
    enabled = _flag("GT_MCP_ENABLED")
    transport = os.getenv("GT_MCP_TRANSPORT", "http").strip().lower() or "http"
    if transport not in ("http", "stdio"):
        raise ValueError(f"GT_MCP_TRANSPORT 只支持 http / stdio: {transport!r}")
    host = os.getenv("GT_MCP_HOST", "127.0.0.1").strip() or "127.0.0.1"
    try:
        port = int(os.getenv("GT_MCP_PORT", "8765"))
    except ValueError as exc:
        raise ValueError(f"GT_MCP_PORT 必须是整数: {os.getenv('GT_MCP_PORT')!r}") from exc
    if not 1 <= port <= 65535:
        raise ValueError(f"GT_MCP_PORT 超出范围: {port}")
    path = os.getenv("GT_MCP_PATH", "/mcp").strip() or "/mcp"
    if not path.startswith("/"):
        raise ValueError(f"GT_MCP_PATH 必须以 / 开头: {path!r}")
    token = os.getenv("GT_MCP_TOKEN", "").strip()
    settings = MCPSettings(
        enabled=enabled, transport=transport, host=host, port=port,
        path=path, token=token,
        allowlist=_names("GT_MCP_COMMANDS"), exclude=_names("GT_MCP_EXCLUDE"),
    )
    if transport == "http" and not settings.loopback and not token:
        raise ValueError("绑定非回环地址时必须配置 GT_MCP_TOKEN（Bearer 鉴权）")
    return settings


__all__ = ["MCPSettings", "load_settings"]