use crate::AppState;
use mana_protocol::InterruptReason;
use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager};

pub const MENU_TOGGLE_LISTEN: &str = "toggle_listen";
pub const MENU_KILL_SWITCH: &str = "kill_switch";
pub const MENU_SETTINGS: &str = "open_settings";
pub const MENU_ONBOARDING: &str = "open_onboarding";
pub const MENU_QUIT: &str = "quit";

pub fn setup_tray(app: &AppHandle) -> tauri::Result<()> {
    let toggle = MenuItem::with_id(app, MENU_TOGGLE_LISTEN, "شروع/توقف شنیدن", true, None::<&str>)?;
    let kill_switch = MenuItem::with_id(
        app,
        MENU_KILL_SWITCH,
        "توقف فوری (Esc×2)",
        true,
        None::<&str>,
    )?;
    let settings = MenuItem::with_id(app, MENU_SETTINGS, "تنظیمات", true, None::<&str>)?;
    let onboarding = MenuItem::with_id(app, MENU_ONBOARDING, "راه‌اندازی اولیه", true, None::<&str>)?;
    let sep = PredefinedMenuItem::separator(app)?;
    let quit = MenuItem::with_id(app, MENU_QUIT, "خروج", true, None::<&str>)?;

    let menu = Menu::with_items(
        app,
        &[&toggle, &kill_switch, &settings, &onboarding, &sep, &quit],
    )?;

    let mut builder = TrayIconBuilder::new()
        .menu(&menu)
        .tooltip("مانا — دستیار صوتی فارسی")
        .show_menu_on_left_click(false)
        .on_menu_event(|app, event| match event.id.as_ref() {
            MENU_TOGGLE_LISTEN => {
                let handle = app.clone();
                tauri::async_runtime::spawn(async move {
                    let state = handle.state::<AppState>();
                    if state.audio_runtime.status().running {
                        crate::stop_audio_capture(
                            &handle,
                            &state.audio_runtime,
                            &state.listening,
                        );
                    } else {
                        let preferred_mic = {
                            let cfg = state.settings.lock().await;
                            let mic = cfg.microphone.trim();
                            if mic.is_empty() || mic.eq_ignore_ascii_case("default") {
                                None
                            } else {
                                Some(mic.to_string())
                            }
                        };
                        let _ = crate::start_audio_capture(
                            handle.clone(),
                            state.sidecar.clone(),
                            state.audio_runtime.clone(),
                            state.listening.clone(),
                            preferred_mic,
                        )
                        .await;
                    }
                });
            }
            MENU_KILL_SWITCH => {
                let handle = app.clone();
                tauri::async_runtime::spawn(async move {
                    let state = handle.state::<AppState>();
                    let _ = state
                        .sidecar
                        .send_interrupt(InterruptReason::EscDoubleTap)
                        .await;
                });
            }
            MENU_SETTINGS => {
                open_main_window(app, "settings");
            }
            MENU_ONBOARDING => {
                open_main_window(app, "onboarding");
            }
            MENU_QUIT => {
                let handle = app.clone();
                tauri::async_runtime::spawn(async move {
                    let state = handle.state::<AppState>();
                    crate::shutdown_input_guards(&state);
                    state.sidecar.shutdown().await;
                    handle.exit(0);
                });
            }
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                open_main_window(tray.app_handle(), "settings");
            }
        });

    if let Some(icon) = app.default_window_icon() {
        builder = builder.icon(icon.clone());
    }

    builder.build(app)?;
    Ok(())
}

pub fn open_main_window(app: &AppHandle, route: &str) {
    if let Some(win) = app.get_webview_window("main") {
        let js = format!("window.location.hash = '#{route}';");
        let _ = win.eval(&js);
        let _ = win.show();
        let _ = win.unminimize();
        let _ = win.set_focus();
    }
}
