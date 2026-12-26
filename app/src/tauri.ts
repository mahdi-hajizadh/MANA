import { invoke } from "@tauri-apps/api/core";
import { listen, type UnlistenFn } from "@tauri-apps/api/event";
import type {
  AppSettings,
  AudioDevice,
  InterruptReason,
  InterruptResult,
  ListMcpToolsResult,
  McpServerStatus,
  McpStatusResult,
  McpToolDescriptor,
  ModelInfo,
  SystemStatus,
  VisionConfig,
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

export const DEFAULT_VISION_CONFIG: VisionConfig = {
  enabled: true,
  provider: "ollama",
  base_url: "http://127.0.0.1:11434",
  model: "qwen2.5vl:7b",
  api_key: null,
  timeout_s: 30,
  max_image_width: 1280,
  dry_run_gui_actions: true,
  ocr_fallback: true,
};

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
  vision: { ...DEFAULT_VISION_CONFIG },
  barge_in: {
    enabled: true,
    energy_multiplier: 2.5,
    fallback_rms_threshold: 0.05,
    min_speech_prob: 0.5,
    min_speech_frames: 3,
    grace_ms: 320,
    cooldown_ms: 1000,
    auto_capture_utterance: true,
  },
  kill_switch: {
    enabled: true,
    key: "Escape",
    window_ms: 800,
    min_interval_ms: 0,
  },
  mcp_servers: [],
};

function normalizeSettings(raw?: Partial<AppSettings> | null): AppSettings {
  const safe = raw ?? {};
  const rawBargeIn = (safe.barge_in ?? {}) as Partial<AppSettings["barge_in"]> & {
    sensitivity?: number;
  };
  const rawKillSwitch = (safe.kill_switch ?? {}) as Partial<
    AppSettings["kill_switch"]
  > & {
    double_esc_window_ms?: number;
  };

  // Migrate legacy sensitivity (0..1, higher = more sensitive) if energy_multiplier is absent
  const legacyEnergyMultiplier =
    typeof rawBargeIn.sensitivity === "number"
      ? Math.max(1.0, Math.min(5.0, Number((4.5 - rawBargeIn.sensitivity * 3.0).toFixed(2))))
      : undefined;

  return {
    ...DEFAULT_SETTINGS,
    ...safe,
    vision: {
      ...DEFAULT_VISION_CONFIG,
      ...(safe.vision ?? {}),
    },
    barge_in: {
      enabled:
        typeof rawBargeIn.enabled === "boolean"
          ? rawBargeIn.enabled
          : DEFAULT_SETTINGS.barge_in.enabled,
      energy_multiplier:
        typeof rawBargeIn.energy_multiplier === "number"
          ? rawBargeIn.energy_multiplier
          : (legacyEnergyMultiplier ?? DEFAULT_SETTINGS.barge_in.energy_multiplier),
      fallback_rms_threshold:
        typeof rawBargeIn.fallback_rms_threshold === "number"
          ? rawBargeIn.fallback_rms_threshold
          : DEFAULT_SETTINGS.barge_in.fallback_rms_threshold,
      min_speech_prob:
        typeof rawBargeIn.min_speech_prob === "number"
          ? rawBargeIn.min_speech_prob
          : DEFAULT_SETTINGS.barge_in.min_speech_prob,
      min_speech_frames:
        typeof rawBargeIn.min_speech_frames === "number"
          ? rawBargeIn.min_speech_frames
          : DEFAULT_SETTINGS.barge_in.min_speech_frames,
      grace_ms:
        typeof rawBargeIn.grace_ms === "number"
          ? rawBargeIn.grace_ms
          : DEFAULT_SETTINGS.barge_in.grace_ms,
      cooldown_ms:
        typeof rawBargeIn.cooldown_ms === "number"
          ? rawBargeIn.cooldown_ms
          : DEFAULT_SETTINGS.barge_in.cooldown_ms,
      auto_capture_utterance:
        typeof rawBargeIn.auto_capture_utterance === "boolean"
          ? rawBargeIn.auto_capture_utterance
          : DEFAULT_SETTINGS.barge_in.auto_capture_utterance,
    },
    kill_switch: {
      enabled:
        typeof rawKillSwitch.enabled === "boolean"
          ? rawKillSwitch.enabled
          : DEFAULT_SETTINGS.kill_switch.enabled,
      key:
        typeof rawKillSwitch.key === "string" && rawKillSwitch.key.trim()
          ? rawKillSwitch.key
          : DEFAULT_SETTINGS.kill_switch.key,
      window_ms:
        typeof rawKillSwitch.window_ms === "number"
          ? rawKillSwitch.window_ms
          : typeof rawKillSwitch.double_esc_window_ms === "number"
            ? rawKillSwitch.double_esc_window_ms
            : DEFAULT_SETTINGS.kill_switch.window_ms,
      min_interval_ms:
        typeof rawKillSwitch.min_interval_ms === "number"
          ? rawKillSwitch.min_interval_ms
          : DEFAULT_SETTINGS.kill_switch.min_interval_ms,
    },
    mcp_servers: Array.isArray(safe.mcp_servers)
      ? safe.mcp_servers.map((srv) => ({
          id: srv.id,
          name: srv.name,
          transport: srv.transport === "http" ? "http" : "stdio",
          command: srv.command ?? null,
          args: Array.isArray(srv.args) ? srv.args : [],
          env: srv.env ?? {},
          url: srv.url ?? null,
          headers: srv.headers ?? {},
          enabled: srv.enabled ?? true,
          require_confirmation: srv.require_confirmation ?? true,
          trusted_tools: Array.isArray(srv.trusted_tools) ? srv.trusted_tools : [],
          timeout_s: typeof srv.timeout_s === "number" ? srv.timeout_s : 20,
        }))
      : [],
  };
}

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
  app_version: "1.1.0",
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
    screen_capture: true,
    ui_tree_inspection: true,
    gui_input: false,
  },
  sidecar: {
    running: false,
    status: "preview",
    sidecar_version: "1.1.0",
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
        return normalizeSettings(JSON.parse(raw) as Partial<AppSettings>);
      } catch {
        return normalizeSettings(null);
      }
    }
    return normalizeSettings(null);
  }
  const raw = await invoke<Partial<AppSettings>>("get_settings");
  return normalizeSettings(raw);
}

