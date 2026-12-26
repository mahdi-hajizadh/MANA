use crate::dispatcher::{dispatch_tool_with_guard, input_guard_now_ms};
use crate::settings::AppSettings;
use mana_audio::{AssistantActivity, AudioRuntimeController, PipelineEvent};
use mana_platform::{CursorPosition, MouseOverrideGuard, SystemBackend};
use mana_protocol::{
    decode_line, encode_line, error_codes, methods, ConfirmResponseParams, GuiWorkflowPhase,
    GuiWorkflowProgressParams, HardwareInfo, HealthParams, HealthResult, InterruptParams,
    InterruptReason, InterruptResult, JsonRpcError, JsonRpcNotification, JsonRpcRequest,
    JsonRpcResponse, ListMcpToolsParams, ListMcpToolsResult, McpStatusParams, McpStatusResult,
    OverlayState, OverlayStateParams, ProviderInfo, RpcMessage, ShutdownParams, SpeakParams,
    ToolCallParams, TranscriptParams, UtteranceAudioParams, UtteranceAudioResult,
    VisualAnnotationKind, VisualAnnotationOp, VisualAnnotationParams, WakeDetectedParams,
};
use serde::{Deserialize, Serialize};
use serde_json::json;
use std::collections::HashMap;
use std::path::{Path, PathBuf};
use std::process::Stdio;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Arc;
use std::time::Duration;
use tauri::{AppHandle, Emitter, Manager};
use tokio::io::{AsyncBufReadExt, AsyncWriteExt, BufReader};
use tokio::process::{Child, ChildStdin, Command};
use tokio::sync::{oneshot, Mutex};

const MAX_AUTO_RESTARTS: u32 = 5;
const INTERRUPT_TIMEOUT: Duration = Duration::from_secs(2);
const MOUSE_OVERRIDE_POLL_INTERVAL_MS: u64 = 60;

pub const VISUAL_GUIDE_WINDOW: &str = "visual-guide";
pub const EVENT_VISUAL_ANNOTATION: &str = "visual-annotation";
pub const EVENT_INTERRUPT: &str = "interrupt";
pub const EVENT_BARGE_IN: &str = "barge-in";
pub const EVENT_KILL_SWITCH: &str = "kill-switch";
pub const EVENT_GUI_WORKFLOW_PROGRESS: &str = "gui-workflow-progress";
pub const EVENT_AUDIO_STATUS: &str = "audio-status";

/// Event payload emitted to frontend windows when barge-in or kill switch fires.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct InterruptEventPayload {
    pub reason: InterruptReason,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub message_fa: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub overlay_state: Option<OverlayState>,
    pub cleared_annotations: bool,
}

/// Optional sink forwarding [`AssistantActivity`] transitions into a live
/// `mana_audio::AudioPipeline` handle.
pub trait ActivitySink: Send + Sync {
    fn set_activity(&self, activity: AssistantActivity);
}

/// Bridges [`SidecarSupervisor`] activity updates directly into [`AudioRuntimeController`].
pub struct AudioActivitySink {
    controller: Arc<AudioRuntimeController>,
}

impl AudioActivitySink {
    pub fn new(controller: Arc<AudioRuntimeController>) -> Self {
        Self { controller }
    }
}

impl ActivitySink for AudioActivitySink {
    fn set_activity(&self, activity: AssistantActivity) {
        self.controller.set_assistant_activity(activity);
    }
}

/// Returns `true` when the mouse-override guard should be armed for `phase`,
/// and `false` when it must be disarmed (including `WaitingConfirm` so the
/// user can move the mouse freely to click Approve/Cancel).
pub fn should_arm_mouse_override(phase: GuiWorkflowPhase) -> bool {
    matches!(
        phase,
        GuiWorkflowPhase::Observing | GuiWorkflowPhase::Planning | GuiWorkflowPhase::Executing
    )
}

/// Applies a `gui_workflow_progress` phase transition to `guard`.
///
/// Returns:
/// - `Some(true)` if the guard transitioned from inactive -> active
/// - `Some(false)` if the guard transitioned from active -> inactive
/// - `None` if active state did not change
pub fn apply_workflow_phase_to_guard(
    guard: &mut MouseOverrideGuard,
    phase: GuiWorkflowPhase,
    cursor_provider: impl FnOnce() -> Option<CursorPosition>,
) -> Option<bool> {
    let was_active = guard.is_active();
    if should_arm_mouse_override(phase) {
        if !was_active {
            if let Some(cursor) = cursor_provider() {
                guard.begin_workflow(cursor);
                return Some(true);
            }
        }
        None
    } else if was_active {
        guard.end_workflow();
        Some(false)
    } else {
        None
    }
}

/// Maps a sidecar [`OverlayState`] into `mana-audio`'s [`AssistantActivity`].
pub fn overlay_state_to_activity(state: OverlayState) -> AssistantActivity {
    match state {
        OverlayState::Speaking => AssistantActivity::Speaking,
        OverlayState::Listening => AssistantActivity::Listening,
        OverlayState::Thinking | OverlayState::Confirm => AssistantActivity::Acting,
        OverlayState::Idle | OverlayState::Error => AssistantActivity::Idle,
    }
}

/// Target overlay state for each [`InterruptReason`].
pub fn default_overlay_state_for_interrupt(reason: InterruptReason) -> OverlayState {
    match reason {
        InterruptReason::BargeIn => OverlayState::Listening,
        InterruptReason::KillSwitch
        | InterruptReason::UserCancel
        | InterruptReason::EscDoubleTap
        | InterruptReason::MouseOverride => OverlayState::Idle,
    }
}

