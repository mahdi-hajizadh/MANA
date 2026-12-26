//! Unit and contract tests for `mana-protocol`.

use std::collections::BTreeMap;
use std::fs;
use std::path::PathBuf;

use mana_protocol::methods::{self, is_gui_tool, is_sensitive_tool, GUI_TOOLS, SENSITIVE_TOOLS};
use mana_protocol::{
    decode_line, encode_line, error_codes, generate_protocol_schema_json, CancelParams,
    ConfigUpdateParams, ConfigUpdateResult, ConfirmRequestParams, ConfirmResponseParams,
    HardwareInfo, HealthParams, HealthResult, InterruptParams, InterruptReason, InterruptResult,
    GuiWorkflowPhase, GuiWorkflowProgressParams,
    JsonRpcError, JsonRpcNotification, JsonRpcRequest, JsonRpcResponse, ListMcpToolsParams,
    ListMcpToolsResult, McpServerConfig, McpServerStatus, McpStatusParams, McpStatusResult,
    McpToolDescriptor, McpTransport, OverlayState, OverlayStateParams, ProtocolError,
    ProviderInfo, RpcId, RpcMessage, ShutdownParams, ShutdownResult, SpeakParams, ToolCallParams,
    ToolResultPayload, TranscriptParams, UtteranceAudioParams, UtteranceAudioResult, VisionConfig,
    VisualAnnotationItem, VisualAnnotationKind, VisualAnnotationOp, VisualAnnotationParams,
    WakeDetectedParams, JSONRPC_VERSION, PROTOCOL_VERSION,
};
use serde_json::{json, Value};

fn round_trip_message(msg: &RpcMessage) -> RpcMessage {
    let line = encode_line(msg).expect("encode_line should succeed");
    assert!(
        line.ends_with('\n'),
        "encoded NDJSON line must end with '\\n'"
    );
    let body = line.strip_suffix('\n').unwrap();
    assert!(
        !body.contains('\n') && !body.contains('\r'),
        "encoded NDJSON body must not contain raw newlines: {body:?}"
    );
    let decoded = decode_line(&line).expect("decode_line should succeed");
    assert_eq!(&decoded, msg, "decoded message must match original");
    decoded
}

#[test]
fn constants_and_error_codes_match_spec() {
    assert_eq!(PROTOCOL_VERSION, "1.0");
    assert_eq!(JSONRPC_VERSION, "2.0");

    assert_eq!(error_codes::PARSE_ERROR, -32700);
    assert_eq!(error_codes::INVALID_REQUEST, -32600);
    assert_eq!(error_codes::METHOD_NOT_FOUND, -32601);
    assert_eq!(error_codes::INVALID_PARAMS, -32602);
    assert_eq!(error_codes::INTERNAL_ERROR, -32603);
    assert_eq!(error_codes::TOOL_EXECUTION_ERROR, -32001);
    assert_eq!(error_codes::CONFIRMATION_REQUIRED, -32002);
    assert_eq!(error_codes::UNSUPPORTED_PLATFORM, -32003);
    assert_eq!(error_codes::MODEL_NOT_READY, -32004);

    assert_eq!(error_codes::name(-32700), Some("PARSE_ERROR"));
    assert_eq!(error_codes::name(-32004), Some("MODEL_NOT_READY"));
    assert_eq!(error_codes::name(-99999), None);

    assert_eq!(methods::ALL.len(), 18);
    for expected in [
        "health",
        "config_update",
        "wake_detected",
        "utterance_audio",
        "transcript",
        "overlay_state",
        "tool_call",
        "tool_result",
        "confirm_request",
        "confirm_response",
        "speak",
        "cancel",
        "shutdown",
        "visual_annotation",
        "interrupt",
        "mcp_status",
        "list_mcp_tools",
        "gui_workflow_progress",
    ] {
        assert!(
            methods::ALL.contains(&expected),
            "missing method {expected} in methods::ALL"
        );
    }

    for gui_tool in [
        "capture_screen",
        "inspect_ui_tree",
        "get_cursor_position",
        "click_at",
        "scroll_at",
        "press_key_combo",
    ] {
        assert!(GUI_TOOLS.contains(&gui_tool), "missing gui tool {gui_tool}");
        assert!(is_gui_tool(gui_tool));
    }
    assert!(!is_gui_tool("set_volume"));

    for tool in [
        "close_app",
        "print_file",
        "delete_file",
        "sleep",
        "sleep_pc",
        "shutdown",
        "shutdown_pc",
        "restart",
        "restart_pc",
        "empty_recycle_bin",
    ] {
        assert!(SENSITIVE_TOOLS.contains(&tool), "missing sensitive tool {tool}");
        assert!(is_sensitive_tool(tool));
    }
    assert!(!is_sensitive_tool("set_volume"));
    assert!(!is_sensitive_tool("get_battery"));
}

