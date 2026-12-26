use mana_app_lib::dispatcher::dispatch_tool;
use mana_platform::{MockBackend, SystemBackend};
use mana_protocol::{
    decode_line, encode_line, methods, ConfigUpdateParams, ConfigUpdateResult,
    ConfirmRequestParams, ConfirmResponseParams, HealthParams, HealthResult, JsonRpcNotification,
    JsonRpcRequest, JsonRpcResponse, RpcMessage, ShutdownParams, ShutdownResult, ToolCallParams,
    UtteranceAudioParams, UtteranceAudioResult, WakeDetectedParams, PROTOCOL_VERSION,
};
use serde::Serialize;
use std::path::PathBuf;
use std::process::Stdio;
use std::time::Duration;
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader, Lines};
use tokio::process::{Child, ChildStdin, ChildStdout, Command};

struct SidecarClient {
    child: Child,
    stdin: ChildStdin,
    lines: Lines<BufReader<ChildStdout>>,
}

impl SidecarClient {
    fn spawn() -> Self {
        let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
        let sidecar_dir = manifest_dir
            .parent()
            .and_then(|p| p.parent())
            .expect("monorepo root")
            .join("sidecar");
        assert!(
            sidecar_dir.is_dir(),
            "sidecar dir not found: {}",
            sidecar_dir.display()
        );

        let python = if cfg!(windows) { "python" } else { "python3" };
        let mut cmd = Command::new(python);
        cmd.args(["-m", "mana_sidecar", "--mock"])
            .env("PYTHONPATH", &sidecar_dir)
            .env("PYTHONUTF8", "1")
            .env("PYTHONIOENCODING", "utf-8")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .kill_on_drop(true);

        let mut child = cmd.spawn().expect("spawn python3 -m mana_sidecar --mock");
        let stdin = child.stdin.take().expect("sidecar stdin");
        let stdout = child.stdout.take().expect("sidecar stdout");
        let lines = BufReader::new(stdout).lines();

        Self {
            child,
            stdin,
            lines,
        }
    }

    async fn send<T: Serialize>(&mut self, msg: &T) {
        let line = encode_line(msg).expect("encode NDJSON line");
        self.stdin
            .write_all(line.as_bytes())
            .await
            .expect("write NDJSON line");
        self.stdin.flush().await.expect("flush stdin");
    }

    async fn recv(&mut self) -> RpcMessage {
        let maybe_line = tokio::time::timeout(Duration::from_secs(10), self.lines.next_line())
            .await
            .expect("timed out waiting for sidecar output")
            .expect("read stdout line")
            .expect("unexpected EOF from sidecar");
        decode_line(&maybe_line).unwrap_or_else(|e| {
            panic!("invalid NDJSON from sidecar: {e}\nraw line: {maybe_line}")
        })
    }
}

