"""MCP 工具服务测试（`mcp` 依赖缺失时整文件跳过）。"""

import pytest

pytest.importorskip("mcp")


@pytest.fixture(autouse=True)
def clean_policy():
    """隔离云端策略，测试后恢复。"""
    from mqtt.commands import CommandHandler

    CommandHandler.reset_policy()
    yield
    CommandHandler.reset_policy()


# ---------------------------------------------------------------------------
# 工具层：与 CommandHandler 同源同门控
# ---------------------------------------------------------------------------

def test_tool_specs_only_include_enabled_commands():
    from mqtt.commands import CommandHandler
    from mcp_server.tools import tool_specs

    names = {spec["name"] for spec in tool_specs()}
    assert {"ping", "load_model", "list_models", "list_algorithms"} <= names

    CommandHandler.apply_policy({"set_config": False})
    names = {spec["name"] for spec in tool_specs()}
    assert "set_config" not in names
    assert "ping" in names  # 公有基础指令不受策略禁用


def test_tool_specs_honour_allow_and_exclude_lists():
    from mcp_server.tools import tool_specs

    specs = tool_specs(allowlist=("ping", "load_model", "set_config"))
    assert {spec["name"] for spec in specs} == {"ping", "load_model", "set_config"}

    specs = tool_specs(allowlist=("ping", "load_model"), exclude=("load_model",))
    assert {spec["name"] for spec in specs} == {"ping"}


def test_declared_schema_passthrough_and_permissive_default():
    from mqtt.commands import CommandHandler
    from mcp_server.tools import tool_specs

    specs = {spec["name"]: spec for spec in tool_specs()}
    # 已声明 schema 的指令：原样透传
    assert specs["load_model"]["inputSchema"]["required"] == ["model"]
    assert specs["execute_shell"]["inputSchema"]["required"] == ["command"]
    # 显式声明「无参数」的指令：空 schema 原样透传（不再是宽松默认）
    assert specs["ping"]["inputSchema"] == {"type": "object", "properties": {}}
    # 未声明 parameters 的指令（第三方拓展）→ 宽松默认 schema

    @CommandHandler.register("tmp_no_schema_cmd", visibility="extension")
    def _tmp_no_schema_cmd(params):
        return {}

    try:
        tmp_spec = {s["name"]: s for s in tool_specs()}["tmp_no_schema_cmd"]
        assert tmp_spec["inputSchema"]["additionalProperties"] is True
    finally:
        CommandHandler._registry.pop("tmp_no_schema_cmd", None)
        CommandHandler._specs.pop("tmp_no_schema_cmd", None)

def test_invoke_returns_unified_envelope():
    from mcp_server.tools import invoke

    ok = invoke("ping")
    assert ok["success"] is True and ok["result"]["pong"] is True

    # 非对象参数收敛为空对象，不抛异常
    tolerant = invoke("ping", "not-a-dict")
    assert tolerant["success"] is True

    unknown = invoke("no_such_tool")
    assert unknown["success"] is False and "未知命令" in unknown["error"]


def test_invoke_respects_command_policy():
    from mqtt.commands import CommandHandler
    from mcp_server.tools import invoke

    CommandHandler.apply_policy({"cloud_probe": False})
    blocked = invoke("cloud_probe")
    assert blocked["success"] is False and "已被禁用" in blocked["error"]


# ---------------------------------------------------------------------------
# 配置
# ---------------------------------------------------------------------------

def test_settings_default_disabled(monkeypatch):
    from mcp_server.settings import load_settings

    for key in ("GT_MCP_ENABLED", "GT_MCP_TOKEN", "GT_MCP_COMMANDS", "GT_MCP_EXCLUDE"):
        monkeypatch.delenv(key, raising=False)
    settings = load_settings()
    assert settings.enabled is False
    assert settings.loopback is True
    assert settings.tool_allowlist is None


def test_settings_parse_lists_and_reject_invalid(monkeypatch):
    from mcp_server.settings import load_settings

    monkeypatch.setenv("GT_MCP_COMMANDS", " ping , load_model , ping ")
    monkeypatch.setenv("GT_MCP_EXCLUDE", "execute_shell")
    settings = load_settings()
    assert settings.allowlist == ("load_model", "ping")
    assert settings.exclude == ("execute_shell",)

    monkeypatch.setenv("GT_MCP_PORT", "not-a-number")
    with pytest.raises(ValueError, match="GT_MCP_PORT"):
        load_settings()