#[test]
fn round_trip_health() {
    let req = JsonRpcRequest::typed("req-001", methods::HEALTH, &HealthParams {}).unwrap();
    let decoded = round_trip_message(&RpcMessage::Request(req));
    let RpcMessage::Request(parsed_req) = decoded else {
        panic!("expected request");
    };
    assert_eq!(parsed_req.id, RpcId::from("req-001"));
    assert_eq!(parsed_req.parse_params::<HealthParams>().unwrap(), HealthParams {});

    let result = HealthResult {
        status: "ok".to_owned(),
        sidecar_version: "1.0.0".to_owned(),
        protocol_version: PROTOCOL_VERSION.to_owned(),
        hardware: HardwareInfo {
            device: "cuda".to_owned(),
            gpu_name: Some("NVIDIA RTX 4060".to_owned()),
            vram_mb: Some(8192),
            recommended_whisper_model: "large-v3".to_owned(),
        },
        providers: ProviderInfo {
            stt: "faster-whisper".to_owned(),
            tts: "piper".to_owned(),
            llm: "ollama".to_owned(),
        },
    };
    let resp = JsonRpcResponse::ok_typed("req-001", &result).unwrap();
    let decoded = round_trip_message(&RpcMessage::Response(resp));
    let RpcMessage::Response(parsed_resp) = decoded else {
        panic!("expected response");
    };
    assert!(parsed_resp.is_ok());
    assert_eq!(parsed_resp.parse_result::<HealthResult>().unwrap(), result);
}

#[test]
fn round_trip_config_update() {
    let params = ConfigUpdateParams {
        language: "fa".to_owned(),
        stt_model: "small".to_owned(),
        stt_device: "auto".to_owned(),
        tts_provider: "piper".to_owned(),
        piper_model_path: Some("/path/to/fa_IR-amir-medium.onnx".to_owned()),
        llm_provider: "ollama".to_owned(),
        llm_model: "qwen3:8b".to_owned(),
        chat_model: "partai/dorna-llama3:8b-instruct-q4_0".to_owned(),
        llm_base_url: "http://127.0.0.1:11434".to_owned(),
        openai_api_key: None,
        wake_word: "hey_mana".to_owned(),
        vision: None,
        mcp_servers: None,
    };
    let req = JsonRpcRequest::typed(42_i64, methods::CONFIG_UPDATE, &params).unwrap();
    let RpcMessage::Request(parsed) = round_trip_message(&RpcMessage::Request(req)) else {
        panic!("expected request");
    };
    assert_eq!(parsed.id, RpcId::Number(42));
    assert_eq!(parsed.parse_params::<ConfigUpdateParams>().unwrap(), params);
    // Optional v1.1 fields omitted when None (wire-compatible with v1.0)
    assert!(parsed.params.get("vision").is_none());
    assert!(parsed.params.get("mcp_servers").is_none());

    // Backward-compatibility: v1.0 JSON without vision/mcp_servers still deserializes
    let legacy_json = json!({
        "language": "fa",
        "stt_model": "small",
        "stt_device": "auto",
        "tts_provider": "piper",
        "piper_model_path": null,
        "llm_provider": "ollama",
        "llm_model": "qwen3:8b",
        "chat_model": "partai/dorna-llama3:8b-instruct-q4_0",
        "llm_base_url": "http://127.0.0.1:11434",
        "openai_api_key": null,
        "wake_word": "hey_mana"
    });
    let legacy_parsed: ConfigUpdateParams = serde_json::from_value(legacy_json).unwrap();
    assert!(legacy_parsed.vision.is_none());
    assert!(legacy_parsed.mcp_servers.is_none());

    let res = ConfigUpdateResult { applied: true };
    let resp = JsonRpcResponse::ok_typed(42_i64, &res).unwrap();
    let RpcMessage::Response(parsed_resp) = round_trip_message(&RpcMessage::Response(resp)) else {
        panic!("expected response");
    };
    assert_eq!(
        parsed_resp.parse_result::<ConfigUpdateResult>().unwrap(),
        res
    );
}

