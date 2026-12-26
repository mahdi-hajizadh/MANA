//! Versioned JSON-RPC 2.0 NDJSON IPC protocol for Mana (v1.0 core + v1.1/v1.2 extensions).
//!
//! Single source of truth for communication between the Rust Tauri host
//! (`app/src-tauri`) and the Python AI sidecar (`sidecar/`).

pub mod envelope;
pub mod error;
pub mod framing;
pub mod messages;
pub mod methods;

/// Canonical Mana IPC protocol version (backward-compatible v1.1/v1.2 extensions keep `"1.0"`).
pub const PROTOCOL_VERSION: &str = "1.0";

/// Required JSON-RPC specification version.
pub const JSONRPC_VERSION: &str = "2.0";

pub use envelope::{
    JsonRpcError, JsonRpcNotification, JsonRpcRequest, JsonRpcResponse, RpcId, RpcMessage,
};
pub use error::{error_codes, ProtocolError};
pub use framing::{decode_line, encode_line};
pub use messages::{
    CancelParams, ConfigUpdateParams, ConfigUpdateResult, ConfirmRequestParams,
    ConfirmResponseParams, GuiWorkflowPhase, GuiWorkflowProgressParams, HardwareInfo,
    HealthParams, HealthResult, InterruptParams, InterruptReason, InterruptResult,
    ListMcpToolsParams, ListMcpToolsResult, McpServerConfig, McpServerStatus, McpStatusParams,
    McpStatusResult, McpToolDescriptor, McpTransport, OverlayState, OverlayStateParams,
    ProtocolSchemaBundle, ProviderInfo, ShutdownParams, ShutdownResult, SpeakParams,
    ToolCallParams, ToolResultPayload, TranscriptParams, UtteranceAudioParams,
    UtteranceAudioResult, VisionConfig, VisualAnnotationItem, VisualAnnotationKind,
    VisualAnnotationOp, VisualAnnotationParams, WakeDetectedParams,
};
pub use methods::{is_gui_tool, is_sensitive_tool, GUI_TOOLS, SENSITIVE_TOOLS};

/// Generates the canonical JSON Schema document covering all envelopes and
/// all 18 canonical Mana JSON-RPC message payloads.
pub fn generate_protocol_schema() -> schemars::schema::RootSchema {
    schemars::schema_for!(ProtocolSchemaBundle)
}

/// Renders the canonical protocol JSON Schema as pretty-printed JSON with a
/// trailing newline.
pub fn generate_protocol_schema_json() -> Result<String, ProtocolError> {
    let schema = generate_protocol_schema();
    let mut json = serde_json::to_string_pretty(&schema)?;
    json.push('\n');
    Ok(json)
}
