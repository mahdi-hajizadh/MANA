# Mana v1.0 / v1.1 / v1.2 — JSON-RPC IPC Protocol Specification

- **Protocol Version:** `"1.0"` *(Mana v1.1 adds 4 backward-compatible methods, 6 GUI tool names, and optional `vision` / `mcp_servers` fields on `config_update`; Mana v1.2 adds `gui_workflow_progress`, `InterruptReason::mouse_override`, and 4 optional `VisionConfig` workflow/guard fields without bumping the wire version.)*
- **Transport:** Newline-delimited UTF-8 JSON (`NDJSON`, one JSON object per `\n`) over `stdin` (Rust → Sidecar) and `stdout` (Sidecar → Rust).
- **Logging:** Sidecar diagnostic logs MUST go exclusively to `stderr` (or log files), **NEVER** to `stdout`.
- **Framing:** Every message MUST include `"jsonrpc": "2.0"` and `"protocol_version": "1.0"`.

---

## 1. Envelope Types

### Request (expects a Response with matching `id`)
```json
{
  "jsonrpc": "2.0",
  "protocol_version": "1.0",
  "id": "req-001",
  "method": "health",
  "params": {}
}
```

### Response (success)
```json
{
  "jsonrpc": "2.0",
  "protocol_version": "1.0",
  "id": "req-001",
  "result": { "status": "ok" }
}
```

### Response (error)
```json
{
  "jsonrpc": "2.0",
  "protocol_version": "1.0",
  "id": "req-001",
  "error": {
    "code": -32001,
    "message": "Tool execution failed",
    "data": { "detail": "Window control unavailable on Wayland" }
  }
}
```

### Notification (one-way event, no `id`)
```json
{
  "jsonrpc": "2.0",
  "protocol_version": "1.0",
  "method": "overlay_state",
  "params": { "state": "listening", "title": "گوش می‌دم", "body": "بگو دستورت را" }
}
```

---

## 2. Standard Error Codes

| Code | Name | Meaning |
|---|---|---|
| `-32700` | `PARSE_ERROR` | Invalid JSON line |
| `-32600` | `INVALID_REQUEST` | Missing `jsonrpc`/`protocol_version`/`method` |
| `-32601` | `METHOD_NOT_FOUND` | Unknown method name |
| `-32602` | `INVALID_PARAMS` | Schema validation failed |
| `-32603` | `INTERNAL_ERROR` | Unhandled sidecar/host exception |
| `-32001` | `TOOL_EXECUTION_ERROR` | OS tool failed cleanly |
| `-32002` | `CONFIRMATION_REQUIRED` | Sensitive tool blocked pending confirmation |
| `-32003` | `UNSUPPORTED_PLATFORM` | Feature unavailable on current OS/compositor |
| `-32004` | `MODEL_NOT_READY` | Required STT/TTS/LLM model not downloaded or offline |

---

## 3. Canonical Methods (18 Messages: 13 v1.0 Core + 4 v1.1 + 1 v1.2 Extensions)

### 3.1 `health` (Request: Rust → Sidecar)
Verifies sidecar liveness and reports detected hardware & loaded providers.
- **Params:** `{}`
- **Result:**
```json
{
  "status": "ok",
  "sidecar_version": "1.0.0",
  "protocol_version": "1.0",
  "hardware": {
    "device": "cuda",
    "gpu_name": "NVIDIA RTX 4060",
    "vram_mb": 8192,
    "recommended_whisper_model": "large-v3"
  },
  "providers": {
    "stt": "faster-whisper",
    "tts": "piper",
    "llm": "ollama"
  }
}
```

