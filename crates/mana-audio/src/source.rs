//! Audio input sources, device enumeration, subprocess capture fallback, and deterministic mocks.

use crate::encoding::le_bytes_to_pcm16;
use crate::error::AudioError;
use crate::{CHANNELS, FRAME_SAMPLES, SAMPLE_RATE};
use serde::{Deserialize, Serialize};
use std::collections::VecDeque;
use std::io::Read;
use std::process::{Child, ChildStdout, Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::Duration;

/// Metadata describing an available audio capture device.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct AudioDeviceInfo {
    pub id: String,
    pub name: String,
    pub is_default: bool,
    pub sample_rate: u32,
    pub channels: u16,
    pub backend: String,
}

/// Abstract mono PCM `i16` frame source consumed by [`crate::AudioPipeline`].
pub trait AudioSource: Send {
    /// Returns the next frame of PCM `i16` samples, or `Ok(None)` on end-of-stream.
    fn next_frame(&mut self) -> Result<Option<Vec<i16>>, AudioError>;

    /// Sample rate in Hz of frames produced by this source.
    fn sample_rate(&self) -> u32;

    /// Human-readable device or source name.
    fn device_name(&self) -> &str;

    /// Optional cooperative abort handle allowing another thread to unblock a pending
    /// [`Self::next_frame`] call during runtime shutdown.
    fn stop_handle(&self) -> Option<Arc<dyn Fn() + Send + Sync>> {
        None
    }
}

impl AudioSource for Box<dyn AudioSource> {
    fn next_frame(&mut self) -> Result<Option<Vec<i16>>, AudioError> {
        (**self).next_frame()
    }

    fn sample_rate(&self) -> u32 {
        (**self).sample_rate()
    }

    fn device_name(&self) -> &str {
        (**self).device_name()
    }

    fn stop_handle(&self) -> Option<Arc<dyn Fn() + Send + Sync>> {
        (**self).stop_handle()
    }
}

/// Opens the best available live microphone capture source for the current platform.
///
/// Selection order:
/// 1. Native `cpal` capture (when compiled with `--features cpal-capture`).
/// 2. On Unix: PipeWire (`pw-record`), PulseAudio (`parec`), then ALSA (`arecord`).
/// 3. Returns a typed [`AudioError`] if no capture backend or device is available.
///
/// Returns `(source, backend_name)` where `backend_name` is a human-readable identifier
/// such as `"cpal"`, `"pipewire (pw-record)"`, `"pulseaudio (parec)"`, or `"alsa (arecord)"`.
pub fn open_default_capture_source(
    device_name: Option<&str>,
) -> Result<(Box<dyn AudioSource>, String), AudioError> {
    #[cfg(feature = "cpal-capture")]
    let cpal_err = match CpalAudioSource::open(device_name, 32) {
        Ok(src) => return Ok((Box::new(src), "cpal".to_string())),
        Err(err) => Some(err),
    };

    #[cfg(unix)]
    {
        match SubprocessAudioSource::start(
            CaptureBackend::Auto,
            device_name,
            SAMPLE_RATE,
            FRAME_SAMPLES,
        ) {
            Ok(src) => {
                let backend = src.backend_label().to_string();
                Ok((Box::new(src), backend))
            }
            Err(sub_err) => {
                #[cfg(feature = "cpal-capture")]
                if let Some(cpal_err) = cpal_err {
                    return Err(AudioError::Capture(format!(
                        "cpal failed ({cpal_err}); subprocess fallback failed ({sub_err})"
                    )));
                }
                Err(sub_err)
            }
        }
    }

    #[cfg(not(unix))]
    {
        let _ = device_name;
        #[cfg(feature = "cpal-capture")]
        if let Some(cpal_err) = cpal_err {
            return Err(cpal_err);
        }
        Err(AudioError::Unsupported(
            "no live audio capture backend available (enable `cpal-capture` feature)".to_string(),
        ))
    }
}

