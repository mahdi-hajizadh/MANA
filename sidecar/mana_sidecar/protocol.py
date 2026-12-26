"""Versioned JSON-RPC 2.0 NDJSON IPC protocol matching docs/IPC_PROTOCOL.md."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

JSONRPC_VERSION = "2.0"
PROTOCOL_VERSION = "1.0"
SIDECAR_VERSION = "1.0.0"

# Canonical IPC methods (13 v1.0 core + 4 v1.1 + 1 v1.2 extensions = 18 messages)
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

# v1.1 backward-compatible extensions
METHOD_VISUAL_ANNOTATION = "visual_annotation"
METHOD_INTERRUPT = "interrupt"
METHOD_MCP_STATUS = "mcp_status"
METHOD_LIST_MCP_TOOLS = "list_mcp_tools"

# v1.2 backward-compatible extensions
METHOD_GUI_WORKFLOW_PROGRESS = "gui_workflow_progress"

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
        METHOD_VISUAL_ANNOTATION,
        METHOD_INTERRUPT,
        METHOD_MCP_STATUS,
        METHOD_LIST_MCP_TOOLS,
        METHOD_GUI_WORKFLOW_PROGRESS,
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
        # v1.1 screen perception & GUI automation tools
        "capture_screen",
        "inspect_ui_tree",
        "get_cursor_position",
        "click_at",
        "scroll_at",
        "press_key_combo",
    }
)

GUI_TOOLS: frozenset[str] = frozenset(
    {
        "capture_screen",
        "inspect_ui_tree",
        "get_cursor_position",
        "click_at",
        "scroll_at",
        "press_key_combo",
    }
)

VISUAL_ANNOTATION_OPS: frozenset[str] = frozenset({"show", "append", "clear"})
VISUAL_ANNOTATION_KINDS: frozenset[str] = frozenset(
    {"box", "arrow", "label", "cursor_target", "dry_run_click"}
)
INTERRUPT_REASONS: frozenset[str] = frozenset(
    {"barge_in", "kill_switch", "user_cancel", "esc_double_tap", "mouse_override"}
)
GUI_WORKFLOW_PHASES: frozenset[str] = frozenset(
    {
        "observing",
        "planning",
        "waiting_confirm",
        "executing",
        "done",
        "cancelled",
        "stuck",
        "error",
    }
)
MCP_TRANSPORTS: frozenset[str] = frozenset({"stdio", "http"})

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


@dataclass
class VisionConfigPayload:
    """Mirror of Rust `mana_protocol::VisionConfig`."""

    enabled: bool = True
    provider: str = "ollama"
    base_url: str = "http://127.0.0.1:11434"
    model: str = "qwen2.5vl:7b"
    api_key: str | None = None
    timeout_s: float = 30.0
    max_image_width: int = 1280
    dry_run_gui_actions: bool = True
    ocr_fallback: bool = True
    max_gui_steps: int = 8
    step_delay_ms: int = 450
    mouse_override_enabled: bool = True
    mouse_override_threshold_px: int = 45

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "provider": self.provider,
            "base_url": self.base_url,
            "model": self.model,
            "api_key": self.api_key,
            "timeout_s": self.timeout_s,
            "max_image_width": self.max_image_width,
            "dry_run_gui_actions": self.dry_run_gui_actions,
            "ocr_fallback": self.ocr_fallback,
            "max_gui_steps": self.max_gui_steps,
            "step_delay_ms": self.step_delay_ms,
            "mouse_override_enabled": self.mouse_override_enabled,
            "mouse_override_threshold_px": self.mouse_override_threshold_px,
        }


@dataclass
class McpServerConfigPayload:
    """Mirror of Rust `mana_protocol::McpServerConfig`."""

    id: str
    name: str
    transport: str
    command: str | None = None
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)
    url: str | None = None
    headers: dict[str, str] = field(default_factory=dict)
    enabled: bool = True
    require_confirmation: bool = True
    trusted_tools: list[str] = field(default_factory=list)
    timeout_s: float = 20.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "transport": self.transport,
            "command": self.command,
            "args": list(self.args),
            "env": dict(self.env),
            "url": self.url,
            "headers": dict(self.headers),
            "enabled": self.enabled,
            "require_confirmation": self.require_confirmation,
            "trusted_tools": list(self.trusted_tools),
            "timeout_s": self.timeout_s,
        }


@dataclass
class VisualAnnotationItem:
    """Mirror of Rust `mana_protocol::VisualAnnotationItem`."""

    id: str
    kind: str
    x: float
    y: float
    width: float | None = None
    height: float | None = None
    screen_width: int = 0
    screen_height: int = 0
    normalized: bool = False
    label: str | None = None
    color: str | None = None
    duration_ms: int | None = None
    request_id: str | None = None
    action_summary: str | None = None
    risk_level: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
            "screen_width": self.screen_width,
            "screen_height": self.screen_height,
            "normalized": self.normalized,
            "label": self.label,
            "color": self.color,
            "duration_ms": self.duration_ms,
            "request_id": self.request_id,
            "action_summary": self.action_summary,
            "risk_level": self.risk_level,
        }


@dataclass
class VisualAnnotationParams:
    """Mirror of Rust `mana_protocol::VisualAnnotationParams`."""

    op: str
    annotations: list[VisualAnnotationItem] = field(default_factory=list)
    clear_ids: list[str] | None = None
    screen_width: int | None = None
    screen_height: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "op": self.op,
            "annotations": [item.to_dict() for item in self.annotations],
            "clear_ids": self.clear_ids,
            "screen_width": self.screen_width,
            "screen_height": self.screen_height,
        }


@dataclass
class InterruptParams:
    """Mirror of Rust `mana_protocol::InterruptParams`."""

    reason: str
    cancel_tts: bool = True
    cancel_actions: bool = True
    clear_annotations: bool = True
    next_overlay_state: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "reason": self.reason,
            "cancel_tts": self.cancel_tts,
            "cancel_actions": self.cancel_actions,
            "clear_annotations": self.clear_annotations,
            "next_overlay_state": self.next_overlay_state,
        }


@dataclass
class InterruptResult:
    """Mirror of Rust `mana_protocol::InterruptResult`."""

    interrupted: bool
    reason: str
    cancelled_utterances: int = 0
    cancelled_actions: int = 0
    cleared_annotations: bool = False
    overlay_state: str = "idle"

    def to_dict(self) -> dict[str, Any]:
        return {
            "interrupted": self.interrupted,
            "reason": self.reason,
            "cancelled_utterances": self.cancelled_utterances,
            "cancelled_actions": self.cancelled_actions,
            "cleared_annotations": self.cleared_annotations,
            "overlay_state": self.overlay_state,
        }


@dataclass
class McpServerStatus:
    """Mirror of Rust `mana_protocol::McpServerStatus`."""

    id: str
    name: str
    transport: str
    enabled: bool
    connected: bool
    tool_count: int
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "transport": self.transport,
            "enabled": self.enabled,
            "connected": self.connected,
            "tool_count": self.tool_count,
            "error": self.error,
        }


@dataclass
class McpToolDescriptor:
    """Mirror of Rust `mana_protocol::McpToolDescriptor`."""

    namespaced_name: str
    server_id: str
    name: str
    description: str
    requires_confirmation: bool
    read_only_hint: bool | None = None
    input_schema: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "namespaced_name": self.namespaced_name,
            "server_id": self.server_id,
            "name": self.name,
            "description": self.description,
            "requires_confirmation": self.requires_confirmation,
            "read_only_hint": self.read_only_hint,
            "input_schema": self.input_schema,
        }


@dataclass
class GuiWorkflowProgressParams:
    """Mirror of Rust `mana_protocol::GuiWorkflowProgressParams` (v1.2)."""

    workflow_id: str
    goal: str
    step_index: int
    max_steps: int
    phase: str
    action_label_fa: str | None = None
    completed_steps: list[str] = field(default_factory=list)
    message_fa: str | None = None
    error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "workflow_id": self.workflow_id,
            "goal": self.goal,
            "step_index": self.step_index,
            "max_steps": self.max_steps,
            "phase": self.phase,
            "action_label_fa": self.action_label_fa,
            "completed_steps": list(self.completed_steps),
            "message_fa": self.message_fa,
            "error": self.error,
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
