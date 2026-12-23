//! Typed error definitions for `mana-audio`.

use thiserror::Error;

/// Errors produced by audio capture, decoding, wake word detection, or pipeline execution.
#[derive(Debug, Error)]
pub enum AudioError {
    #[error("audio input device not found: {0}")]
    DeviceNotFound(String),

    #[error("audio capture error: {0}")]
    Capture(String),

    #[error("wake word engine error: {0}")]
    WakeModel(String),

    #[error("wake word model not loaded: {0}")]
    ModelNotLoaded(String),

    #[error("invalid audio configuration: {0}")]
    Config(String),

    #[error("invalid encoded audio data: {0}")]
    Encoding(String),

    #[error("audio frame channel closed")]
    ChannelClosed,

    #[error("unsupported audio operation: {0}")]
    Unsupported(String),

    #[error("audio I/O error: {0}")]
    Io(#[from] std::io::Error),
}
