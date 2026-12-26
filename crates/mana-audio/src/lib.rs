//! Low-CPU audio capture, ring buffer, VAD, wake-word detection, and utterance pipeline.

pub mod encoding;
pub mod error;
pub mod kill_switch;
pub mod pipeline;
pub mod ring_buffer;
pub mod runtime;
pub mod source;
pub mod vad;
pub mod wake;

pub use encoding::{
    decode_base64, encode_base64, encode_pcm16_base64, le_bytes_to_pcm16, pcm16_to_le_bytes,
};
pub use error::AudioError;
pub use kill_switch::{KillSwitchConfig, KillSwitchDetector};
pub use pipeline::{
    AssistantActivity, AudioPipeline, BargeInConfig, PipelineConfig, PipelineEvent, PipelineState,
};
pub use ring_buffer::PcmRingBuffer;
pub use runtime::{AudioRuntimeController, AudioRuntimeStatus};
pub use source::{
    list_input_devices, noise_frame, open_default_capture_source, silence_frame, sine_wave_frame,
    speech_like_frame, AudioDeviceInfo, AudioSource, CaptureBackend, MockAudioSource,
    SubprocessAudioSource,
};
#[cfg(feature = "cpal-capture")]
pub use source::CpalAudioSource;
pub use vad::{compute_rms, compute_zcr, EnergyVad, EnergyVadConfig, VadEngine};
pub use wake::{FallbackWakeEngine, MockWakeEngine, OnnxWakeConfig, WakeDetection, WakeWordEngine};
#[cfg(feature = "onnx-wake")]
pub use wake::OnnxWakeEngine;

/// Canonical PCM sample rate (16 kHz) expected by VAD, wake word, and STT.
pub const SAMPLE_RATE: u32 = 16_000;

/// Canonical frame size: 80 ms at 16 kHz.
pub const FRAME_SAMPLES: usize = 1280;

/// Mono channel count.
pub const CHANNELS: u16 = 1;
