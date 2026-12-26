//! Canonical method names, platform tool identifiers, and safety-sensitive tool guards.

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

// v1.1 backward-compatible extensions
pub const VISUAL_ANNOTATION: &str = "visual_annotation";
pub const INTERRUPT: &str = "interrupt";
pub const MCP_STATUS: &str = "mcp_status";
pub const LIST_MCP_TOOLS: &str = "list_mcp_tools";

// v1.2 backward-compatible extensions
pub const GUI_WORKFLOW_PROGRESS: &str = "gui_workflow_progress";

/// All 18 canonical protocol method names (13 v1.0 + 4 v1.1 + 1 v1.2).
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
    VISUAL_ANNOTATION,
    INTERRUPT,
    MCP_STATUS,
    LIST_MCP_TOOLS,
    GUI_WORKFLOW_PROGRESS,
];

/// v1.1 screen perception & GUI automation tools executed via `mana-platform`.
pub const GUI_TOOLS: &[&str] = &[
    "capture_screen",
    "inspect_ui_tree",
    "get_cursor_position",
    "click_at",
    "scroll_at",
    "press_key_combo",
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

/// Returns `true` if `tool` is one of the v1.1 screen perception / GUI automation tools.
pub fn is_gui_tool(tool: &str) -> bool {
    GUI_TOOLS.contains(&tool)
}