/// Lists available microphone input devices.
///
/// Uses `cpal` when the `cpal-capture` feature is enabled. Otherwise probes
/// `wpctl status` / `arecord -l` on Unix systems and falls back gracefully to a
/// default virtual descriptor if no CLI tools are available.
pub fn list_input_devices() -> Vec<AudioDeviceInfo> {
    #[cfg(feature = "cpal-capture")]
    {
        return list_cpal_input_devices();
    }

    #[cfg(all(unix, not(feature = "cpal-capture")))]
    {
        let mut devices = probe_wpctl_sources();
        if devices.is_empty() {
            devices = probe_arecord_sources();
        }
        if !devices.is_empty() {
            return devices;
        }
    }

    vec![AudioDeviceInfo {
        id: "default".to_string(),
        name: "Default Microphone".to_string(),
        is_default: true,
        sample_rate: SAMPLE_RATE,
        channels: CHANNELS,
        backend: "subprocess".to_string(),
    }]
}

#[cfg(all(unix, not(feature = "cpal-capture")))]
fn probe_wpctl_sources() -> Vec<AudioDeviceInfo> {
    let output = match Command::new("wpctl").arg("status").output() {
        Ok(out) if out.status.success() => out,
        _ => return Vec::new(),
    };
    let text = String::from_utf8_lossy(&output.stdout);
    parse_wpctl_sources(&text)
}

#[cfg(any(all(unix, not(feature = "cpal-capture")), test))]
fn parse_wpctl_sources(status_output: &str) -> Vec<AudioDeviceInfo> {
    let mut in_sources = false;
    let mut devices = Vec::new();

    for raw in status_output.lines() {
        let trimmed = raw.trim().trim_start_matches(['│', '├', '└', '─', ' ']);
        if trimmed.starts_with("Sources:") {
            in_sources = true;
            continue;
        }
        if in_sources {
            if trimmed.is_empty()
                || trimmed.starts_with("Filters:")
                || trimmed.starts_with("Streams:")
                || trimmed.starts_with("Source endpoints:")
                || trimmed.starts_with("Sink endpoints:")
                || trimmed.starts_with("Video")
                || trimmed.starts_with("Settings")
            {
                break;
            }
            let (is_default, rest) = if let Some(stripped) = trimmed.strip_prefix('*') {
                (true, stripped.trim())
            } else {
                (false, trimmed)
            };
            if let Some((id_part, label_part)) = rest.split_once('.') {
                let id = id_part.trim();
                if !id.is_empty() && id.chars().all(|c| c.is_ascii_digit()) {
                    let name = label_part
                        .split("[vol:")
                        .next()
                        .unwrap_or(label_part)
                        .trim();
                    if !name.is_empty() {
                        devices.push(AudioDeviceInfo {
                            id: id.to_string(),
                            name: name.to_string(),
                            is_default,
                            sample_rate: SAMPLE_RATE,
                            channels: CHANNELS,
                            backend: "pipewire".to_string(),
                        });
                    }
                }
            }
        }
    }

    devices
}

#[cfg(all(unix, not(feature = "cpal-capture")))]
fn probe_arecord_sources() -> Vec<AudioDeviceInfo> {
    let output = match Command::new("arecord").arg("-l").output() {
        Ok(out) if out.status.success() => out,
        _ => return Vec::new(),
    };
    let text = String::from_utf8_lossy(&output.stdout);
    parse_arecord_sources(&text)
}

#[cfg(any(all(unix, not(feature = "cpal-capture")), test))]
fn parse_arecord_sources(output: &str) -> Vec<AudioDeviceInfo> {
    let mut devices = Vec::new();
    for line in output.lines() {
        let trimmed = line.trim();
        if !trimmed.starts_with("card ") {
            continue;
        }
        let Some((card_part, rest)) = trimmed.split_once(':') else {
            continue;
        };
        let card_num = card_part.trim_start_matches("card ").trim();
        let dev_num = rest
            .split("device ")
            .nth(1)
            .and_then(|s| s.split(':').next())
            .map(str::trim)
            .unwrap_or("0");
        let id = format!("plughw:{card_num},{dev_num}");
        let name = rest
            .split(',')
            .next()
            .unwrap_or(trimmed)
            .trim()
            .to_string();
        let is_default = devices.is_empty();
        devices.push(AudioDeviceInfo {
            id,
            name,
            is_default,
            sample_rate: SAMPLE_RATE,
            channels: CHANNELS,
            backend: "alsa".to_string(),
        });
    }
    devices
}

// ---------------------------------------------------------------------------
// Deterministic MockAudioSource + waveform synthesis helpers
// ---------------------------------------------------------------------------

/// Deterministic in-memory [`AudioSource`] for unit and integration tests.
#[derive(Debug, Clone)]
pub struct MockAudioSource {
    sample_rate: u32,
    device_name: String,
    frames: VecDeque<Vec<i16>>,
}

