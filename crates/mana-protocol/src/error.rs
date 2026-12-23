//! Error codes and typed protocol errors for Mana v1.0 JSON-RPC IPC.

use thiserror::Error;

/// Standard and Mana-specific JSON-RPC 2.0 error codes.
pub mod error_codes {
    /// Invalid JSON was received.
    pub const PARSE_ERROR: i32 = -32700;
    /// The JSON sent is not a valid JSON-RPC 2.0 / Mana v1.0 message.
    pub const INVALID_REQUEST: i32 = -32600;
    /// The requested method does not exist or is not available.
    pub const METHOD_NOT_FOUND: i32 = -32601;
    /// Invalid method parameter(s) or schema validation failure.
    pub const INVALID_PARAMS: i32 = -32602;
    /// Unhandled internal error in host or sidecar.
    pub const INTERNAL_ERROR: i32 = -32603;
    /// An OS/platform tool failed cleanly during execution.
    pub const TOOL_EXECUTION_ERROR: i32 = -32001;
    /// A sensitive tool was blocked pending explicit user confirmation.
    pub const CONFIRMATION_REQUIRED: i32 = -32002;
    /// The requested feature is unsupported on the current OS or compositor.
    pub const UNSUPPORTED_PLATFORM: i32 = -32003;
    /// Required STT/TTS/LLM model is missing, not downloaded, or offline.
    pub const MODEL_NOT_READY: i32 = -32004;

    /// Returns a human-readable canonical name for a known error code.
    pub fn name(code: i32) -> Option<&'static str> {
        match code {
            PARSE_ERROR => Some("PARSE_ERROR"),
            INVALID_REQUEST => Some("INVALID_REQUEST"),
            METHOD_NOT_FOUND => Some("METHOD_NOT_FOUND"),
            INVALID_PARAMS => Some("INVALID_PARAMS"),
            INTERNAL_ERROR => Some("INTERNAL_ERROR"),
            TOOL_EXECUTION_ERROR => Some("TOOL_EXECUTION_ERROR"),
            CONFIRMATION_REQUIRED => Some("CONFIRMATION_REQUIRED"),
            UNSUPPORTED_PLATFORM => Some("UNSUPPORTED_PLATFORM"),
            MODEL_NOT_READY => Some("MODEL_NOT_READY"),
            _ => None,
        }
    }
}

/// Errors produced while encoding, decoding, or validating NDJSON protocol messages.
#[derive(Debug, Error)]
pub enum ProtocolError {
    /// Failed to parse or serialize JSON.
    #[error("JSON parse error: {0}")]
    ParseError(#[from] serde_json::Error),

    /// Input line was empty or whitespace-only.
    #[error("invalid request: empty NDJSON line")]
    EmptyLine,

    /// Message envelope violated JSON-RPC 2.0 / Mana framing rules.
    #[error("invalid request: {0}")]
    InvalidRequest(String),

    /// `jsonrpc` field was missing or not `"2.0"`.
    #[error("invalid jsonrpc version: expected \"2.0\", got {0:?}")]
    InvalidJsonRpcVersion(Option<String>),

    /// `protocol_version` field was missing or not matching [`crate::PROTOCOL_VERSION`].
    #[error("unsupported protocol_version: expected \"1.0\", got {0:?}")]
    InvalidProtocolVersion(Option<String>),

    /// Method parameters or response result failed typed deserialization.
    #[error("invalid params: {0}")]
    InvalidParams(String),

    /// Encoded output violated single-line NDJSON framing.
    #[error("NDJSON framing error: {0}")]
    FramingError(String),
}

impl ProtocolError {
    /// Maps this error to its corresponding JSON-RPC 2.0 error code.
    pub fn error_code(&self) -> i32 {
        match self {
            Self::ParseError(_) => error_codes::PARSE_ERROR,
            Self::EmptyLine
            | Self::InvalidRequest(_)
            | Self::InvalidJsonRpcVersion(_)
            | Self::InvalidProtocolVersion(_) => error_codes::INVALID_REQUEST,
            Self::InvalidParams(_) => error_codes::INVALID_PARAMS,
            Self::FramingError(_) => error_codes::INTERNAL_ERROR,
        }
    }
}
