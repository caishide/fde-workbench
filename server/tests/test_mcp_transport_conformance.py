"""MCP Streamable HTTP / lifecycle 协议一致性探针（2025-03-26）。

核验基准（规范原文快照 2026-12-21）：
- https://modelcontextprotocol.io/specification/2025-03-26/basic/transports
- https://modelcontextprotocol.io/specification/2025-03-26/basic/lifecycle

本文件是**只读协议探针**：只调只读工具（help_fetch / system_status）与协议方法，
不创建项目、不写业务状态，不访问模型。缺口项在断言旁显式标注「已知缺口」，
缺口修复后对应断言按注释改。

B7 核验报告：docs/audit/MCP传输兼容性核验-2026-12-21.md
"""
from __future__ import annotations

import json
from uuid import uuid4

import pytest

from fde_api.auth.models import User
from fde_api.control.mcp_gateway import issue_mcp_token


MCP_PATH = "/api/v1/internal/ai/mcp"
MCP_ACCEPT = "application/json, text/event-stream"
PROTOCOL_VERSION = "2025-03-26"


@pytest.fixture
def mcp_headers(app, db_session):
    """管理员账号 + 其 15 分钟 MCP 短时效令牌（system_operator 全能力档）。"""
    admin = User(
        username=f"mcp-conformance-{uuid4().hex}",
        display_name="mcp-conformance",
        password_hash="unused-in-token-auth-tests",
        role="admin",
        is_active=True,
        must_change_password=False,
    )
    db_session.add(admin)
    db_session.commit()
    with app.app_context():
        token = issue_mcp_token(admin, all_projects=True)
    return {"Authorization": f"Bearer {token}", "Accept": MCP_ACCEPT}


def _post(client, headers, payload):
    return client.post(MCP_PATH, json=payload, headers=headers)


def _rpc(client, headers, method, params=None, *, rid="probe-1"):
    payload = {"jsonrpc": "2.0", "id": rid, "method": method}
    if params is not None:
        payload["params"] = params
    return _post(client, headers, payload)


def test_initialize_handshake_shape(client, mcp_headers):
    """initialize 响应形状：protocolVersion / capabilities.tools / serverInfo。"""
    response = _rpc(
        client,
        mcp_headers,
        "initialize",
        {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {},
            "clientInfo": {"name": "conformance-probe", "version": "0.1.0"},
        },
    )
    assert response.status_code == 200
    assert response.mimetype == "application/json"
    body = response.get_json()
    assert body["jsonrpc"] == "2.0"
    assert body["id"] == "probe-1"
    result = body["result"]
    assert result["protocolVersion"] == PROTOCOL_VERSION
    assert result["capabilities"] == {"tools": {}}
    assert isinstance(result["serverInfo"]["name"], str) and result["serverInfo"]["name"]
    assert isinstance(result["serverInfo"]["version"], str) and result["serverInfo"]["version"]


def test_initialized_notification_returns_202_without_body(client, mcp_headers):
    """notifications/initialized：仅通知无 id → HTTP 202 Accepted 且空响应体。"""
    response = _post(client, mcp_headers, {"jsonrpc": "2.0", "method": "notifications/initialized"})
    assert response.status_code == 202
    assert response.get_data() == b""


def test_protocol_version_negotiation_returns_server_supported_version(client, mcp_headers):
    """客户端带旧版 protocolVersion 时，服务端回自己支持的最新版（规范允许）。"""
    response = _rpc(
        client,
        mcp_headers,
        "initialize",
        {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "old", "version": "1"}},
    )
    assert response.status_code == 200
    assert response.get_json()["result"]["protocolVersion"] == PROTOCOL_VERSION


def test_ping_returns_empty_result(client, mcp_headers):
    response = _rpc(client, mcp_headers, "ping")
    assert response.status_code == 200
    assert response.get_json()["result"] == {}


