use mana_audio::{BargeInConfig, KillSwitchConfig};
use mana_platform::{MouseOverrideConfig, DEFAULT_GRACE_AFTER_AGENT_MOVE_MS};
use mana_protocol::{ConfigUpdateParams, McpServerConfig, VisionConfig};
use serde::{Deserialize, Serialize};
use std::fs;
use std::path::{Path, PathBuf};

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ListenMode {
    WakeWord,
    PushToTalk,
    Manual,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum LlmProvider {
    Ollama,
    OpenaiCompatible,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum TtsProvider {
    Piper,
    Espeak,
    Sapi,
    Edge,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum SttDevice {
    Auto,
    Cuda,
    Cpu,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(default)]
pub struct AppSettings {
    pub onboarding_completed: bool,
    pub language: String,
    pub autostart: bool,
    pub listen_mode: ListenMode,
    pub microphone: String,
    pub wake_word: String,
    pub wake_word_enabled: bool,
    pub stt_model: String,
    pub stt_device: SttDevice,
    pub tts_provider: TtsProvider,
    pub piper_model_path: Option<String>,
    pub llm_provider: LlmProvider,
    pub llm_model: String,
    pub chat_model: String,
    pub llm_base_url: String,
    pub openai_api_key: Option<String>,
    pub cloud_mode: bool,
    #[serde(default)]
    pub vision: VisionConfig,
    #[serde(default)]
    pub mcp_servers: Vec<McpServerConfig>,
    #[serde(default)]
    pub barge_in: BargeInConfig,
    #[serde(default)]
    pub kill_switch: KillSwitchConfig,
}

impl Default for AppSettings {
    fn default() -> Self {
        Self {
            onboarding_completed: false,
            language: "fa".to_string(),
            autostart: false,
            listen_mode: ListenMode::WakeWord,
            microphone: "default".to_string(),
            wake_word: "hey_mana".to_string(),
            wake_word_enabled: true,
            stt_model: "small".to_string(),
            stt_device: SttDevice::Auto,
            tts_provider: TtsProvider::Piper,
            piper_model_path: None,
            llm_provider: LlmProvider::Ollama,
            llm_model: "qwen3:8b".to_string(),
            chat_model: "partai/dorna-llama3:8b-instruct-q4_0".to_string(),
            llm_base_url: "http://127.0.0.1:11434".to_string(),
            openai_api_key: None,
            cloud_mode: false,
            vision: VisionConfig::default(),
            mcp_servers: Vec::new(),
            barge_in: BargeInConfig::default(),
            kill_switch: KillSwitchConfig::default(),
        }
    }
}

impl AppSettings {
    pub fn to_config_update(&self) -> ConfigUpdateParams {
        let stt_device = match self.stt_device {
            SttDevice::Auto => "auto",
            SttDevice::Cuda => "cuda",
            SttDevice::Cpu => "cpu",
        };
        let tts_provider = match self.tts_provider {
            TtsProvider::Piper => "piper",
            TtsProvider::Espeak => "espeak",
            TtsProvider::Sapi => "sapi",
            TtsProvider::Edge => "edge",
        };
        let llm_provider = match self.llm_provider {
            LlmProvider::Ollama => "ollama",
            LlmProvider::OpenaiCompatible => "openai_compatible",
        };
        let piper_model_path = self.piper_model_path.clone().or_else(|| {
            let candidate = models_dir().join("fa_IR-amir-medium.onnx");
            if candidate.exists() {
                Some(candidate.to_string_lossy().into_owned())
            } else {
                None
            }
        });
        ConfigUpdateParams {
            language: self.language.clone(),
            stt_model: self.stt_model.clone(),
            stt_device: stt_device.to_string(),
            tts_provider: tts_provider.to_string(),
            piper_model_path,
            llm_provider: llm_provider.to_string(),
            llm_model: self.llm_model.clone(),
            chat_model: self.chat_model.clone(),
            llm_base_url: self.llm_base_url.clone(),
            openai_api_key: self.openai_api_key.clone(),
            wake_word: self.wake_word.clone(),
            vision: Some(self.vision.clone()),
            mcp_servers: Some(self.mcp_servers.clone()),
        }
    }

    pub fn mouse_override_config(&self) -> MouseOverrideConfig {
        MouseOverrideConfig {
            enabled: self.vision.mouse_override_enabled,
            threshold_px: self.vision.mouse_override_threshold_px,
            grace_after_agent_move_ms: DEFAULT_GRACE_AFTER_AGENT_MOVE_MS,
        }
    }
}

/// Returns the OS-appropriate user data directory for Mana.
pub fn mana_data_dir() -> PathBuf {
    #[cfg(target_os = "windows")]
    {
        if let Ok(local) = std::env::var("LOCALAPPDATA") {
            return PathBuf::from(local).join("Mana");
        }
        if let Ok(home) = std::env::var("USERPROFILE") {
            return PathBuf::from(home).join("AppData").join("Local").join("Mana");
        }
    }
    #[cfg(not(target_os = "windows"))]
    {
        if let Ok(xdg) = std::env::var("XDG_DATA_HOME") {
            if !xdg.trim().is_empty() {
                return PathBuf::from(xdg).join("mana");
            }
        }
        if let Ok(home) = std::env::var("HOME") {
            return PathBuf::from(home).join(".local").join("share").join("mana");
        }
    }
    std::env::temp_dir().join("mana")
}

pub fn models_dir() -> PathBuf {
    mana_data_dir().join("models")
}

pub fn settings_path() -> PathBuf {
    mana_data_dir().join("settings.json")
}

pub fn load_settings_from(path: &Path) -> AppSettings {
    match fs::read_to_string(path) {
        Ok(raw) => serde_json::from_str::<AppSettings>(&raw).unwrap_or_default(),
        Err(_) => AppSettings::default(),
    }
}

pub fn save_settings_to(path: &Path, settings: &AppSettings) -> Result<(), String> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|e| format!("failed to create settings dir: {e}"))?;
    }
    let json = serde_json::to_string_pretty(settings)
        .map_err(|e| format!("failed to serialize settings: {e}"))?;
    let tmp = path.with_extension("json.tmp");
    fs::write(&tmp, json).map_err(|e| format!("failed to write temp settings: {e}"))?;
    fs::rename(&tmp, path).map_err(|e| format!("failed to replace settings file: {e}"))?;
    Ok(())
}

