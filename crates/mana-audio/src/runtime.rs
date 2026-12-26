//! Thread-safe background audio capture runtime wrapping [`AudioPipeline`].

use crate::error::AudioError;
use crate::pipeline::{AssistantActivity, AudioPipeline, BargeInConfig, PipelineConfig, PipelineEvent};
use crate::source::{open_default_capture_source, AudioSource};
use crate::vad::{EnergyVad, VadEngine};
use crate::wake::{FallbackWakeEngine, WakeWordEngine};
use serde::{Deserialize, Serialize};
use std::sync::atomic::{AtomicBool, AtomicU32, AtomicU8, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};
use std::thread::JoinHandle;

/// Serializable snapshot of [`AudioRuntimeController`] state for host IPC and UI display.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct AudioRuntimeStatus {
    /// Whether the background capture worker thread is currently active.
    pub running: bool,
    /// Whether the wake-word / utterance capture loop is actively processing frames.
    pub listening: bool,
    /// Human-readable backend name (e.g. `"pipewire (pw-record)"`, `"cpal"`, `"mock"`, `"unavailable"`).
    pub backend: String,
    /// Active or requested microphone device name, if known.
    pub device_name: Option<String>,
    /// Current assistant activity governing VAD barge-in monitoring.
    pub activity: AssistantActivity,
    /// Whether real-time VAD barge-in detection is currently enabled.
    pub barge_in_enabled: bool,
    /// Normalized RMS energy (`[0.0, 1.0]`) of the most recent audio frame.
    pub last_rms: f32,
    /// Last capture/startup error message, if any.
    pub last_error: Option<String>,
}

impl Default for AudioRuntimeStatus {
    fn default() -> Self {
        Self {
            running: false,
            listening: false,
            backend: "unavailable".to_string(),
            device_name: None,
            activity: AssistantActivity::Idle,
            barge_in_enabled: true,
            last_rms: 0.0,
            last_error: None,
        }
    }
}

struct WorkerHandle {
    stop_flag: Arc<AtomicBool>,
    source_stop: Option<Arc<dyn Fn() + Send + Sync>>,
    join: JoinHandle<()>,
}

struct SharedRuntimeState {
    status: Mutex<AudioRuntimeStatus>,
    running: AtomicBool,
    listening: AtomicBool,
    activity: AtomicU8,
    activity_dirty: AtomicBool,
    barge_in_enabled: AtomicBool,
    barge_in_dirty: AtomicBool,
    pending_barge_in: Mutex<Option<BargeInConfig>>,
    manual_wake_pending: AtomicBool,
    last_rms_bits: AtomicU32,
}

impl SharedRuntimeState {
    fn new(config: &PipelineConfig) -> Self {
        Self {
            status: Mutex::new(AudioRuntimeStatus {
                barge_in_enabled: config.barge_in.enabled,
                ..Default::default()
            }),
            running: AtomicBool::new(false),
            listening: AtomicBool::new(false),
            activity: AtomicU8::new(encode_activity(AssistantActivity::Idle)),
            activity_dirty: AtomicBool::new(false),
            barge_in_enabled: AtomicBool::new(config.barge_in.enabled),
            barge_in_dirty: AtomicBool::new(false),
            pending_barge_in: Mutex::new(None),
            manual_wake_pending: AtomicBool::new(false),
            last_rms_bits: AtomicU32::new(0.0f32.to_bits()),
        }
    }

    fn lock_status(&self) -> MutexGuard<'_, AudioRuntimeStatus> {
        self.status.lock().unwrap_or_else(|e| e.into_inner())
    }

    fn lock_pending_barge_in(&self) -> MutexGuard<'_, Option<BargeInConfig>> {
        self.pending_barge_in
            .lock()
            .unwrap_or_else(|e| e.into_inner())
    }

    fn mark_stopped(&self, error: Option<String>) {
        self.running.store(false, Ordering::Release);
        self.listening.store(false, Ordering::Release);
        self.activity
            .store(encode_activity(AssistantActivity::Idle), Ordering::Release);
        self.activity_dirty.store(false, Ordering::Release);
        self.manual_wake_pending.store(false, Ordering::Release);
        let mut status = self.lock_status();
        status.running = false;
        status.listening = false;
        status.activity = AssistantActivity::Idle;
        if let Some(err) = error {
            status.last_error = Some(err);
        }
    }
}

