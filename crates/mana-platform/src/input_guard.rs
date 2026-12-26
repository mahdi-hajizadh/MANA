//! OS-wide Global Escape Monitor (`Esc × 2` hook) and Human Mouse-Override Guard.
//!
//! Provides:
//! - [`MouseOverrideGuard`]: pure, deterministic state machine that detects when a human
//!   user moves the pointer away from the agent's expected position during an autonomous
//!   GUI workflow, disarming itself after firing once per takeover.
//! - [`RisingEdgeTracker`]: pure helper turning key-down state transitions into single
//!   rising-edge triggers so held keys never double-fire.
//! - [`probe_global_escape_capability`]: detects whether a native OS-wide Escape key hook
//!   is available without requiring root privileges.
//! - [`GlobalEscapeMonitor`]: cross-platform background Escape listener with clean
//!   non-blocking `stop()` and `Drop` shutdown.

use crate::types::CursorPosition;
use serde::{Deserialize, Serialize};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::thread::{self, JoinHandle};

/// Default pixel deviation threshold before a human mouse override is triggered.
pub const DEFAULT_MOUSE_OVERRIDE_THRESHOLD_PX: u32 = 45;

/// Default grace window (milliseconds) after an agent-initiated cursor move.
pub const DEFAULT_GRACE_AFTER_AGENT_MOVE_MS: u64 = 150;

/// Configuration controlling [`MouseOverrideGuard`].
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct MouseOverrideConfig {
    pub enabled: bool,
    pub threshold_px: u32,
    pub grace_after_agent_move_ms: u64,
}

impl Default for MouseOverrideConfig {
    fn default() -> Self {
        Self {
            enabled: true,
            threshold_px: DEFAULT_MOUSE_OVERRIDE_THRESHOLD_PX,
            grace_after_agent_move_ms: DEFAULT_GRACE_AFTER_AGENT_MOVE_MS,
        }
    }
}

/// Event emitted once when the user physically overrides cursor position.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct MouseOverrideEvent {
    pub expected: CursorPosition,
    pub actual: CursorPosition,
    pub distance_px: u32,
}

/// Pure, deterministic state machine detecting human mouse takeover during GUI workflows.
#[derive(Debug, Clone)]
pub struct MouseOverrideGuard {
    config: MouseOverrideConfig,
    active: bool,
    expected: Option<CursorPosition>,
    last_agent_move_ms: Option<u64>,
}

impl Default for MouseOverrideGuard {
    fn default() -> Self {
        Self::new(MouseOverrideConfig::default())
    }
}

impl MouseOverrideGuard {
    /// Create a new inactive guard with the given configuration.
    pub fn new(config: MouseOverrideConfig) -> Self {
        Self {
            config,
            active: false,
            expected: None,
            last_agent_move_ms: None,
        }
    }

    /// Update configuration without changing active workflow state.
    pub fn set_config(&mut self, config: MouseOverrideConfig) {
        self.config = config;
    }

    /// Borrow the active configuration.
    pub fn config(&self) -> &MouseOverrideConfig {
        &self.config
    }

    /// Arm the guard for a new GUI workflow starting at `initial_cursor`.
    pub fn begin_workflow(&mut self, initial_cursor: CursorPosition) {
        self.active = true;
        self.expected = Some(initial_cursor);
        self.last_agent_move_ms = None;
    }

    /// Disarm the guard when the workflow ends or is cancelled.
    pub fn end_workflow(&mut self) {
        self.active = false;
        self.expected = None;
        self.last_agent_move_ms = None;
    }

    /// Return `true` while the guard is armed for an active workflow.
    pub fn is_active(&self) -> bool {
        self.active
    }

    /// Record an agent-initiated cursor move so the guard suppresses self-triggered events
    /// during [`MouseOverrideConfig::grace_after_agent_move_ms`].
    pub fn record_agent_move(&mut self, target: CursorPosition, now_ms: u64) {
        if !self.active {
            return;
        }
        self.expected = Some(target);
        self.last_agent_move_ms = Some(now_ms);
    }

    /// Inspect an observed cursor position and return [`Some`] exactly once when the user
    /// moves further than [`MouseOverrideConfig::threshold_px`] outside the agent grace window.
    ///
    /// Automatically disarms itself upon triggering until the next [`Self::begin_workflow`].
    pub fn check_cursor(
        &mut self,
        actual: CursorPosition,
        now_ms: u64,
    ) -> Option<MouseOverrideEvent> {
        if !self.active || !self.config.enabled {
            return None;
        }

        if let Some(last_move_ms) = self.last_agent_move_ms {
            if now_ms.saturating_sub(last_move_ms) <= self.config.grace_after_agent_move_ms {
                self.expected = Some(actual);
                return None;
            }
        }

        let Some(expected) = self.expected else {
            self.expected = Some(actual);
            return None;
        };

        let dx = f64::from(actual.x) - f64::from(expected.x);
        let dy = f64::from(actual.y) - f64::from(expected.y);
        let distance_px = (dx * dx + dy * dy).sqrt().round() as u32;

        if distance_px > self.config.threshold_px {
            self.end_workflow();
            return Some(MouseOverrideEvent {
                expected,
                actual,
                distance_px,
            });
        }

        None
    }
}