def test_settings_require_token_for_non_loopback(monkeypatch):
    from mcp_server.settings import load_settings

    monkeypatch.setenv("GT_MCP_ENABLED", "1")
    monkeypatch.setenv("GT_MCP_HOST", "0.0.0.0")
    monkeypatch.delenv("GT_MCP_TOKEN", raising=False)
    with pytest.raises(ValueError, match="GT_MCP_TOKEN"):
        load_settings()
    monkeypatch.setenv("GT_MCP_TOKEN", "secret")
    assert load_settings().token == "secret"


def test_is_enabled_and_start_noop_when_disabled(monkeypatch):
    import mcp_server

    monkeypatch.delenv("GT_MCP_ENABLED", raising=False)
    assert mcp_server.is_enabled() is False
    assert mcp_server.start() is False
    mcp_server.stop()  # 未运行时空操作


def test_is_enabled_reports_invalid_config(monkeypatch):
    import mcp_server

    monkeypatch.setenv("GT_MCP_ENABLED", "1")
    monkeypatch.setenv("GT_MCP_TRANSPORT", "websocket")
    assert mcp_server.is_enabled() is False  # 非法配置视为关闭而非崩溃


# ---------------------------------------------------------------------------
# HTTP 端到端（Starlette TestClient，不真实绑端口）
# ---------------------------------------------------------------------------

_INITIALIZE = {
    "jsonrpc": "2.0", "id": 1, "method": "initialize",
    "params": {"protocolVersion": "2025-06-18", "capabilities": {},
               "clientInfo": {"name": "pytest", "version": "0"}},
}
_ACCEPT = {"Accept": "application/json, text/event-stream"}


def _build_test_app():
    from mcp_server.http_app import build_http_app
    from mcp_server.settings import MCPSettings

    settings = MCPSettings(enabled=True, transport="http", host="127.0.0.1",
                           port=8765, path="/mcp", token="s3cret")
    return build_http_app(settings)


def test_http_app_requires_bearer_token():
    from starlette.testclient import TestClient

    app = _build_test_app()
    with TestClient(app) as client:
        denied = client.post("/mcp", json=_INITIALIZE, headers=_ACCEPT)
        assert denied.status_code == 401
        allowed = client.post("/mcp", json=_INITIALIZE,
                              headers={**_ACCEPT, "Authorization": "Bearer s3cret"})
        assert allowed.status_code == 200
        assert allowed.json()["result"]["serverInfo"]["name"] == "gtclient"


def test_http_app_exposes_enabled_commands_and_dispatches_calls():
    from mqtt.commands import CommandHandler
    from starlette.testclient import TestClient

    app = _build_test_app()
    headers = {**_ACCEPT, "Authorization": "Bearer s3cret"}
    # conftest 已把本地策略文件指向空文件，这里用云端策略模拟「禁用一条命令」
    CommandHandler.apply_policy({"set_config": False})
    with TestClient(app) as client:
        client.post("/mcp", json=_INITIALIZE, headers=headers)

        listed = client.post("/mcp", json={
            "jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}}, headers=headers)
        tools = {tool["name"]: tool for tool in listed.json()["result"]["tools"]}
        assert "ping" in tools and "load_model" in tools
        assert tools["load_model"]["inputSchema"]["required"] == ["model"]
        assert "set_config" not in tools  # 被策略禁用 → 不暴露

        called = client.post("/mcp", json={
            "jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"name": "ping", "arguments": {}}}, headers=headers)
        payload = called.json()["result"]["content"][0]["text"]
        assert '"success"' in payload and "pong" in payload

        missing = client.post("/mcp", json={
            "jsonrpc": "2.0", "id": 4, "method": "tools/call",
            "params": {"name": "load_model", "arguments": {}}}, headers=headers)
        payload = missing.json()["result"]["content"][0]["text"]
        # SDK 先按声明的 inputSchema 校验入参，缺必填项直接拒绝
        assert "required property" in payload or "缺少参数 model" in payload