#[test]
fn round_trip_config_update_with_v1_1_vision_and_mcp() {
    let mut env = BTreeMap::new();
    env.insert("GITHUB_TOKEN".to_owned(), "secret".to_owned());
    let mut headers = BTreeMap::new();
    headers.insert("Authorization".to_owned(), "Bearer tok".to_owned());

    let params = ConfigUpdateParams {
        language: "fa".to_owned(),
        stt_model: "small".to_owned(),
        stt_device: "auto".to_owned(),
        tts_provider: "piper".to_owned(),
        piper_model_path: None,
        llm_provider: "ollama".to_owned(),
        llm_model: "qwen3:8b".to_owned(),
        chat_model: "partai/dorna-llama3:8b-instruct-q4_0".to_owned(),
        llm_base_url: "http://127.0.0.1:11434".to_owned(),
        openai_api_key: None,
        wake_word: "hey_mana".to_owned(),
        vision: Some(VisionConfig::default()),
        mcp_servers: Some(vec![
            McpServerConfig {
                id: "github".to_owned(),
                name: "GitHub".to_owned(),
                transport: McpTransport::Stdio,
                command: Some("npx".to_owned()),
                args: vec!["-y".to_owned(), "@modelcontextprotocol/server-github".to_owned()],
                env,
                url: None,
                headers: BTreeMap::new(),
                enabled: true,
                require_confirmation: true,
                trusted_tools: vec!["list_issues".to_owned()],
                timeout_s: 25.0,
            },
            McpServerConfig {
                id: "notes".to_owned(),
                name: "Notes".to_owned(),
                transport: McpTransport::Http,
                command: None,
                args: vec![],
                env: BTreeMap::new(),
                url: Some("http://127.0.0.1:8787/mcp".to_owned()),
                headers,
                enabled: false,
                require_confirmation: true,
                trusted_tools: vec![],
                timeout_s: 15.0,
            },
        ]),
    };
    let req = JsonRpcRequest::typed("cfg-v11", methods::CONFIG_UPDATE, &params).unwrap();
    let RpcMessage::Request(parsed) = round_trip_message(&RpcMessage::Request(req)) else {
        panic!("expected request");
    };
    assert_eq!(parsed.parse_params::<ConfigUpdateParams>().unwrap(), params);
}

#[test]
fn round_trip_visual_annotation() {
    let params = VisualAnnotationParams {
        op: VisualAnnotationOp::Show,
        annotations: vec![
            VisualAnnotationItem {
                id: "ann-1".to_owned(),
                kind: VisualAnnotationKind::Box,
                x: 100.0,
                y: 200.0,
                width: Some(180.0),
                height: Some(48.0),
                screen_width: 1920,
                screen_height: 1080,
                normalized: false,
                label: Some("دکمه ارسال".to_owned()),
                color: Some("#38bdf8".to_owned()),
                duration_ms: Some(4000),
                request_id: None,
                action_summary: None,
                risk_level: None,
            },
            VisualAnnotationItem {
                id: "ann-dry-1".to_owned(),
                kind: VisualAnnotationKind::DryRunClick,
                x: 0.5,
                y: 0.75,
                width: Some(0.08),
                height: Some(0.05),
                screen_width: 1920,
                screen_height: 1080,
                normalized: true,
                label: Some("ارسال".to_owned()),
                color: Some("#f59e0b".to_owned()),
                duration_ms: None,
                request_id: Some("cfm-dry-001".to_owned()),
                action_summary: Some("کلیک روی دکمه ارسال".to_owned()),
                risk_level: Some("high".to_owned()),
            },
        ],
        clear_ids: None,
        screen_width: Some(1920),
        screen_height: Some(1080),
    };
    let notif = JsonRpcNotification::typed(methods::VISUAL_ANNOTATION, &params).unwrap();
    let RpcMessage::Notification(parsed) = round_trip_message(&RpcMessage::Notification(notif))
    else {
        panic!("expected notification");
    };
    assert_eq!(
        parsed.parse_params::<VisualAnnotationParams>().unwrap(),
        params
    );

    let clear_params = VisualAnnotationParams {
        op: VisualAnnotationOp::Clear,
        annotations: vec![],
        clear_ids: Some(vec!["ann-1".to_owned()]),
        screen_width: None,
        screen_height: None,
    };
    let clear_notif =
        JsonRpcNotification::typed(methods::VISUAL_ANNOTATION, &clear_params).unwrap();
    let RpcMessage::Notification(parsed_clear) =
        round_trip_message(&RpcMessage::Notification(clear_notif))
    else {
        panic!("expected notification");
    };
    assert_eq!(
        parsed_clear.parse_params::<VisualAnnotationParams>().unwrap(),
        clear_params
    );

    // Check enum string values
    assert_eq!(
        serde_json::to_value(VisualAnnotationKind::CursorTarget).unwrap(),
        json!("cursor_target")
    );
    assert_eq!(
        serde_json::to_value(VisualAnnotationKind::DryRunClick).unwrap(),
        json!("dry_run_click")
    );
    assert_eq!(
        serde_json::to_value(VisualAnnotationOp::Append).unwrap(),
        json!("append")
    );
}

