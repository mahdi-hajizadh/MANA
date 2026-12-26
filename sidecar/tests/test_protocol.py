"""Tests for Mana v1.0 JSON-RPC protocol implementation and JSON Schema parity."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

SIDECAR_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = SIDECAR_DIR.parent
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from mana_sidecar.protocol import (  # noqa: E402
    ALL_METHODS,
    ERR_INVALID_PARAMS,
    ERR_INVALID_REQUEST,
    ERR_PARSE_ERROR,
    GUI_TOOLS,
    GUI_WORKFLOW_PHASES,
    INTERRUPT_REASONS,
    MCP_TRANSPORTS,
    METHOD_CANCEL,
    METHOD_CONFIG_UPDATE,
    METHOD_CONFIRM_REQUEST,
    METHOD_CONFIRM_RESPONSE,
    METHOD_GUI_WORKFLOW_PROGRESS,
    METHOD_HEALTH,
    METHOD_INTERRUPT,
    METHOD_LIST_MCP_TOOLS,
    METHOD_MCP_STATUS,
    METHOD_OVERLAY_STATE,
    METHOD_SHUTDOWN,
    METHOD_SPEAK,
    METHOD_TOOL_CALL,
    METHOD_TOOL_RESULT,
    METHOD_TRANSCRIPT,
    METHOD_UTTERANCE_AUDIO,
    METHOD_VISUAL_ANNOTATION,
    METHOD_WAKE_DETECTED,
    OVERLAY_STATES,
    PROTOCOL_VERSION,
    SENSITIVE_TOOLS,
    STANDARD_TOOLS,
    VISUAL_ANNOTATION_KINDS,
    VISUAL_ANNOTATION_OPS,
    GuiWorkflowProgressParams,
    InterruptParams,
    InterruptResult,
    McpServerConfigPayload,
    McpServerStatus,
    McpToolDescriptor,
    ProtocolError,
    ToolResult,
    VisionConfigPayload,
    VisualAnnotationItem,
    VisualAnnotationParams,
    decode_message,
    encode_message,
    is_notification,
    is_request,
    is_response,
    make_error_response,
    make_notification,
    make_request,
    make_response,
)

SCHEMA_PATH = REPO_ROOT / "crates" / "mana-protocol" / "schemas" / "protocol.schema.json"


def _validate_def(schema: dict, def_name: str, instance: dict) -> None:
    jsonschema = pytest.importorskip("jsonschema")
    validator_schema = {
        "$schema": "http://json-schema.org/draft-07/schema#",
        "$ref": f"#/definitions/{def_name}",
        "definitions": schema["definitions"],
    }
    jsonschema.validate(instance=instance, schema=validator_schema)


def test_canonical_constants() -> None:
    assert PROTOCOL_VERSION == "1.0"
    assert len(ALL_METHODS) == 18
    assert ALL_METHODS == {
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
    assert {
        "capture_screen",
        "inspect_ui_tree",
        "get_cursor_position",
        "click_at",
        "scroll_at",
        "press_key_combo",
    } == GUI_TOOLS
    assert GUI_TOOLS.issubset(STANDARD_TOOLS)
    assert VISUAL_ANNOTATION_OPS == {"show", "append", "clear"}
    assert VISUAL_ANNOTATION_KINDS == {"box", "arrow", "label", "cursor_target", "dry_run_click"}
    assert INTERRUPT_REASONS == {
        "barge_in",
        "kill_switch",
        "user_cancel",
        "esc_double_tap",
        "mouse_override",
    }
    assert GUI_WORKFLOW_PHASES == {
        "observing",
        "planning",
        "waiting_confirm",
        "executing",
        "done",
        "cancelled",
        "stuck",
        "error",
    }
    assert MCP_TRANSPORTS == {"stdio", "http"}
    assert {
        "close_app",
        "print_file",
        "delete_file",
        "sleep_pc",
        "shutdown_pc",
        "restart_pc",
        "empty_recycle_bin",
    }.issubset(SENSITIVE_TOOLS)
    assert OVERLAY_STATES == {"idle", "listening", "thinking", "speaking", "confirm", "error"}


def test_encode_decode_roundtrip() -> None:
    req = make_request("req-1", METHOD_HEALTH, {})
    encoded = encode_message(req)
    assert encoded.endswith("\n")
    assert encoded.count("\n") == 1
    decoded = decode_message(encoded)
    assert decoded == req
    assert is_request(decoded) and not is_notification(decoded) and not is_response(decoded)

    notif = make_notification(METHOD_OVERLAY_STATE, {"state": "listening", "title": "گوش", "body": ""})
    decoded_notif = decode_message(encode_message(notif))
    assert is_notification(decoded_notif) and not is_request(decoded_notif)

    resp = make_response("req-1", {"status": "ok"})
    decoded_resp = decode_message(encode_message(resp))
    assert is_response(decoded_resp)

    err = make_error_response("req-2", -32001, "Tool failed", {"detail": "Wayland"})
    decoded_err = decode_message(encode_message(err))
    assert is_response(decoded_err)
    assert decoded_err["error"]["code"] == -32001


def test_decode_rejects_invalid_messages() -> None:
    with pytest.raises(ProtocolError) as exc:
        decode_message("{not json")
    assert exc.value.code == ERR_PARSE_ERROR

    with pytest.raises(ProtocolError) as exc:
        decode_message("")
    assert exc.value.code == ERR_PARSE_ERROR

    with pytest.raises(ProtocolError) as exc:
        decode_message(json.dumps({"jsonrpc": "1.0", "protocol_version": "1.0", "method": "health"}))
    assert exc.value.code == ERR_INVALID_REQUEST

    with pytest.raises(ProtocolError) as exc:
        decode_message(json.dumps({"jsonrpc": "2.0", "protocol_version": "9.9", "method": "health"}))
    assert exc.value.code == ERR_INVALID_REQUEST

    with pytest.raises(ProtocolError) as exc:
        decode_message(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "protocol_version": "1.0",
                    "method": "health",
                    "params": ["bad"],
                }
            )
        )
    assert exc.value.code == ERR_INVALID_PARAMS

    with pytest.raises(ProtocolError) as exc:
        decode_message(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "protocol_version": "1.0",
                    "id": "1",
                    "result": {},
                    "error": {"code": -1, "message": "both"},
                }
            )
        )
    assert exc.value.code == ERR_INVALID_REQUEST


def test_persian_utf8_roundtrip_unmangled() -> None:
    msg = make_notification(
        METHOD_TRANSCRIPT,
        {"utterance_id": "u1", "text": "صدا رو بذار روی ۵۰", "language": "fa", "duration_ms": 12},
    )
    line = encode_message(msg)
    assert "صدا رو بذار روی ۵۰" in line
    assert decode_message(line)["params"]["text"] == "صدا رو بذار روی ۵۰"


def test_matches_committed_rust_json_schema() -> None:
    assert SCHEMA_PATH.is_file(), f"Missing Rust schema at {SCHEMA_PATH}"
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))

    _validate_def(schema, "JsonRpcRequest", make_request("r1", METHOD_HEALTH, {}))
    _validate_def(schema, "JsonRpcResponse", make_response("r1", {"status": "ok"}))
    _validate_def(schema, "JsonRpcNotification", make_notification(METHOD_WAKE_DETECTED, {"wake_word": "hey_mana", "confidence": 0.9, "timestamp_ms": 1}))
    _validate_def(schema, "HealthResult", {
        "status": "ok",
        "sidecar_version": "1.0.0",
        "protocol_version": "1.0",
        "hardware": {"device": "cpu", "gpu_name": None, "vram_mb": 0, "recommended_whisper_model": "small"},
        "providers": {"stt": "mock", "tts": "null", "llm": "mock"},
    })
    _validate_def(schema, "ConfigUpdateParams", {
        "language": "fa",
        "stt_model": "small",
        "stt_device": "auto",
        "tts_provider": "piper",
        "piper_model_path": None,
        "llm_provider": "ollama",
        "llm_model": "qwen3:8b",
        "chat_model": "partai/dorna-llama3:8b-instruct-q4_0",
        "llm_base_url": "http://127.0.0.1:11434",
        "openai_api_key": None,
        "wake_word": "hey_mana",
    })
    _validate_def(schema, "ConfigUpdateResult", {"applied": True})
    _validate_def(schema, "WakeDetectedParams", {"wake_word": "hey_mana", "confidence": 0.95, "timestamp_ms": 123})
    _validate_def(schema, "UtteranceAudioParams", {
        "utterance_id": "utt-1",
        "sample_rate": 16000,
        "channels": 1,
        "format": "pcm_s16le",
        "audio_base64": "",
        "text_override": "صدا رو بذار روی ۵۰",
    })
    _validate_def(schema, "UtteranceAudioResult", {
        "utterance_id": "utt-1",
        "transcript": "صدا رو بذار روی ۵۰",
        "reply": "صدا روی ۵۰ درصد تنظیم شد.",
        "intent": "action",
        "should_quit": False,
    })
    _validate_def(schema, "TranscriptParams", {"utterance_id": "utt-1", "text": "سلام", "language": "fa", "duration_ms": 0})
    _validate_def(schema, "OverlayStateParams", {"state": "thinking", "title": "فکر", "body": "", "auto_hide_ms": None})
    _validate_def(schema, "ToolCallParams", {"call_id": "tc-1", "tool": "set_volume", "args": {"percent": 50}, "confirmed": False})
    _validate_def(
        schema,
        "ToolResultPayload",
        ToolResult(call_id="tc-1", ok=True, message_fa="تنظیم شد", data={"percent": 50}).to_dict(),
    )
    _validate_def(schema, "ConfirmRequestParams", {
        "confirm_id": "cfm-1",
        "tool": "close_app",
        "args": {"name": "Google Chrome"},
        "summary_fa": "بستن کروم",
        "prompt_fa": "مطمئنی؟",
    })
    _validate_def(schema, "ConfirmResponseParams", {"confirm_id": "cfm-1", "approved": True})
    _validate_def(schema, "SpeakParams", {
        "utterance_id": "utt-1",
        "text": "سلام",
        "provider": "piper",
        "audio_path": None,
        "played_by_sidecar": False,
    })
    _validate_def(schema, "CancelParams", {"reason": "user_cancel"})
    _validate_def(schema, "ShutdownParams", {"timeout_ms": 3000})
    _validate_def(schema, "ShutdownResult", {"bye": True})

    # v1.1 schema parity
    vision_cfg = VisionConfigPayload().to_dict()
    assert vision_cfg["max_gui_steps"] == 8
    assert vision_cfg["step_delay_ms"] == 450
    assert vision_cfg["mouse_override_enabled"] is True
    assert vision_cfg["mouse_override_threshold_px"] == 45
    _validate_def(schema, "VisionConfig", vision_cfg)

    # Backward-compat: v1.1 VisionConfig without v1.2 fields still validates
    legacy_vision = {
        k: v
        for k, v in vision_cfg.items()
        if k not in {"max_gui_steps", "step_delay_ms", "mouse_override_enabled", "mouse_override_threshold_px"}
    }
    _validate_def(schema, "VisionConfig", legacy_vision)

    mcp_cfg = McpServerConfigPayload(
        id="github",
        name="GitHub",
        transport="stdio",
        command="npx",
        args=["-y", "@modelcontextprotocol/server-github"],
        env={"GITHUB_TOKEN": "tok"},
        trusted_tools=["list_issues"],
    ).to_dict()
    _validate_def(schema, "McpServerConfig", mcp_cfg)
    _validate_def(schema, "ConfigUpdateParams", {
        "language": "fa",
        "stt_model": "small",
        "stt_device": "auto",
        "tts_provider": "piper",
        "piper_model_path": None,
        "llm_provider": "ollama",
        "llm_model": "qwen3:8b",
        "chat_model": "partai/dorna-llama3:8b-instruct-q4_0",
        "llm_base_url": "http://127.0.0.1:11434",
        "openai_api_key": None,
        "wake_word": "hey_mana",
        "vision": vision_cfg,
        "mcp_servers": [mcp_cfg],
    })

    ann = VisualAnnotationParams(
        op="show",
        annotations=[
            VisualAnnotationItem(
                id="dry-1",
                kind="dry_run_click",
                x=640.0,
                y=360.0,
                width=120.0,
                height=44.0,
                screen_width=1920,
                screen_height=1080,
                normalized=False,
                label="ارسال",
                color="#f59e0b",
                duration_ms=None,
                request_id="cfm-dry-1",
                action_summary="کلیک روی دکمه ارسال",
                risk_level="high",
            )
        ],
        screen_width=1920,
        screen_height=1080,
    ).to_dict()
    _validate_def(schema, "VisualAnnotationParams", ann)

    _validate_def(
        schema,
        "InterruptParams",
        InterruptParams(reason="esc_double_tap", next_overlay_state="idle").to_dict(),
    )
    _validate_def(
        schema,
        "InterruptResult",
        InterruptResult(
            interrupted=True,
            reason="esc_double_tap",
            cancelled_utterances=1,
            cancelled_actions=1,
            cleared_annotations=True,
            overlay_state="idle",
        ).to_dict(),
    )

    _validate_def(schema, "McpStatusParams", {})
    status_item = McpServerStatus(
        id="github",
        name="GitHub",
        transport="stdio",
        enabled=True,
        connected=True,
        tool_count=2,
        error=None,
    ).to_dict()
    _validate_def(schema, "McpServerStatus", status_item)
    _validate_def(schema, "McpStatusResult", {"servers": [status_item], "total_tools": 2})

    _validate_def(schema, "ListMcpToolsParams", {"server_id": "github"})
    tool_item = McpToolDescriptor(
        namespaced_name="mcp__github__list_issues",
        server_id="github",
        name="list_issues",
        description="List issues",
        requires_confirmation=False,
        read_only_hint=True,
        input_schema={"type": "object", "properties": {}},
    ).to_dict()
    _validate_def(schema, "McpToolDescriptor", tool_item)
    _validate_def(schema, "ListMcpToolsResult", {"tools": [tool_item]})

    # v1.2 schema parity
    _validate_def(
        schema,
        "InterruptParams",
        InterruptParams(reason="mouse_override", next_overlay_state="idle").to_dict(),
    )
    for phase in GUI_WORKFLOW_PHASES:
        _validate_def(schema, "GuiWorkflowPhase", phase)

    wf_progress = GuiWorkflowProgressParams(
        workflow_id="wf-001",
        goal="باز کردن تنظیمات شبکه",
        step_index=2,
        max_steps=8,
        phase="executing",
        action_label_fa="کلیک روی تب شبکه",
        completed_steps=["باز کردن پنجره تنظیمات"],
        message_fa="مرحله ۲ از ۸",
        error=None,
    ).to_dict()
    _validate_def(schema, "GuiWorkflowProgressParams", wf_progress)
    _validate_def(
        schema,
        "JsonRpcNotification",
        make_notification(METHOD_GUI_WORKFLOW_PROGRESS, wf_progress),
    )
