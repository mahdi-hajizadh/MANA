//! Pull-driven audio state machine: `Idle -> WaitingForWake -> RecordingUtterance`,
//! with optional VAD-based barge-in detection while Mana is speaking or acting.

use crate::encoding::encode_pcm16_base64;
use crate::error::AudioError;
use crate::ring_buffer::PcmRingBuffer;
use crate::source::AudioSource;
use crate::vad::{compute_rms, VadEngine};
use crate::wake::{WakeDetection, WakeWordEngine};
use crate::{FRAME_SAMPLES, SAMPLE_RATE};
use serde::{Deserialize, Serialize};

/// Host-reported assistant activity used to govern barge-in monitoring.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default, Serialize, Deserialize)]
pub enum AssistantActivity {
    #[default]
    Idle,
    Listening,
    Speaking,
    Acting,
}

/// Configuration governing VAD-based barge-in detection during `Speaking` and `Acting` states.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct BargeInConfig {
    /// Whether barge-in detection is enabled while the assistant is speaking or acting.
    pub enabled: bool,
    /// Multiplier applied to the VAD's base RMS energy threshold to suppress speaker echo.
    pub energy_multiplier: f32,
    /// Fallback normalized RMS threshold used when [`VadEngine::energy_threshold`] returns `None`.
    pub fallback_rms_threshold: f32,
    /// Minimum VAD speech probability (`[0.0, 1.0]`) required for a frame to count toward barge-in.
    pub min_speech_prob: f32,
    /// Consecutive speech frames above the stricter threshold required to trigger barge-in.
    pub min_speech_frames: usize,
    /// Grace period (in milliseconds) after entering `Speaking` or `Acting` where barge-in is suppressed.
    pub grace_ms: u64,
    /// Cooldown period (in milliseconds) after a barge-in trigger where re-triggering is suppressed.
    pub cooldown_ms: u64,
    /// If `true`, emitting [`PipelineEvent::BargeInDetected`] immediately enters
    /// [`PipelineState::RecordingUtterance`] with pre-roll preserved (including the interrupting
    /// frames) so the host can capture the user's interrupting utterance cleanly.
    pub auto_capture_utterance: bool,
}

impl Default for BargeInConfig {
    fn default() -> Self {
        Self {
            enabled: true,
            energy_multiplier: 2.5,
            fallback_rms_threshold: 0.05,
            min_speech_prob: 0.5,
            min_speech_frames: 3,
            grace_ms: 320,
            cooldown_ms: 1_000,
            auto_capture_utterance: true,
        }
    }
}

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
    /// Barge-in detection parameters active during [`AssistantActivity::Speaking`] and [`AssistantActivity::Acting`].
    pub barge_in: BargeInConfig,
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
            barge_in: BargeInConfig::default(),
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
    /// Emitted when sustained user speech exceeds the stricter barge-in threshold while Mana is
    /// speaking or acting.
    BargeInDetected {
        peak_rms: f32,
        speech_frames: usize,
    },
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

/// State machine coordinating capture, ring-buffer pre-roll, wake word detection, VAD utterance
/// capture, and barge-in interruption detection.
pub struct AudioPipeline<S, V, W> {
    source: S,
    vad: V,
    wake: W,
    config: PipelineConfig,
    state: PipelineState,
    assistant_activity: AssistantActivity,
    pre_roll: PcmRingBuffer,
    utterance_buf: Vec<i16>,
    speech_started: bool,
    wait_samples: usize,
    silence_samples: usize,
    start_timeout_samples: usize,
    silence_end_samples: usize,
    max_utterance_samples: usize,
    barge_in_grace_samples: usize,
    barge_in_cooldown_samples: usize,
    activity_elapsed_samples: usize,
    barge_in_cooldown_remaining: usize,
    barge_in_speech_frames: usize,
    barge_in_peak_rms: f32,
    last_rms: f32,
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
        let barge_in_grace_samples = config.ms_to_samples(config.barge_in.grace_ms);
        let barge_in_cooldown_samples = config.ms_to_samples(config.barge_in.cooldown_ms);