/// Thread-safe controller managing a background [`AudioPipeline`] capture worker.
///
/// Steady-state frame processing reads assistant activity, manual wake requests, stop flags,
/// and updates `last_rms` using atomics so host updates never stall the audio loop.
pub struct AudioRuntimeController {
    config: Mutex<PipelineConfig>,
    shared: Arc<SharedRuntimeState>,
    worker: Mutex<Option<WorkerHandle>>,
}

impl AudioRuntimeController {
    /// Creates an idle controller configured with `config`.
    pub fn new(config: PipelineConfig) -> Self {
        let shared = Arc::new(SharedRuntimeState::new(&config));
        Self {
            config: Mutex::new(config),
            shared,
            worker: Mutex::new(None),
        }
    }

    /// Starts the background capture loop using a caller-supplied [`AudioSource`]
    /// (with default [`EnergyVad`] and [`FallbackWakeEngine`]).
    ///
    /// Any previously running worker thread is stopped cleanly before starting the new one.
    pub fn start_with_source<F>(
        &self,
        source: Box<dyn AudioSource>,
        backend_name: String,
        device_name: Option<String>,
        on_event: F,
    ) -> Result<(), AudioError>
    where
        F: Fn(PipelineEvent) + Send + 'static,
    {
        self.start_with_engines(
            source,
            Box::new(EnergyVad::with_defaults()),
            Box::new(FallbackWakeEngine::default()),
            backend_name,
            device_name,
            on_event,
        )
    }

    /// Starts the background capture loop using caller-supplied source, VAD, and wake engines.
    ///
    /// Useful for tests injecting [`crate::MockWakeEngine`] or custom detectors.
    pub fn start_with_engines<F>(
        &self,
        source: Box<dyn AudioSource>,
        vad: Box<dyn VadEngine>,
        wake: Box<dyn WakeWordEngine>,
        backend_name: String,
        device_name: Option<String>,
        on_event: F,
    ) -> Result<(), AudioError>
    where
        F: Fn(PipelineEvent) + Send + 'static,
    {
        self.stop();

        let cfg = self
            .config
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .clone();
        let source_stop = source.stop_handle();
        let resolved_device = device_name.or_else(|| {
            let name = source.device_name().trim();
            if name.is_empty() {
                None
            } else {
                Some(name.to_string())
            }
        });

        let stop_flag = Arc::new(AtomicBool::new(false));
        let worker_stop = Arc::clone(&stop_flag);
        let shared = Arc::clone(&self.shared);

        // Reset transient per-run flags while preserving host-configured barge-in settings.
        shared.manual_wake_pending.store(false, Ordering::Release);
        shared.barge_in_dirty.store(false, Ordering::Release);
        let _ = shared.lock_pending_barge_in().take();
        shared.last_rms_bits.store(0.0f32.to_bits(), Ordering::Release);
        shared
            .barge_in_enabled
            .store(cfg.barge_in.enabled, Ordering::Release);
        shared
            .activity
            .store(encode_activity(AssistantActivity::Idle), Ordering::Release);
        shared.activity_dirty.store(false, Ordering::Release);
        shared.running.store(true, Ordering::Release);
        shared.listening.store(true, Ordering::Release);

        {
            let mut status = shared.lock_status();
            status.running = true;
            status.listening = true;
            status.backend = backend_name.clone();
            status.device_name = resolved_device;
            status.activity = AssistantActivity::Idle;
            status.barge_in_enabled = cfg.barge_in.enabled;
            status.last_rms = 0.0;
            status.last_error = None;
        }

        let thread_shared = Arc::clone(&shared);
        let join_result = std::thread::Builder::new()
            .name("mana-audio-runtime".to_string())
            .spawn(move || {
                run_audio_worker(source, vad, wake, cfg, worker_stop, thread_shared, on_event);
            });

        match join_result {
            Ok(join) => {
                let mut worker_guard = self.worker.lock().unwrap_or_else(|e| e.into_inner());
                *worker_guard = Some(WorkerHandle {
                    stop_flag,
                    source_stop,
                    join,
                });
                Ok(())
            }
            Err(err) => {
                let msg = format!("failed to spawn audio runtime thread: {err}");
                shared.mark_stopped(Some(msg.clone()));
                Err(AudioError::Capture(msg))
            }
        }
    }