impl MockAudioSource {
    /// Creates a new mock source emitting the supplied frames in FIFO order.
    pub fn new(sample_rate: u32, device_name: impl Into<String>, frames: Vec<Vec<i16>>) -> Self {
        Self {
            sample_rate,
            device_name: device_name.into(),
            frames: VecDeque::from(frames),
        }
    }

    /// Creates a 16 kHz mock source named `"mock-mic"`.
    pub fn from_frames(frames: Vec<Vec<i16>>) -> Self {
        Self::new(SAMPLE_RATE, "mock-mic", frames)
    }

    /// Appends a single frame to the queue.
    pub fn push_frame(&mut self, frame: Vec<i16>) {
        self.frames.push_back(frame);
    }

    /// Appends multiple frames to the queue.
    pub fn push_frames<I>(&mut self, frames: I)
    where
        I: IntoIterator<Item = Vec<i16>>,
    {
        self.frames.extend(frames);
    }

    /// Number of queued frames remaining before EOF.
    pub fn remaining_frames(&self) -> usize {
        self.frames.len()
    }
}

impl AudioSource for MockAudioSource {
    fn next_frame(&mut self) -> Result<Option<Vec<i16>>, AudioError> {
        Ok(self.frames.pop_front())
    }

    fn sample_rate(&self) -> u32 {
        self.sample_rate
    }

    fn device_name(&self) -> &str {
        &self.device_name
    }
}

/// Synthesizes a silent frame of `len` samples.
pub fn silence_frame(len: usize) -> Vec<i16> {
    vec![0i16; len]
}

/// Synthesizes a pure sine wave frame with continuity across frames via `phase_offset`.
pub fn sine_wave_frame(
    len: usize,
    freq_hz: f32,
    amplitude: i16,
    sample_rate: u32,
    phase_offset: usize,
) -> Vec<i16> {
    if sample_rate == 0 {
        return vec![0; len];
    }
    let amp = f32::from(amplitude);
    let sr = sample_rate as f32;
    let two_pi = std::f32::consts::TAU;
    (0..len)
        .map(|i| {
            let t = (phase_offset + i) as f32 / sr;
            let sample = (two_pi * freq_hz * t).sin() * amp;
            sample.clamp(f32::from(i16::MIN), f32::from(i16::MAX)) as i16
        })
        .collect()
}

/// Synthesizes a speech-like voiced burst (multi-harmonic envelope with realistic ZCR and RMS).
pub fn speech_like_frame(
    len: usize,
    amplitude: i16,
    sample_rate: u32,
    phase_offset: usize,
) -> Vec<i16> {
    if sample_rate == 0 {
        return vec![0; len];
    }
    let amp = f32::from(amplitude);
    let sr = sample_rate as f32;
    let two_pi = std::f32::consts::TAU;
    (0..len)
        .map(|i| {
            let t = (phase_offset + i) as f32 / sr;
            // Formant-like mix: fundamental 180 Hz + harmonics 540 Hz & 1200 Hz with syllable modulation
            let carrier = 0.55 * (two_pi * 180.0 * t).sin()
                + 0.30 * (two_pi * 540.0 * t).sin()
                + 0.15 * (two_pi * 1200.0 * t).sin();
            let envelope = 0.75 + 0.25 * (two_pi * 5.0 * t).sin();
            let sample = carrier * envelope * amp;
            sample.clamp(f32::from(i16::MIN), f32::from(i16::MAX)) as i16
        })
        .collect()
}

/// Synthesizes deterministic pseudo-random low-amplitude noise (LCG, zero external crates).
pub fn noise_frame(len: usize, amplitude: i16, seed: u64) -> Vec<i16> {
    let mut state = seed.wrapping_add(0x9E37_79B9_7F4A_7C15);
    let amp = i32::from(amplitude.unsigned_abs());
    if amp == 0 {
        return vec![0; len];
    }
    (0..len)
        .map(|_| {
            state = state
                .wrapping_mul(6_364_136_223_846_793_005)
                .wrapping_add(1_442_695_040_888_963_407);
            let shifted = ((state >> 33) as i32) & 0x7FFF;
            let normalized = (shifted as f32 / 16_384.0) - 1.0;
            (normalized * amp as f32).clamp(f32::from(i16::MIN), f32::from(i16::MAX)) as i16
        })
        .collect()
}

