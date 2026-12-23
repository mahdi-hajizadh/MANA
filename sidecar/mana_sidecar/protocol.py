"""Versioned JSON-RPC 2.0 NDJSON IPC protocol matching docs/IPC_PROTOCOL.md."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

JSONRPC_VERSION = "2.0"
PROTOCOL_VERSION = "1.0"
SIDECAR_VERSION = "1.0.0"

# Canonical IPC methods (13 core messages)
METHOD_HEALTH = "health"
METHOD_CONFIG_UPDATE = "config_update"
METHOD_WAKE_DETECTED = "wake_detected"
METHOD_UTTERANCE_AUDIO = "utterance_audio"
METHOD_TRANSCRIPT = "transcript"
METHOD_OVERLAY_STATE = "overlay_state"
METHOD_TOOL_CALL = "tool_call"
METHOD_TOOL_RESULT = "tool_result"
METHOD_CONFIRM_REQUEST = "confirm_request"
METHOD_CONFIRM_RESPONSE = "confirm_response"
METHOD_SPEAK = "speak"
METHOD_CANCEL = "cancel"
METHOD_SHUTDOWN = "shutdown"

ALL_METHODS: frozenset[str] = frozenset(
    {
        METHOD_HEALTH,
        METHOD_CONFIG_UPDATE,
        METHOD_WAKE_DETECTED,
        METHOD_UTTERANCE_AUDIO,
        METHOD_TRANSCRIPT,
        METHOD_OVERLAY_STATE,
        METHOD_TOOL_CALL,
        METHOD_TOOL_RESULT,
        METHOD_CONFIRM_REQUEST,
        METHOD_CONFIRM_RESPONSE,
        METHOD_SPEAK,
        METHOD_CANCEL,
        METHOD_SHUTDOWN,
    }
)

# Standard JSON-RPC & Mana error codes
ERR_PARSE_ERROR = -32700
ERR_INVALID_REQUEST = -32600
ERR_METHOD_NOT_FOUND = -32601
ERR_INVALID_PARAMS = -32602
ERR_INTERNAL_ERROR = -32603
ERR_TOOL_EXECUTION_ERROR = -32001
ERR_CONFIRMATION_REQUIRED = -32002
ERR_UNSUPPORTED_PLATFORM = -32003
ERR_MODEL_NOT_READY = -32004

ERROR_NAMES: dict[int, str] = {
    ERR_PARSE_ERROR: "PARSE_ERROR",
    ERR_INVALID_REQUEST: "INVALID_REQUEST",
    ERR_METHOD_NOT_FOUND: "METHOD_NOT_FOUND",
    ERR_INVALID_PARAMS: "INVALID_PARAMS",
    ERR_INTERNAL_ERROR: "INTERNAL_ERROR",
    ERR_TOOL_EXECUTION_ERROR: "TOOL_EXECUTION_ERROR",
    ERR_CONFIRMATION_REQUIRED: "CONFIRMATION_REQUIRED",
    ERR_UNSUPPORTED_PLATFORM: "UNSUPPORTED_PLATFORM",
    ERR_MODEL_NOT_READY: "MODEL_NOT_READY",
}

OVERLAY_STATES: frozenset[str] = frozenset(
    {"idle", "listening", "thinking", "speaking", "confirm", "error"}
)

STANDARD_TOOLS: frozenset[str] = frozenset(
    {
        "get_volume",
        "set_volume",
        "change_volume",
        "toggle_mute",
        "get_brightness",
        "set_brightness",
        "lock_screen",
        "sleep_pc",
        "shutdown_pc",
        "restart_pc",
        "empty_recycle_bin",
        "get_battery",
        "get_datetime",
        "get_clipboard",
        "set_clipboard",
        "type_text",
        "get_active_window",
        "window_control",
        "media_control",
        "open_app",
        "close_app",
        "list_apps",
        "find_files",
        "open_path",
        "open_folder",
        "print_file",
        "delete_file",
        "open_url",
        "open_settings",
        "take_screenshot",
    }
)

SENSITIVE_TOOLS: frozenset[str] = frozenset(
    {
        "close_app",
        "print_file",
        "delete_file",
        "sleep_pc",
        "shutdown_pc",
        "restart_pc",
        "empty_recycle_bin",
    }
)


class ProtocolError(Exception):
    """Raised when an IPC message violates the Mana v1.0 JSON-RPC contract."""

    def __init__(
        self,
        code: int,
        message: str,
        data: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data

    def to_error_object(self) -> dict[str, Any]:
        err: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.data is not None:
            err["data"] = self.data
        return err


@dataclass
class ToolResult:
    """Normalized result returned by the Rust host for a tool_call."""

    call_id: str
    ok: bool
    message_fa: str
    data: dict[str, Any] | None = None
    error_code: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "call_id": self.call_id,
            "ok": self.ok,
            "message_fa": self.message_fa,
            "data": self.data,
            "error_code": self.error_code,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any], default_call_id: str = "") -> "ToolResult":
        return cls(
            call_id=str(raw.get("call_id") or default_call_id),
            ok=bool(raw.get("ok", False)),
            message_fa=str(raw.get("message_fa") or ""),
            data=raw.get("data") if isinstance(raw.get("data"), dict) else None,
            error_code=raw.get("error_code"),
        )


@dataclass
class ConfirmPayload:
    """Payload for confirm_request notifications."""

    confirm_id: str
    tool: str
    args: dict[str, Any] = field(default_factory=dict)
    summary_fa: str = ""
    prompt_fa: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "confirm_id": self.confirm_id,
            "tool": self.tool,
            "args": self.args,
            "summary_fa": self.summary_fa,
            "prompt_fa": self.prompt_fa,
        }


def make_request(
    req_id: str | int,
    method: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a JSON-RPC 2.0 request envelope."""
    return {
        "jsonrpc": JSONRPC_VERSION,
        "protocol_version": PROTOCOL_VERSION,
        "id": req_id,
        "method": method,
        "params": params if params is not None else {},
    }