/// Human-readable Persian status message for an interrupt reason.
pub fn interrupt_message_fa(reason: InterruptReason) -> &'static str {
    match reason {
        InterruptReason::BargeIn => "در حال گوش دادن به شما…",
        InterruptReason::EscDoubleTap => "توقف فوری فعال شد (Esc×2).",
        InterruptReason::MouseOverride => "حرکت دستی ماوس تشخیص داده شد — کنترل به شما برگشت.",
        InterruptReason::KillSwitch => "توقف فوری فعال شد.",
        InterruptReason::UserCancel => "عملیات متوقف شد.",
    }
}

/// Tracks active visual annotations so cursor click-through state stays accurate
/// across `show`, `append`, partial `clear`, and full `clear` operations.
#[derive(Debug, Default)]
pub struct VisualAnnotationTracker {
    active: HashMap<String, VisualAnnotationKind>,
}

impl VisualAnnotationTracker {
    pub fn apply(&mut self, params: &VisualAnnotationParams) {
        match params.op {
            VisualAnnotationOp::Show => {
                self.active.clear();
                for item in &params.annotations {
                    self.active.insert(item.id.clone(), item.kind);
                }
            }
            VisualAnnotationOp::Append => {
                for item in &params.annotations {
                    self.active.insert(item.id.clone(), item.kind);
                }
            }
            VisualAnnotationOp::Clear => {
                if let Some(ids) = params.clear_ids.as_ref().filter(|ids| !ids.is_empty()) {
                    for id in ids {
                        self.active.remove(id);
                    }
                } else {
                    self.active.clear();
                }
            }
        }
    }

    pub fn clear_all(&mut self) {
        self.active.clear();
    }

    pub fn is_empty(&self) -> bool {
        self.active.is_empty()
    }

    pub fn has_interactive(&self) -> bool {
        self.active
            .values()
            .any(|kind| matches!(kind, VisualAnnotationKind::DryRunClick))
    }