pub fn load_settings() -> AppSettings {
    load_settings_from(&settings_path())
}

pub fn save_settings(settings: &AppSettings) -> Result<(), String> {
    save_settings_to(&settings_path(), settings)
}

#[cfg(test)]
mod tests {
    use super::*;
    use tempfile::tempdir;

    #[test]
    fn settings_roundtrip_and_default_fallback() {
        let dir = tempdir().unwrap();
        let path = dir.path().join("settings.json");

        assert_eq!(load_settings_from(&path), AppSettings::default());

        let cfg = AppSettings {
            onboarding_completed: true,
            llm_provider: LlmProvider::OpenaiCompatible,
            llm_base_url: "https://api.example.com/v1".to_string(),
            ..Default::default()
        };
        save_settings_to(&path, &cfg).unwrap();

        let loaded = load_settings_from(&path);
        assert_eq!(loaded, cfg);

        let update = loaded.to_config_update();
        assert_eq!(update.llm_provider, "openai_compatible");
        assert_eq!(update.tts_provider, "piper");
        assert!(update.vision.is_some());
        assert!(update.mcp_servers.is_some());
    }

    #[test]
    fn v1_0_settings_json_deserializes_with_v1_1_defaults() {
        let dir = tempdir().unwrap();
        let path = dir.path().join("legacy_settings.json");
        let legacy_json = r#"{
            "onboarding_completed": true,
            "language": "fa",
            "autostart": false,
            "listen_mode": "wake_word",
            "microphone": "default",
            "wake_word": "hey_mana",
            "wake_word_enabled": true,
            "stt_model": "small",
            "stt_device": "cpu",
            "tts_provider": "piper",
            "piper_model_path": null,
            "llm_provider": "ollama",
            "llm_model": "qwen3:8b",
            "chat_model": "partai/dorna-llama3:8b-instruct-q4_0",
            "llm_base_url": "http://127.0.0.1:11434",
            "openai_api_key": null,
            "cloud_mode": false
        }"#;
        fs::write(&path, legacy_json).unwrap();