    /// Opens the platform's default live capture source and starts the background loop.
    ///
    /// If no capture backend/device is available, records the error in [`AudioRuntimeStatus::last_error`]
    /// and returns `Err(...)` without panicking.
    pub fn start_default<F>(
        &self,
        device_name: Option<String>,
        on_event: F,
    ) -> Result<(), AudioError>
    where
        F: Fn(PipelineEvent) + Send + 'static,
    {
        self.stop();
        match open_default_capture_source(device_name.as_deref()) {
            Ok((source, backend_name)) => {
                self.start_with_source(source, backend_name, device_name, on_event)
            }
            Err(err) => {
                let msg = err.to_string();
                let mut status = self.shared.lock_status();
                status.running = false;
                status.listening = false;
                status.backend = "unavailable".to_string();
                status.device_name = device_name;
                status.activity = AssistantActivity::Idle;
                status.last_rms = 0.0;
                status.last_error = Some(msg);
                self.shared.running.store(false, Ordering::Release);
                self.shared.listening.store(false, Ordering::Release);
                self.shared
                    .activity
                    .store(encode_activity(AssistantActivity::Idle), Ordering::Release);
                Err(err)
            }
        }
    }

    /// Signals the background capture loop to stop, aborts any blocking source read,
    /// and joins the worker thread cleanly.
    pub fn stop(&self) {
        let handle = self.worker.lock().unwrap_or_else(|e| e.into_inner()).take();
        if let Some(handle) = handle {
            handle.stop_flag.store(true, Ordering::Release);
            if let Some(source_stop) = handle.source_stop {
                source_stop();
            }
            if handle.join.thread().id() != std::thread::current().id() {
                let _ = handle.join.join();
            }
        }
        self.shared.mark_stopped(None);
    }

    /// Updates the host-reported [`AssistantActivity`] immediately (lock-free).
    ///
    /// The worker applies the updated activity before polling the next audio frame.
    pub fn set_assistant_activity(&self, activity: AssistantActivity) {
        self.shared
            .activity
            .store(encode_activity(activity), Ordering::Release);
        self.shared.activity_dirty.store(true, Ordering::Release);
    }

    /// Hot-reloads [`BargeInConfig`] on the live running pipeline and preserves it for restarts.
    pub fn update_barge_in_config(&self, config: BargeInConfig) {
        let enabled = config.enabled;
        {
            let mut cfg = self.config.lock().unwrap_or_else(|e| e.into_inner());
            cfg.barge_in = config.clone();
        }
        {
            let mut pending = self.shared.lock_pending_barge_in();
            *pending = Some(config);
        }
        self.shared.barge_in_enabled.store(enabled, Ordering::Release);
        self.shared.barge_in_dirty.store(true, Ordering::Release);
    }

    /// Manually kicks the running pipeline into recording an utterance (push-to-talk / wake test).
    ///
    /// Returns `true` if the runtime is running and the manual wake request was queued,
    /// or `false` if the runtime is stopped.
    pub fn force_trigger_wake(&self) -> bool {
        if !self.shared.running.load(Ordering::Acquire) {
            return false;
        }
        self.shared
            .manual_wake_pending
            .store(true, Ordering::Release);
        true
    }