def make_response(req_id: str | int | None, result: Any) -> dict[str, Any]:
    """Build a successful JSON-RPC 2.0 response envelope."""
    return {
        "jsonrpc": JSONRPC_VERSION,
        "protocol_version": PROTOCOL_VERSION,
        "id": req_id,
        "result": result,
    }


def make_error_response(
    req_id: str | int | None,
    code: int,
    message: str,
    data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build an error JSON-RPC 2.0 response envelope."""
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {
        "jsonrpc": JSONRPC_VERSION,
        "protocol_version": PROTOCOL_VERSION,
        "id": req_id,
        "error": err,
    }


def make_notification(
    method: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a one-way JSON-RPC 2.0 notification envelope (no id)."""
    return {
        "jsonrpc": JSONRPC_VERSION,
        "protocol_version": PROTOCOL_VERSION,
        "method": method,
        "params": params if params is not None else {},
    }


def encode_message(message: dict[str, Any]) -> str:
    """Serialize a protocol message to a single UTF-8 NDJSON line."""
    return json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n"


def decode_message(raw_line: str | bytes) -> dict[str, Any]:
    """Parse and validate a single NDJSON line into a protocol envelope."""
    if isinstance(raw_line, bytes):
        try:
            text = raw_line.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ProtocolError(ERR_PARSE_ERROR, f"Invalid UTF-8: {exc}") from exc
    else:
        text = raw_line

    text = text.strip()
    if not text:
        raise ProtocolError(ERR_PARSE_ERROR, "Empty JSON-RPC line")

    try:
        obj = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ProtocolError(ERR_PARSE_ERROR, f"Invalid JSON: {exc.msg}") from exc

    if not isinstance(obj, dict):
        raise ProtocolError(ERR_INVALID_REQUEST, "Message must be a JSON object")

    if obj.get("jsonrpc") != JSONRPC_VERSION:
        raise ProtocolError(
            ERR_INVALID_REQUEST,
            f"Expected jsonrpc='{JSONRPC_VERSION}'",
        )

    if obj.get("protocol_version") != PROTOCOL_VERSION:
        raise ProtocolError(
            ERR_INVALID_REQUEST,
            f"Unsupported protocol_version='{obj.get('protocol_version')}'",
        )

    has_method = isinstance(obj.get("method"), str) and bool(obj.get("method"))
    has_result = "result" in obj
    has_error = "error" in obj

    if has_method:
        if "params" in obj and obj["params"] is not None and not isinstance(obj["params"], dict):
            raise ProtocolError(ERR_INVALID_PARAMS, "params must be an object")
        return obj

    if (has_result or has_error) and "id" in obj:
        if has_result and has_error:
            raise ProtocolError(
                ERR_INVALID_REQUEST,
                "Response cannot contain both result and error",
            )
        if has_error and not isinstance(obj["error"], dict):
            raise ProtocolError(ERR_INVALID_REQUEST, "error must be an object")
        return obj

    raise ProtocolError(
        ERR_INVALID_REQUEST,
        "Envelope must contain 'method' or ('id' and 'result'/'error')",
    )


def is_request(msg: dict[str, Any]) -> bool:
    return isinstance(msg.get("method"), str) and "id" in msg and msg["id"] is not None


def is_notification(msg: dict[str, Any]) -> bool:
    return isinstance(msg.get("method"), str) and ("id" not in msg or msg["id"] is None)


def is_response(msg: dict[str, Any]) -> bool:
    return "method" not in msg and "id" in msg and ("result" in msg or "error" in msg)
