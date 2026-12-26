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

// ---------- Mana v1.1: Visual Guide & Dry-Run Overlay ----------

export type VisualAnnotationOp = "show" | "append" | "clear";

export type VisualAnnotationKind =
  | "box"
  | "arrow"
  | "label"
  | "cursor_target"
  | "dry_run_click";

export interface VisualAnnotationItem {
  id: string;
  kind: VisualAnnotationKind;
  x: number;
  y: number;
  width?: number | null;
  height?: number | null;
  screen_width: number;
  screen_height: number;
  normalized: boolean;
  label?: string | null;
  color?: string | null;
  duration_ms?: number | null;
  request_id?: string | null;
  action_summary?: string | null;
  risk_level?: "low" | "high" | string | null;
}

export interface VisualAnnotationParams {
  op: VisualAnnotationOp;
  annotations: VisualAnnotationItem[];
  clear_ids?: string[] | null;
  screen_width?: number | null;
  screen_height?: number | null;
}

export type VisualAnnotationPayload = VisualAnnotationParams;

// ---------- Mana v1.1: Barge-in & Kill Switch ----------

export type InterruptReason =
  | "barge_in"
  | "kill_switch"
  | "user_cancel"
  | "esc_double_tap"
  | "mouse_override";

export interface InterruptResult {
  interrupted: boolean;
  reason: InterruptReason;
  cancelled_utterances: number;
  cancelled_actions: number;
  cleared_annotations: boolean;
  overlay_state: OverlayState;
}

export interface InterruptEventPayload {
  reason: InterruptReason;
  message_fa?: string | null;
  overlay_state?: OverlayState | null;
  cleared_annotations?: boolean;
}

export interface BargeInSettings {
  enabled: boolean;
  energy_multiplier: number;
  fallback_rms_threshold: number;
  min_speech_prob: number;
  min_speech_frames: number;
  grace_ms: number;
  cooldown_ms: number;
  auto_capture_utterance: boolean;
}

export interface KillSwitchSettings {
  enabled: boolean;
  key: string;
  window_ms: number;
  min_interval_ms: number;
}

// ---------- Mana v1.1 / v1.2: Vision Config ----------

export interface VisionConfig {
  enabled: boolean;
  provider: LlmProvider;
  base_url: string;
  model: string;
  api_key: string | null;
  timeout_s: number;
  max_image_width: number;
  dry_run_gui_actions: boolean;
  ocr_fallback: boolean;
  max_gui_steps: number;
  step_delay_ms: number;
  mouse_override_enabled: boolean;
  mouse_override_threshold_px: number;
}

// ---------- Mana v1.2: Multi-Step GUI Workflows & Runtime Status ----------

export type GuiWorkflowPhase =
  | "observing"
  | "planning"
  | "waiting_confirm"
  | "executing"
  | "done"
  | "cancelled"
  | "stuck"
  | "error";

export interface GuiWorkflowProgressParams {
  workflow_id: string;
  goal: string;
  step_index: number;
  max_steps: number;
  phase: GuiWorkflowPhase;
  action_label_fa?: string | null;
  completed_steps: string[];
  message_fa?: string | null;
  error?: string | null;
}

export type AssistantActivity = "Idle" | "Listening" | "Speaking" | "Acting";

export interface AudioRuntimeStatus {
  running: boolean;
  listening: boolean;
  backend: string;
  device_name: string | null;
  activity: AssistantActivity;
  barge_in_enabled: boolean;
  last_rms: number;
  last_error: string | null;
}

export type GlobalEscapeCapability =
  | { kind: "native_os_hook"; backend: string }
  | { kind: "window_fallback_only"; reason: string };

export interface InputGuardStatus {
  escape_capability: GlobalEscapeCapability;
  escape_monitor_running: boolean;
  mouse_override_enabled: boolean;
  mouse_override_active: boolean;
  mouse_override_threshold_px: number;
}

// ---------- Mana v1.1: MCP Client ----------

export type McpTransport = "stdio" | "http";

export interface McpServerConfig {
  id: string;
  name: string;
  transport: McpTransport;
  command: string | null;
  args: string[];
  env: Record<string, string>;
  url: string | null;
  headers: Record<string, string>;
  enabled: boolean;
  require_confirmation: boolean;
  trusted_tools: string[];
  timeout_s: number;
}

export interface McpServerStatus {
  id: string;
  name: string;
  transport: McpTransport;
  enabled: boolean;
  connected: boolean;
  tool_count: number;
  error?: string | null;
}

export interface McpStatusResult {
  servers: McpServerStatus[];
  total_tools: number;
}

export interface McpToolDescriptor {
  namespaced_name: string;
  server_id: string;
  name: string;
  description: string;
  requires_confirmation: boolean;
  read_only_hint?: boolean | null;
  input_schema: Record<string, unknown>;
}

export interface ListMcpToolsResult {
  tools: McpToolDescriptor[];
}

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
  vision: VisionConfig;
  barge_in: BargeInSettings;
  kill_switch: KillSwitchSettings;
  mcp_servers: McpServerConfig[];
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
  screen_capture?: boolean;
  ui_tree_inspection?: boolean;
  gui_input?: boolean;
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
