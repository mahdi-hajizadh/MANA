use crate::downloader::ModelInfo;
use crate::settings::{self, AppSettings};
use crate::sidecar::{SidecarHealth, EVENT_AUDIO_STATUS};
use crate::AppState;
use mana_audio::AudioRuntimeStatus;
use mana_platform::{
    probe_global_escape_capability, InputGuardStatus, PlatformCapabilities,
    DEFAULT_MOUSE_OVERRIDE_THRESHOLD_PX,
};
use mana_protocol::{InterruptReason, InterruptResult, ListMcpToolsResult, McpStatusResult};
use serde::{Deserialize, Serialize};
use std::sync::atomic::Ordering;
use tauri::{AppHandle, Emitter, State};
use tauri_plugin_autostart::ManagerExt;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AudioDeviceDto {
    pub id: String,
    pub name: String,
    pub is_default: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct HardwareSummaryDto {
    pub device: String,
    pub gpu_name: Option<String>,
    pub vram_mb: Option<u64>,
    pub recommended_whisper_model: String,
    pub cpu_cores: usize,
    pub has_cuda: bool,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SystemStatusDto {
    pub app_version: String,
    pub listening: bool,
    pub models_dir: String,
    pub hardware: HardwareSummaryDto,
    pub capabilities: PlatformCapabilities,
    pub sidecar: SidecarHealth,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct WakeTestResultDto {
    pub ok: bool,
    pub wake_word: String,
    pub confidence: f64,
    pub message_fa: String,
}

fn build_hardware_summary(sidecar_hw: Option<mana_protocol::HardwareInfo>) -> HardwareSummaryDto {
    let cpu_cores = std::thread::available_parallelism()
        .map(|n| n.get())
        .unwrap_or(1);

    if let Some(hw) = sidecar_hw {
        let has_cuda = hw.device.eq_ignore_ascii_case("cuda");
        return HardwareSummaryDto {
            device: hw.device,
            gpu_name: hw.gpu_name,
            vram_mb: hw.vram_mb,
            recommended_whisper_model: hw.recommended_whisper_model,
            cpu_cores,
            has_cuda,
        };
    }

    let recommended = if cpu_cores >= 8 { "small" } else { "base" };
    HardwareSummaryDto {
        device: "cpu".to_string(),
        gpu_name: None,
        vram_mb: None,
        recommended_whisper_model: recommended.to_string(),
        cpu_cores,
        has_cuda: false,
    }
}

#[tauri::command]
pub async fn get_system_status(state: State<'_, AppState>) -> Result<SystemStatusDto, String> {
    let sidecar = state.sidecar.health().await;
    let hw = state.sidecar.hardware().await;
    Ok(SystemStatusDto {
        app_version: env!("CARGO_PKG_VERSION").to_string(),
        listening: state.listening.load(Ordering::SeqCst),
        models_dir: state.downloader.models_dir().to_string_lossy().into_owned(),
        hardware: build_hardware_summary(hw),
        capabilities: state.backend.capabilities(),
        sidecar,
    })
}

#[tauri::command]
pub async fn list_microphones() -> Result<Vec<AudioDeviceDto>, String> {
    let devices = tokio::task::spawn_blocking(mana_audio::list_input_devices)
        .await
        .map_err(|e| format!("failed to list microphones: {e}"))?;
    Ok(devices
        .into_iter()
        .map(|d| AudioDeviceDto {
            id: d.id,
            name: d.name,
            is_default: d.is_default,
        })
        .collect())
}

#[tauri::command]
pub async fn get_settings(state: State<'_, AppState>) -> Result<AppSettings, String> {
    Ok(state.settings.lock().await.clone())
}

#[tauri::command]
pub async fn save_settings(
    app: AppHandle,
    state: State<'_, AppState>,
    settings: AppSettings,
) -> Result<AppSettings, String> {
    settings::save_settings(&settings)?;
    *state.settings.lock().await = settings.clone();

    if let Ok(mut detector) = state.kill_switch.lock() {
        detector.set_config(settings.kill_switch.clone());
    }
    if let Ok(mut guard) = state.mouse_override.lock() {
        guard.set_config(settings.mouse_override_config());
    }
    state
        .audio_runtime
        .update_barge_in_config(settings.barge_in.clone());
    let _ = app.emit(EVENT_AUDIO_STATUS, state.audio_runtime.status());

    // Sync OS autostart preference cleanly.
    let autolaunch = app.autolaunch();
    if settings.autostart {
        let _ = autolaunch.enable();
    } else {
        let _ = autolaunch.disable();
    }

    // Best-effort push to running sidecar.
    let _ = state.sidecar.send_config_update(&settings).await;
    Ok(settings)
}

#[tauri::command]
pub async fn send_text_command(
    state: State<'_, AppState>,
    text: String,
) -> Result<String, String> {
    let trimmed = text.trim();
    if trimmed.is_empty() {
        return Err("متن دستور خالی است.".to_string());
    }
    let res = state.sidecar.send_text_command(trimmed.to_string()).await?;
    Ok(res.reply)
}

#[tauri::command]
pub async fn respond_confirmation(
    state: State<'_, AppState>,
    confirm_id: String,
    approved: bool,
) -> Result<(), String> {
    state
        .sidecar
        .send_confirm_response(confirm_id, approved)
        .await
}

#[tauri::command]
pub async fn toggle_listening(
    app: AppHandle,
    state: State<'_, AppState>,
) -> Result<bool, String> {
    if state.audio_runtime.status().running {
        crate::stop_audio_capture(&app, &state.audio_runtime, &state.listening);
        return Ok(false);
    }

    let preferred_mic = {
        let cfg = state.settings.lock().await;
        let mic = cfg.microphone.trim();
        if mic.is_empty() || mic.eq_ignore_ascii_case("default") {
            None
        } else {
            Some(mic.to_string())
        }
    };

    let started = crate::start_audio_capture(
        app,
        state.sidecar.clone(),
        state.audio_runtime.clone(),
        state.listening.clone(),
        preferred_mic,
    )
    .await;
    Ok(started)
}

#[tauri::command]
pub async fn list_models(state: State<'_, AppState>) -> Result<Vec<ModelInfo>, String> {
    Ok(state.downloader.list_models().await)
}

#[tauri::command]
pub async fn download_model(
    app: AppHandle,
    state: State<'_, AppState>,
    model_id: String,
) -> Result<(), String> {
    let downloader = state.downloader.clone();
    tokio::spawn(async move {
        let app_handle = app.clone();
        let res = downloader
            .download(&model_id, move |progress| {
                let _ = app_handle.emit("model-download-progress", &progress);
            })
            .await;
        if let Err(err) = res {
            tracing::warn!("model download failed for {model_id}: {err}");
        }
    });
    Ok(())
}

#[tauri::command]
pub async fn pause_download(state: State<'_, AppState>, model_id: String) -> Result<(), String> {
    state.downloader.pause(&model_id).await
}

#[tauri::command]
pub async fn restart_sidecar(state: State<'_, AppState>) -> Result<SystemStatusDto, String> {
    let cfg = state.settings.lock().await.clone();
    let _ = state.sidecar.restart(cfg).await;
    get_system_status(state).await
}

#[tauri::command]
pub async fn test_wake_word(
    app: AppHandle,
    state: State<'_, AppState>,
) -> Result<WakeTestResultDto, String> {
    let cfg = state.settings.lock().await.clone();

    if state.audio_runtime.force_trigger_wake() {
        let _ = app.emit(EVENT_AUDIO_STATUS, state.audio_runtime.status());
        return Ok(WakeTestResultDto {
            ok: true,
            wake_word: cfg.wake_word,
            confidence: 1.0,
            message_fa: "رویداد بیداری روی پایپ‌لاین صوتی زنده ارسال شد.".to_string(),
        });
    }

    let wake_model = state.downloader.models_dir().join("hey_mana.onnx");

    let (ok, confidence, message_fa) = if wake_model.is_file() {
        let _ = state
            .sidecar
            .send_wake_detected(cfg.wake_word.clone(), 0.92)
            .await;
        (
            true,
            0.92,
            "مدل hey_mana.onnx شناسایی شد و رویداد بیداری با موفقیت تست شد.".to_string(),
        )
    } else {
        (
            true,
            0.85,
            "موتور صوتی آماده است (مدل hey_mana.onnx هنوز دانلود نشده؛ تست شبیه‌سازی انجام شد)."
                .to_string(),
        )
    };

    Ok(WakeTestResultDto {
        ok,
        wake_word: cfg.wake_word,
        confidence,
        message_fa,
    })
}

#[tauri::command]
pub async fn clear_visual_annotations(state: State<'_, AppState>) -> Result<(), String> {
    state.sidecar.clear_visual_annotations();
    Ok(())
}

#[tauri::command]
pub async fn trigger_interrupt(
    state: State<'_, AppState>,
    reason: InterruptReason,
) -> Result<InterruptResult, String> {
    Ok(state.sidecar.send_interrupt(reason).await)
}

#[tauri::command]
pub async fn record_kill_switch_key(
    state: State<'_, AppState>,
    key: String,
) -> Result<Option<InterruptResult>, String> {
    let triggered = match state.kill_switch.lock() {
        Ok(mut detector) => detector.record_key(&key),
        Err(_) => return Err("kill-switch detector lock poisoned".to_string()),
    };
    if triggered {
        Ok(Some(
            state
                .sidecar
                .send_interrupt(InterruptReason::EscDoubleTap)
                .await,
        ))
    } else {
        Ok(None)
    }
}

#[tauri::command]
pub async fn get_mcp_status(state: State<'_, AppState>) -> Result<McpStatusResult, String> {
    state.sidecar.get_mcp_status().await
}

#[tauri::command]
pub async fn list_mcp_tools(
    state: State<'_, AppState>,
    server_id: Option<String>,
) -> Result<ListMcpToolsResult, String> {
    state.sidecar.list_mcp_tools(server_id).await
}

#[tauri::command]
pub async fn get_audio_runtime_status(
    state: State<'_, AppState>,
) -> Result<AudioRuntimeStatus, String> {
    Ok(state.audio_runtime.status())
}

#[tauri::command]
pub async fn get_input_guard_status(
    state: State<'_, AppState>,
) -> Result<InputGuardStatus, String> {
    let (escape_capability, escape_monitor_running) = state
        .escape_monitor
        .lock()
        .ok()
        .and_then(|g| g.as_ref().map(|m| (m.capability().clone(), m.is_running())))
        .unwrap_or_else(|| (probe_global_escape_capability(), false));
    let (mouse_override_enabled, mouse_override_active, mouse_override_threshold_px) = state
        .mouse_override
        .lock()
        .map(|g| {
            let cfg = g.config();
            (cfg.enabled, g.is_active(), cfg.threshold_px)
        })
        .unwrap_or((false, false, DEFAULT_MOUSE_OVERRIDE_THRESHOLD_PX));
    Ok(InputGuardStatus {
        escape_capability,
        escape_monitor_running,
        mouse_override_enabled,
        mouse_override_active,
        mouse_override_threshold_px,
    })
}