// ---------------------------------------------------------------------------
// SubprocessAudioSource (PipeWire `pw-record` / ALSA `arecord` fallback)
// ---------------------------------------------------------------------------

/// Capture backend choice for [`SubprocessAudioSource`].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum CaptureBackend {
    /// Try `pw-record`, then `parec`, then fall back to `arecord`.
    Auto,
    /// PipeWire `pw-record`.
    PwRecord,
    /// PulseAudio `parec`.
    Parec,
    /// ALSA `arecord`.
    Arecord,
}

impl CaptureBackend {
    /// Human-readable backend identifier reported in runtime status.
    pub fn label(self) -> &'static str {
        match self {
            CaptureBackend::Auto => "auto",
            CaptureBackend::PwRecord => "pipewire (pw-record)",
            CaptureBackend::Parec => "pulseaudio (parec)",
            CaptureBackend::Arecord => "alsa (arecord)",
        }
    }
}

/// Low-overhead Linux fallback capturing raw 16 kHz mono `s16le` PCM via `pw-record`, `parec`,
/// or `arecord`.
pub struct SubprocessAudioSource {
    child: Arc<Mutex<Option<Child>>>,
    stdout: ChildStdout,
    sample_rate: u32,
    frame_samples: usize,
    backend: CaptureBackend,
    device_name: String,
    read_buf: Vec<u8>,
}

impl SubprocessAudioSource {
    /// Starts a capture subprocess using the requested backend (`Auto` tries `pw-record`,
    /// `parec`, then `arecord`).
    pub fn start(
        backend: CaptureBackend,
        device: Option<&str>,
        sample_rate: u32,
        frame_samples: usize,
    ) -> Result<Self, AudioError> {
        if sample_rate == 0 || frame_samples == 0 {
            return Err(AudioError::Config(
                "sample_rate and frame_samples must be non-zero".to_string(),
            ));
        }

        let candidates: &[CaptureBackend] = match backend {
            CaptureBackend::Auto => &[
                CaptureBackend::PwRecord,
                CaptureBackend::Parec,
                CaptureBackend::Arecord,
            ],
            CaptureBackend::PwRecord => &[CaptureBackend::PwRecord],
            CaptureBackend::Parec => &[CaptureBackend::Parec],
            CaptureBackend::Arecord => &[CaptureBackend::Arecord],
        };

        let mut last_err = None;
        for &candidate in candidates {
            match spawn_capture_process(candidate, device, sample_rate) {
                Ok((mut child, label)) => {
                    let Some(stdout) = child.stdout.take() else {
                        let _ = child.kill();
                        let _ = child.wait();
                        last_err = Some(AudioError::Capture(format!(
                            "{label} did not expose stdout pipe"
                        )));
                        continue;
                    };
                    return Ok(Self {
                        child: Arc::new(Mutex::new(Some(child))),
                        stdout,
                        sample_rate,
                        frame_samples,
                        backend: candidate,
                        device_name: label,
                        read_buf: vec![0u8; frame_samples * 2],
                    });
                }
                Err(err) => last_err = Some(err),
            }
        }

        Err(last_err.unwrap_or_else(|| {
            AudioError::Unsupported("no subprocess capture backend available".to_string())
        }))
    }

    /// Starts capture with default 16 kHz / 1280-sample framing and automatic backend selection.
    pub fn open_default() -> Result<Self, AudioError> {
        Self::start(CaptureBackend::Auto, None, SAMPLE_RATE, FRAME_SAMPLES)
    }

    /// Resolved capture backend enum variant.
    pub fn backend(&self) -> CaptureBackend {
        self.backend
    }

