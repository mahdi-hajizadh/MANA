"""Standalone cross-platform MCP (Model Context Protocol) client for Mana v1.1.

Supports stdio (newline-delimited JSON-RPC 2.0 subprocess with background
reader threads + queue.Queue for Linux/Windows parity) and Streamable-HTTP
(JSON and SSE responses with Mcp-Session-Id via stdlib urllib).

Dependencies: Python standard library only.
"""

from __future__ import annotations

import collections
import copy
import hashlib
import json
import logging
import math
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable, Literal

logger = logging.getLogger(__name__)

JSONRPC_VERSION = "2.0"
MCP_PROTOCOL_VERSION = "2024-11-05"
CLIENT_INFO: dict[str, str] = {"name": "mana-sidecar", "version": "1.1.0"}
MCP_TOOL_PREFIX = "mcp__"

MAX_OPENAI_TOOL_NAME_LEN = 64
MAX_LIST_TOOLS_PAGES = 20
MAX_HTTP_RESPONSE_BYTES = 10 * 1024 * 1024  # 10 MiB
MAX_STDERR_TAIL_LINES = 50
_VALID_TRANSPORTS: frozenset[str] = frozenset({"stdio", "http"})
_INVALID_ID_CHARS_RE = re.compile(r"[^a-zA-Z0-9_-]+")
_MULTI_UNDERSCORE_RE = re.compile(r"_{2,}")
_OPENAI_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class McpError(Exception):
    """Base error raised for MCP protocol or runtime failures."""

    def __init__(
        self,
        message: str,
        *,
        code: int | None = None,
        server_id: str = "",
    ) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.server_id = server_id


class McpConnectionError(McpError):
    """Raised when an MCP transport fails to connect, read, or write."""


class McpTimeoutError(McpError):
    """Raised when an MCP request exceeds its timeout."""


class McpCancelledError(McpError):
    """Raised when an MCP operation is aborted via cancel_event."""


# ---------------------------------------------------------------------------
# Naming & Schema Helpers
# ---------------------------------------------------------------------------


def sanitize_server_id(raw: str) -> str:
    """Sanitize a server identifier to [a-zA-Z0-9_-] without '__' delimiter."""
    if not isinstance(raw, str):
        raise ValueError("MCP server id must be a string")
    cleaned = _INVALID_ID_CHARS_RE.sub("_", raw.strip())
    # Collapse consecutive underscores so '__' remains an unambiguous tool delimiter.
    cleaned = _MULTI_UNDERSCORE_RE.sub("_", cleaned)
    cleaned = cleaned.strip("_-")
    if not cleaned:
        raise ValueError(f"MCP server id {raw!r} is empty after sanitization")
    return cleaned


def _sanitize_tool_segment(raw: str) -> str:
    cleaned = _INVALID_ID_CHARS_RE.sub("_", (raw or "").strip()).strip("_")
    return cleaned or "tool"


def make_namespaced_tool_name(server_id: str, tool_name: str) -> str:
    """Build an OpenAI-safe namespaced tool name: mcp__<server_id>__<tool_name>."""
    safe_server = sanitize_server_id(server_id)
    safe_tool = _sanitize_tool_segment(tool_name)
    full = f"{MCP_TOOL_PREFIX}{safe_server}__{safe_tool}"
    if len(full) <= MAX_OPENAI_TOOL_NAME_LEN:
        return full
    digest = hashlib.sha256(f"{safe_server}:{tool_name}".encode("utf-8")).hexdigest()[:8]
    prefix = f"{MCP_TOOL_PREFIX}{safe_server}__"
    budget = MAX_OPENAI_TOOL_NAME_LEN - len(prefix) - len(digest) - 1
    if budget >= 1:
        trimmed = safe_tool[:budget].rstrip("_-") or "t"
        return f"{prefix}{trimmed}_{digest}"
    # Extremely long server id fallback: stay within 64 chars unambiguously.
    return f"{MCP_TOOL_PREFIX}{safe_server[:20]}_{digest}__{safe_tool[:20]}"[:MAX_OPENAI_TOOL_NAME_LEN]


def parse_namespaced_tool_name(name: str) -> tuple[str, str] | None:
    """Parse mcp__<server_id>__<tool_name> into (server_id, tool_name) or None."""
    if not isinstance(name, str) or not name.startswith(MCP_TOOL_PREFIX):
        return None
    rest = name[len(MCP_TOOL_PREFIX) :]
    parts = rest.split("__", 1)
    if len(parts) != 2 or not parts[0] or not parts[1]:
        return None
    return parts[0], parts[1]


def _sanitize_schema_node(node: Any) -> Any:
    if isinstance(node, dict):
        return {str(k): _sanitize_schema_node(v) for k, v in node.items()}
    if isinstance(node, list):
        return [_sanitize_schema_node(item) for item in node]
    if isinstance(node, (str, int, float, bool)) or node is None:
        return node
    return str(node)


def sanitize_tool_input_schema(raw_schema: Any) -> dict[str, Any]:
    """Ensure an MCP tool inputSchema is a valid OpenAI function parameters object."""
    if not isinstance(raw_schema, dict):
        return {"type": "object", "properties": {}}
    schema: dict[str, Any] = _sanitize_schema_node(copy.deepcopy(raw_schema))
    if schema.get("type") != "object":
        schema["type"] = "object"
    props = schema.get("properties")
    if not isinstance(props, dict):
        schema["properties"] = {}
    else:
        schema["properties"] = {
            str(k): (v if isinstance(v, dict) else {"type": "string"})
            for k, v in props.items()
        }
    req = schema.get("required")
    if req is not None:
        if isinstance(req, list):
            valid_props = set(schema["properties"].keys())
            filtered = [str(r) for r in req if isinstance(r, str) and (not valid_props or r in valid_props)]
            if filtered:
                schema["required"] = filtered
            else:
                schema.pop("required", None)
        else:
            schema.pop("required", None)
    return schema


def _check_cancel(cancel_event: threading.Event | None, server_id: str = "") -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise McpCancelledError("MCP operation cancelled", server_id=server_id)