#[test]
fn round_trip_interrupt_request_and_notification() {
    for (reason, expected_str) in [
        (InterruptReason::BargeIn, "barge_in"),
        (InterruptReason::KillSwitch, "kill_switch"),
        (InterruptReason::UserCancel, "user_cancel"),
        (InterruptReason::EscDoubleTap, "esc_double_tap"),
        (InterruptReason::MouseOverride, "mouse_override"),
    ] {
        assert_eq!(serde_json::to_value(reason).unwrap(), json!(expected_str));
    }

    let params = InterruptParams {
        reason: InterruptReason::EscDoubleTap,
        cancel_tts: true,
        cancel_actions: true,
        clear_annotations: true,
        next_overlay_state: Some(OverlayState::Idle),
    };
    let req = JsonRpcRequest::typed("int-1", methods::INTERRUPT, &params).unwrap();
    let RpcMessage::Request(parsed_req) = round_trip_message(&RpcMessage::Request(req)) else {
        panic!("expected request");
    };
    assert_eq!(parsed_req.parse_params::<InterruptParams>().unwrap(), params);

    let res = InterruptResult {
        interrupted: true,
        reason: InterruptReason::EscDoubleTap,
        cancelled_utterances: 1,
        cancelled_actions: 2,
        cleared_annotations: true,
        overlay_state: OverlayState::Idle,
    };
    let resp = JsonRpcResponse::ok_typed("int-1", &res).unwrap();
    let RpcMessage::Response(parsed_resp) = round_trip_message(&RpcMessage::Response(resp)) else {
        panic!("expected response");
    };
    assert_eq!(parsed_resp.parse_result::<InterruptResult>().unwrap(), res);

    // Defaults apply when only `reason` is provided
    let minimal: InterruptParams = serde_json::from_value(json!({ "reason": "barge_in" })).unwrap();
    assert!(minimal.cancel_tts);
    assert!(minimal.cancel_actions);
    assert!(minimal.clear_annotations);
    assert!(minimal.next_overlay_state.is_none());
}

#[test]
fn round_trip_mcp_status_and_list_tools() {
    let status_req =
        JsonRpcRequest::typed("mcp-s1", methods::MCP_STATUS, &McpStatusParams {}).unwrap();
    let RpcMessage::Request(parsed_req) = round_trip_message(&RpcMessage::Request(status_req))
    else {
        panic!("expected request");
    };
    assert_eq!(
        parsed_req.parse_params::<McpStatusParams>().unwrap(),
        McpStatusParams {}
    );

    let status_res = McpStatusResult {
        servers: vec![McpServerStatus {
            id: "github".to_owned(),
            name: "GitHub".to_owned(),
            transport: McpTransport::Stdio,
            enabled: true,
            connected: true,
            tool_count: 3,
            error: None,
        }],
        total_tools: 3,
    };
    let status_resp = JsonRpcResponse::ok_typed("mcp-s1", &status_res).unwrap();
    let RpcMessage::Response(parsed_resp) = round_trip_message(&RpcMessage::Response(status_resp))
    else {
        panic!("expected response");
    };
    assert_eq!(
        parsed_resp.parse_result::<McpStatusResult>().unwrap(),
        status_res
    );

    let list_params = ListMcpToolsParams {
        server_id: Some("github".to_owned()),
    };
    let list_req =
        JsonRpcRequest::typed("mcp-l1", methods::LIST_MCP_TOOLS, &list_params).unwrap();
    let RpcMessage::Request(parsed_list_req) = round_trip_message(&RpcMessage::Request(list_req))
    else {
        panic!("expected request");
    };
    assert_eq!(
        parsed_list_req.parse_params::<ListMcpToolsParams>().unwrap(),
        list_params
    );

    let list_res = ListMcpToolsResult {
        tools: vec![McpToolDescriptor {
            namespaced_name: "mcp__github__list_issues".to_owned(),
            server_id: "github".to_owned(),
            name: "list_issues".to_owned(),
            description: "List repository issues".to_owned(),
            requires_confirmation: false,
            read_only_hint: Some(true),
            input_schema: json!({ "type": "object", "properties": {} }),
        }],
    };
    let list_resp = JsonRpcResponse::ok_typed("mcp-l1", &list_res).unwrap();
    let RpcMessage::Response(parsed_list_resp) =
        round_trip_message(&RpcMessage::Response(list_resp))
    else {
        panic!("expected response");
    };
    assert_eq!(
        parsed_list_resp
            .parse_result::<ListMcpToolsResult>()
            .unwrap(),
        list_res
    );
}