    /// Human-readable backend name (e.g. `"pipewire (pw-record)"`).
    pub fn backend_label(&self) -> &'static str {
        self.backend.label()
    }

    /// Terminates the underlying capture subprocess cleanly.
    pub fn stop(&mut self) {
        if let Some(mut child) = self
            .child
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .take()
        {
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}

impl Drop for SubprocessAudioSource {
    fn drop(&mut self) {
        self.stop();
    }
}

impl AudioSource for SubprocessAudioSource {
    fn next_frame(&mut self) -> Result<Option<Vec<i16>>, AudioError> {
        let target_bytes = self.frame_samples * 2;
        if self.read_buf.len() != target_bytes {
            self.read_buf.resize(target_bytes, 0);
        }

        let mut offset = 0;
        while offset < target_bytes {
            match self.stdout.read(&mut self.read_buf[offset..target_bytes]) {
                Ok(0) => {
                    if offset == 0 {
                        return Ok(None);
                    }
                    // Zero-pad partial final frame cleanly instead of dropping tail audio.
                    self.read_buf[offset..target_bytes].fill(0);
                    break;
                }
                Ok(n) => offset += n,
                Err(err) if err.kind() == std::io::ErrorKind::Interrupted => continue,
                Err(err) => return Err(AudioError::Io(err)),
            }
        }

        let samples = le_bytes_to_pcm16(&self.read_buf[..target_bytes])?;
        Ok(Some(samples))
    }

    fn sample_rate(&self) -> u32 {
        self.sample_rate
    }

    fn device_name(&self) -> &str {
        &self.device_name
    }

    fn stop_handle(&self) -> Option<Arc<dyn Fn() + Send + Sync>> {
        let child = Arc::clone(&self.child);
        Some(Arc::new(move || {
            if let Some(proc) = child
                .lock()
                .unwrap_or_else(|e| e.into_inner())
                .as_mut()
            {
                let _ = proc.kill();
            }
        }))
    }
}

fn spawn_capture_process(
    backend: CaptureBackend,
    device: Option<&str>,
    sample_rate: u32,
) -> Result<(Child, String), AudioError> {
    let rate_str = sample_rate.to_string();
    let mut cmd = match backend {
        CaptureBackend::PwRecord => {
            let mut c = Command::new("pw-record");
            c.args([
                "--rate",
                &rate_str,
                "--channels",
                "1",
                "--format",
                "s16",
                "--raw",
            ]);
            if let Some(dev) = device {
                c.args(["--target", dev]);
            }
            c.arg("-");
            c
        }
        CaptureBackend::Parec => {
            let mut c = Command::new("parec");
            c.args([
                "--format=s16le",
                &format!("--rate={rate_str}"),
                "--channels=1",
                "--raw",
            ]);
            if let Some(dev) = device {
                c.arg(format!("--device={dev}"));
            }
            c
        }
        CaptureBackend::Arecord => {
            let mut c = Command::new("arecord");
            c.args(["-q", "-f", "S16_LE", "-r", &rate_str, "-c", "1", "-t", "raw"]);
            if let Some(dev) = device {
                c.args(["-D", dev]);
            }
            c.arg("-");
            c
        }
        CaptureBackend::Auto => unreachable!("Auto is expanded before spawn_capture_process"),
    };

    let tool_name = match backend {
        CaptureBackend::PwRecord => "pw-record",
        CaptureBackend::Parec => "parec",
        CaptureBackend::Arecord => "arecord",
        CaptureBackend::Auto => "auto",
    };

    let mut child = cmd
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|err| AudioError::Capture(format!("failed to spawn {tool_name}: {err}")))?;

    // Allow the subprocess a brief moment to fail fast (e.g. no running daemon or bad device)
    // so `CaptureBackend::Auto` can cleanly fall through to the next backend.
    std::thread::sleep(Duration::from_millis(40));
    if let Ok(Some(status)) = child.try_wait() {
        return Err(AudioError::Capture(format!(
            "{tool_name} exited immediately with status {status}"
        )));
    }

    let label = match device {
        Some(dev) => format!("{tool_name}:{dev}"),
        None => format!("{tool_name}:default"),
    };
    Ok((child, label))
}

// ---------------------------------------------------------------------------
// Optional native `cpal` capture backend (`--features cpal-capture`)
// ---------------------------------------------------------------------------

#[cfg(feature = "cpal-capture")]
fn list_cpal_input_devices() -> Vec<AudioDeviceInfo> {
    use cpal::traits::{DeviceTrait, HostTrait};

    let host = cpal::default_host();
    let default_name = host.default_input_device().and_then(|d| d.name().ok());
    let mut out = Vec::new();

    if let Ok(devices) = host.input_devices() {
        for dev in devices {
            let name = dev.name().unwrap_or_else(|_| "Unknown Input".to_string());
            let is_default = default_name.as_deref() == Some(name.as_str());
            let (sample_rate, channels) = dev
                .default_input_config()
                .map(|cfg| (cfg.sample_rate().0, cfg.channels()))
                .unwrap_or((SAMPLE_RATE, CHANNELS));
            out.push(AudioDeviceInfo {
                id: name.clone(),
                name,
                is_default,
                sample_rate,
                channels,
                backend: "cpal".to_string(),
            });
        }
    }

    out
}

