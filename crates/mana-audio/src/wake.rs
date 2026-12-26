//! Wake word detection trait, optional ONNX Runtime engine, safe fallback, and mock engine.

use crate::error::AudioError;
use crate::vad::compute_rms;
use crate::SAMPLE_RATE;
use serde::{Deserialize, Serialize};
use std::collections::HashSet;
use std::path::{Path, PathBuf};

/// Wake word trigger metadata emitted by a [`WakeWordEngine`].
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct WakeDetection {
    pub wake_word: String,
    pub confidence: f32,
}

/// Trait implemented by wake word detectors processing mono PCM `i16` frames.
pub trait WakeWordEngine: Send {
    /// Inspects the next PCM frame and returns `Ok(Some(detection))` when triggered.
    fn detect(&mut self, frame: &[i16]) -> Result<Option<WakeDetection>, AudioError>;

    /// Clears sliding audio windows, cooldown counters, and internal state.
    fn reset(&mut self);
}

impl WakeWordEngine for Box<dyn WakeWordEngine> {
    fn detect(&mut self, frame: &[i16]) -> Result<Option<WakeDetection>, AudioError> {
        (**self).detect(frame)
    }

    fn reset(&mut self) {
        (**self).reset()
    }
}

/// Configuration for [`OnnxWakeEngine`] and [`FallbackWakeEngine`].
#[derive(Debug, Clone)]
pub struct OnnxWakeConfig {
    pub model_path: PathBuf,
    pub wake_word: String,
    pub threshold: f32,
    pub window_samples: usize,
    pub cooldown_frames: usize,
}

impl OnnxWakeConfig {
    /// Creates a config targeting `model_path` with standard Mana defaults (`hey_mana`).
    pub fn new(model_path: impl Into<PathBuf>) -> Self {
        Self {
            model_path: model_path.into(),
            wake_word: "hey_mana".to_string(),
            threshold: 0.5,
            window_samples: SAMPLE_RATE as usize,
            cooldown_frames: 15,
        }
    }
}

/// Optional real ONNX Runtime wake word detector (`--features onnx-wake`).
#[cfg(feature = "onnx-wake")]
pub struct OnnxWakeEngine {
    session: ort::session::Session,
    config: OnnxWakeConfig,
    window: std::collections::VecDeque<f32>,
    cooldown_remaining: usize,
}

#[cfg(feature = "onnx-wake")]
impl OnnxWakeEngine {
    /// Validates `config.model_path` and loads the ONNX session via `ort`.
    pub fn load(config: OnnxWakeConfig) -> Result<Self, AudioError> {
        if !config.model_path.exists() {
            return Err(AudioError::WakeModel(format!(
                "ONNX wake model not found at {}",
                config.model_path.display()
            )));
        }
        if config.window_samples == 0 {
            return Err(AudioError::Config(
                "window_samples must be non-zero".to_string(),
            ));
        }

        let session = ort::session::Session::builder()
            .map_err(|err| AudioError::WakeModel(format!("failed to create ort builder: {err}")))?
            .commit_from_file(&config.model_path)
            .map_err(|err| {
                AudioError::WakeModel(format!(
                    "failed to load ONNX wake model {}: {err}",
                    config.model_path.display()
                ))
            })?;

        let window = std::collections::VecDeque::from(vec![0.0f32; config.window_samples]);
        Ok(Self {
            session,
            config,
            window,
            cooldown_remaining: 0,
        })
    }

    /// Returns the active engine configuration.
    pub fn config(&self) -> &OnnxWakeConfig {
        &self.config
    }
}

#[cfg(feature = "onnx-wake")]
impl WakeWordEngine for OnnxWakeEngine {
    fn detect(&mut self, frame: &[i16]) -> Result<Option<WakeDetection>, AudioError> {
        if frame.is_empty() {
            return Ok(None);
        }

        for &sample in frame {
            if self.window.len() == self.config.window_samples {
                self.window.pop_front();
            }
            self.window.push_back(f32::from(sample) / 32_768.0);
        }

        if self.cooldown_remaining > 0 {
            self.cooldown_remaining -= 1;
            return Ok(None);
        }

        let input_data: Vec<f32> = self.window.iter().copied().collect();
        let tensor = ort::value::Tensor::from_array(([1usize, self.config.window_samples], input_data))
            .map_err(|err| AudioError::WakeModel(format!("failed to build input tensor: {err}")))?;

        let inputs = ort::inputs![tensor]
            .map_err(|err| AudioError::WakeModel(format!("failed to build ONNX inputs: {err}")))?;
        let outputs = self
            .session
            .run(inputs)
            .map_err(|err| AudioError::WakeModel(format!("ONNX inference failed: {err}")))?;

        let (_, scores) = outputs[0]
            .try_extract_tensor::<f32>()
            .map_err(|err| AudioError::WakeModel(format!("failed to read output tensor: {err}")))?;

        let confidence = scores.iter().copied().fold(0.0f32, f32::max);
        if confidence >= self.config.threshold {
            self.cooldown_remaining = self.config.cooldown_frames;
            return Ok(Some(WakeDetection {
                wake_word: self.config.wake_word.clone(),
                confidence,
            }));
        }

        Ok(None)
    }

    fn reset(&mut self) {
        self.window.clear();
        self.window.resize(self.config.window_samples, 0.0);
        self.cooldown_remaining = 0;
    }
}