#[test]
fn vision_config_v1_1_backward_compat_and_v1_2_defaults() {
    let default_cfg = VisionConfig::default();
    assert_eq!(default_cfg.max_gui_steps, 8);
    assert_eq!(default_cfg.step_delay_ms, 450);
    assert!(default_cfg.mouse_override_enabled);
    assert_eq!(default_cfg.mouse_override_threshold_px, 45);

    // v1.1 payload omitting all v1.2 fields deserializes cleanly with defaults
    let legacy_v11 = json!({
        "enabled": true,
        "provider": "openai_compatible",
        "base_url": "http://127.0.0.1:8000/v1",
        "model": "qwen2.5-vl",
        "api_key": "sk-test",
        "timeout_s": 25.0,
        "max_image_width": 1024,
        "dry_run_gui_actions": false,
        "ocr_fallback": true
    });
    let parsed: VisionConfig = serde_json::from_value(legacy_v11).unwrap();
    assert!(!parsed.dry_run_gui_actions);
    assert_eq!(parsed.provider, "openai_compatible");
    assert_eq!(parsed.max_gui_steps, 8);
    assert_eq!(parsed.step_delay_ms, 450);
    assert!(parsed.mouse_override_enabled);
    assert_eq!(parsed.mouse_override_threshold_px, 45);
}

#[test]
fn round_trip_gui_workflow_progress() {
    for (phase, expected_str) in [
        (GuiWorkflowPhase::Observing, "observing"),
        (GuiWorkflowPhase::Planning, "planning"),
        (GuiWorkflowPhase::WaitingConfirm, "waiting_confirm"),
        (GuiWorkflowPhase::Executing, "executing"),
        (GuiWorkflowPhase::Done, "done"),
        (GuiWorkflowPhase::Cancelled, "cancelled"),
        (GuiWorkflowPhase::Stuck, "stuck"),
        (GuiWorkflowPhase::Error, "error"),
    ] {
        assert_eq!(serde_json::to_value(phase).unwrap(), json!(expected_str));
    }

    let params = GuiWorkflowProgressParams {
        workflow_id: "wf-001".to_owned(),
        goal: "باز کردن تنظیمات شبکه".to_owned(),
        step_index: 2,
        max_steps: 8,
        phase: GuiWorkflowPhase::Executing,
        action_label_fa: Some("کلیک روی تب شبکه".to_owned()),
        completed_steps: vec!["باز کردن پنجره تنظیمات".to_owned()],
        message_fa: Some("در حال اجرای مرحله ۲ از ۸".to_owned()),
        error: None,
    };
    let notif = JsonRpcNotification::typed(methods::GUI_WORKFLOW_PROGRESS, &params).unwrap();
    let RpcMessage::Notification(parsed) = round_trip_message(&RpcMessage::Notification(notif))
    else {
        panic!("expected notification");
    };
    assert_eq!(
        parsed.parse_params::<GuiWorkflowProgressParams>().unwrap(),
        params
    );

    // Optional fields default cleanly when omitted
    let minimal: GuiWorkflowProgressParams = serde_json::from_value(json!({
        "workflow_id": "wf-min",
        "goal": "تست",
        "step_index": 0,
        "max_steps": 8,
        "phase": "observing"
    }))
    .unwrap();
    assert!(minimal.action_label_fa.is_none());
    assert!(minimal.completed_steps.is_empty());
    assert!(minimal.message_fa.is_none());
    assert!(minimal.error.is_none());
}

#[test]
fn round_trip_wake_detected() {
    let params = WakeDetectedParams {
        wake_word: "hey_mana".to_owned(),
        confidence: 0.92,
        timestamp_ms: 1_766_480_000_000,
    };
    let notif = JsonRpcNotification::typed(methods::WAKE_DETECTED, &params).unwrap();
    let RpcMessage::Notification(parsed) = round_trip_message(&RpcMessage::Notification(notif))
    else {
        panic!("expected notification");
    };
    assert_eq!(parsed.parse_params::<WakeDetectedParams>().unwrap(), params);
}

#[test]
fn round_trip_utterance_audio() {
    let params = UtteranceAudioParams {
        utterance_id: "utt-001".to_owned(),
        sample_rate: 16_000,
        channels: 1,
        format: "pcm_s16le".to_owned(),
        audio_base64: "AAAA".to_owned(),
        text_override: None,
    };
    let req = JsonRpcRequest::typed("req-002", methods::UTTERANCE_AUDIO, &params).unwrap();
    let RpcMessage::Request(parsed) = round_trip_message(&RpcMessage::Request(req)) else {
        panic!("expected request");
    };
    assert_eq!(
        parsed.parse_params::<UtteranceAudioParams>().unwrap(),
        params
    );

    let result = UtteranceAudioResult {
        utterance_id: "utt-001".to_owned(),
        transcript: "صدا رو بذار روی ۵۰".to_owned(),
        reply: "صدا روی ۵۰ درصد تنظیم شد.".to_owned(),
        intent: "action".to_owned(),
        should_quit: false,
    };
    let resp = JsonRpcResponse::ok_typed("req-002", &result).unwrap();
    let RpcMessage::Response(parsed_resp) = round_trip_message(&RpcMessage::Response(resp)) else {
        panic!("expected response");
    };
    assert_eq!(
        parsed_resp.parse_result::<UtteranceAudioResult>().unwrap(),
        result
    );
}

