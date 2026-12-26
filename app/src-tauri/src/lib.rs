pub mod commands;
pub mod dispatcher;
pub mod downloader;
pub mod settings;
pub mod sidecar;
pub mod tray;

use downloader::{default_catalog, ModelDownloader};
use mana_audio::KillSwitchDetector;
use mana_platform::SystemBackend;
use settings::AppSettings;
use sidecar::{SidecarSupervisor, VISUAL_GUIDE_WINDOW};
use std::sync::atomic::AtomicBool;
use std::sync::Arc;
use tauri::Manager;
use tokio::sync::Mutex;

pub struct AppState {
    pub backend: Arc<dyn SystemBackend>,
    pub sidecar: SidecarSupervisor,
    pub downloader: ModelDownloader,
    pub settings: Arc<Mutex<AppSettings>>,
    pub listening: Arc<AtomicBool>,
    pub kill_switch: Arc<std::sync::Mutex<KillSwitchDetector>>,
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
            Some(vec![]),
        ))
        .plugin(tauri_plugin_updater::Builder::new().build())
        .setup(move |app| {
            let backend: Arc<dyn SystemBackend> = Arc::from(mana_platform::default_backend());
            let sidecar = SidecarSupervisor::new(app.handle().clone(), backend.clone());
            let downloader = ModelDownloader::new(settings::models_dir(), default_catalog());
            let settings_arc = Arc::new(Mutex::new(initial_settings.clone()));
            let listening = Arc::new(AtomicBool::new(false));
            let kill_switch = Arc::new(std::sync::Mutex::new(KillSwitchDetector::new(
                initial_settings.kill_switch.clone(),
            )));

            app.manage(AppState {
                backend,
                sidecar: sidecar.clone(),
                downloader,
                settings: settings_arc,
                listening,
                kill_switch,
            });

            // Keep the visual-guide overlay click-through until a dry_run_click card arrives.
            if let Some(guide) = app.get_webview_window(VISUAL_GUIDE_WINDOW) {
                let _ = guide.set_ignore_cursor_events(true);
            }

            tray::setup_tray(app.handle())?;

            // Show main window on first run; otherwise keep app quiet in system tray.
            if show_onboarding_on_launch {
                tray::open_main_window(app.handle(), "onboarding");
            }

            // Spawn Python AI sidecar asynchronously so UI launches immediately.
            let cfg = initial_settings.clone();
            tauri::async_runtime::spawn(async move {
                if let Err(err) = sidecar.start(cfg).await {
                    tracing::warn!("initial sidecar start deferred: {err}");
                }
            });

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
        ])
        .build(tauri::generate_context!())
        .expect("error while building Mana Tauri application");

    app.run(|app_handle, event| {
        if let tauri::RunEvent::Exit = event {
            let state = app_handle.state::<AppState>();
            let sup = state.sidecar.clone();
            tauri::async_runtime::block_on(async move {
                sup.shutdown().await;
            });
        }
    });
}