/// Pure rising-edge detector ensuring a held key only triggers once per press cycle.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct RisingEdgeTracker {
    was_down: bool,
}

impl RisingEdgeTracker {
    pub const fn new() -> Self {
        Self { was_down: false }
    }

    /// Feed the latest key-down boolean; returns `true` only on a `false -> true` transition.
    pub fn update(&mut self, is_down: bool) -> bool {
        let rising = !self.was_down && is_down;
        self.was_down = is_down;
        rising
    }

    /// Reset tracked state back to key-up.
    pub fn reset(&mut self) {
        self.was_down = false;
    }
}

/// Capability report for OS-wide global Escape key monitoring.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case")]
pub enum GlobalEscapeCapability {
    /// A native, rootless OS-wide Escape key listener is available.
    NativeOsHook { backend: String },
    /// Only in-window Escape key handling is available in the current session.
    WindowFallbackOnly { reason: String },
}

/// Combined runtime status snapshot for Escape monitoring and Mouse-Override guarding.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct InputGuardStatus {
    pub escape_capability: GlobalEscapeCapability,
    pub escape_monitor_running: bool,
    pub mouse_override_enabled: bool,
    pub mouse_override_active: bool,
    pub mouse_override_threshold_px: u32,
}

/// Probe whether the current OS and graphical session support a rootless global Escape hook.
pub fn probe_global_escape_capability() -> GlobalEscapeCapability {
    #[cfg(target_os = "windows")]
    {
        GlobalEscapeCapability::NativeOsHook {
            backend: "win32_get_async_key_state".to_string(),
        }
    }
    #[cfg(target_os = "linux")]
    {
        let session = crate::linux::session::detect_session();
        let has_xinput = crate::linux::session::command_exists("xinput");
        linux_escape_capability_for(session, has_xinput)
    }
    #[cfg(not(any(target_os = "windows", target_os = "linux")))]
    {
        GlobalEscapeCapability::WindowFallbackOnly {
            reason: "شنود سراسری کلید Esc روی این سیستم‌عامل پشتیبانی نمی‌شود؛ میان‌بر درون‌پنجره فعال است."
                .to_string(),
        }
    }
}

/// Pure Linux capability mapper (exposed for deterministic unit testing).
#[cfg(target_os = "linux")]
pub fn linux_escape_capability_for(
    session: crate::types::DisplaySession,
    has_xinput: bool,
) -> GlobalEscapeCapability {
    use crate::types::DisplaySession;

    match session {
        DisplaySession::X11 if has_xinput => GlobalEscapeCapability::NativeOsHook {
            backend: "x11_xinput".to_string(),
        },
        DisplaySession::X11 => GlobalEscapeCapability::WindowFallbackOnly {
            reason: "ابزار xinput برای شنود سراسری کلید Esc در نشست X11 نصب نیست؛ بسته xinput را نصب کنید یا از Esc × 2 درون پنجره استفاده کنید."
                .to_string(),
        },
        DisplaySession::Wayland => GlobalEscapeCapability::WindowFallbackOnly {
            reason: "نشست Wayland اجازه شنود سراسری صفحه‌کلید بدون دسترسی root/evdev را نمی‌دهد؛ Esc × 2 درون پنجره‌های مانا فعال است."
                .to_string(),
        },
        DisplaySession::Headless | DisplaySession::Windows | DisplaySession::Unknown => {
            GlobalEscapeCapability::WindowFallbackOnly {
                reason: "در نشست غیرگرافیکی (headless/unknown) شنود سراسری کلید Esc فعال نیست."
                    .to_string(),
            }
        }
    }
}

/// Pure parser for `xinput test-xi2 --root` lines tracking X11 Escape (`detail: 9`) transitions.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct XinputXi2EscapeParser {
    current_event_down: Option<bool>,
}

impl XinputXi2EscapeParser {
    /// Standard X11/evdev keycode for the Escape key in `xinput test-xi2`.
    pub const X11_ESCAPE_KEYCODE: u32 = 9;

    pub const fn new() -> Self {
        Self {
            current_event_down: None,
        }
    }