def test_tools_list_shape_and_schema_invariants(client, mcp_headers):
    """tools/list：每项含 name/description/inputSchema/annotations，required ⊆ properties。"""
    response = _rpc(client, mcp_headers, "tools/list")
    assert response.status_code == 200
    tools = response.get_json()["result"]["tools"]
    assert isinstance(tools, list) and tools
    for tool in tools:
        assert isinstance(tool["name"], str) and tool["name"]
        assert isinstance(tool["description"], str)
        schema = tool["inputSchema"]
        assert schema["type"] == "object"
        assert isinstance(schema["properties"], dict)
        assert schema.get("additionalProperties") is False
        required = schema.get("required", [])
        assert isinstance(required, list)
        assert set(required) <= set(schema["properties"])
        annotations = tool["annotations"]
        assert isinstance(annotations["readOnlyHint"], bool)
        assert isinstance(annotations["destructiveHint"], bool)


def test_tools_call_success_envelope(client, mcp_headers):
    """tools/call 成功：result.content=[{type:text,text:JSON}] + isError=False。"""
    response = _rpc(client, mcp_headers, "tools/call", {"name": "help_fetch", "arguments": {}})
    assert response.status_code == 200
    body = response.get_json()
    result = body["result"]
    assert result["isError"] is False
    assert isinstance(result["content"], list) and result["content"]
    first = result["content"][0]
    assert first["type"] == "text"
    parsed = json.loads(first["text"])
    assert isinstance(parsed, dict)


def test_tools_call_tool_error_is_in_band_is_error(client, mcp_headers):
    """工具层错误（未知工具/参数无效）走 200 + isError=True 的带内错误。"""
    response = _rpc(client, mcp_headers, "tools/call", {"name": "not_a_real_tool", "arguments": {}})
    assert response.status_code == 200
    result = response.get_json()["result"]
    assert result["isError"] is True
    assert result["content"][0]["type"] == "text"
    assert result["content"][0]["text"]


def test_unknown_method_returns_method_not_found(client, mcp_headers):
    response = _rpc(client, mcp_headers, "no/such/method")
    assert response.status_code == 200
    error = response.get_json()["error"]
    assert error["code"] == -32601


def test_invalid_jsonrpc_envelope_rejected(client, mcp_headers):
    response = _post(client, mcp_headers, {"jsonrpc": "1.0", "id": 1, "method": "ping"})
    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == -32600


def test_missing_or_non_mcp_token_is_401(client, mcp_headers):
    assert client.post(MCP_PATH, json={"jsonrpc": "2.0", "id": 1, "method": "ping"}).status_code == 401
    headers = dict(mcp_headers)
    headers["Authorization"] = "Bearer not-a-token"
    assert _rpc(client, headers, "ping").status_code == 401


def test_batch_request_rejected_known_gap(client, mcp_headers):
    """已知缺口①：2025-03-26 Streamable HTTP 允许 POST 体为 JSON-RPC 批处理数组，
    当前实现只接受单个对象（数组 → 400 / -32600）。2025-06-18 起批处理已从规范移除，
    主流客户端按单条发送；若将来补批处理，改此断言为 200 + 数组响应。
    """
    response = client.post(
        MCP_PATH,
        json=[{"jsonrpc": "2.0", "id": 1, "method": "ping"}, {"jsonrpc": "2.0", "id": 2, "method": "ping"}],
        headers=mcp_headers,
    )
    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == -32600


def test_get_and_delete_method_not_allowed(client, mcp_headers):
    """GET 无 SSE 流 / DELETE 无会话：规范允许 405。"""
    assert client.get(MCP_PATH, headers=mcp_headers).status_code == 405
    assert client.delete(MCP_PATH, headers=mcp_headers).status_code == 405


def test_accept_header_not_enforced_server_side(client, mcp_headers):
    """规范要求客户端带 Accept: application/json, text/event-stream；
    服务端不强制校验（宽容），单响应 Content-Type 为 application/json（规范允许二选一）。"""
    headers = {"Authorization": mcp_headers["Authorization"]}
    response = _rpc(client, headers, "ping")
    assert response.status_code == 200
    assert response.mimetype == "application/json"


def test_origin_header_not_validated_known_gap(client, mcp_headers):
    """已知缺口②：规范要求 Streamable HTTP 服务端校验 Origin 头（防 DNS rebinding）。
    当前不校验——本端点为需 Bearer 短时效令牌的内网端点，未持令牌无法被浏览器侧利用；
    若将来对浏览器直连暴露，须补 Origin 白名单。修复后改此断言为 403。
    """
    headers = dict(mcp_headers)
    headers["Origin"] = "https://rebind.example"
    response = _rpc(client, headers, "ping")
    assert response.status_code == 200