#[test]
fn round_trip_transcript() {
    let params = TranscriptParams {
        utterance_id: "utt-001".to_owned(),
        text: "صدا رو بذار روی ۵۰".to_owned(),
        language: "fa".to_owned(),
        duration_ms: 420,
    };
    let notif = JsonRpcNotification::typed(methods::TRANSCRIPT, &params).unwrap();
    let RpcMessage::Notification(parsed) = round_trip_message(&RpcMessage::Notification(notif))
    else {
        panic!("expected notification");
    };
    assert_eq!(parsed.parse_params::<TranscriptParams>().unwrap(), params);
}

#[test]
fn round_trip_overlay_state_all_variants() {
    let variants = [
        (OverlayState::Idle, "idle"),
        (OverlayState::Listening, "listening"),
        (OverlayState::Thinking, "thinking"),
        (OverlayState::Speaking, "speaking"),
        (OverlayState::Confirm, "confirm"),
        (OverlayState::Error, "error"),
    ];
    for (state, expected_str) in variants {
        let val = serde_json::to_value(state).unwrap();
        assert_eq!(val, Value::String(expected_str.to_owned()));

        let params = OverlayStateParams {
            state,
            title: "در حال فکر کردن…".to_owned(),
            body: "صدا رو بذار روی ۵۰".to_owned(),
            auto_hide_ms: Some(2500),
        };
        let notif = JsonRpcNotification::typed(methods::OVERLAY_STATE, &params).unwrap();
        let RpcMessage::Notification(parsed) = round_trip_message(&RpcMessage::Notification(notif))
        else {
            panic!("expected notification");
        };
        assert_eq!(parsed.parse_params::<OverlayStateParams>().unwrap(), params);
    }

    assert!(serde_json::from_value::<OverlayState>(json!("unknown")).is_err());
}

#[test]
fn round_trip_tool_call_and_tool_result() {
    let call = ToolCallParams {
        call_id: "tc-001".to_owned(),
        tool: "set_volume".to_owned(),
        args: json!({ "percent": 50 }),
        confirmed: false,
    };
    let req = JsonRpcRequest::typed("tc-req-1", methods::TOOL_CALL, &call).unwrap();
    let RpcMessage::Request(parsed_req) = round_trip_message(&RpcMessage::Request(req)) else {
        panic!("expected request");
    };
    assert_eq!(parsed_req.parse_params::<ToolCallParams>().unwrap(), call);

    let payload = ToolResultPayload {
        call_id: "tc-001".to_owned(),
        ok: true,
        message_fa: "صدا روی ۵۰ درصد تنظیم شد.".to_owned(),
        data: Some(json!({ "percent": 50 })),
        error_code: None,
    };
    let resp = JsonRpcResponse::ok_typed("tc-req-1", &payload).unwrap();
    let RpcMessage::Response(parsed_resp) = round_trip_message(&RpcMessage::Response(resp)) else {
        panic!("expected response");
    };
    assert_eq!(
        parsed_resp.parse_result::<ToolResultPayload>().unwrap(),
        payload
    );

    let notif = JsonRpcNotification::typed(methods::TOOL_RESULT, &payload).unwrap();
    let RpcMessage::Notification(parsed_notif) =
        round_trip_message(&RpcMessage::Notification(notif))
    else {
        panic!("expected notification");
    };
    assert_eq!(
        parsed_notif.parse_params::<ToolResultPayload>().unwrap(),
        payload
    );
}

#[test]
fn round_trip_confirm_request_and_response() {
    let req_params = ConfirmRequestParams {
        confirm_id: "cfm-001".to_owned(),
        tool: "shutdown_pc".to_owned(),
        args: json!({ "restart": false }),
        summary_fa: "خاموش کردن سیستم".to_owned(),
        prompt_fa: "مطمئنی؟ خاموش کردن سیستم. بگو بله یا نه.".to_owned(),
    };
    let notif = JsonRpcNotification::typed(methods::CONFIRM_REQUEST, &req_params).unwrap();
    let RpcMessage::Notification(parsed) = round_trip_message(&RpcMessage::Notification(notif))
    else {
        panic!("expected notification");
    };
    assert_eq!(
        parsed.parse_params::<ConfirmRequestParams>().unwrap(),
        req_params
    );

    let resp_params = ConfirmResponseParams {
        confirm_id: "cfm-001".to_owned(),
        approved: true,
    };
    let notif = JsonRpcNotification::typed(methods::CONFIRM_RESPONSE, &resp_params).unwrap();
    let RpcMessage::Notification(parsed) = round_trip_message(&RpcMessage::Notification(notif))
    else {
        panic!("expected notification");
    };
    assert_eq!(
        parsed.parse_params::<ConfirmResponseParams>().unwrap(),
        resp_params
    );
}