### 3.2 `config_update` (Request: Rust → Sidecar)
Pushes runtime configuration changes from Settings / Onboarding.
- **Params:**
```json
{
  "language": "fa",
  "stt_model": "small",
  "stt_device": "auto",
  "tts_provider": "piper",
  "piper_model_path": "/path/to/fa_IR-amir-medium.onnx",
  "llm_provider": "ollama",
  "llm_model": "qwen3:8b",
  "chat_model": "partai/dorna-llama3:8b-instruct-q4_0",
  "llm_base_url": "http://127.0.0.1:11434",
  "openai_api_key": null,
  "wake_word": "hey_mana",
  "vision": {
    "enabled": true,
    "provider": "ollama",
    "base_url": "http://127.0.0.1:11434",
    "model": "qwen2.5vl:7b",
    "api_key": null,
    "timeout_s": 30.0,
    "max_image_width": 1280,
    "dry_run_gui_actions": true,
    "ocr_fallback": true,
    "max_gui_steps": 8,
    "step_delay_ms": 450,
    "mouse_override_enabled": true,
    "mouse_override_threshold_px": 45
  },
  "mcp_servers": [
    {
      "id": "github",
      "name": "GitHub",
      "transport": "stdio",
      "command": "npx",
      "args": ["-y", "@modelcontextprotocol/server-github"],
      "env": {},
      "url": null,
      "headers": {},
      "enabled": true,
      "require_confirmation": true,
      "trusted_tools": ["list_issues"],
      "timeout_s": 20.0
    }
  ]
}
```
*(v1.1: `vision` and `mcp_servers` are optional and omitted when unset for full v1.0 backward compatibility. `transport` is `"stdio" | "http"`. v1.2: `max_gui_steps`, `step_delay_ms`, `mouse_override_enabled`, and `mouse_override_threshold_px` are optional with defaults `8`, `450`, `true`, `45` for full v1.1 backward compatibility.)*
- **Result:** `{ "applied": true }`

### 3.3 `wake_detected` (Notification: Rust → Sidecar)
Emitted by `mana-audio` when `hey_mana.onnx` (or fallback) triggers.
- **Params:**
```json
{
  "wake_word": "hey_mana",
  "confidence": 0.92,
  "timestamp_ms": 1766480000000
}
```

### 3.4 `utterance_audio` (Request: Rust → Sidecar)
Sends a captured spoken utterance for STT + Brain processing.
- **Params:**
```json
{
  "utterance_id": "utt-001",
  "sample_rate": 16000,
  "channels": 1,
  "format": "pcm_s16le",
  "audio_base64": "<base64-encoded bytes>",
  "text_override": null
}
```
*(Note: `text_override` allows direct text commands / E2E testing without microphone audio.)*
- **Result:**
```json
{
  "utterance_id": "utt-001",
  "transcript": "صدا رو بذار روی ۵۰",
  "reply": "صدا روی ۵۰ درصد تنظیم شد.",
  "intent": "action",
  "should_quit": false
}
```

### 3.5 `transcript` (Notification: Sidecar → Rust)
Emitted immediately after STT finishes, before LLM/tool execution completes.
- **Params:**
```json
{
  "utterance_id": "utt-001",
  "text": "صدا رو بذار روی ۵۰",
  "language": "fa",
  "duration_ms": 420
}
```

### 3.6 `overlay_state` (Notification: Sidecar ↔ Rust)
Synchronizes the liquid-glass RTL overlay UI state.
- **Valid `state` values:** `"idle" | "listening" | "thinking" | "speaking" | "confirm" | "error"`
- **Params:**
```json
{
  "state": "thinking",
  "title": "در حال فکر کردن…",
  "body": "صدا رو بذار روی ۵۰",
  "auto_hide_ms": null
}
```