def _extract_content(
    result: dict[str, Any],
) -> tuple[str, dict[str, Any] | list[Any] | None, list[dict[str, Any]]]:
    """Extract text, structured content, and raw content blocks from tools/call result."""
    raw_blocks_in = result.get("content")
    raw_content: list[dict[str, Any]] = []
    text_parts: list[str] = []

    if isinstance(raw_blocks_in, list):
        for block in raw_blocks_in:
            if not isinstance(block, dict):
                text_parts.append(str(block))
                raw_content.append({"type": "text", "text": str(block)})
                continue
            raw_content.append(block)
            btype = str(block.get("type") or "")
            if btype == "text":
                txt = block.get("text")
                if txt is not None:
                    text_parts.append(str(txt))
            elif btype == "resource":
                res = block.get("resource")
                if isinstance(res, dict):
                    if res.get("text") is not None:
                        text_parts.append(str(res["text"]))
                    elif res.get("uri"):
                        text_parts.append(f"[resource: {res['uri']}]")
                else:
                    text_parts.append("[resource]")
            elif btype == "image":
                mime = block.get("mimeType") or "image"
                text_parts.append(f"[image: {mime}]")
            elif btype == "audio":
                mime = block.get("mimeType") or "audio"
                text_parts.append(f"[audio: {mime}]")
            elif "text" in block and block["text"] is not None:
                text_parts.append(str(block["text"]))
    elif isinstance(raw_blocks_in, str):
        text_parts.append(raw_blocks_in)
        raw_content.append({"type": "text", "text": raw_blocks_in})

    structured = result.get("structuredContent")
    if not isinstance(structured, (dict, list)):
        structured = None

    content_text = "\n".join(p for p in text_parts if p != "").strip()
    if not content_text and structured is not None:
        try:
            content_text = json.dumps(structured, ensure_ascii=False)
        except TypeError:
            content_text = str(structured)

    return content_text, structured, raw_content


