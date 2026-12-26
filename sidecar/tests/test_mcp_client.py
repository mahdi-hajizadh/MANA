"""Comprehensive tests for the standalone MCP client (stdio, HTTP/SSE, manager, guardrails)."""

from __future__ import annotations

import http.server
import json
import math
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

SIDECAR_DIR = Path(__file__).resolve().parents[1]
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from mana_sidecar.mcp_client import (  # noqa: E402
    HttpMcpConnection,
    McpCallResult,
    McpConnection,
    McpConnectionError,
    McpError,
    McpManager,
    McpServerConfig,
    McpTimeoutError,
    StdioMcpConnection,
    make_namespaced_tool_name,
    parse_namespaced_tool_name,
    sanitize_server_id,
    sanitize_tool_input_schema,
)

# ---------------------------------------------------------------------------
# Minimal real stdio MCP server script executed via sys.executable -c
# ---------------------------------------------------------------------------

MOCK_STDIO_SERVER_CODE = r"""
import json, os, sys, time

if hasattr(sys.stdin, "reconfigure"):
    sys.stdin.reconfigure(encoding="utf-8")
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

env_marker = os.environ.get("MANA_TEST_MARKER", "")
init_proto = ""

for raw in sys.stdin:
    line = raw.strip()
    if not line:
        continue
    msg = json.loads(line)
    req_id = msg.get("id")
    method = msg.get("method", "")
    params = msg.get("params") or {}

    if method == "initialize":
        init_proto = params.get("protocolVersion", "")
        sys.stderr.write("mock stdio server initialized\n")
        sys.stderr.flush()
        # Emit a stray non-JSON line to verify reader resilience.
        sys.stdout.write("DEBUG stray banner\n")
        sys.stdout.flush()
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "mock-stdio", "version": "0.1.0"},
            },
        }
    elif method == "notifications/initialized":
        continue
    elif method == "tools/list":
        cursor = params.get("cursor")
        if not cursor:
            # Emit a notification before responding.
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/message", "params": {"text": "hi"}}) + "\n")
            sys.stdout.flush()
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "tools": [
                        {
                            "name": "echo",
                            "description": "Echo back input text.",
                            "inputSchema": {
                                "type": "object",
                                "properties": {"text": {"type": "string"}},
                                "required": ["text", "nonexistent_prop"],
                            },
                            "annotations": {"readOnlyHint": True},
                        },
                        {
                            "name": "math.add",
                            "description": "Add two numbers.",
                            "inputSchema": {
                                "type": "object",
                                "properties": {"a": {"type": "number"}, "b": {"type": "number"}},
                                "required": ["a", "b"],
                            },
                        },
                    ],
                    "nextCursor": "page2",
                },
            }
        else:
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "tools": [
                        {
                            "name": "slow",
                            "description": "Sleep before returning.",
                            "inputSchema": {
                                "type": "object",
                                "properties": {"seconds": {"type": "number"}},
                            },
                        },
                        {
                            "name": "fail_tool",
                            "description": "Always returns isError.",
                            "inputSchema": {"type": "object", "properties": {}},
                        },
                        {
                            "name": "crash",
                            "description": "Exit abruptly.",
                            "inputSchema": {"type": "object", "properties": {}},
                        },
                        {
                            "name": "meta",
                            "description": "Return structured content and init info.",
                            "inputSchema": {"type": "object", "properties": {}},
                        },
                    ]
                },
            }
    elif method == "tools/call":
        name = params.get("name", "")
        args = params.get("arguments") or {}
        if name == "echo":
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": f"ECHO:{args.get('text', '')}"}],
                },
            }
        elif name == "math.add":
            total = float(args.get("a", 0)) + float(args.get("b", 0))
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": str(total)}],
                    "structuredContent": {"sum": total},
                },
            }
        elif name == "meta":
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "structuredContent": {"protocolVersion": init_proto, "env": env_marker},
                },
            }
        elif name == "slow":
            time.sleep(float(args.get("seconds", 2.0)))
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": "finished"}]},
            }
        elif name == "fail_tool":
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "isError": True,
                    "content": [{"type": "text", "text": "boom from tool"}],
                },
            }
        elif name == "crash":
            sys.stderr.write("fatal simulated crash\n")
            sys.stderr.flush()
            sys.exit(42)
        else:
            resp = {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Unknown tool: {name}"},
            }
    else:
        resp = {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": -32601, "message": f"Unknown method: {method}"},
        }

    sys.stdout.write(json.dumps(resp) + "\n")
    sys.stdout.flush()
"""