### 3.7 `tool_call` (Request: Sidecar → Rust)
Requests an OS/platform action executed by `crates/mana-platform`.
- **Params:**
```json
{
  "call_id": "tc-001",
  "tool": "set_volume",
  "args": { "percent": 50 },
  "confirmed": false
}
```
- **Supported standard tool names:**
  - `get_volume`, `set_volume`, `change_volume`, `toggle_mute`
  - `get_brightness`, `set_brightness`
  - `lock_screen`, `sleep_pc`, `shutdown_pc`, `restart_pc`, `empty_recycle_bin`
  - `get_battery`, `get_datetime`
  - `get_clipboard`, `set_clipboard`, `type_text`
  - `get_active_window`, `window_control`, `media_control`
  - `open_app`, `close_app`, `list_apps`
  - `find_files`, `open_path`, `open_folder`, `print_file`, `delete_file`, `open_url`, `open_settings`
  - `take_screenshot`
  - **v1.1 screen perception & GUI automation tools:**
    - `capture_screen` — returns `{ width, height, mime_type: "image/png", png_base64, saved_path }`
    - `inspect_ui_tree` — args `{ max_depth?, max_elements? }`, returns `{ app_name, window_title, screen_width, screen_height, elements[], truncated }`
    - `get_cursor_position` — returns `{ x, y }`
    - `click_at` — args `{ x, y, button?: "left"|"right"|"middle", kind?: "single"|"double" }` (respects `confirmed` safety flag)
    - `scroll_at` — args `{ x, y, delta_x, delta_y }`
    - `press_key_combo` — args `{ keys: string[] }` (respects `confirmed` safety flag for high-risk combos)

### 3.8 `tool_result` (Response / Notification: Rust → Sidecar)
Returned as the JSON-RPC `result` of `tool_call` (and also representable as standalone payload `ToolResultPayload` for event streams/tests):
```json
{
  "call_id": "tc-001",
  "ok": true,
  "message_fa": "صدا روی ۵۰ درصد تنظیم شد.",
  "data": { "percent": 50 },
  "error_code": null
}
```

### 3.9 `confirm_request` (Notification / Request: Sidecar → Rust)
Asks the UI/user to confirm a sensitive operation (can be answered by voice OR overlay Accept/Cancel buttons).
- **Params:**
```json
{
  "confirm_id": "cfm-001",
  "tool": "shutdown_pc",
  "args": { "restart": false },
  "summary_fa": "خاموش کردن سیستم",
  "prompt_fa": "مطمئنی؟ خاموش کردن سیستم. بگو بله یا نه."
}
```

### 3.10 `confirm_response` (Notification / Request: Rust → Sidecar)
Delivers user's confirmation decision (from UI button click or voice).
- **Params:**
```json
{
  "confirm_id": "cfm-001",
  "approved": true
}
```

### 3.11 `speak` (Notification: Sidecar → Rust)
Notifies host of spoken TTS output (with optional synthesized WAV/PCM path or base64 audio if host plays it, or `played_by_sidecar: true` when sidecar plays directly).
- **Params:**
```json
{
  "utterance_id": "utt-001",
  "text": "صدا روی ۵۰ درصد تنظیم شد.",
  "provider": "piper",
  "audio_path": null,
  "played_by_sidecar": true
}
```

### 3.12 `cancel` (Notification: Rust → Sidecar)
Cancels active speech/LLM generation (barge-in or tray/overlay cancel button).
- **Params:**
```json
{
  "reason": "user_cancel"
}
```

### 3.13 `shutdown` (Request: Rust → Sidecar)
Gracefully terminates timers, TTS, and the sidecar process.
- **Params:** `{ "timeout_ms": 3000 }`
- **Result:** `{ "bye": true }`

---

## 4. Mana v1.1 Extension Methods

See [V1_1_DESIGN.md](./V1_1_DESIGN.md) for end-to-end flows and safety invariants.