#[test]
fn round_trip_speak_cancel_shutdown() {
    let speak = SpeakParams {
        utterance_id: "utt-001".to_owned(),
        text: "خط اول\nخط دوم\r\nخط سوم".to_owned(),
        provider: "piper".to_owned(),
        audio_path: None,
        played_by_sidecar: true,
    };
    let notif = JsonRpcNotification::typed(methods::SPEAK, &speak).unwrap();
    let RpcMessage::Notification(parsed) = round_trip_message(&RpcMessage::Notification(notif))
    else {
        panic!("expected notification");
    };
    assert_eq!(parsed.parse_params::<SpeakParams>().unwrap(), speak);

    let cancel = CancelParams {
        reason: "user_cancel".to_owned(),
    };
    let notif = JsonRpcNotification::typed(methods::CANCEL, &cancel).unwrap();
    let RpcMessage::Notification(parsed) = round_trip_message(&RpcMessage::Notification(notif))
    else {
        panic!("expected notification");
    };
    assert_eq!(parsed.parse_params::<CancelParams>().unwrap(), cancel);

    let shutdown = ShutdownParams::default();
    assert_eq!(shutdown.timeout_ms, 3000);
    let req = JsonRpcRequest::typed("sd-1", methods::SHUTDOWN, &shutdown).unwrap();
    let RpcMessage::Request(parsed_req) = round_trip_message(&RpcMessage::Request(req)) else {
        panic!("expected request");
    };
    assert_eq!(
        parsed_req.parse_params::<ShutdownParams>().unwrap(),
        shutdown
    );

    let bye = ShutdownResult { bye: true };
    let resp = JsonRpcResponse::ok_typed("sd-1", &bye).unwrap();
    let RpcMessage::Response(parsed_resp) = round_trip_message(&RpcMessage::Response(resp)) else {
        panic!("expected response");
    };
    assert_eq!(parsed_resp.parse_result::<ShutdownResult>().unwrap(), bye);
}

#[test]
fn round_trip_error_response() {
    let err = JsonRpcError::with_data(
        error_codes::UNSUPPORTED_PLATFORM,
        "Window control unavailable on Wayland",
        json!({ "detail": "compositor does not expose window management" }),
    );
    let resp = JsonRpcResponse::err("req-err", err.clone());
    let RpcMessage::Response(parsed) = round_trip_message(&RpcMessage::Response(resp)) else {
        panic!("expected response");
    };
    assert!(parsed.is_err());
    assert!(!parsed.is_ok());
    assert_eq!(parsed.error, Some(err));
    assert!(parsed.parse_result::<Value>().is_err());
}

