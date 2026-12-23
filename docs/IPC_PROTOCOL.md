# Mana v1.0 — JSON-RPC IPC Protocol Specification

- **Protocol Version:** `"1.0"`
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

## 3. Canonical Methods (13 Core Messages)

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
  "wake_word": "hey_mana"
}
```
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
  - `find_files`, `open_path`, `open_folder`, `print_file`, `open_url`, `open_settings`
  - `take_screenshot`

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
