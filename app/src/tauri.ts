import { invoke } from "@tauri-apps/api/core";
import { listen, type UnlistenFn } from "@tauri-apps/api/event";
import type {
  AppSettings,
  AudioDevice,
  ModelInfo,
  SystemStatus,
  WakeTestResult,
} from "./types";

declare global {
  interface Window {
    __TAURI_INTERNALS__?: unknown;
  }
}

export function isTauriRuntime(): boolean {
  return typeof window !== "undefined" && Boolean(window.__TAURI_INTERNALS__);
}

export const DEFAULT_SETTINGS: AppSettings = {
  onboarding_completed: false,
  language: "fa",
  autostart: false,
  listen_mode: "wake_word",
  microphone: "default",
  wake_word: "hey_mana",
  wake_word_enabled: true,
  stt_model: "small",
  stt_device: "auto",
  tts_provider: "piper",
  piper_model_path: null,
  llm_provider: "ollama",
  llm_model: "qwen3:8b",
  chat_model: "partai/dorna-llama3:8b-instruct-q4_0",
  llm_base_url: "http://127.0.0.1:11434",
  openai_api_key: null,
  cloud_mode: false,
};

const PREVIEW_MODELS: ModelInfo[] = [
  {
    id: "whisper-small",
    name: "faster-whisper Small",
    description: "تشخیص گفتار فارسی (CTranslate2) با تعادل عالی بین سرعت و دقت",
    category: "stt",
    filename: "faster-whisper-small-model.bin",
    url: "https://huggingface.co/Systran/faster-whisper-small/resolve/main/model.bin",
    sha256: null,
    size_bytes: 484_000_000,
    downloaded_bytes: 0,
    speed_bps: 0,
    status: "not_downloaded",
    error: null,
    local_path: "~/.local/share/mana/models/faster-whisper-small-model.bin",
  },
  {
    id: "piper-fa-amir",
    name: "Piper Persian Voice (Amir)",
    description: "صدای آفلاین فارسی با کیفیت بالا و لایسنس تجاری امن",
    category: "tts",
    filename: "fa_IR-amir-medium.onnx",
    url: "https://huggingface.co/rhasspy/piper-voices/resolve/main/fa/fa_IR/amir/medium/fa_IR-amir-medium.onnx",
    sha256: null,
    size_bytes: 63_200_000,
    downloaded_bytes: 63_200_000,
    speed_bps: 0,
    status: "downloaded",
    error: null,
    local_path: "~/.local/share/mana/models/fa_IR-amir-medium.onnx",
  },
  {
    id: "hey-mana-onnx",
    name: "Hey Mana Wake Word (ONNX)",
    description: "تشخیص سبک و کم‌مصرف عبارت بیداری «هی مانا» در پس‌زمینه",
    category: "wake",
    filename: "hey_mana.onnx",
    url: "https://github.com/mahdi-hajizadh/MANA/releases/latest/download/hey_mana.onnx",
    sha256: null,
    size_bytes: 2_400_000,
    downloaded_bytes: 0,
    speed_bps: 0,
    status: "not_downloaded",
    error: null,
    local_path: "~/.local/share/mana/models/hey_mana.onnx",
  },
];

const PREVIEW_STATUS: SystemStatus = {
  app_version: "1.0.0",
  listening: false,
  models_dir: "~/.local/share/mana/models",
  hardware: {
    device: "cpu",
    gpu_name: null,
    vram_mb: null,
    recommended_whisper_model: "small",
    cpu_cores: 8,
    has_cuda: false,
  },
  capabilities: {
    os: "preview",
    session: "wayland",
    can_control_volume: true,
    can_control_brightness: true,
    can_control_windows: false,
    can_type_text: true,
    can_read_clipboard: true,
    has_native_indexer: true,
  },
  sidecar: {
    running: false,
    status: "preview",
    sidecar_version: "1.0.0",
    protocol_version: "1.0",
    last_error: null,
    restart_count: 0,
    providers: {
      stt: "faster-whisper",
      tts: "piper",
      llm: "ollama",
    },
  },
};

export async function safeListen<T>(
  event: string,
  handler: (payload: T) => void,
): Promise<UnlistenFn> {
  if (!isTauriRuntime()) {
    return () => {};
  }
  return listen<T>(event, (evt) => handler(evt.payload));
}

export async function getSystemStatus(): Promise<SystemStatus> {
  if (!isTauriRuntime()) return PREVIEW_STATUS;
  return invoke<SystemStatus>("get_system_status");
}

export async function listMicrophones(): Promise<AudioDevice[]> {
  if (!isTauriRuntime()) {
    return [
      { id: "default", name: "میکروفون پیش‌فرض سیستم", is_default: true },
      { id: "preview-usb", name: "USB Condenser Mic (پیش‌نمایش)", is_default: false },
    ];
  }
  return invoke<AudioDevice[]>("list_microphones");
}

export async function getSettings(): Promise<AppSettings> {
  if (!isTauriRuntime()) {
    const raw = localStorage.getItem("mana_preview_settings");
    if (raw) {
      try {
        return { ...DEFAULT_SETTINGS, ...JSON.parse(raw) };
      } catch {
        return DEFAULT_SETTINGS;
      }
    }
    return DEFAULT_SETTINGS;
  }
  return invoke<AppSettings>("get_settings");
}

export async function saveSettings(settings: AppSettings): Promise<AppSettings> {
  if (!isTauriRuntime()) {
    localStorage.setItem("mana_preview_settings", JSON.stringify(settings));
    return settings;
  }
  return invoke<AppSettings>("save_settings", { settings });
}

export async function sendTextCommand(text: string): Promise<string> {
  if (!isTauriRuntime()) {
    return `پیش‌نمایش مرورگر: دستور «${text}» ثبت شد.`;
  }
  return invoke<string>("send_text_command", { text });
}

export async function respondConfirmation(
  confirmId: string,
  approved: boolean,
): Promise<void> {
  if (!isTauriRuntime()) return;
  await invoke("respond_confirmation", { confirmId, approved });
}

export async function toggleListening(): Promise<boolean> {
  if (!isTauriRuntime()) return true;
  return invoke<boolean>("toggle_listening");
}

export async function listModels(): Promise<ModelInfo[]> {
  if (!isTauriRuntime()) return PREVIEW_MODELS;
  return invoke<ModelInfo[]>("list_models");
}

export async function downloadModel(modelId: string): Promise<void> {
  if (!isTauriRuntime()) return;
  await invoke("download_model", { modelId });
}

export async function pauseDownload(modelId: string): Promise<void> {
  if (!isTauriRuntime()) return;
  await invoke("pause_download", { modelId });
}

export async function restartSidecar(): Promise<SystemStatus> {
  if (!isTauriRuntime()) return PREVIEW_STATUS;
  return invoke<SystemStatus>("restart_sidecar");
}

export async function testWakeWord(): Promise<WakeTestResult> {
  if (!isTauriRuntime()) {
    return {
      ok: true,
      wake_word: "hey_mana",
      confidence: 0.94,
      message_fa: "کلمه بیداری «هی مانا» با موفقیت شبیه‌سازی شد.",
    };
  }
  return invoke<WakeTestResult>("test_wake_word");
}