    /// Returns a consistent snapshot of the current runtime status.
    pub fn status(&self) -> AudioRuntimeStatus {
        let mut status = self.shared.lock_status().clone();
        status.running = self.shared.running.load(Ordering::Acquire);
        status.listening = self.shared.listening.load(Ordering::Acquire);
        status.activity = decode_activity(self.shared.activity.load(Ordering::Acquire));
        status.barge_in_enabled = self.shared.barge_in_enabled.load(Ordering::Acquire);
        status.last_rms = f32::from_bits(self.shared.last_rms_bits.load(Ordering::Acquire));
        status
    }
}

impl Drop for AudioRuntimeController {
    fn drop(&mut self) {
        self.stop();
    }
}

fn run_audio_worker<F>(
    source: Box<dyn AudioSource>,
    vad: Box<dyn VadEngine>,
    wake: Box<dyn WakeWordEngine>,
    config: PipelineConfig,
    stop_flag: Arc<AtomicBool>,
    shared: Arc<SharedRuntimeState>,
    on_event: F,
) where
    F: Fn(PipelineEvent) + Send + 'static,
{
    let mut pipeline = AudioPipeline::new(source, vad, wake, config);
    pipeline.start();

    let mut exit_error: Option<String> = None;

    while !stop_flag.load(Ordering::Acquire) {
        let mut manual_wake_event: Option<PipelineEvent> = None;
        let poll_result = pipeline.poll_with(|p| {
            if stop_flag.load(Ordering::Acquire) {
                p.stop();
                return;
            }
            // Apply hot-reloaded barge-in config and explicit host activity updates to the
            // freshly arrived frame with zero one-frame lag.
            if shared.barge_in_dirty.swap(false, Ordering::AcqRel) {
                let next_cfg = shared.lock_pending_barge_in().take();
                if let Some(cfg) = next_cfg {
                    p.set_barge_in_config(cfg);
                }
            }
            if shared.activity_dirty.swap(false, Ordering::AcqRel) {
                let activity = decode_activity(shared.activity.load(Ordering::Acquire));
                p.set_assistant_activity(activity);
            }
            if shared.manual_wake_pending.swap(false, Ordering::AcqRel) {
                manual_wake_event = p.trigger_manual_wake();
            }
        });

        if stop_flag.load(Ordering::Acquire) {
            break;
        }

        if let Some(evt) = manual_wake_event {
            if !shared.activity_dirty.load(Ordering::Acquire) {
                shared.activity.store(
                    encode_activity(pipeline.assistant_activity()),
                    Ordering::Release,
                );
            }
            on_event(evt);
        }

        match poll_result {
            Ok(Some(event)) => {
                shared
                    .last_rms_bits
                    .store(pipeline.last_rms().to_bits(), Ordering::Release);
                // Mirror pipeline-driven activity changes only if the host didn't concurrently push a newer one.
                if !shared.activity_dirty.load(Ordering::Acquire) {
                    shared.activity.store(
                        encode_activity(pipeline.assistant_activity()),
                        Ordering::Release,
                    );
                }
                let is_eos = matches!(event, PipelineEvent::EndOfStream);
                on_event(event);
                if is_eos {
                    break;
                }
            }
            Ok(None) => {
                shared
                    .last_rms_bits
                    .store(pipeline.last_rms().to_bits(), Ordering::Release);
            }
            Err(err) => {
                if !stop_flag.load(Ordering::Acquire) {
                    tracing::warn!(error = %err, "audio runtime capture error");
                    exit_error = Some(err.to_string());
                }
                break;
            }
        }
    }

    pipeline.stop();
    shared.mark_stopped(exit_error);
}

fn encode_activity(activity: AssistantActivity) -> u8 {
    match activity {
        AssistantActivity::Idle => 0,
        AssistantActivity::Listening => 1,
        AssistantActivity::Speaking => 2,
        AssistantActivity::Acting => 3,
    }
}

fn decode_activity(code: u8) -> AssistantActivity {
    match code {
        1 => AssistantActivity::Listening,
        2 => AssistantActivity::Speaking,
        3 => AssistantActivity::Acting,
        _ => AssistantActivity::Idle,
    }
}