#[test]
fn rejects_invalid_json_versions_and_envelopes() {
    // Empty & whitespace lines
    assert!(matches!(decode_line(""), Err(ProtocolError::EmptyLine)));
    assert!(matches!(
        decode_line("   \n"),
        Err(ProtocolError::EmptyLine)
    ));

    // Malformed JSON
    let parse_err = decode_line("{not valid json").unwrap_err();
    assert_eq!(parse_err.error_code(), error_codes::PARSE_ERROR);

    // Embedded raw newline
    let nl_err =
        decode_line("{\"jsonrpc\":\"2.0\",\"protocol_version\":\"1.0\",\n\"method\":\"cancel\"}")
            .unwrap_err();
    assert_eq!(nl_err.error_code(), error_codes::INVALID_REQUEST);

    // Non-object JSON
    assert!(matches!(
        decode_line("[1, 2, 3]"),
        Err(ProtocolError::InvalidRequest(_))
    ));

    // Missing / wrong jsonrpc version
    assert!(matches!(
        decode_line(r#"{"protocol_version":"1.0","method":"cancel","params":{"reason":"x"}}"#),
        Err(ProtocolError::InvalidJsonRpcVersion(None))
    ));
    assert!(matches!(
        decode_line(
            r#"{"jsonrpc":"1.0","protocol_version":"1.0","method":"cancel","params":{"reason":"x"}}"#
        ),
        Err(ProtocolError::InvalidJsonRpcVersion(Some(_)))
    ));

    // Missing / wrong protocol_version
    assert!(matches!(
        decode_line(r#"{"jsonrpc":"2.0","method":"cancel","params":{"reason":"x"}}"#),
        Err(ProtocolError::InvalidProtocolVersion(None))
    ));
    assert!(matches!(
        decode_line(
            r#"{"jsonrpc":"2.0","protocol_version":"2.0","method":"cancel","params":{"reason":"x"}}"#
        ),
        Err(ProtocolError::InvalidProtocolVersion(Some(_)))
    ));

    // Response with both result and error
    assert!(matches!(
        decode_line(
            r#"{"jsonrpc":"2.0","protocol_version":"1.0","id":"1","result":{},"error":{"code":-32001,"message":"boom"}}"#
        ),
        Err(ProtocolError::InvalidRequest(_))
    ));

    // Response without id
    assert!(matches!(
        decode_line(r#"{"jsonrpc":"2.0","protocol_version":"1.0","result":{"ok":true}}"#),
        Err(ProtocolError::InvalidRequest(_))
    ));

    // Null id on request
    assert!(matches!(
        decode_line(
            r#"{"jsonrpc":"2.0","protocol_version":"1.0","id":null,"method":"health","params":{}}"#
        ),
        Err(ProtocolError::InvalidRequest(_))
    ));

    // Empty method
    assert!(matches!(
        decode_line(r#"{"jsonrpc":"2.0","protocol_version":"1.0","method":"  ","params":{}}"#),
        Err(ProtocolError::InvalidRequest(_))
    ));

    // Neither method nor result/error
    assert!(matches!(
        decode_line(r#"{"jsonrpc":"2.0","protocol_version":"1.0","id":"1"}"#),
        Err(ProtocolError::InvalidRequest(_))
    ));

    // Request with result field
    assert!(matches!(
        decode_line(
            r#"{"jsonrpc":"2.0","protocol_version":"1.0","id":"1","method":"health","result":{}}"#
        ),
        Err(ProtocolError::InvalidRequest(_))
    ));

    // Accepts CRLF line endings cleanly
    let msg = decode_line(
        "{\"jsonrpc\":\"2.0\",\"protocol_version\":\"1.0\",\"method\":\"cancel\",\"params\":{\"reason\":\"barge_in\"}}\r\n",
    )
    .expect("CRLF line should decode");
    assert_eq!(msg.method(), Some(methods::CANCEL));
    assert_eq!(msg.id(), None);
}

#[test]
fn committed_schema_matches_live_generated_schema() {
    let schema_path =
        PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("schemas/protocol.schema.json");
    let committed = fs::read_to_string(&schema_path)
        .expect("schemas/protocol.schema.json must exist and be readable");
    let live = generate_protocol_schema_json().expect("schema generation should succeed");

    let committed_value: Value =
        serde_json::from_str(&committed).expect("committed schema must be valid JSON");
    let live_value: Value = serde_json::from_str(&live).expect("live schema must be valid JSON");

    assert_eq!(
        committed_value, live_value,
        "schemas/protocol.schema.json is out of date; re-run `cargo run -p mana-protocol --bin generate_schema`"
    );
    assert_eq!(committed, live, "committed schema formatting mismatch");

    // Sanity check key definitions exist in schema
    let defs = committed_value
        .get("definitions")
        .and_then(Value::as_object)
        .expect("schema should have definitions");
    for expected in [
        "JsonRpcRequest",
        "JsonRpcResponse",
        "JsonRpcNotification",
        "JsonRpcError",
        "HealthParams",
        "HealthResult",
        "HardwareInfo",
        "ProviderInfo",
        "ConfigUpdateParams",
        "ConfigUpdateResult",
        "WakeDetectedParams",
        "UtteranceAudioParams",
        "UtteranceAudioResult",
        "TranscriptParams",
        "OverlayState",
        "OverlayStateParams",
        "ToolCallParams",
        "ToolResultPayload",
        "ConfirmRequestParams",
        "ConfirmResponseParams",
        "SpeakParams",
        "CancelParams",
        "ShutdownParams",
        "ShutdownResult",
        "VisionConfig",
        "McpTransport",
        "McpServerConfig",
        "VisualAnnotationOp",
        "VisualAnnotationKind",
        "VisualAnnotationItem",
        "VisualAnnotationParams",
        "InterruptReason",
        "InterruptParams",
        "InterruptResult",
        "McpStatusParams",
        "McpServerStatus",
        "McpStatusResult",
        "ListMcpToolsParams",
        "McpToolDescriptor",
        "ListMcpToolsResult",
        "GuiWorkflowPhase",
        "GuiWorkflowProgressParams",
    ] {
        assert!(
            defs.contains_key(expected),
            "missing schema definition: {expected}"
        );
    }
}