        Self {
            source,
            vad,
            wake,
            config,
            state: PipelineState::Idle,
            assistant_activity: AssistantActivity::Idle,
            pre_roll,
            utterance_buf: Vec::new(),
            speech_started: false,
            wait_samples: 0,
            silence_samples: 0,
            start_timeout_samples,
            silence_end_samples,
            max_utterance_samples,
            barge_in_grace_samples,
            barge_in_cooldown_samples,
            activity_elapsed_samples: 0,
            barge_in_cooldown_remaining: 0,
            barge_in_speech_frames: 0,
            barge_in_peak_rms: 0.0,
            last_rms: 0.0,
        }
    }

    /// Transitions from `Idle` to `WaitingForWake`.
    pub fn start(&mut self) {
        if self.state == PipelineState::Idle {
            self.reset_utterance_state();
            self.reset_barge_in_counters();
            self.state = PipelineState::WaitingForWake;
        }
    }

    /// Stops the pipeline, returning to `Idle` and clearing all buffers and engine state.
    pub fn stop(&mut self) {
        self.state = PipelineState::Idle;
        self.assistant_activity = AssistantActivity::Idle;
        self.pre_roll.clear();
        self.reset_utterance_state();
        self.reset_barge_in_counters();
        self.activity_elapsed_samples = 0;
        self.barge_in_cooldown_remaining = 0;
        self.last_rms = 0.0;
        self.vad.reset();
        self.wake.reset();
    }

    /// Hot-reloads the barge-in configuration on the live pipeline.
    ///
    /// Recomputes grace and cooldown durations in samples using the pipeline's sample rate.
    /// If barge-in is disabled by the new configuration, pending consecutive-speech counters
    /// are cleared immediately.
    pub fn set_barge_in_config(&mut self, config: BargeInConfig) {
        self.barge_in_grace_samples = self.config.ms_to_samples(config.grace_ms);
        self.barge_in_cooldown_samples = self.config.ms_to_samples(config.cooldown_ms);
        self.barge_in_cooldown_remaining = self
            .barge_in_cooldown_remaining
            .min(self.barge_in_cooldown_samples);
        if !config.enabled {
            self.reset_barge_in_counters();
        }
        self.config.barge_in = config;
    }

    /// Normalized RMS energy (`[0.0, 1.0]`) of the most recently processed audio frame.
    pub fn last_rms(&self) -> f32 {
        self.last_rms
    }

    /// Updates the host-reported assistant activity governing barge-in monitoring.
    ///
    /// Transitioning into `Speaking` or `Acting` from another activity resets the grace timer
    /// and consecutive speech counter. Re-setting the same activity is a no-op so repeated calls
    /// (e.g. per TTS chunk) do not extend the grace period indefinitely.
    pub fn set_assistant_activity(&mut self, activity: AssistantActivity) {
        if self.assistant_activity == activity {
            return;
        }
        self.assistant_activity = activity;
        self.reset_barge_in_counters();
        if matches!(
            activity,
            AssistantActivity::Speaking | AssistantActivity::Acting
        ) {
            self.activity_elapsed_samples = 0;
        }
    }

    /// Convenience helper for notifying the pipeline when TTS playback starts or stops.
    ///
    /// Passing `true` sets [`AssistantActivity::Speaking`]. Passing `false` returns to
    /// [`AssistantActivity::Idle`] only if currently `Speaking` (preserving `Acting`/`Listening`).
    pub fn set_assistant_speaking(&mut self, speaking: bool) {
        if speaking {
            self.set_assistant_activity(AssistantActivity::Speaking);
        } else if self.assistant_activity == AssistantActivity::Speaking {
            self.set_assistant_activity(AssistantActivity::Idle);
        }
    }

    /// Current host-reported assistant activity.
    pub fn assistant_activity(&self) -> AssistantActivity {
        self.assistant_activity
    }

    /// Returns `true` when barge-in detection is actively monitoring incoming audio frames.
    pub fn is_barge_in_monitoring(&self) -> bool {
        self.config.barge_in.enabled
            && self.state == PipelineState::WaitingForWake
            && matches!(
                self.assistant_activity,
                AssistantActivity::Speaking | AssistantActivity::Acting
            )
    }

    /// Triggers manual utterance recording (push-to-talk) preserving the current pre-roll buffer.
    pub fn trigger_manual_listen(&mut self) {
        self.assistant_activity = AssistantActivity::Listening;
        self.reset_barge_in_counters();
        self.enter_recording_state();
    }

    /// Manually kicks the pipeline into [`PipelineState::RecordingUtterance`] (push-to-talk /
    /// wake test) and returns a synthetic [`PipelineEvent::WakeDetected`] event.
    ///
    /// Returns `None` if the pipeline is currently [`PipelineState::Idle`] or already
    /// [`PipelineState::RecordingUtterance`].
    pub fn trigger_manual_wake(&mut self) -> Option<PipelineEvent> {
        if self.state != PipelineState::WaitingForWake {
            return None;
        }
        self.trigger_manual_listen();
        Some(PipelineEvent::WakeDetected(WakeDetection {
            wake_word: "manual".to_string(),
            confidence: 1.0,
        }))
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
        self.poll_with(|_| {})
    }

    /// Processes a single frame from the audio source, invoking `before_process` immediately
    /// after the frame arrives and before state-machine evaluation.
    ///
    /// This lets background runtimes apply concurrent host updates (activity changes, hot-reloaded
    /// barge-in config, manual wake, or stop requests) to the arriving frame with zero lag.
    pub fn poll_with<F>(&mut self, before_process: F) -> Result<Option<PipelineEvent>, AudioError>
    where
        F: FnOnce(&mut Self),
    {
        if self.state == PipelineState::Idle {
            return Ok(None);
        }

        let Some(frame) = self.source.next_frame()? else {
            return Ok(Some(self.handle_eof()));
        };

        before_process(self);

        if self.state == PipelineState::Idle {
            return Ok(None);
        }

        let rms = compute_rms(&frame);
        self.last_rms = rms;

        let in_cooldown = self.barge_in_cooldown_remaining > 0;
        self.barge_in_cooldown_remaining =
            self.barge_in_cooldown_remaining.saturating_sub(frame.len());

        match self.state {
            PipelineState::Idle => Ok(None),
            PipelineState::WaitingForWake => self.process_waiting_frame(&frame, rms, in_cooldown),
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

    fn process_waiting_frame(
        &mut self,
        frame: &[i16],
        rms: f32,
        in_cooldown: bool,
    ) -> Result<Option<PipelineEvent>, AudioError> {
        self.pre_roll.push_slice(frame);

        if self.is_barge_in_monitoring() {
            return Ok(self.process_barge_in_frame(frame, rms, in_cooldown));
        }

        if let Some(detection) = self.wake.detect(frame)? {
            tracing::debug!(
                wake_word = %detection.wake_word,
                confidence = detection.confidence,
                pre_roll_samples = self.pre_roll.len(),
                "wake word detected"
            );
            self.assistant_activity = AssistantActivity::Listening;
            self.activity_elapsed_samples = 0;
            self.enter_recording_state();
            return Ok(Some(PipelineEvent::WakeDetected(detection)));
        }
        Ok(None)
    }

    fn process_barge_in_frame(
        &mut self,
        frame: &[i16],
        rms: f32,
        in_cooldown: bool,
    ) -> Option<PipelineEvent> {
        let in_grace = self.activity_elapsed_samples < self.barge_in_grace_samples;
        self.activity_elapsed_samples = self.activity_elapsed_samples.saturating_add(frame.len());

        if in_grace || in_cooldown || frame.is_empty() {
            self.reset_barge_in_counters();
            return None;
        }

        let base_threshold = self
            .vad
            .energy_threshold()
            .unwrap_or(self.config.barge_in.fallback_rms_threshold);
        let barge_in_threshold = base_threshold * self.config.barge_in.energy_multiplier.max(1.0);
        let prob = self.vad.speech_probability(frame);

        let is_barge_in_speech =
            rms >= barge_in_threshold && prob >= self.config.barge_in.min_speech_prob;

        if is_barge_in_speech {
            self.barge_in_speech_frames = self.barge_in_speech_frames.saturating_add(1);
            self.barge_in_peak_rms = self.barge_in_peak_rms.max(rms);

            let needed = self.config.barge_in.min_speech_frames.max(1);
            if self.barge_in_speech_frames >= needed {
                let peak_rms = self.barge_in_peak_rms;
                let speech_frames = self.barge_in_speech_frames;
                self.reset_barge_in_counters();
                self.barge_in_cooldown_remaining = self.barge_in_cooldown_samples;

                tracing::debug!(
                    peak_rms,
                    speech_frames,
                    activity = ?self.assistant_activity,
                    "barge-in detected"
                );

                if self.config.barge_in.auto_capture_utterance {
                    self.assistant_activity = AssistantActivity::Listening;
                    self.activity_elapsed_samples = 0;
                    self.enter_recording_state();
                    // The interrupting speech is already at the tail of the drained pre-roll.
                    self.speech_started = true;
                } else {
                    self.assistant_activity = AssistantActivity::Idle;
                    self.activity_elapsed_samples = 0;
                }

                return Some(PipelineEvent::BargeInDetected {
                    peak_rms,
                    speech_frames,
                });
            }
        } else {
            self.reset_barge_in_counters();
        }

        None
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
        self.reset_barge_in_counters();
        if self.assistant_activity == AssistantActivity::Listening {
            self.assistant_activity = AssistantActivity::Idle;
        }
        self.vad.reset();
        self.wake.reset();
        self.state = PipelineState::WaitingForWake;
    }

    fn reset_barge_in_counters(&mut self) {
        self.barge_in_speech_frames = 0;
        self.barge_in_peak_rms = 0.0;
    }

    fn reset_utterance_state(&mut self) {
        self.utterance_buf.clear();
        self.speech_started = false;
        self.wait_samples = 0;
        self.silence_samples = 0;
    }
}