def _validate_http_url(url: str) -> str:
    cleaned = (url or "").strip()
    parsed = urllib.parse.urlparse(cleaned)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Invalid MCP HTTP URL: {url!r} (expected http:// or https://)")
    return cleaned


def _coerce_str_list(value: Any, field_name: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        raise ValueError(f"MCP config field '{field_name}' must be a list of strings")
    return list(value)


def _coerce_str_dict(value: Any, field_name: str) -> dict[str, str]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"MCP config field '{field_name}' must be an object/dict")
    return {str(k): str(v) for k, v in value.items()}


# ---------------------------------------------------------------------------
# Configuration & Data Models
# ---------------------------------------------------------------------------


@dataclass
class McpServerConfig:
    """Configuration for a single external MCP server."""

    id: str
    name: str
    transport: Literal["stdio", "http"]
    enabled: bool = True
    command: str = ""
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    url: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    require_confirmation: bool = True
    trusted_tools: list[str] = field(default_factory=list)
    timeout_s: float = 20.0

    def __post_init__(self) -> None:
        self.id = sanitize_server_id(self.id)
        self.name = str(self.name).strip() if self.name is not None else ""
        if not self.name:
            self.name = self.id
        transport = str(self.transport or "").strip().lower()
        if transport not in _VALID_TRANSPORTS:
            raise ValueError(
                f"Invalid MCP transport {self.transport!r} (expected 'stdio' or 'http')"
            )
        self.transport = transport  # type: ignore[assignment]
        self.enabled = bool(self.enabled)
        self.command = str(self.command or "").strip()
        self.args = _coerce_str_list(self.args, "args")
        self.env = _coerce_str_dict(self.env, "env")
        self.url = str(self.url or "").strip()
        self.headers = _coerce_str_dict(self.headers, "headers")
        self.require_confirmation = bool(self.require_confirmation)
        self.trusted_tools = _coerce_str_list(self.trusted_tools, "trusted_tools")
        try:
            timeout = float(self.timeout_s)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Invalid MCP timeout_s: {self.timeout_s!r}") from exc
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError(f"MCP timeout_s must be a positive finite number, got {timeout}")
        self.timeout_s = timeout
        self.validate()

    def validate(self) -> None:
        """Validate transport-specific required fields."""
        if self.url:
            self.url = _validate_http_url(self.url)
        if not self.enabled:
            return
        if self.transport == "stdio" and not self.command:
            raise ValueError(f"MCP stdio server {self.id!r} requires a non-empty 'command'")
        if self.transport == "http" and not self.url:
            raise ValueError(f"MCP http server {self.id!r} requires a valid 'url'")

    def to_dict(self) -> dict[str, Any]:
        """Serialize config to a plain JSON-compatible dictionary."""
        return {
            "id": self.id,
            "name": self.name,
            "transport": self.transport,
            "enabled": self.enabled,
            "command": self.command,
            "args": list(self.args),
            "env": dict(self.env),
            "url": self.url,
            "headers": dict(self.headers),
            "require_confirmation": self.require_confirmation,
            "trusted_tools": list(self.trusted_tools),
            "timeout_s": self.timeout_s,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "McpServerConfig":
        """Create and validate an McpServerConfig from a dictionary."""
        if not isinstance(raw, dict):
            raise ValueError("MCP server config must be a dictionary")
        if "id" not in raw or not isinstance(raw.get("id"), str):
            raise ValueError("MCP server config requires string field 'id'")
        if "transport" not in raw or not isinstance(raw.get("transport"), str):
            raise ValueError("MCP server config requires string field 'transport'")
        raw_enabled = raw.get("enabled", True)
        if not isinstance(raw_enabled, bool):
            raise ValueError("MCP config field 'enabled' must be a boolean")
        raw_req_confirm = raw.get("require_confirmation", True)
        if not isinstance(raw_req_confirm, bool):
            raise ValueError("MCP config field 'require_confirmation' must be a boolean")
        raw_name = raw.get("name")
        return cls(
            id=raw["id"],
            name=str(raw_name) if raw_name is not None else "",
            transport=raw["transport"],  # type: ignore[arg-type]
            enabled=raw_enabled,
            command=str(raw.get("command") or ""),
            args=_coerce_str_list(raw.get("args"), "args"),
            env=_coerce_str_dict(raw.get("env"), "env"),
            url=str(raw.get("url") or ""),
            headers=_coerce_str_dict(raw.get("headers"), "headers"),
            require_confirmation=raw_req_confirm,
            trusted_tools=_coerce_str_list(raw.get("trusted_tools"), "trusted_tools"),
            timeout_s=raw.get("timeout_s", 20.0),
        )


@dataclass
class McpToolInfo:
    """Metadata for a tool discovered from an MCP server."""

    server_id: str
    name: str
    namespaced_name: str
    description: str = ""
    input_schema: dict[str, Any] = field(default_factory=lambda: {"type": "object", "properties": {}})
    annotations: dict[str, Any] = field(default_factory=dict)
    require_confirmation: bool = True

    @property
    def read_only_hint(self) -> bool:
        return self.annotations.get("readOnlyHint") is True

    @property
    def destructive_hint(self) -> bool:
        return self.annotations.get("destructiveHint") is True

    def to_openai_schema(self) -> dict[str, Any]:
        """Convert to an OpenAI-compatible function-calling tool schema."""
        desc = self.description or f"MCP tool '{self.name}' from server '{self.server_id}'."
        if self.require_confirmation and "confirm" not in desc.lower():
            desc = f"{desc} (requires confirmation)"
        return {
            "type": "function",
            "function": {
                "name": self.namespaced_name,
                "description": desc,
                "parameters": sanitize_tool_input_schema(self.input_schema),
            },
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "server_id": self.server_id,
            "name": self.name,
            "namespaced_name": self.namespaced_name,
            "description": self.description,
            "input_schema": sanitize_tool_input_schema(self.input_schema),
            "annotations": copy.deepcopy(self.annotations),
            "require_confirmation": self.require_confirmation,
            "read_only_hint": self.read_only_hint,
        }


@dataclass
class McpCallResult:
    """Normalized result of invoking a remote MCP tool."""

    ok: bool
    server_id: str
    tool_name: str
    namespaced_name: str
    content_text: str = ""
    structured_content: dict[str, Any] | list[Any] | None = None
    raw_content: list[dict[str, Any]] = field(default_factory=list)
    is_error: bool = False
    error: str | None = None
    elapsed_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "server_id": self.server_id,
            "tool_name": self.tool_name,
            "namespaced_name": self.namespaced_name,
            "content_text": self.content_text,
            "structured_content": self.structured_content,
            "raw_content": list(self.raw_content),
            "is_error": self.is_error,
            "error": self.error,
            "elapsed_ms": self.elapsed_ms,
        }


# ---------------------------------------------------------------------------
# Transports
# ---------------------------------------------------------------------------


class McpConnection(ABC):
    """Abstract MCP transport connection."""

    def __init__(self, config: McpServerConfig) -> None:
        self.config = config
        self._id_lock = threading.Lock()
        self._next_id = 1
        self._connected = False

    def _alloc_id(self) -> int:
        with self._id_lock:
            req_id = self._next_id
            self._next_id += 1
            return req_id

    @property
    def connected(self) -> bool:
        return self._connected

    @abstractmethod
    def connect(
        self,
        *,
        timeout_s: float | None = None,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        """Open transport and perform MCP initialize handshake."""

    @abstractmethod
    def _send_request(
        self,
        method: str,
        params: dict[str, Any] | None,
        *,
        timeout_s: float | None = None,
        cancel_event: threading.Event | None = None,
    ) -> Any:
        """Send a JSON-RPC 2.0 request and return its result field."""

    @abstractmethod
    def _send_notification(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> None:
        """Send a one-way JSON-RPC 2.0 notification."""

    def list_tools(
        self,
        *,
        timeout_s: float | None = None,
        cancel_event: threading.Event | None = None,
    ) -> list[dict[str, Any]]:
        """Discover all tools advertised by the server (handles cursor pagination)."""
        tools: list[dict[str, Any]] = []
        cursor: str | None = None
        seen_cursors: set[str] = set()

        for _ in range(MAX_LIST_TOOLS_PAGES):
            _check_cancel(cancel_event, self.config.id)
            params: dict[str, Any] = {"cursor": cursor} if cursor else {}
            res = self._send_request(
                "tools/list",
                params,
                timeout_s=timeout_s,
                cancel_event=cancel_event,
            )
            if not isinstance(res, dict):
                raise McpError(
                    f"Server {self.config.id!r} returned non-object tools/list result",
                    server_id=self.config.id,
                )
            page_tools = res.get("tools") or []
            if not isinstance(page_tools, list):
                raise McpError(
                    f"Server {self.config.id!r} returned invalid tools list",
                    server_id=self.config.id,
                )
            for item in page_tools:
                if isinstance(item, dict) and isinstance(item.get("name"), str) and item["name"].strip():
                    tools.append(item)
            next_cursor = res.get("nextCursor")
            if not isinstance(next_cursor, str) or not next_cursor or next_cursor in seen_cursors:
                break
            seen_cursors.add(next_cursor)
            cursor = next_cursor

        return tools

    def call_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        """Invoke a remote tool via tools/call."""
        res = self._send_request(
            "tools/call",
            {"name": tool_name, "arguments": arguments if arguments is not None else {}},
            timeout_s=timeout_s,
            cancel_event=cancel_event,
        )
        if not isinstance(res, dict):
            return {"content": [{"type": "text", "text": str(res)}]}
        return res

    @abstractmethod
    def close(self) -> None:
        """Close the transport connection cleanly."""

    def __enter__(self) -> "McpConnection":
        self.connect()
        return self

    def __exit__(self, *_args: Any) -> None:
        self.close()


class StdioMcpConnection(McpConnection):
    """MCP connection over subprocess stdin/stdout using newline-delimited JSON-RPC 2.0.

    Uses dedicated daemon reader threads + queue.Queue so timeouts and
    cancellation work identically on Windows, Linux, and macOS.
    """

    def __init__(self, config: McpServerConfig) -> None:
        super().__init__(config)
        self._proc: subprocess.Popen[bytes] | None = None
        self._write_lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._pending: dict[int, queue.Queue[dict[str, Any] | Exception]] = {}
        self._stdout_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None
        self._stderr_tail: collections.deque[str] = collections.deque(maxlen=MAX_STDERR_TAIL_LINES)
        self._closed = False
        self._state_lock = threading.Lock()

    def _stderr_summary(self) -> str:
        if not self._stderr_tail:
            return ""
        return " | stderr: " + " / ".join(list(self._stderr_tail)[-5:])

    def _fail_all_pending(self, exc: Exception) -> None:
        with self._pending_lock:
            queues = list(self._pending.values())
            self._pending.clear()
        for q in queues:
            q.put(exc)

    def _stdout_reader(self, proc: subprocess.Popen[bytes]) -> None:
        stdout = proc.stdout
        if stdout is None:
            return
        try:
            while True:
                raw_line = stdout.readline()
                if not raw_line:
                    break
                text = raw_line.decode("utf-8", errors="replace").strip()
                if not text:
                    continue
                try:
                    msg = json.loads(text)
                except json.JSONDecodeError:
                    logger.warning(
                        "MCP stdio server %s emitted non-JSON stdout line: %.120s",
                        self.config.id,
                        text,
                    )
                    continue
                if not isinstance(msg, dict):
                    continue
                msg_id = msg.get("id")
                if msg_id is None:
                    # Server-initiated notification; ignore cleanly.
                    continue
                try:
                    key = int(msg_id) if isinstance(msg_id, (int, str)) and not isinstance(msg_id, bool) else None
                except ValueError:
                    key = None
                if key is None:
                    continue
                with self._pending_lock:
                    waiter = self._pending.pop(key, None)
                if waiter is not None:
                    waiter.put(msg)
        except Exception as exc:
            logger.debug("MCP stdio stdout reader %s stopped: %s", self.config.id, exc)
        finally:
            self._connected = False
            rc = proc.poll()
            detail = f"exit code {rc}" if rc is not None else "EOF"
            err = McpConnectionError(
                f"MCP stdio server {self.config.id!r} closed stdout ({detail}){self._stderr_summary()}",
                server_id=self.config.id,
            )
            self._fail_all_pending(err)

    def _stderr_reader(self, proc: subprocess.Popen[bytes]) -> None:
        stderr = proc.stderr
        if stderr is None:
            return
        try:
            while True:
                raw_line = stderr.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace").strip()
                if line:
                    self._stderr_tail.append(line)
                    logger.debug("MCP [%s] stderr: %s", self.config.id, line)
        except Exception:
            pass

    def _spawn(self) -> subprocess.Popen[bytes]:
        if not self.config.command:
            raise McpConnectionError(
                f"MCP stdio server {self.config.id!r} has empty command",
                server_id=self.config.id,
            )
        resolved_cmd = shutil.which(self.config.command) or self.config.command
        argv = [resolved_cmd, *self.config.args]
        env = os.environ.copy()
        env.setdefault("PYTHONUTF8", "1")
        env.setdefault("PYTHONIOENCODING", "utf-8")
        env.update(self.config.env)

        popen_kwargs: dict[str, Any] = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "bufsize": 0,
            "env": env,
        }
        if sys.platform == "win32":
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            if creationflags:
                popen_kwargs["creationflags"] = creationflags

        try:
            return subprocess.Popen(argv, **popen_kwargs)
        except OSError as exc:
            raise McpConnectionError(
                f"Failed to start MCP stdio server {self.config.id!r} ({self.config.command}): {exc}",
                server_id=self.config.id,
            ) from exc

    def _write_message(self, payload: dict[str, Any]) -> None:
        proc = self._proc
        if proc is None or proc.stdin is None or self._closed:
            raise McpConnectionError(
                f"MCP stdio server {self.config.id!r} is not running",
                server_id=self.config.id,
            )
        data = (json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        with self._write_lock:
            try:
                proc.stdin.write(data)
                proc.stdin.flush()
            except OSError as exc:
                self._connected = False
                raise McpConnectionError(
                    f"Failed writing to MCP stdio server {self.config.id!r}: {exc}{self._stderr_summary()}",
                    server_id=self.config.id,
                ) from exc

    def connect(
        self,
        *,
        timeout_s: float | None = None,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        _check_cancel(cancel_event, self.config.id)
        with self._state_lock:
            if self._connected and self._proc is not None and self._proc.poll() is None:
                return {}
            self._closed = False
            self._stderr_tail.clear()
            proc = self._spawn()
            self._proc = proc
            self._stdout_thread = threading.Thread(
                target=self._stdout_reader,
                args=(proc,),
                name=f"mcp-stdout-{self.config.id}",
                daemon=True,
            )
            self._stderr_thread = threading.Thread(
                target=self._stderr_reader,
                args=(proc,),
                name=f"mcp-stderr-{self.config.id}",
                daemon=True,
            )
            self._stdout_thread.start()
            self._stderr_thread.start()

        try:
            init_result = self._send_request(
                "initialize",
                {
                    "protocolVersion": MCP_PROTOCOL_VERSION,
                    "capabilities": {},
                    "clientInfo": dict(CLIENT_INFO),
                },
                timeout_s=timeout_s,
                cancel_event=cancel_event,
            )
            if not isinstance(init_result, dict):
                init_result = {}
            self._send_notification("notifications/initialized", {})
            self._connected = True
            return init_result
        except Exception:
            self.close()
            raise

    def _send_notification(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> None:
        del timeout_s
        envelope: dict[str, Any] = {"jsonrpc": JSONRPC_VERSION, "method": method}
        if params is not None:
            envelope["params"] = params
        self._write_message(envelope)

    def _send_request(
        self,
        method: str,
        params: dict[str, Any] | None,
        *,
        timeout_s: float | None = None,
        cancel_event: threading.Event | None = None,
    ) -> Any:
        _check_cancel(cancel_event, self.config.id)
        effective_timeout = self.config.timeout_s if timeout_s is None else float(timeout_s)
        if effective_timeout <= 0 or not math.isfinite(effective_timeout):
            raise ValueError(f"timeout_s must be positive and finite, got {effective_timeout}")

        req_id = self._alloc_id()
        waiter: queue.Queue[dict[str, Any] | Exception] = queue.Queue(maxsize=1)
        with self._pending_lock:
            self._pending[req_id] = waiter

        envelope: dict[str, Any] = {
            "jsonrpc": JSONRPC_VERSION,
            "id": req_id,
            "method": method,
        }
        if params is not None:
            envelope["params"] = params

        try:
            self._write_message(envelope)
            deadline = time.monotonic() + effective_timeout
            while True:
                _check_cancel(cancel_event, self.config.id)
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise McpTimeoutError(
                        f"MCP stdio request {method!r} to {self.config.id!r} timed out after {effective_timeout:.2f}s",
                        server_id=self.config.id,
                    )
                slice_s = min(0.05, remaining)
                try:
                    item = waiter.get(timeout=slice_s)
                except queue.Empty:
                    continue
                if isinstance(item, Exception):
                    raise item
                if "error" in item and item["error"] is not None:
                    err_obj = item["error"]
                    if isinstance(err_obj, dict):
                        raise McpError(
                            str(err_obj.get("message") or "MCP RPC error"),
                            code=err_obj.get("code") if isinstance(err_obj.get("code"), int) else None,
                            server_id=self.config.id,
                        )
                    raise McpError(str(err_obj), server_id=self.config.id)
                return item.get("result")
        except Exception:
            with self._pending_lock:
                self._pending.pop(req_id, None)
            raise

    def close(self) -> None:
        with self._state_lock:
            if self._closed and self._proc is None:
                return
            self._closed = True
            self._connected = False
            proc = self._proc
            self._proc = None
            stdout_t = self._stdout_thread
            stderr_t = self._stderr_thread
            self._stdout_thread = None
            self._stderr_thread = None

        self._fail_all_pending(
            McpConnectionError(
                f"MCP stdio connection to {self.config.id!r} closed",
                server_id=self.config.id,
            )
        )

        if proc is not None:
            try:
                if proc.stdin is not None:
                    proc.stdin.close()
            except OSError:
                pass

            if proc.poll() is None:
                try:
                    proc.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    try:
                        proc.terminate()
                        proc.wait(timeout=1.0)
                    except subprocess.TimeoutExpired:
                        try:
                            proc.kill()
                            proc.wait(timeout=1.0)
                        except (OSError, subprocess.TimeoutExpired):
                            pass
                    except OSError:
                        pass
                except OSError:
                    pass

            for pipe in (proc.stdout, proc.stderr):
                if pipe is not None:
                    try:
                        pipe.close()
                    except OSError:
                        pass

        for t in (stdout_t, stderr_t):
            if t is not None and t is not threading.current_thread():
                t.join(timeout=0.5)


class HttpMcpConnection(McpConnection):
    """MCP Streamable-HTTP transport using stdlib urllib.request.

    Handles both ``application/json`` and ``text/event-stream`` (SSE) responses
    and tracks the ``Mcp-Session-Id`` header across requests.
    """

    def __init__(
        self,
        config: McpServerConfig,
        *,
        opener: Callable[..., Any] | None = None,
    ) -> None:
        super().__init__(config)
        self._opener = opener or urllib.request.urlopen
        self._session_id: str | None = None
        self._session_lock = threading.Lock()

    @property
    def session_id(self) -> str | None:
        with self._session_lock:
            return self._session_id

    def _build_headers(self) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        headers.update(self.config.headers)
        sid = self.session_id
        if sid:
            headers["Mcp-Session-Id"] = sid
        return headers

    def _capture_session_id(self, resp: Any) -> None:
        resp_headers = getattr(resp, "headers", None)
        if resp_headers is None:
            return
        sid = resp_headers.get("Mcp-Session-Id") or resp_headers.get("mcp-session-id")
        if sid:
            with self._session_lock:
                self._session_id = str(sid).strip() or self._session_id

    def _parse_sse_response(
        self,
        resp: Any,
        *,
        expected_id: int | None,
        deadline: float,
        cancel_event: threading.Event | None,
    ) -> dict[str, Any] | None:
        data_lines: list[str] = []
        total_bytes = 0
        fallback_msg: dict[str, Any] | None = None

        def _flush_event() -> dict[str, Any] | None:
            nonlocal fallback_msg
            if not data_lines:
                return None
            joined = "\n".join(data_lines).strip()
            data_lines.clear()
            if not joined or joined == "[DONE]":
                return None
            try:
                parsed = json.loads(joined)
            except json.JSONDecodeError:
                logger.warning(
                    "MCP HTTP server %s sent invalid SSE JSON payload: %.120s",
                    self.config.id,
                    joined,
                )
                return None
            if not isinstance(parsed, dict):
                return None
            if fallback_msg is None:
                fallback_msg = parsed
            if expected_id is not None and parsed.get("id") == expected_id:
                return parsed
            if expected_id is None:
                return parsed
            return None

        while True:
            _check_cancel(cancel_event, self.config.id)
            if time.monotonic() >= deadline:
                raise McpTimeoutError(
                    f"MCP HTTP SSE stream from {self.config.id!r} timed out",
                    server_id=self.config.id,
                )
            raw_line = resp.readline()
            if not raw_line:
                match = _flush_event()
                return match if match is not None else fallback_msg
            total_bytes += len(raw_line)
            if total_bytes > MAX_HTTP_RESPONSE_BYTES:
                raise McpConnectionError(
                    f"MCP HTTP SSE response from {self.config.id!r} exceeded size limit",
                    server_id=self.config.id,
                )
            line = raw_line.decode("utf-8", errors="replace").rstrip("\r\n")
            if not line:
                match = _flush_event()
                if match is not None:
                    return match
                continue
            if line.startswith(":"):
                continue
            if line.startswith("data:"):
                data_lines.append(line[5:].lstrip(" "))

    def _post_jsonrpc(
        self,
        payload: dict[str, Any],
        *,
        expected_id: int | None,
        timeout_s: float | None = None,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any] | None:
        _check_cancel(cancel_event, self.config.id)
        if not self.config.url:
            raise McpConnectionError(
                f"MCP HTTP server {self.config.id!r} has empty URL",
                server_id=self.config.id,
            )
        effective_timeout = self.config.timeout_s if timeout_s is None else float(timeout_s)
        if effective_timeout <= 0 or not math.isfinite(effective_timeout):
            raise ValueError(f"timeout_s must be positive and finite, got {effective_timeout}")
        deadline = time.monotonic() + effective_timeout

        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        req = urllib.request.Request(
            self.config.url,
            data=body,
            headers=self._build_headers(),
            method="POST",
        )

        try:
            with self._opener(req, timeout=effective_timeout) as resp:
                _check_cancel(cancel_event, self.config.id)
                self._capture_session_id(resp)
                status = int(getattr(resp, "status", None) or getattr(resp, "code", 200))
                if status in (202, 204):
                    return None
                resp_headers = getattr(resp, "headers", None)
                content_type = ""
                if resp_headers is not None:
                    content_type = str(resp_headers.get("Content-Type") or "").lower()

                if "text/event-stream" in content_type:
                    return self._parse_sse_response(
                        resp,
                        expected_id=expected_id,
                        deadline=deadline,
                        cancel_event=cancel_event,
                    )

                raw_bytes = resp.read(MAX_HTTP_RESPONSE_BYTES + 1)
                if len(raw_bytes) > MAX_HTTP_RESPONSE_BYTES:
                    raise McpConnectionError(
                        f"MCP HTTP response from {self.config.id!r} exceeded size limit",
                        server_id=self.config.id,
                    )
                text = raw_bytes.decode("utf-8", errors="replace").strip()
                if not text:
                    return None
                # Handle servers that omit Content-Type header for SSE bodies.
                if text.startswith("data:") or "\ndata:" in text:
                    import io

                    return self._parse_sse_response(
                        io.BytesIO(raw_bytes),
                        expected_id=expected_id,
                        deadline=deadline,
                        cancel_event=cancel_event,
                    )
                parsed = json.loads(text)
                if not isinstance(parsed, dict):
                    raise McpError(
                        f"MCP HTTP server {self.config.id!r} returned non-object JSON",
                        server_id=self.config.id,
                    )
                return parsed
        except (McpError, ValueError):
            raise
        except urllib.error.HTTPError as exc:
            snippet = ""
            try:
                snippet = exc.read(512).decode("utf-8", errors="replace").strip()
            except Exception:
                pass
            detail = f": {snippet}" if snippet else ""
            raise McpConnectionError(
                f"MCP HTTP server {self.config.id!r} returned HTTP {exc.code}{detail}",
                code=exc.code,
                server_id=self.config.id,
            ) from exc
        except (socket.timeout, TimeoutError) as exc:
            raise McpTimeoutError(
                f"MCP HTTP request to {self.config.id!r} timed out after {effective_timeout:.2f}s",
                server_id=self.config.id,
            ) from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, (socket.timeout, TimeoutError)):
                raise McpTimeoutError(
                    f"MCP HTTP request to {self.config.id!r} timed out after {effective_timeout:.2f}s",
                    server_id=self.config.id,
                ) from exc
            raise McpConnectionError(
                f"MCP HTTP connection error for {self.config.id!r}: {exc.reason}",
                server_id=self.config.id,
            ) from exc
        except json.JSONDecodeError as exc:
            raise McpError(
                f"MCP HTTP server {self.config.id!r} returned invalid JSON: {exc.msg}",
                server_id=self.config.id,
            ) from exc
        except OSError as exc:
            raise McpConnectionError(
                f"MCP HTTP I/O error for {self.config.id!r}: {exc}",
                server_id=self.config.id,
            ) from exc

    def connect(
        self,
        *,
        timeout_s: float | None = None,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        _check_cancel(cancel_event, self.config.id)
        with self._session_lock:
            self._session_id = None
        init_result = self._send_request(
            "initialize",
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": dict(CLIENT_INFO),
            },
            timeout_s=timeout_s,
            cancel_event=cancel_event,
        )
        if not isinstance(init_result, dict):
            init_result = {}
        try:
            self._send_notification(
                "notifications/initialized",
                {},
                timeout_s=timeout_s,
            )
        except McpConnectionError as exc:
            # Some minimal HTTP MCP servers reject notifications or return 405.
            if exc.code not in (404, 405):
                raise
            logger.debug(
                "MCP HTTP server %s ignored notifications/initialized (HTTP %s)",
                self.config.id,
                exc.code,
            )
        self._connected = True
        return init_result

    def _send_notification(
        self,
        method: str,
        params: dict[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> None:
        envelope: dict[str, Any] = {"jsonrpc": JSONRPC_VERSION, "method": method}
        if params is not None:
            envelope["params"] = params
        self._post_jsonrpc(envelope, expected_id=None, timeout_s=timeout_s)

    def _send_request(
        self,
        method: str,
        params: dict[str, Any] | None,
        *,
        timeout_s: float | None = None,
        cancel_event: threading.Event | None = None,
    ) -> Any:
        req_id = self._alloc_id()
        envelope: dict[str, Any] = {
            "jsonrpc": JSONRPC_VERSION,
            "id": req_id,
            "method": method,
        }
        if params is not None:
            envelope["params"] = params

        resp = self._post_jsonrpc(
            envelope,
            expected_id=req_id,
            timeout_s=timeout_s,
            cancel_event=cancel_event,
        )
        if resp is None:
            raise McpError(
                f"MCP HTTP server {self.config.id!r} returned empty body for {method!r}",
                server_id=self.config.id,
            )
        if "error" in resp and resp["error"] is not None:
            err_obj = resp["error"]
            if isinstance(err_obj, dict):
                raise McpError(
                    str(err_obj.get("message") or "MCP RPC error"),
                    code=err_obj.get("code") if isinstance(err_obj.get("code"), int) else None,
                    server_id=self.config.id,
                )
            raise McpError(str(err_obj), server_id=self.config.id)
        return resp.get("result")

    def close(self) -> None:
        was_connected = self._connected
        self._connected = False
        with self._session_lock:
            sid = self._session_id
            self._session_id = None
        if was_connected and sid and self.config.url:
            headers = dict(self.config.headers)
            headers["Mcp-Session-Id"] = sid
            req = urllib.request.Request(self.config.url, headers=headers, method="DELETE")
            try:
                with self._opener(req, timeout=min(2.0, self.config.timeout_s)):
                    pass
            except Exception:
                pass


def _default_connection_factory(config: McpServerConfig) -> McpConnection:
    if config.transport == "stdio":
        return StdioMcpConnection(config)
    if config.transport == "http":
        return HttpMcpConnection(config)
    raise ValueError(f"Unsupported MCP transport: {config.transport!r}")


# ---------------------------------------------------------------------------
# Manager
# ---------------------------------------------------------------------------


@dataclass
class _ServerEntry:
    config: McpServerConfig
    generation: int = 0
    connection: McpConnection | None = None
    tools: dict[str, McpToolInfo] = field(default_factory=dict)  # keyed by namespaced_name
    raw_to_namespaced: dict[str, str] = field(default_factory=dict)
    error: str | None = None

    @property
    def connected(self) -> bool:
        return self.connection is not None and self.connection.connected


class McpManager:
    """Manages multiple MCP server connections, tool schemas, guardrails, and calls."""

    def __init__(
        self,
        *,
        connection_factory: Callable[[McpServerConfig], McpConnection] | None = None,
    ) -> None:
        self._factory = connection_factory or _default_connection_factory
        self._lock = threading.RLock()
        self._entries: dict[str, _ServerEntry] = {}
        self._tool_index: dict[str, tuple[str, str]] = {}  # namespaced_name -> (server_id, remote_tool_name)

    def _rebuild_tool_index_locked(self) -> None:
        idx: dict[str, tuple[str, str]] = {}
        for entry in self._entries.values():
            for ns_name, info in entry.tools.items():
                idx[ns_name] = (entry.config.id, info.name)
        self._tool_index = idx

    @staticmethod
    def _effective_require_confirmation(
        config: McpServerConfig,
        *,
        tool_name: str,
        namespaced_name: str,
        annotations: dict[str, Any],
    ) -> bool:
        trusted = set(config.trusted_tools)
        if tool_name in trusted or namespaced_name in trusted:
            return False
        if config.require_confirmation:
            return True
        if annotations.get("readOnlyHint") is True:
            return False
        return False

    def _build_tool_infos(
        self,
        config: McpServerConfig,
        raw_tools: list[dict[str, Any]],
    ) -> tuple[dict[str, McpToolInfo], dict[str, str]]:
        tools: dict[str, McpToolInfo] = {}
        raw_to_ns: dict[str, str] = {}
        for item in raw_tools:
            raw_name = str(item.get("name") or "").strip()
            if not raw_name:
                continue
            ns_name = make_namespaced_tool_name(config.id, raw_name)
            # Disambiguate rare collision after sanitization/truncation.
            if ns_name in tools and tools[ns_name].name != raw_name:
                digest = hashlib.sha256(raw_name.encode("utf-8")).hexdigest()[:6]
                base = ns_name[: MAX_OPENAI_TOOL_NAME_LEN - len(digest) - 1]
                ns_name = f"{base}_{digest}"
            if not _OPENAI_NAME_RE.match(ns_name):
                logger.warning("Skipping MCP tool %r with invalid OpenAI name %r", raw_name, ns_name)
                continue
            desc = str(item.get("description") or "").strip()
            schema = sanitize_tool_input_schema(item.get("inputSchema"))
            raw_ann = item.get("annotations")
            annotations = copy.deepcopy(raw_ann) if isinstance(raw_ann, dict) else {}
            req_confirm = self._effective_require_confirmation(
                config,
                tool_name=raw_name,
                namespaced_name=ns_name,
                annotations=annotations,
            )
            info = McpToolInfo(
                server_id=config.id,
                name=raw_name,
                namespaced_name=ns_name,
                description=desc,
                input_schema=schema,
                annotations=annotations,
                require_confirmation=req_confirm,
            )
            tools[ns_name] = info
            raw_to_ns[raw_name] = ns_name
        return tools, raw_to_ns

    def configure(self, servers: list[McpServerConfig]) -> None:
        """Diff and apply a new list of MCP server configs (closes removed/disabled/changed)."""
        new_by_id: dict[str, McpServerConfig] = {}
        for cfg in servers:
            if cfg.id in new_by_id:
                raise ValueError(f"Duplicate MCP server id: {cfg.id!r}")
            new_by_id[cfg.id] = cfg

        to_close: list[McpConnection] = []
        with self._lock:
            old_entries = self._entries
            next_entries: dict[str, _ServerEntry] = {}

            for server_id, old_entry in old_entries.items():
                if server_id not in new_by_id:
                    if old_entry.connection is not None:
                        to_close.append(old_entry.connection)
                        old_entry.connection = None

            for server_id, new_cfg in new_by_id.items():
                old_entry = old_entries.get(server_id)
                if old_entry is None:
                    next_entries[server_id] = _ServerEntry(config=new_cfg, generation=1)
                    continue

                if not new_cfg.enabled:
                    if old_entry.connection is not None:
                        to_close.append(old_entry.connection)
                    next_entries[server_id] = _ServerEntry(
                        config=new_cfg,
                        generation=old_entry.generation + 1,
                    )
                    continue

                if old_entry.config == new_cfg:
                    # Keep live connection and discovered tools intact on unchanged servers.
                    next_entries[server_id] = old_entry
                    continue

                # Config changed for an enabled server: recycle connection and re-discover.
                if old_entry.connection is not None:
                    to_close.append(old_entry.connection)
                next_entries[server_id] = _ServerEntry(
                    config=new_cfg,
                    generation=old_entry.generation + 1,
                )

            self._entries = next_entries
            self._rebuild_tool_index_locked()

        for conn in to_close:
            try:
                conn.close()
            except Exception:
                logger.exception("Error closing MCP connection during configure()")

    def connect_server(
        self,
        server_id: str,
        *,
        cancel_event: threading.Event | None = None,
    ) -> bool:
        """Connect a single enabled MCP server and cache its tool definitions."""
        with self._lock:
            entry = self._entries.get(server_id)
            if entry is None or not entry.config.enabled:
                return False
            if entry.connected:
                return True
            cfg = entry.config
            gen = entry.generation

        conn = self._factory(cfg)
        try:
            conn.connect(timeout_s=cfg.timeout_s, cancel_event=cancel_event)
            raw_tools = conn.list_tools(timeout_s=cfg.timeout_s, cancel_event=cancel_event)
        except Exception as exc:
            try:
                conn.close()
            except Exception:
                pass
            with self._lock:
                cur = self._entries.get(server_id)
                if cur is not None and cur.generation == gen:
                    cur.connection = None
                    cur.tools = {}
                    cur.raw_to_namespaced = {}
                    cur.error = str(exc)
                    self._rebuild_tool_index_locked()
            logger.warning("Failed to connect MCP server %s: %s", server_id, exc)
            return False

        tools, raw_to_ns = self._build_tool_infos(cfg, raw_tools)
        stale_conn: McpConnection | None = None
        with self._lock:
            cur = self._entries.get(server_id)
            if cur is None or cur.generation != gen or not cur.config.enabled:
                stale_conn = conn
            else:
                if cur.connection is not None and cur.connection is not conn:
                    stale_conn = cur.connection
                cur.connection = conn
                cur.tools = tools
                cur.raw_to_namespaced = raw_to_ns
                cur.error = None
                self._rebuild_tool_index_locked()

        if stale_conn is not None:
            try:
                stale_conn.close()
            except Exception:
                pass
            return stale_conn is not conn
        return True

    def connect_all(
        self,
        *,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, str | None]:
        """Connect all enabled servers that are not yet connected."""
        with self._lock:
            targets = [sid for sid, e in self._entries.items() if e.config.enabled]
        results: dict[str, str | None] = {}
        for sid in targets:
            if cancel_event is not None and cancel_event.is_set():
                results[sid] = "Cancelled"
                continue
            self.connect_server(sid, cancel_event=cancel_event)
            with self._lock:
                entry = self._entries.get(sid)
                results[sid] = entry.error if entry is not None else "Removed"
        return results

    def refresh_tools(
        self,
        server_id: str | None = None,
        *,
        cancel_event: threading.Event | None = None,
    ) -> list[McpToolInfo]:
        """Refresh tools/list for a single server or all enabled servers."""
        with self._lock:
            if server_id is not None:
                targets = [server_id] if server_id in self._entries else []
            else:
                targets = [sid for sid, e in self._entries.items() if e.config.enabled]

        for sid in targets:
            _check_cancel(cancel_event, sid)
            with self._lock:
                entry = self._entries.get(sid)
                if entry is None or not entry.config.enabled:
                    continue
                conn = entry.connection if entry.connected else None
                cfg = entry.config
                gen = entry.generation
            if conn is None:
                self.connect_server(sid, cancel_event=cancel_event)
                continue
            try:
                raw_tools = conn.list_tools(timeout_s=cfg.timeout_s, cancel_event=cancel_event)
            except Exception as exc:
                with self._lock:
                    cur = self._entries.get(sid)
                    if cur is not None and cur.generation == gen:
                        cur.error = str(exc)
                        if isinstance(exc, McpConnectionError):
                            cur.connection = None
                            cur.tools = {}
                            cur.raw_to_namespaced = {}
                            self._rebuild_tool_index_locked()
                continue
            tools, raw_to_ns = self._build_tool_infos(cfg, raw_tools)
            with self._lock:
                cur = self._entries.get(sid)
                if cur is not None and cur.generation == gen:
                    cur.tools = tools
                    cur.raw_to_namespaced = raw_to_ns
                    cur.error = None
                    self._rebuild_tool_index_locked()
        return self.list_tools()

    def list_tools(self) -> list[McpToolInfo]:
        """Return all currently discovered MCP tools across enabled connected servers."""
        with self._lock:
            result: list[McpToolInfo] = []
            for entry in self._entries.values():
                if entry.config.enabled:
                    result.extend(entry.tools.values())
            return result

    def openai_tool_schemas(self) -> list[dict[str, Any]]:
        """Return OpenAI-compatible function-calling schemas for all discovered MCP tools."""
        return [tool.to_openai_schema() for tool in self.list_tools()]

    def get_tool(self, namespaced_name: str) -> McpToolInfo | None:
        """Look up metadata for a discovered namespaced MCP tool."""
        with self._lock:
            mapping = self._tool_index.get(namespaced_name)
            if mapping is None:
                return None
            entry = self._entries.get(mapping[0])
            if entry is None:
                return None
            return entry.tools.get(namespaced_name)

    def is_mcp_tool(self, tool_name: str) -> bool:
        """Return True if tool_name belongs to the mcp__<server_id>__<tool_name> namespace."""
        return parse_namespaced_tool_name(tool_name) is not None

    def requires_confirmation(self, tool_name: str) -> bool:
        """Return whether executing the given namespaced MCP tool requires user confirmation.

        Policy (safe-by-default):
        1. If the tool is unknown / not currently registered -> True (fail closed).
        2. If the tool's raw name or namespaced name is in server.trusted_tools -> False.
        3. If server.require_confirmation is True -> True.
        4. If tool annotations.readOnlyHint is explicitly True -> False.
        5. Otherwise (server.require_confirmation is False) -> False.
        """
        with self._lock:
            mapping = self._tool_index.get(tool_name)
            if mapping is None:
                return True
            server_id = mapping[0]
            entry = self._entries.get(server_id)
            if entry is None:
                return True
            tool_info = entry.tools.get(tool_name)
            if tool_info is None:
                return True
            return self._effective_require_confirmation(
                entry.config,
                tool_name=tool_info.name,
                namespaced_name=tool_info.namespaced_name,
                annotations=tool_info.annotations,
            )

    def call_tool(
        self,
        namespaced_name: str,
        arguments: dict[str, Any] | None = None,
        *,
        cancel_event: threading.Event | None = None,
    ) -> McpCallResult:
        """Invoke a remote MCP tool safely; never crashes on bad server output."""
        started = time.monotonic()
        args = dict(arguments) if isinstance(arguments, dict) else {}

        def _err(
            server_id: str,
            tool_name: str,
            message: str,
        ) -> McpCallResult:
            return McpCallResult(
                ok=False,
                server_id=server_id,
                tool_name=tool_name,
                namespaced_name=namespaced_name,
                is_error=True,
                error=message,
                elapsed_ms=(time.monotonic() - started) * 1000.0,
            )

        if cancel_event is not None and cancel_event.is_set():
            parsed = parse_namespaced_tool_name(namespaced_name) or ("", namespaced_name)
            return _err(parsed[0], parsed[1], "MCP tool call cancelled")

        # Resolve target server & remote tool name.
        with self._lock:
            mapping = self._tool_index.get(namespaced_name)
            if mapping is not None:
                server_id, remote_name = mapping
            else:
                parsed = parse_namespaced_tool_name(namespaced_name)
                if parsed is None:
                    return _err("", namespaced_name, f"Invalid MCP tool name: {namespaced_name!r}")
                server_id, remote_name = parsed
            entry = self._entries.get(server_id)
            if entry is None:
                return _err(server_id, remote_name, f"Unknown MCP server: {server_id!r}")
            if not entry.config.enabled:
                return _err(server_id, remote_name, f"MCP server {server_id!r} is disabled")
            is_conn = entry.connected

        if not is_conn:
            if not self.connect_server(server_id, cancel_event=cancel_event):
                with self._lock:
                    err_entry = self._entries.get(server_id)
                    reason = (err_entry.error if err_entry and err_entry.error else "connection failed")
                return _err(server_id, remote_name, f"Failed to connect to MCP server {server_id!r}: {reason}")

        with self._lock:
            entry = self._entries.get(server_id)
            if entry is None or not entry.connected or entry.connection is None:
                return _err(server_id, remote_name, f"MCP server {server_id!r} is not connected")
            # Re-resolve in case connect_server mapped a sanitized tool name.
            if namespaced_name in entry.tools:
                remote_name = entry.tools[namespaced_name].name
            conn = entry.connection
            cfg = entry.config
            gen = entry.generation

        try:
            raw_result = conn.call_tool(
                remote_name,
                args,
                timeout_s=cfg.timeout_s,
                cancel_event=cancel_event,
            )
        except Exception as exc:
            if isinstance(exc, McpConnectionError):
                with self._lock:
                    cur = self._entries.get(server_id)
                    if cur is not None and cur.generation == gen and cur.connection is conn:
                        cur.connection = None
                        cur.error = str(exc)
            return _err(server_id, remote_name, str(exc))

        if not isinstance(raw_result, dict):
            return _err(server_id, remote_name, f"Malformed MCP tool response: {type(raw_result).__name__}")

        content_text, structured, raw_content = _extract_content(raw_result)
        is_error = bool(raw_result.get("isError", False))
        return McpCallResult(
            ok=not is_error,
            server_id=server_id,
            tool_name=remote_name,
            namespaced_name=namespaced_name,
            content_text=content_text,
            structured_content=structured,
            raw_content=raw_content,
            is_error=is_error,
            error=(content_text or "MCP tool returned an error") if is_error else None,
            elapsed_ms=(time.monotonic() - started) * 1000.0,
        )

    def status_summary(self) -> list[dict[str, Any]]:
        """Return per-server status snapshots for UI Settings and diagnostics."""
        with self._lock:
            return [
                {
                    "id": entry.config.id,
                    "name": entry.config.name,
                    "enabled": entry.config.enabled,
                    "connected": entry.connected,
                    "tool_count": len(entry.tools),
                    "error": entry.error,
                }
                for entry in self._entries.values()
            ]

    def shutdown(self) -> None:
        """Cleanly close all managed MCP connections."""
        to_close: list[McpConnection] = []
        with self._lock:
            for entry in self._entries.values():
                entry.generation += 1
                if entry.connection is not None:
                    to_close.append(entry.connection)
                    entry.connection = None
                entry.tools = {}
                entry.raw_to_namespaced = {}
            self._tool_index = {}

        for conn in to_close:
            try:
                conn.close()
            except Exception:
                logger.exception("Error closing MCP connection during shutdown()")

    def __enter__(self) -> "McpManager":
        return self

    def __exit__(self, *_args: Any) -> None:
        self.shutdown()