    /// Feed a single output line from `xinput test-xi2 --root`.
    ///
    /// Returns `Some(true)` on Escape key press, `Some(false)` on Escape key release,
    /// and `None` for all other lines.
    pub fn feed_line(&mut self, line: &str) -> Option<bool> {
        let trimmed = line.trim();
        if trimmed.starts_with("EVENT type") {
            if trimmed.contains("(RawKeyPress)") {
                self.current_event_down = Some(true);
            } else if trimmed.contains("(RawKeyRelease)") {
                self.current_event_down = Some(false);
            } else {
                self.current_event_down = None;
            }
            return None;
        }

        if let Some(rest) = trimmed.strip_prefix("detail:") {
            let event_down = self.current_event_down.take()?;
            let keycode = rest.trim().parse::<u32>().ok()?;
            if keycode == Self::X11_ESCAPE_KEYCODE {
                return Some(event_down);
            }
        }

        None
    }
}

/// Background monitor invoking a callback on each OS-wide Escape key press (rising edge).
///
/// Always degrades cleanly to idle `WindowFallbackOnly` mode when a native hook is not
/// available, never spawns failing subprocess loops, and joins its worker thread cleanly
/// on [`Self::stop`] and [`Drop`].
pub struct GlobalEscapeMonitor {
    capability: GlobalEscapeCapability,
    running: Arc<AtomicBool>,
    stop_flag: Arc<AtomicBool>,
    worker: Option<JoinHandle<()>>,
    platform_stop: PlatformStopHandle,
}

impl std::fmt::Debug for GlobalEscapeMonitor {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("GlobalEscapeMonitor")
            .field("capability", &self.capability)
            .field("running", &self.is_running())
            .finish()
    }
}

#[cfg(target_os = "windows")]
struct PlatformStopHandle {
    wake: Arc<(std::sync::Mutex<bool>, std::sync::Condvar)>,
}

#[cfg(target_os = "windows")]
impl PlatformStopHandle {
    fn signal(&self) {
        let (lock, cvar) = &*self.wake;
        if let Ok(mut stopped) = lock.lock() {
            *stopped = true;
            cvar.notify_all();
        }
    }
}

#[cfg(target_os = "linux")]
struct PlatformStopHandle {
    child: Arc<std::sync::Mutex<Option<std::process::Child>>>,
}

#[cfg(target_os = "linux")]
impl PlatformStopHandle {
    fn signal(&self) {
        if let Ok(mut guard) = self.child.lock() {
            if let Some(child) = guard.as_mut() {
                let _ = child.kill();
            }
        }
    }
}

#[cfg(not(any(target_os = "windows", target_os = "linux")))]
struct PlatformStopHandle;

#[cfg(not(any(target_os = "windows", target_os = "linux")))]
impl PlatformStopHandle {
    fn signal(&self) {}
}

impl GlobalEscapeMonitor {
    /// Start monitoring Escape key presses globally if supported by the current OS/session.
    ///
    /// On Windows, polls `GetAsyncKeyState(VK_ESCAPE)` every `poll_interval_ms` (clamped to
    /// at least `5ms`). On Linux X11 with `xinput`, streams `xinput test-xi2 --root` events.
    /// Otherwise enters idle `WindowFallbackOnly` mode without spawning any thread or process.
    pub fn start<F>(poll_interval_ms: u64, on_escape_press: F) -> Self
    where
        F: Fn() + Send + 'static,
    {
        let capability = probe_global_escape_capability();
        let running = Arc::new(AtomicBool::new(false));
        let stop_flag = Arc::new(AtomicBool::new(false));

        #[cfg(target_os = "windows")]
        {
            let wake = Arc::new((std::sync::Mutex::new(false), std::sync::Condvar::new()));
            let interval = std::time::Duration::from_millis(poll_interval_ms.max(5));
            let worker = spawn_windows_monitor(
                interval,
                Arc::clone(&running),
                Arc::clone(&stop_flag),
                Arc::clone(&wake),
                on_escape_press,
            );
            Self {
                capability,
                running,
                stop_flag,
                worker: Some(worker),
                platform_stop: PlatformStopHandle { wake },
            }
        }

        #[cfg(target_os = "linux")]
        {
            let _ = poll_interval_ms;
            let child_slot: Arc<std::sync::Mutex<Option<std::process::Child>>> =
                Arc::new(std::sync::Mutex::new(None));
            let worker = if matches!(capability, GlobalEscapeCapability::NativeOsHook { .. }) {
                spawn_linux_xinput_monitor(
                    Arc::clone(&running),
                    Arc::clone(&stop_flag),
                    Arc::clone(&child_slot),
                    on_escape_press,
                )
            } else {
                let _ = on_escape_press;
                None
            };
            Self {
                capability,
                running,
                stop_flag,
                worker,
                platform_stop: PlatformStopHandle { child: child_slot },
            }
        }

        #[cfg(not(any(target_os = "windows", target_os = "linux")))]
        {
            let _ = (poll_interval_ms, on_escape_press);
            Self {
                capability,
                running,
                stop_flag,
                worker: None,
                platform_stop: PlatformStopHandle,
            }
        }
    }

