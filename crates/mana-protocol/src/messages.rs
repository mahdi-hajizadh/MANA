//! Typed payloads for all 13 canonical Mana v1.0 JSON-RPC messages.

use schemars::JsonSchema;
use serde::{Deserialize, Serialize};
use serde_json::Value;

// ---------------------------------------------------------------------------
// 3.1 health
// ---------------------------------------------------------------------------

/// Parameters for the `health` request (empty object `{}`).
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct HealthParams {}

/// Detected compute hardware reported by the Python sidecar.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct HardwareInfo {
    /// Compute device identifier (e.g. `"cuda"`, `"cpu"`, `"mps"`).
    pub device: String,
    /// Human-readable GPU name when a GPU is available.
    #[serde(default)]
    pub gpu_name: Option<String>,
    /// Available GPU VRAM in MiB, if applicable.
    #[serde(default)]
    pub vram_mb: Option<u64>,
    /// Recommended Whisper model size for this hardware.
    pub recommended_whisper_model: String,
}

/// Active AI providers configured inside the Python sidecar.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct ProviderInfo {
    pub stt: String,
    pub tts: String,
    pub llm: String,
}

/// Result of the `health` request.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct HealthResult {
    pub status: String,
    pub sidecar_version: String,
    pub protocol_version: String,
    pub hardware: HardwareInfo,
    pub providers: ProviderInfo,
}

// ---------------------------------------------------------------------------
// 3.2 config_update
// ---------------------------------------------------------------------------

/// Runtime configuration pushed from Settings / Onboarding to the sidecar.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct ConfigUpdateParams {
    pub language: String,
    pub stt_model: String,
    pub stt_device: String,
    pub tts_provider: String,
    #[serde(default)]
    pub piper_model_path: Option<String>,
    pub llm_provider: String,
    pub llm_model: String,
    pub chat_model: String,
    pub llm_base_url: String,
    #[serde(default)]
    pub openai_api_key: Option<String>,
    pub wake_word: String,
}

/// Result of the `config_update` request.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct ConfigUpdateResult {
    pub applied: bool,
}

// ---------------------------------------------------------------------------
// 3.3 wake_detected
// ---------------------------------------------------------------------------

/// Notification emitted when the wake-word detector triggers.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct WakeDetectedParams {
    pub wake_word: String,
    pub confidence: f64,
    pub timestamp_ms: u64,
}

// ---------------------------------------------------------------------------
// 3.4 utterance_audio
// ---------------------------------------------------------------------------

/// Request sending captured spoken audio (or `text_override`) to the sidecar.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct UtteranceAudioParams {
    pub utterance_id: String,
    pub sample_rate: u32,
    pub channels: u8,
    pub format: String,
    pub audio_base64: String,
    #[serde(default)]
    pub text_override: Option<String>,
}

/// Result returned after STT, intent routing, and response generation complete.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct UtteranceAudioResult {
    pub utterance_id: String,
    pub transcript: String,
    pub reply: String,
    pub intent: String,
    pub should_quit: bool,
}

// ---------------------------------------------------------------------------
// 3.5 transcript
// ---------------------------------------------------------------------------

/// Notification emitted immediately after STT completes.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct TranscriptParams {
    pub utterance_id: String,
    pub text: String,
    pub language: String,
    pub duration_ms: u64,
}

// ---------------------------------------------------------------------------
// 3.6 overlay_state
// ---------------------------------------------------------------------------

/// Visual state of the liquid-glass RTL overlay UI.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum OverlayState {
    Idle,
    Listening,
    Thinking,
    Speaking,
    Confirm,
    Error,
}

/// Notification synchronizing overlay UI state between Rust and Python.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct OverlayStateParams {
    pub state: OverlayState,
    pub title: String,
    pub body: String,
    #[serde(default)]
    pub auto_hide_ms: Option<u64>,
}

// ---------------------------------------------------------------------------
// 3.7 tool_call
// ---------------------------------------------------------------------------