#[tokio::test]
async fn rust_python_e2e_sidecar_protocol_and_safety() {
    let mut client = SidecarClient::spawn();
    let backend = MockBackend::new();
    assert_eq!(backend.get_volume().unwrap(), 50);

    // Move initial volume away from 50 so we prove the tool_call actually changed it.
    backend.set_volume(20).unwrap();
    backend.state.lock().unwrap().actions_log.clear();

    // (a) health
    let health_req = JsonRpcRequest::typed("req-health", methods::HEALTH, &HealthParams {}).unwrap();
    client.send(&health_req).await;
    let health_resp = match client.recv().await {
        RpcMessage::Response(r) => r,
        other => panic!("expected health response, got {other:?}"),
    };
    assert!(health_resp.is_ok());
    let health: HealthResult = health_resp.parse_result().unwrap();
    assert_eq!(health.status, "ok");
    assert_eq!(health.protocol_version, PROTOCOL_VERSION);

    // (b) config_update
    let cfg = ConfigUpdateParams {
        language: "fa".to_string(),
        stt_model: "small".to_string(),
        stt_device: "cpu".to_string(),
        tts_provider: "piper".to_string(),
        piper_model_path: None,
        llm_provider: "openai_compatible".to_string(),
        llm_model: "qwen3:8b".to_string(),
        chat_model: "partai/dorna-llama3:8b-instruct-q4_0".to_string(),
        llm_base_url: "http://127.0.0.1:11434/v1".to_string(),
        openai_api_key: None,
        wake_word: "hey_mana".to_string(),
        vision: None,
        mcp_servers: None,
    };
    let cfg_req = JsonRpcRequest::typed("req-cfg", methods::CONFIG_UPDATE, &cfg).unwrap();
    client.send(&cfg_req).await;
    let cfg_resp = match client.recv().await {
        RpcMessage::Response(r) => r,
        other => panic!("expected config_update response, got {other:?}"),
    };
    assert!(cfg_resp.is_ok());
    let cfg_res: ConfigUpdateResult = cfg_resp.parse_result().unwrap();
    assert!(cfg_res.applied);

    // (c) wake_detected
    let wake = JsonRpcNotification::typed(
        methods::WAKE_DETECTED,
        &WakeDetectedParams {
            wake_word: "hey_mana".to_string(),
            confidence: 0.95,
            timestamp_ms: 1_766_480_000_000,
        },
    )
    .unwrap();
    client.send(&wake).await;

    // (d) utterance_audio: "صدا رو بذار روی ۵۰"
    let utt_vol = JsonRpcRequest::typed(
        "req-utt-1",
        methods::UTTERANCE_AUDIO,
        &UtteranceAudioParams {
            utterance_id: "utt-1".to_string(),
            sample_rate: 16_000,
            channels: 1,
            format: "pcm_s16le".to_string(),
            audio_base64: String::new(),
            text_override: Some("صدا رو بذار روی ۵۰".to_string()),
        },
    )
    .unwrap();
    client.send(&utt_vol).await;

    let mut saw_transcript = false;
    let mut saw_overlay_state = false;
    let mut saw_set_volume_tool = false;
    let mut saw_speak = false;
    let mut utt1_result: Option<UtteranceAudioResult> = None;

    while utt1_result.is_none() {
        match client.recv().await {
            RpcMessage::Notification(notif) => match notif.method.as_str() {
                methods::TRANSCRIPT => saw_transcript = true,
                methods::OVERLAY_STATE => saw_overlay_state = true,
                methods::SPEAK => saw_speak = true,
                _ => {}
            },
            RpcMessage::Request(req) if req.method == methods::TOOL_CALL => {
                let call: ToolCallParams = req.parse_params().unwrap();
                if call.tool == "set_volume" {
                    saw_set_volume_tool = true;
                }
                let result = dispatch_tool(&backend, &call);
                assert!(result.ok, "tool_call {} failed: {}", call.tool, result.message_fa);
                let resp = JsonRpcResponse::ok_typed(req.id, &result).unwrap();
                client.send(&resp).await;
            }
            RpcMessage::Response(resp) if resp.id.to_string() == "req-utt-1" => {
                assert!(resp.is_ok(), "utterance_audio failed: {:?}", resp.error);
                utt1_result = Some(resp.parse_result().unwrap());
            }
            other => panic!("unexpected message during utt-1: {other:?}"),
        }
    }

    assert!(saw_transcript, "expected transcript notification");
    assert!(saw_overlay_state, "expected overlay_state notification");
    assert!(saw_set_volume_tool, "expected tool_call(set_volume)");
    assert!(saw_speak, "expected speak notification");
    assert_eq!(backend.get_volume().unwrap(), 50);

    // (e) sensitive action: "کروم رو ببند" -> confirm_request BEFORE close_app
    let utt_close = JsonRpcRequest::typed(
        "req-utt-2",
        methods::UTTERANCE_AUDIO,
        &UtteranceAudioParams {
            utterance_id: "utt-2".to_string(),
            sample_rate: 16_000,
            channels: 1,
            format: "pcm_s16le".to_string(),
            audio_base64: String::new(),
            text_override: Some("کروم رو ببند".to_string()),
        },
    )
    .unwrap();
    client.send(&utt_close).await;

    let mut confirm_id: Option<String> = None;
    let mut utt2_done = false;
    while !utt2_done {
        match client.recv().await {
            RpcMessage::Notification(notif) if notif.method == methods::CONFIRM_REQUEST => {
                let cfm: ConfirmRequestParams = notif.parse_params().unwrap();
                assert_eq!(cfm.tool, "close_app");
                assert!(
                    !backend
                        .recorded_actions()
                        .iter()
                        .any(|a| a.starts_with("close_app")),
                    "close_app MUST NOT execute before confirmation"
                );
                confirm_id = Some(cfm.confirm_id);
            }
            RpcMessage::Request(req) if req.method == methods::TOOL_CALL => {
                let call: ToolCallParams = req.parse_params().unwrap();
                panic!("sensitive tool_call must NOT fire before confirm_response: {call:?}");
            }
            RpcMessage::Notification(_) => {}
            RpcMessage::Response(resp) if resp.id.to_string() == "req-utt-2" => {
                assert!(resp.is_ok());
                utt2_done = true;
            }
            other => panic!("unexpected message during utt-2: {other:?}"),
        }
    }

    let cfm_id = confirm_id.expect("expected confirm_request for close_app");
    assert!(
        !backend
            .recorded_actions()
            .iter()
            .any(|a| a.starts_with("close_app")),
        "close_app must still not be executed before approval"
    );

    // Approve confirmation via confirm_response notification (or request).
    let approve = JsonRpcNotification::typed(
        methods::CONFIRM_RESPONSE,
        &ConfirmResponseParams {
            confirm_id: cfm_id,
            approved: true,
        },
    )
    .unwrap();
    client.send(&approve).await;

    let mut saw_confirmed_close = false;
    while !saw_confirmed_close {
        match client.recv().await {
            RpcMessage::Request(req) if req.method == methods::TOOL_CALL => {
                let call: ToolCallParams = req.parse_params().unwrap();
                assert_eq!(call.tool, "close_app");
                assert!(call.confirmed, "close_app must arrive with confirmed=true");
                let result = dispatch_tool(&backend, &call);
                assert!(result.ok, "confirmed close_app failed: {}", result.message_fa);
                let resp = JsonRpcResponse::ok_typed(req.id, &result).unwrap();
                client.send(&resp).await;
                saw_confirmed_close = true;
            }
            RpcMessage::Notification(_) => {}
            other => panic!("unexpected message waiting for confirmed close_app: {other:?}"),
        }
    }

    assert!(
        backend
            .recorded_actions()
            .iter()
            .any(|a| a.starts_with("close_app")),
        "close_app should have executed after explicit approval"
    );

    // (f) shutdown -> clean exit code 0
    let shutdown_req = JsonRpcRequest::typed(
        "req-shutdown",
        methods::SHUTDOWN,
        &ShutdownParams { timeout_ms: 2000 },
    )
    .unwrap();
    client.send(&shutdown_req).await;

    loop {
        match client.recv().await {
            RpcMessage::Response(resp) if resp.id.to_string() == "req-shutdown" => {
                assert!(resp.is_ok());
                let res: ShutdownResult = resp.parse_result().unwrap();
                assert!(res.bye);
                break;
            }
            RpcMessage::Notification(_) => {}
            other => panic!("unexpected message during shutdown: {other:?}"),
        }
    }

    let status = tokio::time::timeout(Duration::from_secs(5), client.child.wait())
        .await
        .expect("sidecar did not exit in time")
        .expect("wait on sidecar child");
    assert_eq!(status.code(), Some(0), "expected clean exit code 0");
}
