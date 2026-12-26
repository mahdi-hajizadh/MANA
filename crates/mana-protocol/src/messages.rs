//! Typed payloads for all 18 canonical Mana JSON-RPC messages (13 v1.0 + 4 v1.1 + 1 v1.2).

use std::collections::BTreeMap;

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
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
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
    /// Optional v1.1 hybrid Vision / VLM configuration pushed live from Settings.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub vision: Option<VisionConfig>,
    /// Optional v1.1 MCP server definitions pushed live from Settings.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub mcp_servers: Option<Vec<McpServerConfig>>,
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
// v1.1 Config DTOs: Vision / VLM & MCP Servers
// ---------------------------------------------------------------------------

fn default_true() -> bool {
    true
}

fn default_vision_provider() -> String {
    "ollama".to_owned()
}

fn default_vision_base_url() -> String {
    "http://127.0.0.1:11434".to_owned()
}

fn default_vision_model() -> String {
    "qwen2.5vl:7b".to_owned()
}

fn default_vision_timeout_s() -> f64 {
    30.0
}

fn default_max_image_width() -> u32 {
    1280
}

fn default_max_gui_steps() -> u32 {
    8
}

fn default_step_delay_ms() -> u64 {
    450
}

fn default_mouse_override_threshold_px() -> u32 {
    45
}

/// Configuration for Mana v1.1/v1.2 hybrid screen awareness (VLM + OCR fallback)
/// and autonomous multi-step GUI workflows.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct VisionConfig {
    #[serde(default = "default_true")]
    pub enabled: bool,
    /// `"ollama"` (default) or `"openai_compatible"` (sidecar also accepts `"openai_compat"`).
    #[serde(default = "default_vision_provider")]
    pub provider: String,
    #[serde(default = "default_vision_base_url")]
    pub base_url: String,
    #[serde(default = "default_vision_model")]
    pub model: String,
    #[serde(default)]
    pub api_key: Option<String>,
    #[serde(default = "default_vision_timeout_s")]
    pub timeout_s: f64,
    #[serde(default = "default_max_image_width")]
    pub max_image_width: u32,
    /// When `true`, emit a `dry_run_click` overlay and await confirmation before clicking.
    #[serde(default = "default_true")]
    pub dry_run_gui_actions: bool,
    #[serde(default = "default_true")]
    pub ocr_fallback: bool,
    /// v1.2: Maximum number of Plan → Act → Observe → Verify steps per autonomous GUI workflow.
    #[serde(default = "default_max_gui_steps")]
    pub max_gui_steps: u32,
    /// v1.2: Delay in milliseconds between a GUI action and re-observing the screen.
    #[serde(default = "default_step_delay_ms")]
    pub step_delay_ms: u64,
    /// v1.2: Abort active GUI workflow automatically when human pointer movement is detected.
    #[serde(default = "default_true")]
    pub mouse_override_enabled: bool,
    /// v1.2: Minimum Euclidean pixel delta from expected cursor position to trigger `mouse_override`.
    #[serde(default = "default_mouse_override_threshold_px")]
    pub mouse_override_threshold_px: u32,
}

impl Default for VisionConfig {
    fn default() -> Self {
        Self {
            enabled: true,
            provider: default_vision_provider(),
            base_url: default_vision_base_url(),
            model: default_vision_model(),
            api_key: None,
            timeout_s: default_vision_timeout_s(),
            max_image_width: default_max_image_width(),
            dry_run_gui_actions: true,
            ocr_fallback: true,
            max_gui_steps: default_max_gui_steps(),
            step_delay_ms: default_step_delay_ms(),
            mouse_override_enabled: true,
            mouse_override_threshold_px: default_mouse_override_threshold_px(),
        }
    }
}

/// Transport protocol used to connect to an external MCP server.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum McpTransport {
    Stdio,
    Http,
}

fn default_mcp_timeout_s() -> f64 {
    20.0
}