# ---------------------------------------------------------------------------
# Helpers for fake HTTP MCP server tests
# ---------------------------------------------------------------------------


def _start_mock_http_mcp_server(
    *,
    mode: str = "json",
    session_id: str = "sess-mana-123",
    http_error_code: int | None = None,
) -> tuple[http.server.ThreadingHTTPServer, str, dict[str, Any]]:
    state: dict[str, Any] = {
        "requests": [],
        "delete_called": False,
        "delete_session_id": None,
        "mode": mode,
        "http_error_code": http_error_code,
    }

    class _Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, _format: str, *_args: Any) -> None:  # silence test logs
            return

        def do_DELETE(self) -> None:
            state["delete_called"] = True
            state["delete_session_id"] = self.headers.get("Mcp-Session-Id")
            self.send_response(204)
            self.end_headers()

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            payload = json.loads(raw.decode("utf-8"))
            state["requests"].append(
                {
                    "path": self.path,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "body": payload,
                }
            )

            err_code = state["http_error_code"]
            if err_code is not None:
                body = b'{"error": "server exploded"}'
                self.send_response(err_code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            method = payload.get("method", "")
            req_id = payload.get("id")
            if method == "notifications/initialized":
                self.send_response(202)
                self.send_header("Mcp-Session-Id", session_id)
                self.end_headers()
                return

            if method == "initialize":
                rpc_resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "protocolVersion": "2024-11-05",
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "mock-http", "version": "1.0.0"},
                    },
                }
            elif method == "tools/list":
                rpc_resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "tools": [
                            {
                                "name": "ping",
                                "description": "Ping remote HTTP MCP server.",
                                "inputSchema": {
                                    "type": "object",
                                    "properties": {"label": {"type": "string"}},
                                },
                                "annotations": {"readOnlyHint": True},
                            },
                            {
                                "name": "rich",
                                "description": "Return mixed content blocks.",
                                "inputSchema": {"type": "object", "properties": {}},
                            },
                        ]
                    },
                }
            elif method == "tools/call":
                params = payload.get("params") or {}
                tname = params.get("name")
                targs = params.get("arguments") or {}
                if tname == "ping":
                    rpc_resp = {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [{"type": "text", "text": f"pong:{targs.get('label', '')}"}],
                        },
                    }
                elif tname == "rich":
                    rpc_resp = {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "content": [
                                {"type": "text", "text": "hello"},
                                {"type": "resource", "resource": {"uri": "file:///a.txt", "text": "res-text"}},
                                {"type": "image", "mimeType": "image/png", "data": "AAAA"},
                                {"type": "audio", "mimeType": "audio/wav", "data": "BBBB"},
                            ]
                        },
                    }
                else:
                    rpc_resp = {
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "error": {"code": -32601, "message": "tool not found"},
                    }
            else:
                rpc_resp = {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": "unknown method"},
                }

            if state["mode"] == "sse":
                notif = {"jsonrpc": "2.0", "method": "notifications/progress", "params": {"p": 50}}
                sse_payload = (
                    ": keepalive comment\n\n"
                    f"event: message\ndata: {json.dumps(notif)}\n\n"
                    f"event: message\ndata: {json.dumps(rpc_resp)}\n\n"
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Mcp-Session-Id", session_id)
                self.send_header("Content-Length", str(len(sse_payload)))
                self.end_headers()
                self.wfile.write(sse_payload)
            else:
                body = json.dumps(rpc_resp).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Mcp-Session-Id", session_id)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, f"http://127.0.0.1:{port}/mcp", state


# ---------------------------------------------------------------------------
# 1. Config & Sanitization Tests
# ---------------------------------------------------------------------------


def test_config_roundtrip_and_id_sanitization() -> None:
    raw = {
        "id": "my server/v1!",
        "name": "My Server",
        "transport": "STDIO",
        "enabled": True,
        "command": sys.executable,
        "args": ["-V"],
        "env": {"FOO": "bar"},
        "require_confirmation": True,
        "trusted_tools": ["echo"],
        "timeout_s": 12.5,
    }
    cfg = McpServerConfig.from_dict(raw)
    assert cfg.id == "my_server_v1"
    assert cfg.transport == "stdio"
    assert cfg.timeout_s == 12.5
    as_dict = cfg.to_dict()
    assert McpServerConfig.from_dict(as_dict) == cfg

    assert sanitize_server_id("a__b___c") == "a_b_c"
    assert sanitize_server_id("  fs-local_1  ") == "fs-local_1"
    with pytest.raises(ValueError):
        sanitize_server_id("!!!$$$")


@pytest.mark.parametrize(
    "bad_raw",
    [
        "not-a-dict",
        {},
        {"id": "", "transport": "stdio", "command": "x"},
        {"id": "!!!", "transport": "stdio", "command": "x"},
        {"id": "s1", "transport": "grpc", "command": "x"},
        {"id": "s1", "transport": "stdio", "command": ""},
        {"id": "s1", "transport": "http", "url": ""},
        {"id": "s1", "transport": "http", "url": "ftp://example.com/mcp"},
        {"id": "s1", "transport": "stdio", "command": "x", "timeout_s": 0},
        {"id": "s1", "transport": "stdio", "command": "x", "timeout_s": -5},
        {"id": "s1", "transport": "stdio", "command": "x", "timeout_s": math.nan},
        {"id": "s1", "transport": "stdio", "command": "x", "timeout_s": math.inf},
        {"id": "s1", "transport": "stdio", "command": "x", "args": "not-a-list"},
        {"id": "s1", "transport": "stdio", "command": "x", "env": ["not", "dict"]},
        {"id": "s1", "transport": "stdio", "command": "x", "enabled": "yes"},
        {"id": "s1", "transport": "stdio", "command": "x", "require_confirmation": 1},
    ],
)
def test_config_validation_rejects_invalid_inputs(bad_raw: Any) -> None:
    with pytest.raises(ValueError):
        McpServerConfig.from_dict(bad_raw)


def test_disabled_config_allows_empty_command_or_url() -> None:
    c1 = McpServerConfig.from_dict({"id": "stub1", "name": "Stub", "transport": "stdio", "enabled": False})
    c2 = McpServerConfig.from_dict({"id": "stub2", "name": "Stub2", "transport": "http", "enabled": False})
    assert not c1.enabled
    assert not c2.enabled


def test_namespaced_tool_name_and_schema_sanitization() -> None:
    ns = make_namespaced_tool_name("fs-1", "read_file")
    assert ns == "mcp__fs-1__read_file"
    assert parse_namespaced_tool_name(ns) == ("fs-1", "read_file")
    assert parse_namespaced_tool_name("open_app") is None
    assert parse_namespaced_tool_name("mcp__") is None
    assert parse_namespaced_tool_name("mcp__onlyserver") is None

    long_ns = make_namespaced_tool_name("github", "very_long_remote_tool_name_that_exceeds_openai_sixty_four_character_limit")
    assert len(long_ns) <= 64
    assert long_ns.startswith("mcp__github__")

    schema = sanitize_tool_input_schema(
        {
            "type": "array",
            "properties": {"x": {"type": "integer"}, "bad": "oops"},
            "required": ["x", "missing"],
        }
    )
    assert schema["type"] == "object"
    assert schema["properties"]["bad"] == {"type": "string"}
    assert schema["required"] == ["x"]

    assert sanitize_tool_input_schema(None) == {"type": "object", "properties": {}}


# ---------------------------------------------------------------------------
# 2. Real End-to-End Stdio MCP Server Tests
# ---------------------------------------------------------------------------


def _make_stdio_config(server_id: str = "demo", **overrides: Any) -> McpServerConfig:
    defaults: dict[str, Any] = {
        "id": server_id,
        "name": "Demo Stdio",
        "transport": "stdio",
        "command": sys.executable,
        "args": ["-u", "-c", MOCK_STDIO_SERVER_CODE],
        "env": {"MANA_TEST_MARKER": "ok-42"},
        "timeout_s": 5.0,
    }
    defaults.update(overrides)
    return McpServerConfig(**defaults)


def test_stdio_end_to_end_initialize_list_call_timeout_cancel_crash_shutdown() -> None:
    cfg = _make_stdio_config(trusted_tools=["echo"])
    manager = McpManager()
    try:
        manager.configure([cfg])
        res = manager.connect_all()
        assert res == {"demo": None}

        status = manager.status_summary()
        assert len(status) == 1
        assert status[0] == {
            "id": "demo",
            "name": "Demo Stdio",
            "enabled": True,
            "connected": True,
            "tool_count": 6,
            "error": None,
        }

        # Verify pagination + schema generation + sanitization of math.add & required
        schemas = manager.openai_tool_schemas()
        by_name = {s["function"]["name"]: s["function"] for s in schemas}
        assert "mcp__demo__echo" in by_name
        assert "mcp__demo__math_add" in by_name
        assert by_name["mcp__demo__echo"]["parameters"]["required"] == ["text"]

        # Verify protocolVersion & env passthrough
        meta = manager.call_tool("mcp__demo__meta", {})
        assert meta.ok is True
        assert meta.structured_content == {"protocolVersion": "2024-11-05", "env": "ok-42"}

        # Call normal text tool
        echo = manager.call_tool("mcp__demo__echo", {"text": "سلام"})
        assert echo.ok is True
        assert echo.content_text == "ECHO:سلام"
        assert echo.elapsed_ms >= 0

        # Call sanitized dotted tool name (maps back to remote "math.add")
        added = manager.call_tool("mcp__demo__math_add", {"a": 1.5, "b": 2.5})
        assert added.ok is True
        assert added.structured_content == {"sum": 4.0}
        assert added.content_text == "4.0"

        # Call tool returning isError
        failed = manager.call_tool("mcp__demo__fail_tool", {})
        assert failed.ok is False
        assert failed.is_error is True
        assert "boom from tool" in (failed.error or "")

        # Cancellation before invocation
        cancel_ev = threading.Event()
        cancel_ev.set()
        cancelled = manager.call_tool("mcp__demo__echo", {"text": "x"}, cancel_event=cancel_ev)
        assert cancelled.ok is False
        assert "cancel" in (cancelled.error or "").lower()

        # Timeout test (use short-timeout server instance)
        short_cfg = _make_stdio_config(server_id="short", timeout_s=0.25)
        manager.configure([cfg, short_cfg])
        assert manager.connect_server("short") is True
        timed_out = manager.call_tool("mcp__short__slow", {"seconds": 3.0})
        assert timed_out.ok is False
        assert "timed out" in (timed_out.error or "").lower()

        # Crash / EOF test
        crashed = manager.call_tool("mcp__demo__crash", {})
        assert crashed.ok is False
        assert "fatal simulated crash" in (crashed.error or "") or "closed stdout" in (crashed.error or "")
        demo_status = {s["id"]: s for s in manager.status_summary()}["demo"]
        assert demo_status["connected"] is False
    finally:
        manager.shutdown()

    assert manager.list_tools() == []
    assert all(not s["connected"] for s in manager.status_summary())


def test_stdio_direct_connection_timeout_exception() -> None:
    cfg = _make_stdio_config(server_id="t1", timeout_s=0.2)
    conn = StdioMcpConnection(cfg)
    try:
        info = conn.connect()
        assert info["serverInfo"]["name"] == "mock-stdio"
        with pytest.raises(McpTimeoutError):
            conn.call_tool("slow", {"seconds": 2.0})
    finally:
        conn.close()
    assert conn.connected is False


# ---------------------------------------------------------------------------
# 3. Real HTTP / Streamable-HTTP (JSON + SSE + Mcp-Session-Id) Tests
# ---------------------------------------------------------------------------


def test_http_json_session_id_headers_and_delete() -> None:
    server, url, state = _start_mock_http_mcp_server(mode="json", session_id="sid-json-99")
    try:
        cfg = McpServerConfig(
            id="remote",
            name="Remote JSON",
            transport="http",
            url=url,
            headers={"Authorization": "Bearer secret-tok"},
            timeout_s=5.0,
        )
        conn = HttpMcpConnection(cfg)
        info = conn.connect()
        assert info["serverInfo"]["name"] == "mock-http"
        assert conn.session_id == "sid-json-99"

        tools = conn.list_tools()
        assert [t["name"] for t in tools] == ["ping", "rich"]

        # Subsequent requests include Authorization AND Mcp-Session-Id
        assert state["requests"][0]["headers"]["authorization"] == "Bearer secret-tok"
        assert state["requests"][1]["headers"]["mcp-session-id"] == "sid-json-99"
        assert state["requests"][2]["headers"]["mcp-session-id"] == "sid-json-99"

        res = conn.call_tool("ping", {"label": "ok"})
        assert res["content"][0]["text"] == "pong:ok"

        conn.close()
        assert state["delete_called"] is True
        assert state["delete_session_id"] == "sid-json-99"
    finally:
        server.shutdown()
        server.server_close()


def test_http_sse_stream_parsing_and_mixed_content_blocks() -> None:
    server, url, state = _start_mock_http_mcp_server(mode="sse", session_id="sid-sse-77")
    manager = McpManager()
    try:
        cfg = McpServerConfig(
            id="sse",
            name="Remote SSE",
            transport="http",
            url=url,
            timeout_s=5.0,
        )
        manager.configure([cfg])
        assert manager.connect_all() == {"sse": None}

        ping = manager.call_tool("mcp__sse__ping", {"label": "stream"})
        assert ping.ok is True
        assert ping.content_text == "pong:stream"

        rich = manager.call_tool("mcp__sse__rich", {})
        assert rich.ok is True
        assert "hello" in rich.content_text
        assert "res-text" in rich.content_text
        assert "[image: image/png]" in rich.content_text
        assert "[audio: audio/wav]" in rich.content_text
        assert state["requests"][-1]["headers"]["mcp-session-id"] == "sid-sse-77"
    finally:
        manager.shutdown()
        server.shutdown()
        server.server_close()


def test_http_error_reporting_and_cancel() -> None:
    server, url, state = _start_mock_http_mcp_server(mode="json", http_error_code=503)
    try:
        cfg = McpServerConfig(id="bad", name="Bad HTTP", transport="http", url=url, timeout_s=3.0)
        conn = HttpMcpConnection(cfg)

        ev = threading.Event()
        ev.set()
        with pytest.raises(McpError):
            conn.connect(cancel_event=ev)
        assert state["requests"] == []

        with pytest.raises(McpConnectionError) as exc_info:
            conn.connect()
        assert exc_info.value.code == 503
        assert "503" in str(exc_info.value)
        assert "server exploded" in str(exc_info.value)
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------------------
# 4. Manager Confirmation Guardrails & Hot-Reload Diffing
# ---------------------------------------------------------------------------


class _FakeConn(McpConnection):
    def __init__(self, config: McpServerConfig, tools: list[dict[str, Any]], *, fail_connect: bool = False) -> None:
        super().__init__(config)
        self._tools = tools
        self._fail_connect = fail_connect
        self.closed = False
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def connect(self, *, timeout_s: float | None = None, cancel_event: threading.Event | None = None) -> dict[str, Any]:
        del timeout_s, cancel_event
        if self._fail_connect:
            raise McpConnectionError("boom connect", server_id=self.config.id)
        self._connected = True
        return {"protocolVersion": "2024-11-05"}

    def _send_request(
        self,
        method: str,
        params: dict[str, Any] | None,
        *,
        timeout_s: float | None = None,
        cancel_event: threading.Event | None = None,
    ) -> Any:
        del timeout_s, cancel_event
        if method == "tools/list":
            return {"tools": self._tools}
        if method == "tools/call":
            p = params or {}
            self.calls.append((p["name"], p.get("arguments") or {}))
            return {"content": [{"type": "text", "text": f"called:{p['name']}"}]}
        raise McpError(f"unexpected {method}")

    def _send_notification(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> None:
        del method, params, timeout_s

    def close(self) -> None:
        self._connected = False
        self.closed = True


def test_confirmation_policy_matrix() -> None:
    tools = [
        {"name": "read_note", "description": "Read", "annotations": {"readOnlyHint": True}},
        {"name": "delete_note", "description": "Delete", "annotations": {"destructiveHint": True}},
        {"name": "trusted_raw", "description": "Trusted by raw name"},
        {"name": "trusted_ns", "description": "Trusted by namespaced name"},
    ]

    def _factory(cfg: McpServerConfig) -> McpConnection:
        return _FakeConn(cfg, tools)

    strict_cfg = McpServerConfig(
        id="strict",
        name="Strict",
        transport="stdio",
        command="fake",
        require_confirmation=True,
        trusted_tools=["trusted_raw", "mcp__strict__trusted_ns"],
    )
    relaxed_cfg = McpServerConfig(
        id="relaxed",
        name="Relaxed",
        transport="stdio",
        command="fake",
        require_confirmation=False,
    )

    mgr = McpManager(connection_factory=_factory)
    mgr.configure([strict_cfg, relaxed_cfg])
    mgr.connect_all()

    assert mgr.is_mcp_tool("mcp__strict__read_note") is True
    assert mgr.is_mcp_tool("set_volume") is False

    # Safe-by-default: require_confirmation=True forces confirm even for readOnlyHint=True unless trusted.
    assert mgr.requires_confirmation("mcp__strict__read_note") is True
    assert mgr.requires_confirmation("mcp__strict__delete_note") is True
    assert mgr.requires_confirmation("mcp__strict__trusted_raw") is False
    assert mgr.requires_confirmation("mcp__strict__trusted_ns") is False

    # Server does not force confirmation -> allowed without confirm (including readOnlyHint=True).
    assert mgr.requires_confirmation("mcp__relaxed__read_note") is False
    assert mgr.requires_confirmation("mcp__relaxed__delete_note") is False

    # Unknown MCP tool fails closed.
    assert mgr.requires_confirmation("mcp__unknown__danger") is True
    assert mgr.requires_confirmation("mcp__strict__does_not_exist") is True

    mgr.shutdown()


def test_manager_configure_hot_reload_diffing_and_isolation() -> None:
    created: list[_FakeConn] = []

    def _factory(cfg: McpServerConfig) -> McpConnection:
        conn = _FakeConn(
            cfg,
            [{"name": "op", "description": "Do op"}],
            fail_connect=(cfg.id == "broken"),
        )
        created.append(conn)
        return conn

    mgr = McpManager(connection_factory=_factory)

    cfg_a = McpServerConfig(id="a", name="A", transport="stdio", command="cmd-a")
    cfg_b = McpServerConfig(id="b", name="B", transport="stdio", command="cmd-b")
    cfg_broken = McpServerConfig(id="broken", name="Broken", transport="stdio", command="cmd-bad")

    mgr.configure([cfg_a, cfg_b, cfg_broken])
    results = mgr.connect_all()
    assert results["a"] is None
    assert results["b"] is None
    assert results["broken"] is not None

    conn_a1, conn_b1 = created[0], created[1]
    assert conn_a1.connected and conn_b1.connected

    # Duplicate IDs rejected.
    with pytest.raises(ValueError):
        mgr.configure([cfg_a, cfg_a])

    # Hot-reload: A unchanged (kept!), B disabled (closed!), C added (lazy!), broken removed.
    cfg_b_disabled = McpServerConfig(id="b", name="B", transport="stdio", command="cmd-b", enabled=False)
    cfg_c = McpServerConfig(id="c", name="C", transport="stdio", command="cmd-c")
    mgr.configure([cfg_a, cfg_b_disabled, cfg_c])

    assert conn_a1.closed is False
    assert conn_b1.closed is True
    assert mgr.get_tool("mcp__a__op") is not None
    assert mgr.get_tool("mcp__b__op") is None

    # Lazy connect on call_tool for newly added server C.
    res_c = mgr.call_tool("mcp__c__op", {})
    assert isinstance(res_c, McpCallResult)
    assert res_c.ok is True
    assert res_c.content_text == "called:op"

    # Calling disabled server fails cleanly without spawning a connection.
    res_b = mgr.call_tool("mcp__b__op", {})
    assert res_b.ok is False
    assert "disabled" in (res_b.error or "").lower()

    # Modifying A's config closes old conn and requires fresh connect.
    cfg_a_mod = McpServerConfig(id="a", name="A v2", transport="stdio", command="cmd-a-v2")
    mgr.configure([cfg_a_mod, cfg_c])
    assert conn_a1.closed is True
    assert mgr.connect_server("a") is True
    assert len([c for c in created if c.config.id == "a"]) == 2

    mgr.shutdown()
