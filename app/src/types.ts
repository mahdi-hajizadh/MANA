export type OverlayState =
  | "idle"
  | "listening"
  | "thinking"
  | "speaking"
  | "confirm"
  | "error";

export interface OverlayPayload {
  state: OverlayState;
  title: string;
  body?: string | null;
  auto_hide_ms?: number | null;
  confirm_id?: string | null;
  confirm_summary?: string | null;
}

export interface ConfirmRequestPayload {
  confirm_id: string;
  tool: string;
  summary_fa: string;
  prompt_fa: string;
}

export interface TranscriptPayload {
  utterance_id: string;
  text: string;
  language: string;
  duration_ms: number;
}

export type ListenMode = "wake_word" | "push_to_talk" | "manual";
export type LlmProvider = "ollama" | "openai_compatible";
export type TtsProvider = "piper" | "espeak" | "sapi" | "edge";
export type SttDevice = "auto" | "cuda" | "cpu";

export interface AppSettings {
  onboarding_completed: boolean;
  language: string;
  autostart: boolean;
  listen_mode: ListenMode;
  microphone: string;
  wake_word: string;
  wake_word_enabled: boolean;
  stt_model: string;
  stt_device: SttDevice;
  tts_provider: TtsProvider;
  piper_model_path: string | null;
  llm_provider: LlmProvider;
  llm_model: string;
  chat_model: string;
  llm_base_url: string;
  openai_api_key: string | null;
  cloud_mode: boolean;
}

export interface AudioDevice {
  id: string;
  name: string;
  is_default: boolean;
}

export interface HardwareSummary {
  device: string;
  gpu_name: string | null;
  vram_mb: number | null;
  recommended_whisper_model: string;
  cpu_cores: number;
  has_cuda: boolean;
}

export interface PlatformCaps {
  os: string;
  session: string;
  can_control_volume: boolean;
  can_control_brightness: boolean;
  can_control_windows: boolean;
  can_type_text: boolean;
  can_read_clipboard: boolean;
  has_native_indexer: boolean;
}

export interface SidecarHealth {
  running: boolean;
  status: string;
  sidecar_version: string | null;
  protocol_version: string | null;
  last_error: string | null;
  restart_count: number;
  providers: {
    stt: string;
    tts: string;
    llm: string;
  } | null;
}

export interface SystemStatus {
  app_version: string;
  listening: boolean;
  models_dir: string;
  hardware: HardwareSummary;
  capabilities: PlatformCaps;
  sidecar: SidecarHealth;
}

export type ModelCategory = "stt" | "tts" | "wake";
export type ModelStatus =
  | "not_downloaded"
  | "downloading"
  | "paused"
  | "downloaded"
  | "error";

export interface ModelInfo {
  id: string;
  name: string;
  description: string;
  category: ModelCategory;
  filename: string;
  url: string;
  sha256: string | null;
  size_bytes: number;
  downloaded_bytes: number;
  speed_bps: number;
  status: ModelStatus;
  error: string | null;
  local_path: string;
}

export interface DownloadProgressEvent {
  model_id: string;
  downloaded_bytes: number;
  total_bytes: number;
  speed_bps: number;
  status: ModelStatus;
  error: string | null;
}

export interface WakeTestResult {
  ok: boolean;
  wake_word: string;
  confidence: number;
  message_fa: string;
}