/// Definition of a single external Model Context Protocol (MCP) server.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct McpServerConfig {
    pub id: String,
    pub name: String,
    pub transport: McpTransport,
    #[serde(default)]
    pub command: Option<String>,
    #[serde(default)]
    pub args: Vec<String>,
    #[serde(default)]
    pub env: BTreeMap<String, String>,
    #[serde(default)]
    pub url: Option<String>,
    #[serde(default)]
    pub headers: BTreeMap<String, String>,
    #[serde(default = "default_true")]
    pub enabled: bool,
    #[serde(default = "default_true")]
    pub require_confirmation: bool,
    /// Tool names (unprefixed) explicitly allowed to run without confirmation.
    #[serde(default)]
    pub trusted_tools: Vec<String>,
    #[serde(default = "default_mcp_timeout_s")]
    pub timeout_s: f64,
}

// ---------------------------------------------------------------------------
// 3.14 visual_annotation (v1.1)
// ---------------------------------------------------------------------------

/// Operation to apply to the Visual Guide & Dry-Run Overlay window.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum VisualAnnotationOp {
    /// Replace all currently displayed annotations with `annotations`.
    Show,
    /// Append `annotations` to the currently displayed set.
    Append,
    /// Remove all annotations, or only `clear_ids` when supplied.
    Clear,
}

/// Visual primitive rendered on the transparent screen overlay.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum VisualAnnotationKind {
    Box,
    Arrow,
    Label,
    CursorTarget,
    DryRunClick,
}

/// Single annotation or interactive dry-run click preview item.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct VisualAnnotationItem {
    pub id: String,
    pub kind: VisualAnnotationKind,
    pub x: f64,
    pub y: f64,
    #[serde(default)]
    pub width: Option<f64>,
    #[serde(default)]
    pub height: Option<f64>,
    /// Reference screen width in pixels (defaults to parent `VisualAnnotationParams.screen_width` if 0).
    #[serde(default)]
    pub screen_width: u32,
    /// Reference screen height in pixels (defaults to parent `VisualAnnotationParams.screen_height` if 0).
    #[serde(default)]
    pub screen_height: u32,
    /// If `true`, coordinates are normalized in `0.0..=1.0`; otherwise pixels relative to screen dimensions.
    #[serde(default)]
    pub normalized: bool,
    #[serde(default)]
    pub label: Option<String>,
    #[serde(default)]
    pub color: Option<String>,
    /// Optional auto-clear timeout in milliseconds.
    #[serde(default)]
    pub duration_ms: Option<u64>,
    /// Unified confirmation ID for `dry_run_click` (returned as `confirm_response.confirm_id`).
    #[serde(default)]
    pub request_id: Option<String>,
    /// Human-readable Persian summary shown on dry-run confirmation card.
    #[serde(default)]
    pub action_summary: Option<String>,
    /// Optional risk classification (`"low"` or `"high"`).
    #[serde(default)]
    pub risk_level: Option<String>,
}

/// Notification sent from the sidecar to update the Visual Guide / Dry-Run Overlay.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct VisualAnnotationParams {
    pub op: VisualAnnotationOp,
    #[serde(default)]
    pub annotations: Vec<VisualAnnotationItem>,
    #[serde(default)]
    pub clear_ids: Option<Vec<String>>,
    #[serde(default)]
    pub screen_width: Option<u32>,
    #[serde(default)]
    pub screen_height: Option<u32>,
}

// ---------------------------------------------------------------------------
// 3.15 interrupt (v1.1)
// ---------------------------------------------------------------------------

/// Trigger reason for an instant override / interrupt command.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum InterruptReason {
    BargeIn,
    KillSwitch,
    UserCancel,
    EscDoubleTap,
    /// v1.2: Human moved the mouse beyond `mouse_override_threshold_px` during an active GUI workflow.
    MouseOverride,
}

/// Request or notification cancelling TTS, active LLM/GUI actions, and annotations immediately.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct InterruptParams {
    pub reason: InterruptReason,
    #[serde(default = "default_true")]
    pub cancel_tts: bool,
    #[serde(default = "default_true")]
    pub cancel_actions: bool,
    #[serde(default = "default_true")]
    pub clear_annotations: bool,
    /// Optional target overlay state hint (`listening` for barge-in, `idle` for kill switch).
    #[serde(default)]
    pub next_overlay_state: Option<OverlayState>,
}

/// Acknowledgement returned when `interrupt` is sent as a JSON-RPC request.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct InterruptResult {
    pub interrupted: bool,
    pub reason: InterruptReason,
    #[serde(default)]
    pub cancelled_utterances: u32,
    #[serde(default)]
    pub cancelled_actions: u32,
    #[serde(default)]
    pub cleared_annotations: bool,
    pub overlay_state: OverlayState,
}