/// Real cross-platform microphone capture backed by `cpal` (`--features cpal-capture`).
///
/// The underlying `cpal::Stream` runs on a dedicated capture thread so `CpalAudioSource`
/// remains `Send` on all platforms without unsafe wrappers. Incoming multi-channel audio
/// is mixed down to mono, linearly resampled to 16 kHz, framed into `FRAME_SAMPLES` chunks,
/// and forwarded through a bounded channel.
#[cfg(feature = "cpal-capture")]
pub struct CpalAudioSource {
    rx: std::sync::mpsc::Receiver<Vec<i16>>,
    stop_flag: std::sync::Arc<std::sync::atomic::AtomicBool>,
    worker: Option<std::thread::JoinHandle<()>>,
    sample_rate: u32,
    device_name: String,
    recv_timeout: std::time::Duration,
}

#[cfg(feature = "cpal-capture")]
impl CpalAudioSource {
    /// Opens the named input device (or system default if `None`) and begins streaming.
    pub fn open(device_name: Option<&str>, channel_capacity: usize) -> Result<Self, AudioError> {
        use std::sync::atomic::{AtomicBool, Ordering};
        use std::sync::{mpsc, Arc};
        use std::time::Duration;

        let cap = channel_capacity.max(2);
        let (tx, rx) = mpsc::sync_channel::<Vec<i16>>(cap);
        let (ready_tx, ready_rx) = mpsc::sync_channel::<Result<String, AudioError>>(1);
        let stop_flag = Arc::new(AtomicBool::new(false));
        let stop_worker = Arc::clone(&stop_flag);
        let requested_name = device_name.map(ToOwned::to_owned);

        let worker = std::thread::Builder::new()
            .name("mana-cpal-capture".to_string())
            .spawn(move || {
                run_cpal_capture_thread(requested_name, tx, ready_tx, stop_worker);
            })
            .map_err(|err| AudioError::Capture(format!("failed to spawn cpal thread: {err}")))?;

        match ready_rx.recv() {
            Ok(Ok(resolved_name)) => Ok(Self {
                rx,
                stop_flag,
                worker: Some(worker),
                sample_rate: SAMPLE_RATE,
                device_name: resolved_name,
                recv_timeout: Duration::from_secs(2),
            }),
            Ok(Err(err)) => {
                stop_flag.store(true, Ordering::Release);
                let _ = worker.join();
                Err(err)
            }
            Err(_) => {
                stop_flag.store(true, Ordering::Release);
                let _ = worker.join();
                Err(AudioError::Capture(
                    "cpal capture thread exited before initializing".to_string(),
                ))
            }
        }
    }

    /// Sets the timeout used by [`AudioSource::next_frame`] when waiting for microphone data.
    pub fn set_recv_timeout(&mut self, timeout: std::time::Duration) {
        self.recv_timeout = timeout;
    }

    /// Signals the capture thread to stop and joins it.
    pub fn stop(&mut self) {
        self.stop_flag
            .store(true, std::sync::atomic::Ordering::Release);
        if let Some(handle) = self.worker.take() {
            let _ = handle.join();
        }
    }
}

#[cfg(feature = "cpal-capture")]
impl Drop for CpalAudioSource {
    fn drop(&mut self) {
        self.stop();
    }
}

#[cfg(feature = "cpal-capture")]
impl AudioSource for CpalAudioSource {
    fn next_frame(&mut self) -> Result<Option<Vec<i16>>, AudioError> {
        use std::sync::mpsc::RecvTimeoutError;

        let step = Duration::from_millis(50);
        let mut waited = Duration::ZERO;
        loop {
            if self.stop_flag.load(std::sync::atomic::Ordering::Acquire) {
                return Ok(None);
            }
            let remaining = self.recv_timeout.saturating_sub(waited);
            let wait = remaining.min(step);
            if wait.is_zero() {
                return Err(AudioError::Capture(
                    "timed out waiting for microphone frame".to_string(),
                ));
            }
            match self.rx.recv_timeout(wait) {
                Ok(frame) => return Ok(Some(frame)),
                Err(RecvTimeoutError::Timeout) => {
                    waited = waited.saturating_add(wait);
                }
                Err(RecvTimeoutError::Disconnected) => return Ok(None),
            }
        }
    }

