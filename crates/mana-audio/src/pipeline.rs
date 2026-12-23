//! Pull-driven audio state machine: `Idle -> WaitingForWake -> RecordingUtterance`.

use crate::encoding::encode_pcm16_base64;
use crate::error::AudioError;
use crate::ring_buffer::PcmRingBuffer;
use crate::source::AudioSource;
use crate::vad::VadEngine;
use crate::wake::{WakeDetection, WakeWordEngine};
use crate::{FRAME_SAMPLES, SAMPLE_RATE};
use serde::{Deserialize, Serialize};

/// Current lifecycle state of [`AudioPipeline`].
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
pub enum PipelineState {
    Idle,
    WaitingForWake,
    RecordingUtterance,
}

/// Timing and framing parameters governing [`AudioPipeline`].
#[derive(Debug, Clone)]
pub struct PipelineConfig {
    pub sample_rate: u32,
    pub frame_samples: usize,
    /// Pre-roll audio retained in the ring buffer prior to wake detection.
    pub pre_roll_ms: u64,
    /// Maximum wait for speech onset after wake detection before emitting [`PipelineEvent::UtteranceTimeout`].
    pub start_timeout_ms: u64,
    /// Trailing silence duration after speech onset that finishes an utterance.
    pub silence_end_ms: u64,
    /// Hard maximum duration for a single captured utterance (including pre-roll).
    pub max_utterance_ms: u64,
}

impl Default for PipelineConfig {
    fn default() -> Self {
        Self {
            sample_rate: SAMPLE_RATE,
            frame_samples: FRAME_SAMPLES,
            pre_roll_ms: 640,
            start_timeout_ms: 4_000,
            silence_end_ms: 960,
            max_utterance_ms: 15_000,
        }
    }
}

impl PipelineConfig {
    fn ms_to_samples(&self, ms: u64) -> usize {
        ((ms.saturating_mul(u64::from(self.sample_rate))) / 1000) as usize
    }

    fn samples_to_ms(&self, samples: usize) -> u64 {
        if self.sample_rate == 0 {
            return 0;
        }
        (samples as u64).saturating_mul(1000) / u64::from(self.sample_rate)
    }
}

/// Events emitted by [`AudioPipeline::poll`] and [`AudioPipeline::next_event`].
#[derive(Debug, Clone, PartialEq)]
pub enum PipelineEvent {
    WakeDetected(WakeDetection),
    UtteranceCaptured {
        samples: Vec<i16>,
        pcm_base64: String,
        duration_ms: u64,
    },
    UtteranceTimeout {
        waited_ms: u64,
    },
    EndOfStream,
}

/// State machine coordinating capture, ring-buffer pre-roll, wake word detection, and VAD utterance capture.
pub struct AudioPipeline<S, V, W> {
    source: S,
    vad: V,
    wake: W,
    config: PipelineConfig,
    state: PipelineState,
    pre_roll: PcmRingBuffer,
    utterance_buf: Vec<i16>,
    speech_started: bool,
    wait_samples: usize,
    silence_samples: usize,
    start_timeout_samples: usize,
    silence_end_samples: usize,
    max_utterance_samples: usize,
}

