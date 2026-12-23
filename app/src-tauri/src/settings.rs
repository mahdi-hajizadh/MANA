use mana_protocol::ConfigUpdateParams;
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

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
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
    }
}