    fn sample_rate(&self) -> u32 {
        self.sample_rate
    }

    fn device_name(&self) -> &str {
        &self.device_name
    }

    fn stop_handle(&self) -> Option<Arc<dyn Fn() + Send + Sync>> {
        let stop_flag = std::sync::Arc::clone(&self.stop_flag);
        Some(Arc::new(move || {
            stop_flag.store(true, std::sync::atomic::Ordering::Release);
        }))
    }
}

#[cfg(feature = "cpal-capture")]
fn run_cpal_capture_thread(
    requested_name: Option<String>,
    tx: std::sync::mpsc::SyncSender<Vec<i16>>,
    ready_tx: std::sync::mpsc::SyncSender<Result<String, AudioError>>,
    stop_flag: std::sync::Arc<std::sync::atomic::AtomicBool>,
) {
    use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
    use cpal::SampleFormat;
    use std::sync::atomic::Ordering;
    use std::time::Duration;

    let host = cpal::default_host();
    let device = match requested_name {
        Some(ref wanted) => host
            .input_devices()
            .ok()
            .and_then(|mut iter| {
                iter.find(|d| d.name().ok().as_deref() == Some(wanted.as_str()))
            })
            .ok_or_else(|| AudioError::DeviceNotFound(wanted.clone())),
        None => host
            .default_input_device()
            .ok_or_else(|| AudioError::DeviceNotFound("default input device".to_string())),
    };

    let device = match device {
        Ok(d) => d,
        Err(err) => {
            let _ = ready_tx.send(Err(err));
            return;
        }
    };

    let resolved_name = device
        .name()
        .unwrap_or_else(|_| "cpal-default-mic".to_string());

    let supported_cfg = match device.default_input_config() {
        Ok(cfg) => cfg,
        Err(err) => {
            let _ = ready_tx.send(Err(AudioError::Capture(err.to_string())));
            return;
        }
    };

    let in_rate = supported_cfg.sample_rate().0;
    let in_channels = usize::from(supported_cfg.channels().max(1));
    let sample_format = supported_cfg.sample_format();
    let stream_cfg: cpal::StreamConfig = supported_cfg.into();

    let err_fn = |err: cpal::StreamError| {
        tracing::warn!(error = %err, "cpal input stream error");
    };

    let mut resampler = LinearFrameResampler::new(in_rate, SAMPLE_RATE, FRAME_SAMPLES);

    let stream_result = match sample_format {
        SampleFormat::F32 => device.build_input_stream(
            &stream_cfg,
            move |data: &[f32], _| {
                push_cpal_chunk(data, in_channels, |s| s, &mut resampler, &tx);
            },
            err_fn,
            None,
        ),
        SampleFormat::I16 => device.build_input_stream(
            &stream_cfg,
            move |data: &[i16], _| {
                push_cpal_chunk(
                    data,
                    in_channels,
                    |s| f32::from(s) / 32_768.0,
                    &mut resampler,
                    &tx,
                );
            },
            err_fn,
            None,
        ),
        SampleFormat::U16 => device.build_input_stream(
            &stream_cfg,
            move |data: &[u16], _| {
                push_cpal_chunk(
                    data,
                    in_channels,
                    |s| (f32::from(s) - 32_768.0) / 32_768.0,
                    &mut resampler,
                    &tx,
                );
            },
            err_fn,
            None,
        ),
        other => {
            let _ = ready_tx.send(Err(AudioError::Unsupported(format!(
                "unsupported cpal sample format: {other:?}"
            ))));
            return;
        }
    };

    let stream = match stream_result {
        Ok(s) => s,
        Err(err) => {
            let _ = ready_tx.send(Err(AudioError::Capture(err.to_string())));
            return;
        }
    };

    if let Err(err) = stream.play() {
        let _ = ready_tx.send(Err(AudioError::Capture(err.to_string())));
        return;
    }

    let _ = ready_tx.send(Ok(resolved_name));

    while !stop_flag.load(Ordering::Acquire) {
        std::thread::sleep(Duration::from_millis(25));
    }

    drop(stream);
}