/// Request from the sidecar asking the Rust host to execute an OS action.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct ToolCallParams {
    pub call_id: String,
    pub tool: String,
    #[serde(default = "empty_json_object")]
    pub args: Value,
    #[serde(default)]
    pub confirmed: bool,
}

// ---------------------------------------------------------------------------
// 3.8 tool_result
// ---------------------------------------------------------------------------

/// Structured outcome of executing a `tool_call` on the Rust host.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct ToolResultPayload {
    pub call_id: String,
    pub ok: bool,
    pub message_fa: String,
    #[serde(default)]
    pub data: Option<Value>,
    #[serde(default)]
    pub error_code: Option<i32>,
}

// ---------------------------------------------------------------------------
// 3.9 confirm_request
// ---------------------------------------------------------------------------

/// Request/notification asking the user to confirm a sensitive operation.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct ConfirmRequestParams {
    pub confirm_id: String,
    pub tool: String,
    #[serde(default = "empty_json_object")]
    pub args: Value,
    pub summary_fa: String,
    pub prompt_fa: String,
}

// ---------------------------------------------------------------------------
// 3.10 confirm_response
// ---------------------------------------------------------------------------

/// User's confirmation decision delivered from UI buttons or voice.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct ConfirmResponseParams {
    pub confirm_id: String,
    pub approved: bool,
}

// ---------------------------------------------------------------------------
// 3.11 speak
// ---------------------------------------------------------------------------

/// Notification announcing spoken TTS output.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct SpeakParams {
    pub utterance_id: String,
    pub text: String,
    pub provider: String,
    #[serde(default)]
    pub audio_path: Option<String>,
    #[serde(default)]
    pub played_by_sidecar: bool,
}

// ---------------------------------------------------------------------------
// 3.12 cancel
// ---------------------------------------------------------------------------

/// Notification cancelling active speech or LLM generation.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct CancelParams {
    pub reason: String,
}

// ---------------------------------------------------------------------------
// 3.13 shutdown
// ---------------------------------------------------------------------------

fn default_shutdown_timeout_ms() -> u64 {
    3000
}

/// Request asking the sidecar to gracefully shut down.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct ShutdownParams {
    #[serde(default = "default_shutdown_timeout_ms")]
    pub timeout_ms: u64,
}

impl Default for ShutdownParams {
    fn default() -> Self {
        Self {
            timeout_ms: default_shutdown_timeout_ms(),
        }
    }
}

/// Result confirming graceful shutdown initiation.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct ShutdownResult {
    pub bye: bool,
}

fn empty_json_object() -> Value {
    Value::Object(serde_json::Map::new())
}

// ---------------------------------------------------------------------------
// Root JSON Schema bundle
// ---------------------------------------------------------------------------

/// Root bundle exposing every Mana v1.0 envelope and canonical payload type in
/// a single JSON Schema document (`schemas/protocol.schema.json`).
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct ProtocolSchemaBundle {
    pub protocol_version: String,
    pub message: crate::envelope::RpcMessage,
    pub request: crate::envelope::JsonRpcRequest,
    pub response: crate::envelope::JsonRpcResponse,
    pub notification: crate::envelope::JsonRpcNotification,
    pub error: crate::envelope::JsonRpcError,
    pub health_params: HealthParams,
    pub health_result: HealthResult,
    pub hardware_info: HardwareInfo,
    pub provider_info: ProviderInfo,
    pub config_update_params: ConfigUpdateParams,
    pub config_update_result: ConfigUpdateResult,
    pub wake_detected_params: WakeDetectedParams,
    pub utterance_audio_params: UtteranceAudioParams,
    pub utterance_audio_result: UtteranceAudioResult,
    pub transcript_params: TranscriptParams,
    pub overlay_state: OverlayState,
    pub overlay_state_params: OverlayStateParams,
    pub tool_call_params: ToolCallParams,
    pub tool_result_payload: ToolResultPayload,
    pub confirm_request_params: ConfirmRequestParams,
    pub confirm_response_params: ConfirmResponseParams,
    pub speak_params: SpeakParams,
    pub cancel_params: CancelParams,
    pub shutdown_params: ShutdownParams,
    pub shutdown_result: ShutdownResult,
}
