pub mod commands;
pub mod dispatcher;
pub mod downloader;
pub mod settings;
pub mod sidecar;
pub mod tray;

use downloader::{default_catalog, ModelDownloader};
use mana_audio::{
    encode_pcm16_base64, AudioRuntimeController, KillSwitchDetector, PipelineConfig, PipelineEvent,
    SAMPLE_RATE,
};
use mana_platform::{
    probe_global_escape_capability, GlobalEscapeCapability, GlobalEscapeMonitor,
    MouseOverrideGuard, SystemBackend,
};
use mana_protocol::InterruptReason;
use settings::AppSettings;
use sidecar::{AudioActivitySink, SidecarSupervisor, EVENT_AUDIO_STATUS};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use tauri::{AppHandle, Emitter, Manager};
use tokio::sync::Mutex;

pub struct AppState {
    pub backend: Arc<dyn SystemBackend>,
    pub sidecar: SidecarSupervisor,
    pub downloader: ModelDownloader,
    pub settings: Arc<Mutex<AppSettings>>,
    pub listening: Arc<AtomicBool>,
    pub kill_switch: Arc<std::sync::Mutex<KillSwitchDetector>>,
    pub audio_runtime: Arc<AudioRuntimeController>,
    pub mouse_override: Arc<std::sync::Mutex<MouseOverrideGuard>>,
    pub escape_monitor: Arc<std::sync::Mutex<Option<GlobalEscapeMonitor>>>,
}

/// Starts the live background audio capture loop and wires events to `sidecar` and frontend.
/// Never panics on headless/mic-less machines; errors are captured in `AudioRuntimeStatus`.
pub async fn start_audio_capture(
    app: AppHandle,
    sidecar: SidecarSupervisor,
    audio_runtime: Arc<AudioRuntimeController>,
    listening: Arc<AtomicBool>,
    device_name: Option<String>,
) -> bool {
    let runtime_for_start = audio_runtime.clone();
    let app_for_cb = app.clone();
    let sidecar_for_cb = sidecar.clone();
    let runtime_for_cb = audio_runtime.clone();

    let result = tokio::task::spawn_blocking(move || {
        runtime_for_start.start_default(device_name, move |event| match event {
            PipelineEvent::WakeDetected(det) => {
                let sc = sidecar_for_cb.clone();
                let handle = app_for_cb.clone();
                let rt = runtime_for_cb.clone();
                tauri::async_runtime::spawn(async move {
                    let _ = sc
                        .send_wake_detected(det.wake_word, f64::from(det.confidence))
                        .await;
                    let _ = handle.emit(EVENT_AUDIO_STATUS, rt.status());
                });
            }
            PipelineEvent::BargeInDetected { .. } => {
                sidecar_for_cb.handle_pipeline_event(event);
                let _ = app_for_cb.emit(EVENT_AUDIO_STATUS, runtime_for_cb.status());
            }
            PipelineEvent::UtteranceCaptured {
                samples,
                pcm_base64,
                ..
            } => {
                let encoded = if pcm_base64.is_empty() {
                    encode_pcm16_base64(&samples)
                } else {
                    pcm_base64
                };
                let sc = sidecar_for_cb.clone();
                let handle = app_for_cb.clone();
                let rt = runtime_for_cb.clone();
                tauri::async_runtime::spawn(async move {
                    if let Err(err) = sc.send_utterance_audio_encoded(encoded, SAMPLE_RATE).await {
                        tracing::warn!("failed to forward captured utterance to sidecar: {err}");
                    }
                    let _ = handle.emit(EVENT_AUDIO_STATUS, rt.status());
                });
            }
            PipelineEvent::UtteranceTimeout { .. } | PipelineEvent::EndOfStream => {
                let _ = app_for_cb.emit(EVENT_AUDIO_STATUS, runtime_for_cb.status());
            }
        })
    })
    .await;

    let started = match result {
        Ok(Ok(())) => true,
        Ok(Err(err)) => {
            tracing::warn!("live audio capture unavailable: {err}");
            false
        }
        Err(err) => {
            tracing::warn!("audio startup task failed: {err}");
            false
        }
    };

    listening.store(started, Ordering::SeqCst);
    let _ = app.emit("listening-changed", started);
    let _ = app.emit(EVENT_AUDIO_STATUS, audio_runtime.status());
    started
}

/// Stops the live background audio capture loop and emits updated status events.
pub fn stop_audio_capture(
    app: &AppHandle,
    audio_runtime: &AudioRuntimeController,
    listening: &AtomicBool,
) {
    audio_runtime.stop();
    listening.store(false, Ordering::SeqCst);
    let _ = app.emit("listening-changed", false);
    let _ = app.emit(EVENT_AUDIO_STATUS, audio_runtime.status());
}