export async function saveSettings(settings: AppSettings): Promise<AppSettings> {
  const normalized = normalizeSettings(settings);
  if (!isTauriRuntime()) {
    localStorage.setItem("mana_preview_settings", JSON.stringify(normalized));
    return normalized;
  }
  const saved = await invoke<Partial<AppSettings>>("save_settings", {
    settings: normalized,
  });
  return normalizeSettings(saved);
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

// ---------- Mana v1.1 Commands ----------

export async function triggerInterrupt(
  reason: InterruptReason,
): Promise<InterruptResult> {
  if (!isTauriRuntime()) {
    return {
      interrupted: true,
      reason,
      cancelled_utterances: 1,
      cancelled_actions: 0,
      cleared_annotations: true,
      overlay_state: reason === "barge_in" ? "listening" : "idle",
    };
  }
  return invoke<InterruptResult>("trigger_interrupt", { reason });
}

export async function clearVisualAnnotations(): Promise<void> {
  if (!isTauriRuntime()) return;
  await invoke("clear_visual_annotations");
}

export async function getMcpStatus(): Promise<McpStatusResult> {
  if (!isTauriRuntime()) {
    const cfg = await getSettings();
    const servers: McpServerStatus[] = cfg.mcp_servers.map((srv) => ({
      id: srv.id,
      name: srv.name,
      transport: srv.transport,
      enabled: srv.enabled,
      connected: srv.enabled,
      tool_count: srv.enabled ? 2 : 0,
      error: srv.enabled ? null : null,
    }));
    return {
      servers,
      total_tools: servers.reduce((acc, s) => acc + s.tool_count, 0),
    };
  }
  return invoke<McpStatusResult>("get_mcp_status");
}

export async function listMcpTools(
  serverId?: string | null,
): Promise<ListMcpToolsResult> {
  if (!isTauriRuntime()) {
    const cfg = await getSettings();
    const targetServers = cfg.mcp_servers.filter(
      (srv) => srv.enabled && (!serverId || srv.id === serverId),
    );
    const tools: McpToolDescriptor[] = targetServers.flatMap((srv) => [
      {
        namespaced_name: `mcp__${srv.id}__list_items`,
        server_id: srv.id,
        name: "list_items",
        description: `فهرست موارد از سرور ${srv.name} (پیش‌نمایش)`,
        requires_confirmation:
          srv.require_confirmation && !srv.trusted_tools.includes("list_items"),
        read_only_hint: true,
        input_schema: { type: "object", properties: {} },
      },
      {
        namespaced_name: `mcp__${srv.id}__run_action`,
        server_id: srv.id,
        name: "run_action",
        description: `اجرای عملیات روی سرور ${srv.name} (پیش‌نمایش)`,
        requires_confirmation:
          srv.require_confirmation && !srv.trusted_tools.includes("run_action"),
        read_only_hint: false,
        input_schema: { type: "object", properties: { query: { type: "string" } } },
      },
    ]);
    return { tools };
  }
  return invoke<ListMcpToolsResult>("list_mcp_tools", {
    serverId: serverId ?? null,
  });
}