impl<S, V, W> AudioPipeline<S, V, W>
where
    S: AudioSource,
    V: VadEngine,
    W: WakeWordEngine,
{
    /// Constructs a new pipeline starting in [`PipelineState::Idle`].
    pub fn new(source: S, vad: V, wake: W, config: PipelineConfig) -> Self {
        let pre_roll = PcmRingBuffer::from_duration_ms(config.pre_roll_ms, config.sample_rate);
        let start_timeout_samples = config.ms_to_samples(config.start_timeout_ms);
        let silence_end_samples = config.ms_to_samples(config.silence_end_ms);
        let max_utterance_samples = config.ms_to_samples(config.max_utterance_ms);

        Self {
            source,
            vad,
            wake,
            config,
            state: PipelineState::Idle,
            pre_roll,
            utterance_buf: Vec::new(),
            speech_started: false,
            wait_samples: 0,
            silence_samples: 0,
            start_timeout_samples,
            silence_end_samples,
            max_utterance_samples,
        }
    }

    /// Transitions from `Idle` to `WaitingForWake`.
    pub fn start(&mut self) {
        if self.state == PipelineState::Idle {
            self.reset_utterance_state();
            self.state = PipelineState::WaitingForWake;
        }
    }

    /// Stops the pipeline, returning to `Idle` and clearing all buffers and engine state.
    pub fn stop(&mut self) {
        self.state = PipelineState::Idle;
        self.pre_roll.clear();
        self.reset_utterance_state();
        self.vad.reset();
        self.wake.reset();
    }

    /// Triggers manual utterance recording (push-to-talk) preserving the current pre-roll buffer.
    pub fn trigger_manual_listen(&mut self) {
        self.enter_recording_state();
    }

    /// Current state of the pipeline state machine.
    pub fn state(&self) -> PipelineState {
        self.state
    }

    /// Active pipeline configuration.
    pub fn config(&self) -> &PipelineConfig {
        &self.config
    }

    /// Number of samples currently buffered in the pre-roll ring buffer.
    pub fn pre_roll_len(&self) -> usize {
        self.pre_roll.len()
    }

    /// Immutable access to the underlying audio source.
    pub fn source(&self) -> &S {
        &self.source
    }

    /// Mutable access to the underlying audio source.
    pub fn source_mut(&mut self) -> &mut S {
        &mut self.source
    }

    /// Immutable access to the VAD engine.
    pub fn vad(&self) -> &V {
        &self.vad
    }

    /// Mutable access to the VAD engine.
    pub fn vad_mut(&mut self) -> &mut V {
        &mut self.vad
    }

    /// Immutable access to the wake word engine.
    pub fn wake(&self) -> &W {
        &self.wake
    }

    /// Mutable access to the wake word engine.
    pub fn wake_mut(&mut self) -> &mut W {
        &mut self.wake
    }

    /// Processes a single frame from the audio source and returns an event if a transition fired.
    pub fn poll(&mut self) -> Result<Option<PipelineEvent>, AudioError> {
        if self.state == PipelineState::Idle {
            return Ok(None);
        }

        let Some(frame) = self.source.next_frame()? else {
            return Ok(Some(self.handle_eof()));
        };

        match self.state {
            PipelineState::Idle => Ok(None),
            PipelineState::WaitingForWake => self.process_waiting_frame(&frame),
            PipelineState::RecordingUtterance => Ok(self.process_recording_frame(&frame)),
        }
    }

    /// Repeatedly calls [`Self::poll`] until an event is emitted (or `EndOfStream` when stopped/EOF).
    pub fn next_event(&mut self) -> Result<PipelineEvent, AudioError> {
        if self.state == PipelineState::Idle {
            return Ok(PipelineEvent::EndOfStream);
        }
        loop {
            if let Some(event) = self.poll()? {
                return Ok(event);
            }
        }
    }

    fn process_waiting_frame(&mut self, frame: &[i16]) -> Result<Option<PipelineEvent>, AudioError> {
        self.pre_roll.push_slice(frame);
        if let Some(detection) = self.wake.detect(frame)? {
            tracing::debug!(
                wake_word = %detection.wake_word,
                confidence = detection.confidence,
                pre_roll_samples = self.pre_roll.len(),
                "wake word detected"
            );
            self.enter_recording_state();
            return Ok(Some(PipelineEvent::WakeDetected(detection)));
        }
        Ok(None)
    }

    fn process_recording_frame(&mut self, frame: &[i16]) -> Option<PipelineEvent> {
        let is_speech = self.vad.is_speech(frame);
        self.utterance_buf.extend_from_slice(frame);

        if is_speech {
            self.speech_started = true;
            self.silence_samples = 0;
        } else if self.speech_started {
            self.silence_samples = self.silence_samples.saturating_add(frame.len());
        } else {
            self.wait_samples = self.wait_samples.saturating_add(frame.len());
        }

        // Check max utterance duration first so memory stays bounded.
        if self.max_utterance_samples > 0 && self.utterance_buf.len() >= self.max_utterance_samples {
            if self.speech_started {
                self.utterance_buf.truncate(self.max_utterance_samples);
                return Some(self.finish_utterance());
            } else {
                let waited_ms = self.config.samples_to_ms(self.wait_samples);
                self.return_to_waiting();
                return Some(PipelineEvent::UtteranceTimeout { waited_ms });
            }
        }

        if !self.speech_started {
            if self.start_timeout_samples > 0 && self.wait_samples >= self.start_timeout_samples {
                let waited_ms = self.config.samples_to_ms(self.wait_samples);
                self.return_to_waiting();
                return Some(PipelineEvent::UtteranceTimeout { waited_ms });
            }
            return None;
        }

        if self.silence_end_samples > 0 && self.silence_samples >= self.silence_end_samples {
            return Some(self.finish_utterance());
        }

        None
    }

    fn handle_eof(&mut self) -> PipelineEvent {
        if self.state == PipelineState::RecordingUtterance
            && self.speech_started
            && !self.utterance_buf.is_empty()
        {
            return self.finish_utterance();
        }
        self.state = PipelineState::Idle;
        self.reset_utterance_state();
        PipelineEvent::EndOfStream
    }

    fn enter_recording_state(&mut self) {
        self.utterance_buf.clear();
        self.utterance_buf = self.pre_roll.drain_ordered();
        self.vad.reset();
        self.speech_started = false;
        self.wait_samples = 0;
        self.silence_samples = 0;
        self.state = PipelineState::RecordingUtterance;
    }

    fn finish_utterance(&mut self) -> PipelineEvent {
        let mut samples = std::mem::take(&mut self.utterance_buf);
        if self.max_utterance_samples > 0 && samples.len() > self.max_utterance_samples {
            samples.truncate(self.max_utterance_samples);
        }
        let duration_ms = self.config.samples_to_ms(samples.len());
        let pcm_base64 = encode_pcm16_base64(&samples);
        self.return_to_waiting();
        PipelineEvent::UtteranceCaptured {
            samples,
            pcm_base64,
            duration_ms,
        }
    }

    fn return_to_waiting(&mut self) {
        self.reset_utterance_state();
        self.vad.reset();
        self.wake.reset();
        self.state = PipelineState::WaitingForWake;
    }

    fn reset_utterance_state(&mut self) {
        self.utterance_buf.clear();
        self.speech_started = false;
        self.wait_samples = 0;
        self.silence_samples = 0;
    }
}
