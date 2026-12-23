//! Newline-delimited JSON (NDJSON) framing helpers.

use serde::Serialize;
use serde_json::Value;

use crate::envelope::RpcMessage;
use crate::error::ProtocolError;

/// Serializes `value` as a single-line JSON string terminated with `\n`.
///
/// Guarantees that the serialized JSON body contains no unescaped `\n` or `\r`
/// characters, preserving strict NDJSON line boundaries.
pub fn encode_line<T: Serialize>(value: &T) -> Result<String, ProtocolError> {
    let mut encoded = serde_json::to_string(value)?;
    if encoded.contains('\n') || encoded.contains('\r') {
        return Err(ProtocolError::FramingError(
            "serialized JSON unexpectedly contained a raw newline".to_owned(),
        ));
    }
    encoded.push('\n');
    Ok(encoded)
}

/// Decodes and strictly validates a single NDJSON line into an [`RpcMessage`].
///
/// Accepts lines with or without a trailing `\n` or `\r\n`, and rejects empty
/// lines, embedded newlines, invalid JSON, and version/envelope violations.
pub fn decode_line(line: &str) -> Result<RpcMessage, ProtocolError> {
    let trimmed = line.strip_suffix('\n').unwrap_or(line);
    let trimmed = trimmed.strip_suffix('\r').unwrap_or(trimmed);

    if trimmed.contains('\n') || trimmed.contains('\r') {
        return Err(ProtocolError::InvalidRequest(
            "NDJSON line must not contain embedded newlines".to_owned(),
        ));
    }

    if trimmed.trim().is_empty() {
        return Err(ProtocolError::EmptyLine);
    }

    let value: Value = serde_json::from_str(trimmed)?;
    RpcMessage::from_value_strict(value)
}