/// Safe non-ONNX fallback engine that checks the configured model path and never panics.
#[derive(Debug, Clone)]
pub struct FallbackWakeEngine {
    model_path: Option<PathBuf>,
    wake_word: String,
    model_file_exists: bool,
    status_message: String,
    logged_notice: bool,
}

impl FallbackWakeEngine {
    /// Creates a fallback engine inspecting whether `model_path` exists on disk.
    pub fn new(model_path: Option<PathBuf>, wake_word: impl Into<String>) -> Self {
        let wake_word = wake_word.into();
        let (model_file_exists, status_message) = match &model_path {
            Some(path) if path.exists() => (
                true,
                format!(
                    "wake model found at {} but `onnx-wake` feature is not enabled; passive fallback active",
                    path.display()
                ),
            ),
            Some(path) => (
                false,
                format!(
                    "wake model not found at {}; passive fallback active",
                    path.display()
                ),
            ),
            None => (
                false,
                "no wake model path configured; passive fallback active".to_string(),
            ),
        };

        Self {
            model_path,
            wake_word,
            model_file_exists,
            status_message,
            logged_notice: false,
        }
    }

    /// Configured wake word identifier.
    pub fn wake_word(&self) -> &str {
        &self.wake_word
    }

    /// Configured model file path, if any.
    pub fn model_path(&self) -> Option<&Path> {
        self.model_path.as_deref()
    }

    /// Returns `true` if a model file exists at the configured path (even though ONNX is disabled).
    pub fn model_available(&self) -> bool {
        self.model_file_exists
    }

    /// Returns `false` because this fallback does not run an active ONNX runtime session.
    pub fn is_onnx_loaded(&self) -> bool {
        false
    }

    /// Human-readable status explaining why ONNX wake detection is inactive.
    pub fn status_message(&self) -> &str {
        &self.status_message
    }
}

impl Default for FallbackWakeEngine {
    fn default() -> Self {
        Self::new(None, "hey_mana")
    }
}

impl WakeWordEngine for FallbackWakeEngine {
    fn detect(&mut self, _frame: &[i16]) -> Result<Option<WakeDetection>, AudioError> {
        if !self.logged_notice {
            tracing::debug!(
                wake_word = %self.wake_word,
                model_exists = self.model_file_exists,
                "{}",
                self.status_message
            );
            self.logged_notice = true;
        }
        Ok(None)
    }

    fn reset(&mut self) {
        // Stateless fallback — intentionally no-op.
    }
}

/// Deterministic mock wake word engine for tests and automated pipeline verification.
#[derive(Debug, Clone)]
pub struct MockWakeEngine {
    wake_word: String,
    confidence: f32,
    trigger_frames: HashSet<usize>,
    energy_threshold: Option<f32>,
    cooldown_frames: usize,
    cooldown_remaining: usize,
    frames_seen: usize,
    armed_once: bool,
}

impl MockWakeEngine {
    /// Creates a mock wake engine triggering at exact zero-based frame indices.
    pub fn on_frame_indices<I>(wake_word: impl Into<String>, confidence: f32, indices: I) -> Self
    where
        I: IntoIterator<Item = usize>,
    {
        Self {
            wake_word: wake_word.into(),
            confidence,
            trigger_frames: indices.into_iter().collect(),
            energy_threshold: None,
            cooldown_frames: 0,
            cooldown_remaining: 0,
            frames_seen: 0,
            armed_once: false,
        }
    }

    /// Creates a mock wake engine triggering whenever a frame's normalized RMS meets `rms_threshold`.
    pub fn on_energy_threshold(
        wake_word: impl Into<String>,
        confidence: f32,
        rms_threshold: f32,
        cooldown_frames: usize,
    ) -> Self {
        Self {
            wake_word: wake_word.into(),
            confidence,
            trigger_frames: HashSet::new(),
            energy_threshold: Some(rms_threshold),
            cooldown_frames,
            cooldown_remaining: 0,
            frames_seen: 0,
            armed_once: false,
        }
    }

    /// Arms a one-shot wake trigger for the very next frame processed.
    pub fn trigger_next(&mut self) {
        self.armed_once = true;
    }

    /// Number of frames evaluated since creation or last [`WakeWordEngine::reset`].
    pub fn frames_seen(&self) -> usize {
        self.frames_seen
    }
}

impl WakeWordEngine for MockWakeEngine {
    fn detect(&mut self, frame: &[i16]) -> Result<Option<WakeDetection>, AudioError> {
        let idx = self.frames_seen;
        self.frames_seen += 1;

        if self.cooldown_remaining > 0 {
            self.cooldown_remaining -= 1;
            if !self.armed_once {
                return Ok(None);
            }
        }

        let by_arm = self.armed_once;
        self.armed_once = false;

        let by_index = self.trigger_frames.contains(&idx);
        let by_energy = self
            .energy_threshold
            .map(|thr| compute_rms(frame) >= thr)
            .unwrap_or(false);

        if by_arm || by_index || by_energy {
            self.cooldown_remaining = self.cooldown_frames;
            Ok(Some(WakeDetection {
                wake_word: self.wake_word.clone(),
                confidence: self.confidence,
            }))
        } else {
            Ok(None)
        }
    }

    fn reset(&mut self) {
        self.frames_seen = 0;
        self.cooldown_remaining = 0;
        self.armed_once = false;
    }
}