#[cfg(feature = "cpal-capture")]
fn push_cpal_chunk<T: Copy>(
    interleaved: &[T],
    channels: usize,
    to_f32: impl Fn(T) -> f32,
    resampler: &mut LinearFrameResampler,
    tx: &std::sync::mpsc::SyncSender<Vec<i16>>,
) {
    let ch = channels.max(1);
    for frame in interleaved.chunks_exact(ch) {
        let sum: f32 = frame.iter().map(|&s| to_f32(s)).sum();
        let mono = (sum / ch as f32).clamp(-1.0, 1.0);
        if let Some(out_frame) = resampler.push_mono(mono) {
            // Never block the real-time audio callback thread.
            let _ = tx.try_send(out_frame);
        }
    }
}

/// Simple streaming linear resampler converting mono `f32` samples to fixed-size `i16` frames.
#[cfg(any(feature = "cpal-capture", test))]
struct LinearFrameResampler {
    ratio: f64, // input samples per output sample
    pos: f64,
    prev: Option<f32>,
    frame_samples: usize,
    acc: Vec<i16>,
}

#[cfg(any(feature = "cpal-capture", test))]
impl LinearFrameResampler {
    fn new(in_rate: u32, out_rate: u32, frame_samples: usize) -> Self {
        let ratio = if out_rate == 0 {
            1.0
        } else {
            f64::from(in_rate.max(1)) / f64::from(out_rate)
        };
        Self {
            ratio,
            pos: 0.0,
            prev: None,
            frame_samples,
            acc: Vec::with_capacity(frame_samples),
        }
    }

    fn push_mono(&mut self, sample: f32) -> Option<Vec<i16>> {
        let prev = match self.prev {
            Some(p) => p,
            None => {
                self.prev = Some(sample);
                self.pos = 0.0;
                return None;
            }
        };

        let mut completed = None;
        while self.pos <= 1.0 {
            let t = self.pos as f32;
            let interp = prev + (sample - prev) * t;
            let pcm = (interp * 32_767.0).clamp(f32::from(i16::MIN), f32::from(i16::MAX)) as i16;
            self.acc.push(pcm);
            if self.acc.len() == self.frame_samples {
                completed = Some(std::mem::replace(
                    &mut self.acc,
                    Vec::with_capacity(self.frame_samples),
                ));
            }
            self.pos += self.ratio;
        }
        self.pos -= 1.0;
        self.prev = Some(sample);
        completed
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_wpctl_sources_output() {
        let sample = r#"
Audio
 ├─ Sinks:
 │  *   42. Built-in Audio Analog Stereo [vol: 0.65]
 ├─ Sources:
 │  *   55. Built-in Audio Analog Stereo [vol: 0.80]
 │      58. USB Podcast Mic Mono [vol: 1.00]
 ├─ Filters:
 │      60. Echo Cancel
"#;
        let parsed = parse_wpctl_sources(sample);
        assert_eq!(parsed.len(), 2);
        assert_eq!(parsed[0].id, "55");
        assert!(parsed[0].is_default);
        assert_eq!(parsed[0].name, "Built-in Audio Analog Stereo");
        assert_eq!(parsed[0].backend, "pipewire");
        assert_eq!(parsed[1].id, "58");
        assert!(!parsed[1].is_default);
        assert_eq!(parsed[1].name, "USB Podcast Mic Mono");
    }

    #[test]
    fn parses_arecord_sources_output() {
        let sample = r#"
**** List of CAPTURE Hardware Devices ****
card 0: PCH [HDA Intel PCH], device 0: ALC257 Analog [ALC257 Analog]
  Subdevices: 1/1
card 1: Mic [USB Mic], device 0: USB Audio [USB Audio]
  Subdevices: 1/1
"#;
        let parsed = parse_arecord_sources(sample);
        assert_eq!(parsed.len(), 2);
        assert_eq!(parsed[0].id, "plughw:0,0");
        assert!(parsed[0].is_default);
        assert_eq!(parsed[1].id, "plughw:1,0");
        assert!(!parsed[1].is_default);
    }

    #[test]
    fn resampler_downsamples_48k_to_16k_frame_count() {
        let mut r = LinearFrameResampler::new(48_000, 16_000, 100);
        let mut frames = 0usize;
        // 48000 samples = 1 second -> should produce ~16000 output samples (~160 frames of 100)
        for i in 0..48_000usize {
            let s = ((i as f32 / 48_000.0) * std::f32::consts::TAU * 440.0).sin() * 0.5;
            if let Some(frame) = r.push_mono(s) {
                assert_eq!(frame.len(), 100);
                frames += 1;
            }
        }
        assert!((158..=161).contains(&frames), "unexpected frame count: {frames}");
    }
}