        let loaded = load_settings_from(&path);
        assert!(loaded.onboarding_completed);
        assert_eq!(loaded.stt_device, SttDevice::Cpu);
        assert_eq!(loaded.vision, VisionConfig::default());
        assert!(loaded.mcp_servers.is_empty());
        assert_eq!(loaded.barge_in, BargeInConfig::default());
        assert_eq!(loaded.kill_switch, KillSwitchConfig::default());
        assert!(loaded.vision.dry_run_gui_actions);
        assert!(loaded.kill_switch.enabled);
        assert_eq!(loaded.kill_switch.window_ms, 800);
    }

    #[test]
    fn v1_1_full_settings_roundtrip_and_config_update_sync() {
        use mana_protocol::{McpServerConfig, McpTransport};
        use std::collections::BTreeMap;

        let dir = tempdir().unwrap();
        let path = dir.path().join("v1_1_settings.json");

        let mut env = BTreeMap::new();
        env.insert("GITHUB_TOKEN".to_string(), "tok".to_string());

        let cfg = AppSettings {
            onboarding_completed: true,
            vision: VisionConfig {
                enabled: true,
                provider: "openai_compatible".to_string(),
                base_url: "http://127.0.0.1:8080/v1".to_string(),
                model: "gpt-4o-mini".to_string(),
                api_key: Some("sk-test".to_string()),
                timeout_s: 45.0,
                max_image_width: 1024,
                dry_run_gui_actions: true,
                ocr_fallback: false,
                max_gui_steps: 10,
                step_delay_ms: 600,
                mouse_override_enabled: true,
                mouse_override_threshold_px: 55,
            },
            mcp_servers: vec![
                McpServerConfig {
                    id: "github".to_string(),
                    name: "GitHub".to_string(),
                    transport: McpTransport::Stdio,
                    command: Some("npx".to_string()),
                    args: vec!["-y".to_string(), "server-github".to_string()],
                    env,
                    url: None,
                    headers: BTreeMap::new(),
                    enabled: true,
                    require_confirmation: true,
                    trusted_tools: vec!["list_issues".to_string()],
                    timeout_s: 15.0,
                },
                McpServerConfig {
                    id: "docs".to_string(),
                    name: "Docs".to_string(),
                    transport: McpTransport::Http,
                    command: None,
                    args: Vec::new(),
                    env: BTreeMap::new(),
                    url: Some("http://127.0.0.1:9000/mcp".to_string()),
                    headers: BTreeMap::new(),
                    enabled: false,
                    require_confirmation: true,
                    trusted_tools: Vec::new(),
                    timeout_s: 20.0,
                },
            ],
            barge_in: BargeInConfig {
                enabled: true,
                energy_multiplier: 3.0,
                grace_ms: 400,
                ..Default::default()
            },
            kill_switch: KillSwitchConfig {
                key: "Escape".to_string(),
                window_ms: 650,
                min_interval_ms: 50,
                enabled: true,
            },
            ..Default::default()
        };

        save_settings_to(&path, &cfg).unwrap();
        let loaded = load_settings_from(&path);
        assert_eq!(loaded, cfg);

        let update = loaded.to_config_update();
        assert_eq!(update.vision.as_ref(), Some(&cfg.vision));
        assert_eq!(update.mcp_servers.as_ref(), Some(&cfg.mcp_servers));
    }

    #[test]
    fn partial_v1_1_fields_load_with_defaults() {
        let partial = r#"{
            "barge_in": { "enabled": false },
            "kill_switch": { "window_ms": 500 }
        }"#;
        let loaded: AppSettings = serde_json::from_str(partial).unwrap();
        assert!(!loaded.barge_in.enabled);
        assert_eq!(loaded.barge_in.grace_ms, BargeInConfig::default().grace_ms);
        assert!(loaded.kill_switch.enabled);
        assert_eq!(loaded.kill_switch.window_ms, 500);
    }

    #[test]
    fn v1_1_settings_json_deserializes_with_v1_2_defaults() {
        let v1_1_json = r#"{
            "onboarding_completed": true,
            "vision": {
                "enabled": true,
                "provider": "ollama",
                "base_url": "http://127.0.0.1:11434",
                "model": "qwen2.5vl:7b",
                "api_key": null,
                "timeout_s": 30.0,
                "max_image_width": 1280,
                "dry_run_gui_actions": true,
                "ocr_fallback": true
            }
        }"#;
        let loaded: AppSettings = serde_json::from_str(v1_1_json).unwrap();
        assert_eq!(loaded.vision.max_gui_steps, 8);
        assert_eq!(loaded.vision.step_delay_ms, 450);
        assert!(loaded.vision.mouse_override_enabled);
        assert_eq!(loaded.vision.mouse_override_threshold_px, 45);

        let guard_cfg = loaded.mouse_override_config();
        assert!(guard_cfg.enabled);
        assert_eq!(guard_cfg.threshold_px, 45);
        assert_eq!(
            guard_cfg.grace_after_agent_move_ms,
            DEFAULT_GRACE_AFTER_AGENT_MOVE_MS
        );
    }

    #[test]
    fn v1_2_vision_fields_propagate_to_config_update_and_guard_config() {
        let cfg = AppSettings {
            vision: VisionConfig {
                max_gui_steps: 12,
                step_delay_ms: 750,
                mouse_override_enabled: false,
                mouse_override_threshold_px: 80,
                ..Default::default()
            },
            ..Default::default()
        };
        let update = cfg.to_config_update();
        let vision = update.vision.expect("vision config must be present");
        assert_eq!(vision.max_gui_steps, 12);
        assert_eq!(vision.step_delay_ms, 750);
        assert!(!vision.mouse_override_enabled);
        assert_eq!(vision.mouse_override_threshold_px, 80);

        let guard_cfg = cfg.mouse_override_config();
        assert!(!guard_cfg.enabled);
        assert_eq!(guard_cfg.threshold_px, 80);
    }
}