    /// Return the detected [`GlobalEscapeCapability`] for this monitor instance.
    pub fn capability(&self) -> &GlobalEscapeCapability {
        &self.capability
    }

    /// Return `true` if a background OS hook is currently active and running.
    pub fn is_running(&self) -> bool {
        self.running.load(Ordering::Acquire)
    }

    /// Stop the background monitor (if running) and join its worker thread cleanly.
    pub fn stop(&mut self) {
        self.stop_flag.store(true, Ordering::Release);
        self.platform_stop.signal();
        if let Some(handle) = self.worker.take() {
            let _ = handle.join();
        }
        self.running.store(false, Ordering::Release);
    }
}

impl Drop for GlobalEscapeMonitor {
    fn drop(&mut self) {
        self.stop();
    }
}

#[cfg(target_os = "windows")]
fn spawn_windows_monitor<F>(
    interval: std::time::Duration,
    running: Arc<AtomicBool>,
    stop_flag: Arc<AtomicBool>,
    wake: Arc<(std::sync::Mutex<bool>, std::sync::Condvar)>,
    on_escape_press: F,
) -> JoinHandle<()>
where
    F: Fn() + Send + 'static,
{
    use windows::Win32::UI::Input::KeyboardAndMouse::{GetAsyncKeyState, VK_ESCAPE};

    running.store(true, Ordering::Release);
    thread::Builder::new()
        .name("mana-global-esc-win32".to_string())
        .spawn(move || {
            let mut edge = RisingEdgeTracker::new();
            let (lock, cvar) = &*wake;
            while !stop_flag.load(Ordering::Acquire) {
                let state = unsafe { GetAsyncKeyState(i32::from(VK_ESCAPE.0)) };
                let is_down = (state as u16 & 0x8000) != 0;
                if edge.update(is_down) {
                    on_escape_press();
                }
                match lock.lock() {
                    Ok(guard) => {
                        if *guard {
                            break;
                        }
                        let _ = cvar.wait_timeout(guard, interval);
                    }
                    Err(_) => break,
                }
            }
            running.store(false, Ordering::Release);
        })
        .expect("failed to spawn windows global escape monitor thread")
}

#[cfg(target_os = "linux")]
fn spawn_linux_xinput_monitor<F>(
    running: Arc<AtomicBool>,
    stop_flag: Arc<AtomicBool>,
    child_slot: Arc<std::sync::Mutex<Option<std::process::Child>>>,
    on_escape_press: F,
) -> Option<JoinHandle<()>>
where
    F: Fn() + Send + 'static,
{
    use std::io::{BufRead, BufReader};
    use std::process::{Command, Stdio};

    let mut child = match Command::new("xinput")
        .args(["test-xi2", "--root"])
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
    {
        Ok(c) => c,
        Err(err) => {
            tracing::warn!(%err, "failed to spawn xinput test-xi2 --root; staying in fallback mode");
            return None;
        }
    };

    let Some(stdout) = child.stdout.take() else {
        let _ = child.kill();
        let _ = child.wait();
        return None;
    };

    if let Ok(mut guard) = child_slot.lock() {
        *guard = Some(child);
    }

    running.store(true, Ordering::Release);
    let thread_running = Arc::clone(&running);
    let thread_child_slot = Arc::clone(&child_slot);
    let handle = thread::Builder::new()
        .name("mana-global-esc-xinput".to_string())
        .spawn(move || {
            let mut parser = XinputXi2EscapeParser::new();
            let mut edge = RisingEdgeTracker::new();
            let mut reader = BufReader::new(stdout);
            let mut line = String::new();

            while !stop_flag.load(Ordering::Acquire) {
                line.clear();
                match reader.read_line(&mut line) {
                    Ok(0) => break,
                    Ok(_) => {
                        if let Some(is_down) = parser.feed_line(&line) {
                            if edge.update(is_down) {
                                on_escape_press();
                            }
                        }
                    }
                    Err(err) => {
                        tracing::debug!(%err, "xinput stdout read ended");
                        break;
                    }
                }
            }

            if let Ok(mut guard) = thread_child_slot.lock() {
                if let Some(mut c) = guard.take() {
                    let _ = c.kill();
                    let _ = c.wait();
                }
            }
            thread_running.store(false, Ordering::Release);
        });

    match handle {
        Ok(h) => Some(h),
        Err(err) => {
            tracing::warn!(%err, "failed to spawn xinput reader thread");
            if let Ok(mut guard) = child_slot.lock() {
                if let Some(mut c) = guard.take() {
                    let _ = c.kill();
                    let _ = c.wait();
                }
            }
            running.store(false, Ordering::Release);
            None
        }
    }
}