pub(crate) fn shutdown_input_guards(state: &AppState) {
    state.audio_runtime.stop();
    if let Ok(mut guard) = state.mouse_override.lock() {
        guard.end_workflow();
    }
    if let Ok(mut slot) = state.escape_monitor.lock() {
        if let Some(mut monitor) = slot.take() {
            monitor.stop();
        }
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let _ = tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env()
                .unwrap_or_else(|_| tracing_subscriber::EnvFilter::new("info")),
        )
        .try_init();

    let initial_settings = settings::load_settings();
    let show_onboarding_on_launch = !initial_settings.onboarding_completed;

    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            tray::open_main_window(app, "settings");
        }))
        .plugin(tauri_plugin_autostart::init(
            tauri_plugin_autostart::MacosLauncher::LaunchAgent,
            Some(vec!["--minimized"]),
        ))
        .plugin(tauri_plugin_updater::Builder::new().build())
        .setup(move |app| {
            let backend: Arc<dyn SystemBackend> = Arc::from(mana_platform::default_backend());
            let mouse_override = Arc::new(std::sync::Mutex::new(MouseOverrideGuard::new(
                initial_settings.mouse_override_config(),
            )));
            let sidecar = SidecarSupervisor::with_mouse_override(
                app.handle().clone(),
                backend.clone(),
                mouse_override.clone(),
            );
            let downloader = ModelDownloader::new(settings::models_dir(), default_catalog());
            let settings_arc = Arc::new(Mutex::new(initial_settings.clone()));
            let listening = Arc::new(AtomicBool::new(false));
            let kill_switch = Arc::new(std::sync::Mutex::new(KillSwitchDetector::new(
                initial_settings.kill_switch.clone(),
            )));
            let audio_runtime = Arc::new(AudioRuntimeController::new(PipelineConfig {
                barge_in: initial_settings.barge_in.clone(),
                ..Default::default()
            }));
            sidecar.set_activity_sink(Arc::new(AudioActivitySink::new(audio_runtime.clone())));

            let escape_cap = probe_global_escape_capability();
            let escape_monitor = if matches!(escape_cap, GlobalEscapeCapability::NativeOsHook { .. })
            {
                let ks = kill_switch.clone();
                let sc = sidecar.clone();
                Some(GlobalEscapeMonitor::start(25, move || {
                    let triggered = ks
                        .lock()
                        .map(|mut detector| detector.record_key("Escape"))
                        .unwrap_or(false);
                    if triggered {
                        let sup = sc.clone();
                        tauri::async_runtime::spawn(async move {
                            let _ = sup.send_interrupt(InterruptReason::EscDoubleTap).await;
                        });
                    }
                }))
            } else {
                tracing::info!("global escape monitor in window-fallback mode: {escape_cap:?}");
                None
            };
            let escape_monitor_arc = Arc::new(std::sync::Mutex::new(escape_monitor));

            app.manage(AppState {
                backend,
                sidecar: sidecar.clone(),
                downloader,
                settings: settings_arc,
                listening: listening.clone(),
                kill_switch,
                audio_runtime: audio_runtime.clone(),
                mouse_override,
                escape_monitor: escape_monitor_arc,
            });

            tray::setup_tray(app.handle())?;

            // Open the main window when launched interactively; autostart passes `--minimized`.
            // Note: never call `set_ignore_cursor_events(true)` on hidden GTK windows —
            // tao panics on unrealized Linux windows (window.window().unwrap()).
            let start_minimized = std::env::args().any(|a| a == "--minimized" || a == "--tray");
            if show_onboarding_on_launch {
                tray::open_main_window(app.handle(), "onboarding");
            } else if !start_minimized {
                tray::open_main_window(app.handle(), "settings");
            }

            // Spawn Python AI sidecar asynchronously so UI launches immediately.
            let cfg = initial_settings.clone();
            let sidecar_for_start = sidecar.clone();
            tauri::async_runtime::spawn(async move {
                if let Err(err) = sidecar_for_start.start(cfg).await {
                    tracing::warn!("initial sidecar start deferred: {err}");
                }
            });

            // Start live background audio capture gracefully (never fails app startup).
            if initial_settings.wake_word_enabled {
                let handle = app.handle().clone();
                let preferred_mic = {
                    let mic = initial_settings.microphone.trim();
                    if mic.is_empty() || mic.eq_ignore_ascii_case("default") {
                        None
                    } else {
                        Some(mic.to_string())
                    }
                };
                tauri::async_runtime::spawn(async move {
                    let _ = start_audio_capture(
                        handle,
                        sidecar,
                        audio_runtime,
                        listening,
                        preferred_mic,
                    )
                    .await;
                });
            }

            Ok(())
        })
        .on_window_event(|window, event| {
            // Hide main settings window to tray instead of quitting the assistant.
            if window.label() == "main" {
                if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                    let _ = window.hide();
                    api.prevent_close();
                }
            }
        })
        .invoke_handler(tauri::generate_handler![
            commands::get_system_status,
            commands::list_microphones,
            commands::get_settings,
            commands::save_settings,
            commands::send_text_command,
            commands::respond_confirmation,
            commands::toggle_listening,
            commands::list_models,
            commands::download_model,
            commands::pause_download,
            commands::restart_sidecar,
            commands::test_wake_word,
            commands::clear_visual_annotations,
            commands::trigger_interrupt,
            commands::record_kill_switch_key,
            commands::get_mcp_status,
            commands::list_mcp_tools,
            commands::get_audio_runtime_status,
            commands::get_input_guard_status,
        ])
        .build(tauri::generate_context!())
        .expect("error while building Mana Tauri application");

    app.run(|app_handle, event| {
        if let tauri::RunEvent::Exit = event {
            let state = app_handle.state::<AppState>();
            shutdown_input_guards(&state);
            let sup = state.sidecar.clone();
            tauri::async_runtime::block_on(async move {
                sup.shutdown().await;
            });
        }
    });
}