    /// Returns `true` when the transparent overlay should pass mouse clicks
    /// through to underlying windows (no `dry_run_click` approval card active).
    pub fn should_ignore_cursor_events(&self) -> bool {
        !self.has_interactive()
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SidecarHealth {
    pub running: bool,
    pub status: String,
    pub sidecar_version: Option<String>,
    pub protocol_version: Option<String>,
    pub last_error: Option<String>,
    pub restart_count: u32,
    pub providers: Option<ProviderInfo>,
}

impl Default for SidecarHealth {
    fn default() -> Self {
        Self {
            running: false,
            status: "stopped".to_string(),
            sidecar_version: None,
            protocol_version: None,
            last_error: None,
            restart_count: 0,
            providers: None,
        }
    }
}

#[derive(Debug, Clone)]
pub enum SidecarLaunchSpec {
    Packaged(PathBuf),
    DevPython { repo_root: PathBuf },
}

/// Resolves the packaged `mana-sidecar` binary or falls back to
/// `python3 -m mana_sidecar` from the monorepo `sidecar/` directory.
pub fn resolve_launch_spec(resource_dir: Option<&Path>) -> SidecarLaunchSpec {
    if let Some(dir) = resource_dir {
        let exe_name = if cfg!(windows) {
            "mana-sidecar.exe"
        } else {
            "mana-sidecar"
        };
        let direct = dir.join(exe_name);
        if direct.is_file() {
            return SidecarLaunchSpec::Packaged(direct);
        }
        let nested = dir.join("binaries").join(exe_name);
        if nested.is_file() {
            return SidecarLaunchSpec::Packaged(nested);
        }
    }

    if let Ok(current_exe) = std::env::current_exe() {
        if let Some(parent) = current_exe.parent() {
            let sibling = parent.join(if cfg!(windows) {
                "mana-sidecar.exe"
            } else {
                "mana-sidecar"
            });
            if sibling.is_file() {
                return SidecarLaunchSpec::Packaged(sibling);
            }
        }
    }

    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let repo_root = manifest_dir
        .parent()
        .and_then(Path::parent)
        .map(Path::to_path_buf)
        .unwrap_or(manifest_dir);
    SidecarLaunchSpec::DevPython { repo_root }
}

type PendingMap = HashMap<String, oneshot::Sender<Result<JsonRpcResponse, String>>>;

struct SidecarInner {
    child: Option<Child>,
    stdin: Option<ChildStdin>,
    pending: PendingMap,
    health: SidecarHealth,
    hardware: Option<HardwareInfo>,
    shutting_down: bool,
}

#[derive(Clone)]
pub struct SidecarSupervisor {
    app: AppHandle,
    backend: Arc<dyn SystemBackend>,
    inner: Arc<Mutex<SidecarInner>>,
    next_id: Arc<AtomicU64>,
    supervising: Arc<AtomicBool>,
    annotations: Arc<std::sync::Mutex<VisualAnnotationTracker>>,
    activity: Arc<std::sync::Mutex<AssistantActivity>>,
    activity_sink: Arc<std::sync::Mutex<Option<Arc<dyn ActivitySink>>>>,
    mouse_override: Arc<std::sync::Mutex<MouseOverrideGuard>>,
    mouse_poll_running: Arc<AtomicBool>,
}

impl SidecarSupervisor {
    pub fn new(app: AppHandle, backend: Arc<dyn SystemBackend>) -> Self {
        Self::with_mouse_override(
            app,
            backend,
            Arc::new(std::sync::Mutex::new(MouseOverrideGuard::default())),
        )
    }

    pub fn with_mouse_override(
        app: AppHandle,
        backend: Arc<dyn SystemBackend>,
        mouse_override: Arc<std::sync::Mutex<MouseOverrideGuard>>,
    ) -> Self {
        Self {
            app,
            backend,
            inner: Arc::new(Mutex::new(SidecarInner {
                child: None,
                stdin: None,
                pending: HashMap::new(),
                health: SidecarHealth::default(),
                hardware: None,
                shutting_down: false,
            })),
            next_id: Arc::new(AtomicU64::new(1)),
            supervising: Arc::new(AtomicBool::new(false)),
            annotations: Arc::new(std::sync::Mutex::new(VisualAnnotationTracker::default())),
            activity: Arc::new(std::sync::Mutex::new(AssistantActivity::Idle)),
            activity_sink: Arc::new(std::sync::Mutex::new(None)),
            mouse_override,
            mouse_poll_running: Arc::new(AtomicBool::new(false)),
        }
    }

    fn handle_gui_workflow_progress(&self, params: &GuiWorkflowProgressParams) {
        let transition = self.mouse_override.lock().ok().and_then(|mut guard| {
            apply_workflow_phase_to_guard(&mut guard, params.phase, || {
                self.backend.get_cursor_position().ok()
            })
        });
        if matches!(transition, Some(true)) {
            let enabled = self
                .mouse_override
                .lock()
                .map(|g| g.config().enabled)
                .unwrap_or(false);
            if enabled {
                self.ensure_mouse_override_poll_loop();
            }
        }
    }

    fn ensure_mouse_override_poll_loop(&self) {
        if self.mouse_poll_running.swap(true, Ordering::SeqCst) {
            return;
        }
        let sup = self.clone();
        tauri::async_runtime::spawn(async move {
            loop {
                tokio::time::sleep(Duration::from_millis(MOUSE_OVERRIDE_POLL_INTERVAL_MS)).await;
                let (active, enabled) = match sup.mouse_override.lock() {
                    Ok(g) => (g.is_active(), g.config().enabled),
                    Err(_) => (false, false),
                };
                if !active || !enabled {
                    sup.mouse_poll_running.store(false, Ordering::SeqCst);
                    let recheck = sup
                        .mouse_override
                        .lock()
                        .map(|g| g.is_active() && g.config().enabled)
                        .unwrap_or(false);
                    if recheck && !sup.mouse_poll_running.swap(true, Ordering::SeqCst) {
                        continue;
                    }
                    break;
                }
                let backend = sup.backend.clone();
                let pos =
                    match tokio::task::spawn_blocking(move || backend.get_cursor_position()).await {
                        Ok(Ok(p)) => p,
                        _ => continue,
                    };
                let fired = sup
                    .mouse_override
                    .lock()
                    .ok()
                    .and_then(|mut g| g.check_cursor(pos, input_guard_now_ms()));
                if let Some(ev) = fired {
                    tracing::info!(
                        "mouse override detected: expected=({}, {}), actual=({}, {}), dist={}px",
                        ev.expected.x,
                        ev.expected.y,
                        ev.actual.x,
                        ev.actual.y,
                        ev.distance_px
                    );
                    sup.mouse_poll_running.store(false, Ordering::SeqCst);
                    let _ = sup.send_interrupt(InterruptReason::MouseOverride).await;
                    break;
                }
            }
        });
    }

    pub fn set_activity_sink(&self, sink: Arc<dyn ActivitySink>) {
        if let Ok(mut slot) = self.activity_sink.lock() {
            *slot = Some(sink);
        }
    }

    pub fn assistant_activity(&self) -> AssistantActivity {
        self.activity
            .lock()
            .map(|g| *g)
            .unwrap_or(AssistantActivity::Idle)
    }

    fn set_assistant_activity(&self, next: AssistantActivity) {
        if let Ok(mut guard) = self.activity.lock() {
            *guard = next;
        }
        let sink = self.activity_sink.lock().ok().and_then(|g| g.clone());
        if let Some(sink) = sink {
            sink.set_activity(next);
        }
    }

    /// Forwards [`PipelineEvent::BargeInDetected`] into an immediate interrupt.
    pub fn handle_pipeline_event(&self, event: PipelineEvent) {
        if let PipelineEvent::BargeInDetected {
            peak_rms,
            speech_frames,
        } = event
        {
            tracing::info!(
                "barge-in detected (peak_rms={peak_rms:.3}, speech_frames={speech_frames})"
            );
            let sup = self.clone();
            tauri::async_runtime::spawn(async move {
                let _ = sup.send_interrupt(InterruptReason::BargeIn).await;
            });
        }
    }

    pub async fn health(&self) -> SidecarHealth {
        self.inner.lock().await.health.clone()
    }

    pub async fn hardware(&self) -> Option<HardwareInfo> {
        self.inner.lock().await.hardware.clone()
    }

    fn alloc_id(&self, prefix: &str) -> String {
        let n = self.next_id.fetch_add(1, Ordering::Relaxed);
        format!("{prefix}-{n:04}")
    }

    pub async fn start(&self, settings: AppSettings) -> Result<(), String> {
        {
            let mut st = self.inner.lock().await;
            st.shutting_down = false;
            if st.child.is_some() {
                return Ok(());
            }
        }

        self.spawn_once(settings.clone()).await?;
        let _ = self.send_config_update(&settings).await;

        if !self.supervising.swap(true, Ordering::SeqCst) {
            let sup = self.clone();
            tokio::spawn(async move {
                sup.monitor_loop(settings).await;
            });
        }
        Ok(())
    }

    async fn spawn_once(&self, _settings: AppSettings) -> Result<(), String> {
        let resource_dir = self.app.path().resource_dir().ok();
        let spec = resolve_launch_spec(resource_dir.as_deref());

        let mut cmd = match spec {
            SidecarLaunchSpec::Packaged(path) => {
                tracing::info!("spawning packaged sidecar: {}", path.display());
                Command::new(path)
            }
            SidecarLaunchSpec::DevPython { repo_root } => {
                let python = if cfg!(windows) { "python" } else { "python3" };
                let sidecar_dir = repo_root.join("sidecar");
                tracing::info!(
                    "spawning dev python sidecar from {}",
                    sidecar_dir.display()
                );
                let mut c = Command::new(python);
                c.args(["-m", "mana_sidecar"]);
                if sidecar_dir.is_dir() {
                    let existing = std::env::var("PYTHONPATH").unwrap_or_default();
                    let sep = if cfg!(windows) { ";" } else { ":" };
                    let merged = if existing.is_empty() {
                        sidecar_dir.to_string_lossy().into_owned()
                    } else {
                        format!("{}{sep}{existing}", sidecar_dir.display())
                    };
                    c.env("PYTHONPATH", merged);
                }
                c
            }
        };

        cmd.env("PYTHONUTF8", "1")
            .env("PYTHONIOENCODING", "utf-8")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .kill_on_drop(true);

        let mut child = cmd
            .spawn()
            .map_err(|e| format!("failed to spawn sidecar process: {e}"))?;

        let stdin = child
            .stdin
            .take()
            .ok_or_else(|| "sidecar stdin pipe unavailable".to_string())?;
        let stdout = child
            .stdout
            .take()
            .ok_or_else(|| "sidecar stdout pipe unavailable".to_string())?;
        let stderr = child.stderr.take();

        {
            let mut st = self.inner.lock().await;
            st.child = Some(child);
            st.stdin = Some(stdin);
            st.health.running = true;
            st.health.status = "starting".to_string();
            st.health.last_error = None;
        }

        // Drain stderr exclusively to tracing logs.
        if let Some(stderr_pipe) = stderr {
            tokio::spawn(async move {
                let mut lines = BufReader::new(stderr_pipe).lines();
                while let Ok(Some(line)) = lines.next_line().await {
                    tracing::info!(target: "mana_sidecar", "{line}");
                }
            });
        }

        // Spawn stdout NDJSON reader loop.
        let sup = self.clone();
        tokio::spawn(async move {
            let mut lines = BufReader::new(stdout).lines();
            while let Ok(Some(line)) = lines.next_line().await {
                if line.trim().is_empty() {
                    continue;
                }
                sup.handle_stdout_line(&line).await;
            }
            sup.on_stdout_closed().await;
        });

        // Probe sidecar health immediately (best-effort if dev sidecar isn't ready yet).
        match tokio::time::timeout(Duration::from_secs(5), self.check_health()).await {
            Ok(Ok(res)) => {
                let mut st = self.inner.lock().await;
                st.health.running = true;
                st.health.status = res.status;
                st.health.sidecar_version = Some(res.sidecar_version);
                st.health.protocol_version = Some(res.protocol_version);
                st.health.providers = Some(res.providers);
                st.hardware = Some(res.hardware);
                Ok(())
            }
            Ok(Err(err)) => {
                let mut st = self.inner.lock().await;
                st.health.last_error = Some(err.clone());
                Err(err)
            }
            Err(_) => {
                let err = "sidecar health check timed out".to_string();
                let mut st = self.inner.lock().await;
                st.health.last_error = Some(err.clone());
                Err(err)
            }
        }
    }

    async fn on_stdout_closed(&self) {
        let mut st = self.inner.lock().await;
        st.stdin = None;
        st.health.running = false;
        if !st.shutting_down {
            st.health.status = "disconnected".to_string();
        }
        let pending = std::mem::take(&mut st.pending);
        for (_, tx) in pending {
            let _ = tx.send(Err("sidecar disconnected".to_string()));
        }
    }

    async fn monitor_loop(&self, settings: AppSettings) {
        let mut backoff_secs = 1u64;
        loop {
            tokio::time::sleep(Duration::from_secs(2)).await;

            let (should_restart, shutting_down, restarts) = {
                let mut st = self.inner.lock().await;
                if st.shutting_down {
                    (false, true, st.health.restart_count)
                } else if let Some(child) = st.child.as_mut() {
                    match child.try_wait() {
                        Ok(Some(status)) => {
                            st.child = None;
                            st.stdin = None;
                            st.health.running = false;
                            st.health.status = "crashed".to_string();
                            st.health.last_error = Some(format!("sidecar exited: {status}"));
                            (true, false, st.health.restart_count)
                        }
                        Ok(None) => {
                            backoff_secs = 1;
                            (false, false, st.health.restart_count)
                        }
                        Err(err) => {
                            st.health.last_error = Some(err.to_string());
                            (false, false, st.health.restart_count)
                        }
                    }
                } else {
                    (true, false, st.health.restart_count)
                }
            };

            if shutting_down {
                break;
            }
            if !should_restart {
                continue;
            }
            if restarts >= MAX_AUTO_RESTARTS {
                let mut st = self.inner.lock().await;
                st.health.status = "failed".to_string();
                st.health.last_error = Some(format!(
                    "sidecar exceeded max restart attempts ({MAX_AUTO_RESTARTS})"
                ));
                break;
            }

            tracing::warn!(
                "restarting sidecar in {backoff_secs}s (attempt {}/{MAX_AUTO_RESTARTS})",
                restarts + 1
            );
            tokio::time::sleep(Duration::from_secs(backoff_secs)).await;
            backoff_secs = (backoff_secs * 2).min(30);

            {
                let mut st = self.inner.lock().await;
                if st.shutting_down {
                    break;
                }
                st.health.restart_count += 1;
            }

            if let Err(err) = self.spawn_once(settings.clone()).await {
                tracing::error!("sidecar restart failed: {err}");
            } else {
                let _ = self.send_config_update(&settings).await;
            }
        }
        self.supervising.store(false, Ordering::SeqCst);
    }

    async fn handle_stdout_line(&self, line: &str) {
        let msg = match decode_line(line) {
            Ok(m) => m,
            Err(err) => {
                tracing::warn!("invalid NDJSON from sidecar: {err} (line: {line})");
                return;
            }
        };

        match msg {
            RpcMessage::Response(resp) => {
                let id_key = resp.id.to_string();
                let waiter = self.inner.lock().await.pending.remove(&id_key);
                if let Some(tx) = waiter {
                    let _ = tx.send(Ok(resp));
                }
            }
            RpcMessage::Notification(notif) => {
                self.handle_notification(notif).await;
            }
            RpcMessage::Request(req) => {
                self.handle_incoming_request(req).await;
            }
        }
    }

    async fn handle_notification(&self, notif: JsonRpcNotification) {
        match notif.method.as_str() {
            methods::OVERLAY_STATE => {
                if let Ok(params) = notif.parse_params::<OverlayStateParams>() {
                    self.set_assistant_activity(overlay_state_to_activity(params.state));
                    let _ = self.app.emit("overlay-state", &params);
                    self.sync_overlay_visibility(&params);
                }
            }
            methods::VISUAL_ANNOTATION => {
                match notif.parse_params::<VisualAnnotationParams>() {
                    Ok(params) => {
                        let (is_empty, ignore_cursor) = match self.annotations.lock() {
                            Ok(mut tracker) => {
                                tracker.apply(&params);
                                (tracker.is_empty(), tracker.should_ignore_cursor_events())
                            }
                            Err(_) => (
                                matches!(params.op, VisualAnnotationOp::Clear),
                                !params
                                    .annotations
                                    .iter()
                                    .any(|a| matches!(a.kind, VisualAnnotationKind::DryRunClick)),
                            ),
                        };
                        self.sync_visual_guide_window(is_empty, ignore_cursor);
                        let _ = self.app.emit(EVENT_VISUAL_ANNOTATION, &params);
                    }
                    Err(err) => {
                        tracing::warn!("invalid visual_annotation notification: {err}");
                    }
                }
            }
            methods::TRANSCRIPT => {
                if let Ok(params) = notif.parse_params::<TranscriptParams>() {
                    let _ = self.app.emit("transcript", &params);
                }
            }
            methods::CONFIRM_REQUEST => {
                let _ = self.app.emit("confirm-request", &notif.params);
                if let Some(win) = self.app.get_webview_window("overlay") {
                    let _ = win.show();
                }
            }
            methods::SPEAK => {
                if let Ok(params) = notif.parse_params::<SpeakParams>() {
                    let _ = self.app.emit("speak", &params);
                }
            }
            methods::GUI_WORKFLOW_PROGRESS => {
                match notif.parse_params::<GuiWorkflowProgressParams>() {
                    Ok(params) => {
                        self.handle_gui_workflow_progress(&params);
                        let _ = self.app.emit(EVENT_GUI_WORKFLOW_PROGRESS, &params);
                    }
                    Err(err) => {
                        tracing::warn!("invalid gui_workflow_progress notification: {err}");
                    }
                }
            }
            other => {
                tracing::debug!("unhandled sidecar notification: {other}");
            }
        }
    }

    async fn handle_incoming_request(&self, req: JsonRpcRequest) {
        match req.method.as_str() {
            methods::TOOL_CALL => {
                let parsed = req.parse_params::<ToolCallParams>();
                let resp = match parsed {
                    Ok(call) => {
                        let backend = self.backend.clone();
                        let mouse_override = self.mouse_override.clone();
                        let result = tokio::task::spawn_blocking(move || {
                            dispatch_tool_with_guard(&*backend, &call, Some(&mouse_override))
                        })
                        .await
                        .unwrap_or_else(|e| mana_protocol::ToolResultPayload {
                            call_id: "unknown".to_string(),
                            ok: false,
                            message_fa: format!("خطای داخلی اجرا: {e}"),
                            data: None,
                            error_code: Some(error_codes::INTERNAL_ERROR),
                        });
                        match JsonRpcResponse::ok_typed(req.id, &result) {
                            Ok(r) => r,
                            Err(e) => JsonRpcResponse::err(
                                "unknown",
                                JsonRpcError::new(error_codes::INTERNAL_ERROR, e.to_string()),
                            ),
                        }
                    }
                    Err(err) => JsonRpcResponse::err(
                        req.id,
                        JsonRpcError::new(err.error_code(), err.to_string()),
                    ),
                };
                let _ = self.write_message(&resp).await;
            }
            methods::CONFIRM_REQUEST => {
                let _ = self.app.emit("confirm-request", &req.params);
                if let Some(win) = self.app.get_webview_window("overlay") {
                    let _ = win.show();
                }
                let resp = JsonRpcResponse::ok(req.id, json!({ "displayed": true }));
                let _ = self.write_message(&resp).await;
            }
            other => {
                let resp = JsonRpcResponse::err(
                    req.id,
                    JsonRpcError::new(
                        error_codes::METHOD_NOT_FOUND,
                        format!("unknown host method: {other}"),
                    ),
                );
                let _ = self.write_message(&resp).await;
            }
        }
    }

    fn sync_overlay_visibility(&self, params: &OverlayStateParams) {
        let Some(win) = self.app.get_webview_window("overlay") else {
            return;
        };
        if matches!(params.state, OverlayState::Idle) {
            let _ = win.hide();
        } else {
            let _ = win.show();
        }
    }

    fn sync_visual_guide_window(&self, is_empty: bool, ignore_cursor_events: bool) {
        let Some(win) = self.app.get_webview_window(VISUAL_GUIDE_WINDOW) else {
            return;
        };
        if is_empty {
            // Only hide — calling set_ignore_cursor_events(true) on a hidden/unrealized
            // GTK window panics inside tao (`window.window().unwrap()`).
            let _ = win.hide();
            return;
        }
        if let Ok(Some(monitor)) = win.primary_monitor() {
            let _ = win.set_position(*monitor.position());
            let _ = win.set_size(*monitor.size());
        }
        // Show FIRST so GTK realizes the native GdkWindow before setting input region.
        let _ = win.show();
        if win.is_visible().unwrap_or(false) {
            let _ = win.set_ignore_cursor_events(ignore_cursor_events);
        }
    }

    /// Clears all active visual guide annotations and restores click-through hidden state.
    pub fn clear_visual_annotations(&self) {
        if let Ok(mut tracker) = self.annotations.lock() {
            tracker.clear_all();
        }
        self.sync_visual_guide_window(true, true);
        let clear = VisualAnnotationParams {
            op: VisualAnnotationOp::Clear,
            annotations: Vec::new(),
            clear_ids: None,
            screen_width: None,
            screen_height: None,
        };
        let _ = self.app.emit(EVENT_VISUAL_ANNOTATION, &clear);
    }

    async fn write_message<T: Serialize>(&self, message: &T) -> Result<(), String> {
        let line = encode_line(message).map_err(|e| e.to_string())?;
        let mut st = self.inner.lock().await;
        let stdin = st
            .stdin
            .as_mut()
            .ok_or_else(|| "sidecar stdin is not connected".to_string())?;
        stdin
            .write_all(line.as_bytes())
            .await
            .map_err(|e| format!("failed to write to sidecar stdin: {e}"))?;
        stdin
            .flush()
            .await
            .map_err(|e| format!("failed to flush sidecar stdin: {e}"))?;
        Ok(())
    }

    pub async fn send_request<P: Serialize, R: for<'de> Deserialize<'de>>(
        &self,
        method: &str,
        params: &P,
    ) -> Result<R, String> {
        self.send_request_with_timeout(method, params, Duration::from_secs(30))
            .await
    }

    pub async fn send_request_with_timeout<P: Serialize, R: for<'de> Deserialize<'de>>(
        &self,
        method: &str,
        params: &P,
        timeout: Duration,
    ) -> Result<R, String> {
        let id = self.alloc_id("req");
        let req = JsonRpcRequest::typed(id.as_str(), method, params).map_err(|e| e.to_string())?;
        let (tx, rx) = oneshot::channel();
        self.inner.lock().await.pending.insert(id.clone(), tx);

        if let Err(err) = self.write_message(&req).await {
            self.inner.lock().await.pending.remove(&id);
            return Err(err);
        }

        let resp = tokio::time::timeout(timeout, rx)
            .await
            .map_err(|_| {
                let sup = self.clone();
                let id_rm = id.clone();
                tokio::spawn(async move {
                    sup.inner.lock().await.pending.remove(&id_rm);
                });
                format!("request '{method}' timed out")
            })?
            .map_err(|_| format!("sidecar dropped response for '{method}'"))??;

        if let Some(err) = resp.error {
            return Err(format!("sidecar error ({}): {}", err.code, err.message));
        }
        resp.parse_result::<R>().map_err(|e| e.to_string())
    }

    pub async fn send_notification<P: Serialize>(
        &self,
        method: &str,
        params: &P,
    ) -> Result<(), String> {
        let notif = JsonRpcNotification::typed(method, params).map_err(|e| e.to_string())?;
        self.write_message(&notif).await
    }

    pub async fn check_health(&self) -> Result<HealthResult, String> {
        self.send_request(methods::HEALTH, &HealthParams {}).await
    }

    pub async fn send_config_update(&self, settings: &AppSettings) -> Result<(), String> {
        let params = settings.to_config_update();
        let _: mana_protocol::ConfigUpdateResult =
            self.send_request(methods::CONFIG_UPDATE, &params).await?;
        Ok(())
    }

    pub async fn send_text_command(&self, text: String) -> Result<UtteranceAudioResult, String> {
        let params = UtteranceAudioParams {
            utterance_id: self.alloc_id("utt"),
            sample_rate: 16_000,
            channels: 1,
            format: "pcm_s16le".to_string(),
            audio_base64: String::new(),
            text_override: Some(text),
        };
        self.send_request(methods::UTTERANCE_AUDIO, &params).await
    }

    pub async fn send_utterance_audio_encoded(
        &self,
        audio_base64: String,
        sample_rate: u32,
    ) -> Result<UtteranceAudioResult, String> {
        let params = UtteranceAudioParams {
            utterance_id: self.alloc_id("utt"),
            sample_rate,
            channels: 1,
            format: "pcm_s16le".to_string(),
            audio_base64,
            text_override: None,
        };
        self.send_request(methods::UTTERANCE_AUDIO, &params).await
    }

    pub async fn send_confirm_response(
        &self,
        confirm_id: String,
        approved: bool,
    ) -> Result<(), String> {
        let params = ConfirmResponseParams {
            confirm_id,
            approved,
        };
        self.send_notification(methods::CONFIRM_RESPONSE, &params)
            .await
    }

    pub async fn send_wake_detected(&self, wake_word: String, confidence: f64) -> Result<(), String> {
        let now_ms = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_millis() as u64)
            .unwrap_or(0);
        let params = WakeDetectedParams {
            wake_word,
            confidence,
            timestamp_ms: now_ms,
        };
        self.send_notification(methods::WAKE_DETECTED, &params).await
    }

    /// Triggers an immediate interrupt locally (clearing visual-guide overlay,
    /// updating assistant activity, emitting UI events) and sends `interrupt`
    /// to the Python sidecar.
    pub async fn send_interrupt(&self, reason: InterruptReason) -> InterruptResult {
        let next_state = default_overlay_state_for_interrupt(reason);
        let message_fa = interrupt_message_fa(reason).to_string();

        // Immediate local preemption before awaiting sidecar round-trip.
        if let Ok(mut guard) = self.mouse_override.lock() {
            guard.end_workflow();
        }
        self.clear_visual_annotations();
        self.set_assistant_activity(overlay_state_to_activity(next_state));

        let event_payload = InterruptEventPayload {
            reason,
            message_fa: Some(message_fa.clone()),
            overlay_state: Some(next_state),
            cleared_annotations: true,
        };
        let _ = self.app.emit(EVENT_INTERRUPT, &event_payload);
        match reason {
            InterruptReason::BargeIn => {
                let _ = self.app.emit(EVENT_BARGE_IN, &event_payload);
            }
            InterruptReason::KillSwitch
            | InterruptReason::EscDoubleTap
            | InterruptReason::MouseOverride => {
                let _ = self.app.emit(EVENT_KILL_SWITCH, &event_payload);
            }
            InterruptReason::UserCancel => {}
        }

        let overlay_params = OverlayStateParams {
            state: next_state,
            title: message_fa,
            body: String::new(),
            auto_hide_ms: None,
        };
        let _ = self.app.emit("overlay-state", &overlay_params);
        self.sync_overlay_visibility(&overlay_params);

        let params = InterruptParams {
            reason,
            cancel_tts: true,
            cancel_actions: true,
            clear_annotations: true,
            next_overlay_state: Some(next_state),
        };

        match self
            .send_request_with_timeout::<_, InterruptResult>(
                methods::INTERRUPT,
                &params,
                INTERRUPT_TIMEOUT,
            )
            .await
        {
            Ok(res) => res,
            Err(err) => {
                tracing::warn!("interrupt request fallback ({err}); sending notification");
                let _ = self.send_notification(methods::INTERRUPT, &params).await;
                InterruptResult {
                    interrupted: true,
                    reason,
                    cancelled_utterances: 0,
                    cancelled_actions: 0,
                    cleared_annotations: true,
                    overlay_state: next_state,
                }
            }
        }
    }

    pub async fn get_mcp_status(&self) -> Result<McpStatusResult, String> {
        self.send_request(methods::MCP_STATUS, &McpStatusParams {})
            .await
    }

    pub async fn list_mcp_tools(
        &self,
        server_id: Option<String>,
    ) -> Result<ListMcpToolsResult, String> {
        self.send_request(methods::LIST_MCP_TOOLS, &ListMcpToolsParams { server_id })
            .await
    }

    pub async fn restart(&self, settings: AppSettings) -> Result<(), String> {
        self.shutdown().await;
        {
            let mut st = self.inner.lock().await;
            st.shutting_down = false;
            st.health.restart_count = 0;
        }
        self.start(settings).await
    }

    pub async fn shutdown(&self) {
        if let Ok(mut guard) = self.mouse_override.lock() {
            guard.end_workflow();
        }
        {
            let mut st = self.inner.lock().await;
            st.shutting_down = true;
        }
        let _ = tokio::time::timeout(
            Duration::from_secs(2),
            self.send_request::<_, mana_protocol::ShutdownResult>(
                methods::SHUTDOWN,
                &ShutdownParams { timeout_ms: 2000 },
            ),
        )
        .await;

        let mut child_opt = {
            let mut st = self.inner.lock().await;
            st.stdin = None;
            st.health.running = false;
            st.health.status = "stopped".to_string();
            st.child.take()
        };

        if let Some(mut child) = child_opt.take() {
            let _ = tokio::time::timeout(Duration::from_secs(2), child.wait()).await;
            let _ = child.kill().await;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use mana_audio::KillSwitchDetector;
    use mana_protocol::VisualAnnotationItem;

    fn item(id: &str, kind: VisualAnnotationKind) -> VisualAnnotationItem {
        VisualAnnotationItem {
            id: id.to_string(),
            kind,
            x: 100.0,
            y: 200.0,
            width: Some(80.0),
            height: Some(32.0),
            screen_width: 1920,
            screen_height: 1080,
            normalized: false,
            label: Some("دکمه".to_string()),
            color: None,
            duration_ms: None,
            request_id: if matches!(kind, VisualAnnotationKind::DryRunClick) {
                Some("cfm-dry-1".to_string())
            } else {
                None
            },
            action_summary: None,
            risk_level: None,
        }
    }

    #[test]
    fn annotation_tracker_toggles_click_through_accurately() {
        let mut tracker = VisualAnnotationTracker::default();
        assert!(tracker.is_empty());
        assert!(tracker.should_ignore_cursor_events());

        // Passive guide stays click-through.
        tracker.apply(&VisualAnnotationParams {
            op: VisualAnnotationOp::Show,
            annotations: vec![
                item("box-1", VisualAnnotationKind::Box),
                item("lbl-1", VisualAnnotationKind::Label),
            ],
            clear_ids: None,
            screen_width: Some(1920),
            screen_height: Some(1080),
        });
        assert!(!tracker.is_empty());
        assert!(tracker.should_ignore_cursor_events());

        // Appending dry_run_click makes overlay interactive.
        tracker.apply(&VisualAnnotationParams {
            op: VisualAnnotationOp::Append,
            annotations: vec![item("dry-1", VisualAnnotationKind::DryRunClick)],
            clear_ids: None,
            screen_width: Some(1920),
            screen_height: Some(1080),
        });
        assert!(tracker.has_interactive());
        assert!(!tracker.should_ignore_cursor_events());

        // Partial clear removing only dry_run_click restores click-through while staying visible.
        tracker.apply(&VisualAnnotationParams {
            op: VisualAnnotationOp::Clear,
            annotations: Vec::new(),
            clear_ids: Some(vec!["dry-1".to_string()]),
            screen_width: None,
            screen_height: None,
        });
        assert!(!tracker.is_empty());
        assert!(tracker.should_ignore_cursor_events());

        // Full clear empties tracker.
        tracker.apply(&VisualAnnotationParams {
            op: VisualAnnotationOp::Clear,
            annotations: Vec::new(),
            clear_ids: None,
            screen_width: None,
            screen_height: None,
        });
        assert!(tracker.is_empty());
        assert!(tracker.should_ignore_cursor_events());
    }

    #[test]
    fn overlay_activity_and_interrupt_mappings() {
        assert_eq!(
            overlay_state_to_activity(OverlayState::Speaking),
            AssistantActivity::Speaking
        );
        assert_eq!(
            overlay_state_to_activity(OverlayState::Thinking),
            AssistantActivity::Acting
        );
        assert_eq!(
            overlay_state_to_activity(OverlayState::Confirm),
            AssistantActivity::Acting
        );
        assert_eq!(
            overlay_state_to_activity(OverlayState::Listening),
            AssistantActivity::Listening
        );
        assert_eq!(
            overlay_state_to_activity(OverlayState::Idle),
            AssistantActivity::Idle
        );
        assert_eq!(
            overlay_state_to_activity(OverlayState::Error),
            AssistantActivity::Idle
        );

        assert_eq!(
            default_overlay_state_for_interrupt(InterruptReason::BargeIn),
            OverlayState::Listening
        );
        assert_eq!(
            default_overlay_state_for_interrupt(InterruptReason::EscDoubleTap),
            OverlayState::Idle
        );
        assert_eq!(
            default_overlay_state_for_interrupt(InterruptReason::KillSwitch),
            OverlayState::Idle
        );
        assert_eq!(
            default_overlay_state_for_interrupt(InterruptReason::UserCancel),
            OverlayState::Idle
        );
        assert_eq!(
            default_overlay_state_for_interrupt(InterruptReason::MouseOverride),
            OverlayState::Idle
        );

        let mouse_msg = interrupt_message_fa(InterruptReason::MouseOverride);
        assert!(mouse_msg.contains("ماوس"));
        let payload = InterruptEventPayload {
            reason: InterruptReason::MouseOverride,
            message_fa: Some(mouse_msg.to_string()),
            overlay_state: Some(default_overlay_state_for_interrupt(
                InterruptReason::MouseOverride,
            )),
            cleared_annotations: true,
        };
        let encoded = serde_json::to_value(&payload).unwrap();
        assert_eq!(encoded["reason"], "mouse_override");
        assert_eq!(encoded["overlay_state"], "idle");
        assert_eq!(encoded["cleared_annotations"], true);
    }

    #[test]
    fn gui_workflow_phase_arms_and_disarms_mouse_override_safely() {
        use mana_platform::MouseOverrideConfig;

        let mut guard = MouseOverrideGuard::new(MouseOverrideConfig::default());
        assert!(!guard.is_active());

        // Observing arms the guard with the initial cursor position.
        assert_eq!(
            apply_workflow_phase_to_guard(&mut guard, GuiWorkflowPhase::Observing, || Some(
                CursorPosition { x: 100, y: 100 }
            )),
            Some(true)
        );
        assert!(guard.is_active());

        // Planning / Executing keep the guard armed without re-arming.
        assert_eq!(
            apply_workflow_phase_to_guard(&mut guard, GuiWorkflowPhase::Planning, || Some(
                CursorPosition { x: 999, y: 999 }
            )),
            None
        );
        assert!(guard.is_active());
        assert_eq!(
            apply_workflow_phase_to_guard(&mut guard, GuiWorkflowPhase::Executing, || Some(
                CursorPosition { x: 999, y: 999 }
            )),
            None
        );
        assert!(guard.is_active());

        // WaitingConfirm MUST disarm so the user can move the mouse freely to click Approve/Cancel.
        assert_eq!(
            apply_workflow_phase_to_guard(&mut guard, GuiWorkflowPhase::WaitingConfirm, || Some(
                CursorPosition { x: 100, y: 100 }
            )),
            Some(false)
        );
        assert!(!guard.is_active());
        assert!(guard
            .check_cursor(CursorPosition { x: 900, y: 800 }, 500)
            .is_none());

        // Resuming Executing after approval re-arms cleanly.
        assert_eq!(
            apply_workflow_phase_to_guard(&mut guard, GuiWorkflowPhase::Executing, || Some(
                CursorPosition { x: 250, y: 250 }
            )),
            Some(true)
        );
        assert!(guard.is_active());

        // All terminal phases disarm cleanly.
        for terminal in [
            GuiWorkflowPhase::Done,
            GuiWorkflowPhase::Cancelled,
            GuiWorkflowPhase::Stuck,
            GuiWorkflowPhase::Error,
        ] {
            guard.begin_workflow(CursorPosition { x: 200, y: 200 });
            assert_eq!(
                apply_workflow_phase_to_guard(&mut guard, terminal, || None),
                Some(false)
            );
            assert!(!guard.is_active(), "{terminal:?} must disarm mouse override");
        }

        // Unavailable cursor (e.g. headless Wayland) safely leaves guard inactive.
        assert_eq!(
            apply_workflow_phase_to_guard(&mut guard, GuiWorkflowPhase::Observing, || None),
            None
        );
        assert!(!guard.is_active());
    }

    #[test]
    fn audio_activity_sink_bridges_to_controller() {
        use mana_audio::PipelineConfig;

        let controller = Arc::new(AudioRuntimeController::new(PipelineConfig::default()));
        let sink = AudioActivitySink::new(controller.clone());

        sink.set_activity(overlay_state_to_activity(OverlayState::Speaking));
        assert_eq!(controller.status().activity, AssistantActivity::Speaking);

        sink.set_activity(overlay_state_to_activity(OverlayState::Thinking));
        assert_eq!(controller.status().activity, AssistantActivity::Acting);

        sink.set_activity(overlay_state_to_activity(OverlayState::Listening));
        assert_eq!(controller.status().activity, AssistantActivity::Listening);

        sink.set_activity(overlay_state_to_activity(OverlayState::Idle));
        assert_eq!(controller.status().activity, AssistantActivity::Idle);
    }

    #[test]
    fn kill_switch_detector_integrates_with_default_settings() {
        let cfg = AppSettings::default().kill_switch;
        let mut detector = KillSwitchDetector::new(cfg);

        assert!(!detector.record_key_at_ms("esc", 100));
        assert!(detector.record_key_at_ms("Escape", 500));

        // Expired window re-arms instead of triggering.
        assert!(!detector.record_key_at_ms("Escape", 1_000));
        assert!(!detector.record_key_at_ms("Escape", 2_000));
        assert!(detector.record_key_at_ms("Esc", 2_800));
    }
}
