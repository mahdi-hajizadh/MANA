//! Canonical method names and safety-sensitive tool identifiers.

pub const HEALTH: &str = "health";
pub const CONFIG_UPDATE: &str = "config_update";
pub const WAKE_DETECTED: &str = "wake_detected";
pub const UTTERANCE_AUDIO: &str = "utterance_audio";
pub const TRANSCRIPT: &str = "transcript";
pub const OVERLAY_STATE: &str = "overlay_state";
pub const TOOL_CALL: &str = "tool_call";
pub const TOOL_RESULT: &str = "tool_result";
pub const CONFIRM_REQUEST: &str = "confirm_request";
pub const CONFIRM_RESPONSE: &str = "confirm_response";
pub const SPEAK: &str = "speak";
pub const CANCEL: &str = "cancel";
pub const SHUTDOWN: &str = "shutdown";

/// All 13 canonical protocol method names.
pub const ALL: &[&str] = &[
    HEALTH,
    CONFIG_UPDATE,
    WAKE_DETECTED,
    UTTERANCE_AUDIO,
    TRANSCRIPT,
    OVERLAY_STATE,
    TOOL_CALL,
    TOOL_RESULT,
    CONFIRM_REQUEST,
    CONFIRM_RESPONSE,
    SPEAK,
    CANCEL,
    SHUTDOWN,
];

/// Sensitive OS actions that MUST NEVER execute without explicit user confirmation.
///
/// Includes both the conceptual names from `docs/ARCHITECTURE.md` and the canonical
/// tool identifiers from `docs/IPC_PROTOCOL.md`.
pub const SENSITIVE_TOOLS: &[&str] = &[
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
];

/// Returns `true` if `tool` requires explicit user confirmation before execution.
pub fn is_sensitive_tool(tool: &str) -> bool {
    SENSITIVE_TOOLS.contains(&tool)
}