### 3.14 `visual_annotation` (Notification: Sidecar → Rust)
Updates the transparent Visual Guide & Dry-Run Overlay window.
- **Valid `op` values:** `"show" | "append" | "clear"`
- **Valid `kind` values:** `"box" | "arrow" | "label" | "cursor_target" | "dry_run_click"`
- **Params:**
```json
{
  "op": "show",
  "annotations": [
    {
      "id": "dry-001",
      "kind": "dry_run_click",
      "x": 640.0,
      "y": 360.0,
      "width": 120.0,
      "height": 44.0,
      "screen_width": 1920,
      "screen_height": 1080,
      "normalized": false,
      "label": "ارسال",
      "color": "#f59e0b",
      "duration_ms": null,
      "request_id": "cfm-dry-001",
      "action_summary": "کلیک روی دکمه ارسال",
      "risk_level": "high"
    }
  ],
  "clear_ids": null,
  "screen_width": 1920,
  "screen_height": 1080
}
```
- **Dry-run approval:** When the user clicks Approve or Cancel on a `dry_run_click` card, the host reuses `confirm_response` with `confirm_id = item.request_id`.

### 3.15 `interrupt` (Request or Notification: Rust → Sidecar)
Instant override for barge-in, global kill switch, or double-tap `Esc`. Handled **inline** on the sidecar reader loop so it preempts active work immediately.
- **Valid `reason` values:** `"barge_in" | "kill_switch" | "user_cancel" | "esc_double_tap" | "mouse_override"` *(v1.2 adds `"mouse_override"` when human pointer movement takes control during an active GUI workflow.)*
- **Params:**
```json
{
  "reason": "esc_double_tap",
  "cancel_tts": true,
  "cancel_actions": true,
  "clear_annotations": true,
  "next_overlay_state": "idle"
}
```
*(Only `reason` is required; boolean flags default to `true`.)*
- **Result (when sent as a Request):**
```json
{
  "interrupted": true,
  "reason": "esc_double_tap",
  "cancelled_utterances": 1,
  "cancelled_actions": 1,
  "cleared_annotations": true,
  "overlay_state": "idle"
}
```

### 3.16 `mcp_status` (Request: Rust → Sidecar)
Queries runtime connection status of all configured MCP servers.
- **Params:** `{}`
- **Result:**
```json
{
  "servers": [
    {
      "id": "github",
      "name": "GitHub",
      "transport": "stdio",
      "enabled": true,
      "connected": true,
      "tool_count": 3,
      "error": null
    }
  ],
  "total_tools": 3
}
```

### 3.17 `list_mcp_tools` (Request: Rust → Sidecar)
Lists discovered MCP tools (optionally filtered by `server_id`).
- **Params:** `{ "server_id": null }`
- **Result:**
```json
{
  "tools": [
    {
      "namespaced_name": "mcp__github__list_issues",
      "server_id": "github",
      "name": "list_issues",
      "description": "List repository issues",
      "requires_confirmation": false,
      "read_only_hint": true,
      "input_schema": { "type": "object", "properties": {} }
    }
  ]
}
```

---

## 5. Mana v1.2 Extension Methods

See [V1_2_DESIGN.md](./V1_2_DESIGN.md) for live audio runtime, global kill switch / mouse override guard, and multi-step autonomous GUI workflow architecture.

### 3.18 `gui_workflow_progress` (Notification: Sidecar → Rust)
Streams step-by-step progress of an autonomous multi-step GUI workflow (`Plan → Act → Observe → Verify`) to the Tauri host and overlay UI.
- **Valid `phase` values:** `"observing" | "planning" | "waiting_confirm" | "executing" | "done" | "cancelled" | "stuck" | "error"`
- **Params:**
```json
{
  "workflow_id": "wf-001",
  "goal": "باز کردن تنظیمات شبکه",
  "step_index": 2,
  "max_steps": 8,
  "phase": "executing",
  "action_label_fa": "کلیک روی تب شبکه",
  "completed_steps": ["باز کردن پنجره تنظیمات"],
  "message_fa": "در حال اجرای مرحله ۲ از ۸",
  "error": null
}
```
*(Optional fields: `action_label_fa`, `completed_steps`, `message_fa`, `error`.)*
