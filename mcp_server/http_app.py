"""Streamable HTTP 承载 —— Starlette 应用 + Bearer 鉴权 + 会话管理。"""

from __future__ import annotations

import contextlib
import hmac
import logging

import uvicorn
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.types import Scope

from mcp.server.streamable_http_manager import StreamableHTTPSessionManager

from .server import build_server
from .settings import MCPSettings

logger = logging.getLogger("mcp-http")


class _BearerAuthMiddleware:
    """纯 ASGI 中间件：校验 Authorization: Bearer <token>，失败返回 401。"""

    def __init__(self, app, token: str):
        self.app = app
        self._expected = f"Bearer {token}"

    async def __call__(self, scope: Scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {key.lower(): value for key, value in scope.get("headers") or []}
        supplied = headers.get(b"authorization", b"").decode("latin-1").strip()
        if supplied and hmac.compare_digest(supplied, self._expected):
            await self.app(scope, receive, send)
            return
        response = JSONResponse(
            {"error": "未授权：缺少或错误的 Bearer 令牌"}, status_code=401)
        await response(scope, receive, send)


class _ASGIHandler:
    """把 ASGI 三参函数包装成类实例 —— Route 会将其识别为原生 ASGI 应用。"""

    def __init__(self, handler):
        self._handler = handler

    async def __call__(self, scope, receive, send):
        await self._handler(scope, receive, send)


def build_http_app(settings: MCPSettings) -> Starlette:
    """构建可被 uvicorn 运行的 ASGI 应用（无状态 JSON 会话模式）。"""
    server = build_server(allowlist=settings.tool_allowlist, exclude=settings.exclude)
    manager = StreamableHTTPSessionManager(
        app=server, json_response=True, stateless=True,
    )

    async def asgi_handle_mcp(scope, receive, send):
        await manager.handle_request(scope, receive, send)

    @contextlib.asynccontextmanager
    async def lifespan(app):
        async with manager.run():
            logger.info("MCP 会话管理器已就绪: %s", settings.url())
            yield

    base = settings.path.rstrip("/")
    # 精确匹配带/不带尾部斜杠两种拼法，避免 307 重定向（部分 MCP 客户端不跟随）；
    # 用类实例承载 ASGI 处理器，各版本 Starlette 的 Route 都会按原生 ASGI 应用对待
    methods = ["GET", "POST", "DELETE"]
    handler = _ASGIHandler(asgi_handle_mcp)
    app = Starlette(
        routes=[
            Route(base, handler, methods=methods),
            Route(f"{base}/", handler, methods=methods),
        ],
        lifespan=lifespan,
    )
    if settings.token:
        app = _BearerAuthMiddleware(app, settings.token)  # type: ignore[assignment]
    return app


class HttpRunner:
    """在 uvicorn 中承载 MCP HTTP 服务，支持 stop() 优雅退出。"""

    def __init__(self, settings: MCPSettings):
        self.settings = settings
        self.app = build_http_app(settings)
        self._server: uvicorn.Server | None = None

    def run_blocking(self) -> None:
        config = uvicorn.Config(
            self.app, host=self.settings.host, port=self.settings.port,
            log_level="warning", lifespan="on", timeout_keep_alive=2,
        )
        self._server = uvicorn.Server(config)
        self._server.run()

    def stop(self) -> None:
        if self._server is not None:
            self._server.should_exit = True


__all__ = ["HttpRunner", "build_http_app"]