// ---------------------------------------------------------------------------
// 3.16 mcp_status (v1.1)
// ---------------------------------------------------------------------------

/// Parameters for `mcp_status` request (empty object `{}`).
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct McpStatusParams {}

/// Runtime connection status of one configured MCP server.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct McpServerStatus {
    pub id: String,
    pub name: String,
    pub transport: McpTransport,
    pub enabled: bool,
    pub connected: bool,
    pub tool_count: usize,
    #[serde(default)]
    pub error: Option<String>,
}

/// Result of `mcp_status` summarizing all configured MCP servers.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct McpStatusResult {
    pub servers: Vec<McpServerStatus>,
    pub total_tools: usize,
}

// ---------------------------------------------------------------------------
// 3.17 list_mcp_tools (v1.1)
// ---------------------------------------------------------------------------

/// Parameters for `list_mcp_tools` request.
#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct ListMcpToolsParams {
    /// Optional filter returning tools only from the specified server ID.
    #[serde(default)]
    pub server_id: Option<String>,
}

/// Metadata describing a single discovered MCP tool.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct McpToolDescriptor {
    /// Unambiguous namespaced tool name (`mcp__<server_id>__<tool_name>`).
    pub namespaced_name: String,
    pub server_id: String,
    pub name: String,
    pub description: String,
    pub requires_confirmation: bool,
    #[serde(default)]
    pub read_only_hint: Option<bool>,
    #[serde(default = "empty_json_object")]
    pub input_schema: Value,
}

/// Result of `list_mcp_tools` request.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize, JsonSchema)]
pub struct ListMcpToolsResult {
    pub tools: Vec<McpToolDescriptor>,
}

// ---------------------------------------------------------------------------
// 3.18 gui_workflow_progress (v1.2)
// ---------------------------------------------------------------------------

/// Current lifecycle phase of a multi-step autonomous GUI workflow.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Serialize, Deserialize, JsonSchema)]
#[serde(rename_all = "snake_case")]
pub enum GuiWorkflowPhase {
    Observing,
    Planning,
    WaitingConfirm,
    Executing,
    Done,
    Cancelled,
    Stuck,
    Error,
}

/// Notification emitted from the sidecar as an autonomous GUI workflow progresses.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize, JsonSchema)]
pub struct GuiWorkflowProgressParams {
    pub workflow_id: String,
    pub goal: String,
    pub step_index: u32,
    pub max_steps: u32,
    pub phase: GuiWorkflowPhase,
    #[serde(default)]
    pub action_label_fa: Option<String>,
    #[serde(default)]
    pub completed_steps: Vec<String>,
    #[serde(default)]
    pub message_fa: Option<String>,
    #[serde(default)]
    pub error: Option<String>,
}

// ---------------------------------------------------------------------------
// Root JSON Schema bundle
// ---------------------------------------------------------------------------

/// Root bundle exposing every Mana envelope and canonical payload type (v1.0 + v1.1 + v1.2)
/// in a single JSON Schema document (`schemas/protocol.schema.json`).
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
    pub vision_config: VisionConfig,
    pub mcp_transport: McpTransport,
    pub mcp_server_config: McpServerConfig,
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
    pub visual_annotation_op: VisualAnnotationOp,
    pub visual_annotation_kind: VisualAnnotationKind,
    pub visual_annotation_item: VisualAnnotationItem,
    pub visual_annotation_params: VisualAnnotationParams,
    pub interrupt_reason: InterruptReason,
    pub interrupt_params: InterruptParams,
    pub interrupt_result: InterruptResult,
    pub mcp_status_params: McpStatusParams,
    pub mcp_server_status: McpServerStatus,
    pub mcp_status_result: McpStatusResult,
    pub list_mcp_tools_params: ListMcpToolsParams,
    pub mcp_tool_descriptor: McpToolDescriptor,
    pub list_mcp_tools_result: ListMcpToolsResult,
    pub gui_workflow_phase: GuiWorkflowPhase,
    pub gui_workflow_progress_params: GuiWorkflowProgressParams,
}
