# Mana v1.1 — Architecture & Integration Spec

> **Single source of truth** for Mana v1.1's four Skydive-inspired capabilities, extending v1.0 (`docs/ARCHITECTURE.md`) with **100% backward-compatible** IPC additions (`protocol_version` remains `"1.0"`).

---

## 1. Overview of the 4 Capabilities

| # | Capability | Rust Core / Host | Python Sidecar | UI (`app/src`) |
|---|---|---|---|---|
| 1 | **Hybrid Screen Awareness & GUI Automation** | `crates/mana-platform` (`capture_screen`, `inspect_ui_tree`, `get_cursor_position`, `click_at`, `scroll_at`, `press_key_combo`) | `vision.py` (`VisionEngine`, `VisionConfig`, `ScreenAnalysis`, `GuiActionPlan`) | Settings VLM section |
| 2 | **Visual Guide + Dry-Run Overlay** | `app/src-tauri` emits `visual-annotation` event to transparent overlay window | `visual_annotation` JSON-RPC notification; reuses `confirm_response` | Transparent click-through guide + interactive dry-run approve/cancel card |
| 3 | **Barge-In & Global Kill Switch** | `crates/mana-audio` (`AssistantActivity`, `PipelineEvent::BargeInDetected`, `KillSwitchDetector`) + host global `Esc`×2 listener | `interrupt` handler cancels TTS, LLM, GUI loops, MCP calls, and clears annotations | Instant transition to `listening` (barge-in) or `idle` (kill switch) |
| 4 | **MCP Client Support** | `app/src-tauri` Settings persistence, live `config_update`, `mcp_status`, `list_mcp_tools` RPC proxies | `mcp_client.py` (`McpManager`, `McpServerConfig`, stdio & HTTP/SSE transports) | Settings MCP server editor + live status badges + tool list |

---

## 2. Protocol Delta (v1.0 → v1.1)

Canonical definitions live in:
- Rust: `crates/mana-protocol/src/{methods.rs, messages.rs, lib.rs}`
- JSON Schema: `crates/mana-protocol/schemas/protocol.schema.json`
- Python mirror: `sidecar/mana_sidecar/protocol.py`
- Wire spec: `docs/IPC_PROTOCOL.md`

### 2.1 New JSON-RPC Methods (13 → 17 total)
| Method | Direction | Kind | Rust Types | Python Constants/Classes |
|---|---|---|---|---|
| `visual_annotation` | Sidecar → Rust | Notification | `VisualAnnotationParams`, `VisualAnnotationItem`, `VisualAnnotationOp`, `VisualAnnotationKind` | `METHOD_VISUAL_ANNOTATION`, `VisualAnnotationParams`, `VisualAnnotationItem` |
| `interrupt` | Rust → Sidecar | Request **or** Notification | `InterruptParams`, `InterruptReason`, `InterruptResult` | `METHOD_INTERRUPT`, `InterruptParams`, `InterruptResult` |
| `mcp_status` | Rust → Sidecar | Request | `McpStatusParams`, `McpStatusResult`, `McpServerStatus` | `METHOD_MCP_STATUS`, `McpServerStatus` |
| `list_mcp_tools` | Rust → Sidecar | Request | `ListMcpToolsParams`, `ListMcpToolsResult`, `McpToolDescriptor` | `METHOD_LIST_MCP_TOOLS`, `McpToolDescriptor` |

### 2.2 Backward-Compatible Extensions to Existing Methods
- **`config_update` (`ConfigUpdateParams`)** gains two optional fields (`#[serde(default, skip_serializing_if = "Option::is_none")]`):
  - `vision: Option<VisionConfig>`
  - `mcp_servers: Option<Vec<McpServerConfig>>`
  - Existing v1.0 JSON payloads without these fields continue to deserialize with `None`.
  - **Stage 2 note (`tauri-host`):** update struct literals in `app/src-tauri/src/settings.rs` and `app/src-tauri/tests/e2e_sidecar.rs` to populate `vision` and `mcp_servers`.
- **`tool_call`** supports 6 new platform tool names (`methods::GUI_TOOLS` / `GUI_TOOLS`):
  - `capture_screen`, `inspect_ui_tree`, `get_cursor_position`, `click_at`, `scroll_at`, `press_key_combo`
- **`confirm_response`** is **reused** for dry-run GUI overlay approvals (`confirm_id == VisualAnnotationItem.request_id`). No duplicate approval RPC is introduced.
- **`cancel`** remains supported for backward compatibility; new callers SHOULD prefer `interrupt`.

### 2.3 Provider Alias Normalization
- Canonical `VisionConfig.provider` values are `"ollama"` and `"openai_compatible"` (matching `AppSettings.llm_provider`). Sidecar wiring SHOULD also accept `"openai_compat"` as an alias when forwarding to `vision.py`.

---

## 3. Data Flows

### 3.1 Hybrid Screen Awareness (Read-Only / Visual Guide)
```text
User: "این دکمه تنظیمات کجاست؟" / "رو صفحه چی هست؟"
  → Sidecar intent/brain routes to screen awareness ONLY on demand
  → Sidecar calls tool_call("inspect_ui_tree", {max_depth: 6, max_elements: 150})
  → Sidecar calls tool_call("capture_screen", {})  [skipped if UI tree alone suffices]
  → VisionEngine.analyze_screen(question, screenshot_b64, ui_tree, cancel_event)
      ├─ Fast fallback if VLM offline/disabled & ocr_fallback=true: UI tree + optional tesseract OCR
      └─ VLM (Ollama / OpenAI-compatible) returns Persian reply + optional VisualAnnotationItem[]
  → If annotations present: Sidecar emits visual_annotation(op="show", annotations=[...])
      └─ Tauri host forwards Tauri event "visual-annotation" to transparent overlay window
  → Sidecar emits speak + overlay_state("speaking") → overlay_state("idle")
```

### 3.2 GUI Action Automation with Dry-Run Preview
```text
User: "روی دکمه ارسال کلیک کن"
  → Sidecar obtains ui_tree (+ screenshot if ambiguous)
  → VisionEngine.plan_gui_action(goal, screenshot_b64, ui_tree, cancel_event)
      ├─ Fast path: unambiguous deterministic UI tree match (zero VLM latency)
      └─ Fallback: VLM structured JSON plan with coordinate clamping + risk_level ("low" | "high")
  → IF vision.dry_run_gui_actions == true OR risk_level == "high":
      1. Generate confirm_id = "cfm-dry-<id>"
      2. Emit visual_annotation(op="show", [item{kind:"dry_run_click", request_id:confirm_id, action_summary:label_fa, risk_level}])
      3. Emit overlay_state("confirm", ...) + speak(prompt_fa)
      4. WAIT for confirm_response(confirm_id, approved) OR interrupt
      5. Emit visual_annotation(op="clear")
      6. If !approved or interrupted → abort cleanly, never call click_at/press_key_combo
  → Send tool_call("click_at" | "scroll_at" | "press_key_combo", args, confirmed=approved_or_low_risk)
  → Rust dispatcher executes via mana-platform SystemBackend → returns ToolResultPayload
```

### 3.3 Barge-In & Global Kill Switch
```text
Case A — Barge-in (while AssistantActivity is Speaking or Acting):
  mana-audio detects sustained speech above stricter barge-in threshold
  → PipelineEvent::BargeInDetected { peak_rms, speech_frames }
  → Tauri host immediately stops local TTS playback
  → Host sends interrupt({reason: "barge_in", cancel_tts: true, cancel_actions: true, clear_annotations: true, next_overlay_state: "listening"})
  → Sidecar sets cancel_event (aborts LLM/VLM/GUI/MCP in flight), clears pending confirmations, emits visual_annotation(op="clear") + overlay_state("listening")
  → Host forwards interrupting utterance audio as next utterance_audio

Case B — Global Kill Switch (double-tap Esc within 800ms or tray/hotkey):
  KillSwitchDetector triggers
  → Tauri host immediately stops TTS + cancels local UI overlay cards
  → Host sends interrupt({reason: "esc_double_tap" | "kill_switch", cancel_tts: true, cancel_actions: true, clear_annotations: true, next_overlay_state: "idle"})
  → Sidecar aborts everything, clears pending confirmations, emits visual_annotation(op="clear") + overlay_state("idle")
```

### 3.4 MCP Client Discovery & Invocation
```text
Settings UI edits MCP servers → save_settings → Tauri host sends config_update({..., mcp_servers})
  → Sidecar calls McpManager.configure(servers) (hot-reload diff, closes removed/disabled servers)
  → Settings UI polls/refreshes via Tauri commands → host sends mcp_status / list_mcp_tools
During LLM tool calling:
  → Brain merges native Mana tool schemas + McpManager.openai_tool_schemas() (namespaced: mcp__<server_id>__<tool_name>)
  → If LLM invokes mcp__* tool:
      ├─ If McpManager.requires_confirmation(tool_name) → emit confirm_request and wait for confirm_response
      └─ Else invoke McpManager.call_tool(name, args, cancel_event=cancel_event)
```

---

## 4. Safety Invariants

1. **Native OS tools stay first-class.** Screen capture and GUI automation are invoked only on demand when native tools cannot answer/act.
2. **Existing sensitive tools remain strictly gated.** `SENSITIVE_TOOLS` (`close_app`, `print_file`, `delete_file`, `sleep_pc`, `shutdown_pc`, `restart_pc`, `empty_recycle_bin`) are ALWAYS blocked without `confirmed: true` in both sidecar and Rust `dispatcher.rs`.
3. **Dry-run by default for GUI clicks.** `VisionConfig.dry_run_gui_actions` defaults to `true`. High-risk GUI actions (`send`, `delete`, `pay`, `purchase`, `submit`, `format`, `close` in Persian/English) and dangerous key combos (e.g. `Alt+F4`, `Ctrl+W`, `Super+L`) MUST require explicit confirmation (`confirmed: true`) even when dry-run is toggled off.
4. **MCP safe-by-default.** `McpServerConfig.require_confirmation` defaults to `true`; remote tools execute without confirmation only if explicitly allowlisted in `trusted_tools` (or when `require_confirmation == false`).
5. **Cancellation is prompt and non-blocking.** Every network/tool loop (VLM, MCP, GUI) checks `cancel_event`; `interrupt` is handled **inline** on the sidecar stdin reader loop (never queued behind a busy worker thread!).
6. **Wayland resilience.** On Wayland without `ydotool`/`wtype`/AT-SPI, `mana-platform` returns typed `PlatformError::Unsupported` (`error_code = -32003`) with Persian/English guidance — never panics or hangs.
7. **Unified confirmation ID.** Dry-run overlay cards carry `request_id` which maps 1:1 to `confirm_response.confirm_id`.

---

## 5. Stage 2 Integration Checklist

### `tauri-host` (`app/src-tauri/**`)
- Add `VisionSettings` / `McpServerSettings` (or reuse `mana_protocol::VisionConfig` / `McpServerConfig`) to `AppSettings` (`settings.rs`) and pass them in `to_config_update()`.
- Update `e2e_sidecar.rs` `ConfigUpdateParams` literal with `vision: None, mcp_servers: None`.
- Wire `methods::GUI_TOOLS` in `dispatcher.rs` calling the new `SystemBackend` methods (mapping `ScreenCapture`, `UiTree`, `CursorPosition`, `MouseButton`, `ClickKind`).
- Forward `methods::VISUAL_ANNOTATION` notifications from `sidecar.rs` to Tauri event `"visual-annotation"` and show/manage the dedicated transparent always-on-top annotation window (click-through when no `dry_run_click` card is active; interactive when approving/canceling).
- Wire `mana-audio` `AssistantActivity` (`Speaking`/`Acting`/`Listening`/`Idle`) + `PipelineEvent::BargeInDetected` + `KillSwitchDetector` to call `send_interrupt(InterruptParams)`.
- Expose Tauri commands for `interrupt`, `get_mcp_status`, `list_mcp_tools`, and `update_vision_config` / `update_mcp_servers` (reusing `save_settings` + `send_config_update`).

### `frontend-ui` (`app/src/**`)
- Mirror new types in `app/src/types.ts` (`VisionConfig`, `McpServerConfig`, `McpServerStatus`, `McpToolDescriptor`, `VisualAnnotationParams`, `VisualAnnotationItem`, `InterruptReason`).
- Build Visual Guide & Dry-Run Overlay view listening to `"visual-annotation"` (renders `box`, `arrow`, `label`, `cursor_target`, and interactive RTL Persian Approve/Cancel card for `dry_run_click` calling `confirm_response` with `item.request_id`). Handle pixel vs `normalized` coordinate scaling cleanly with `devicePixelRatio`.
- Add Vision / VLM settings section (enable toggle, provider `ollama`/`openai_compatible`, base URL, model, API key, dry-run default toggle, OCR fallback toggle) and MCP Servers section (add/edit/delete stdio/http servers, enable toggle, require_confirmation toggle, trusted_tools list, live connected/tool_count/error status badges, expandable tool list).
- Add a visible quick Stop / Cancel button on the active overlay triggering `interrupt({reason: "user_cancel"})`.

### `sidecar-wiring` (`sidecar/mana_sidecar/**`)
- Wire `VisionEngine` (`vision.py`) and `McpManager` (`mcp_client.py`) into `brain.py`, `llm.py`, and `server.py`.
- Handle `METHOD_INTERRUPT` **inline** on `SidecarServer.serve_forever()` (same fast path as `METHOD_CANCEL`), returning `InterruptResult` when sent as a request and emitting `visual_annotation(op="clear")` + `overlay_state` transition (`listening` or `idle`).
- Handle `METHOD_MCP_STATUS` and `METHOD_LIST_MCP_TOOLS` requests returning `McpStatusResult` / `ListMcpToolsResult` shapes.
- Extend `_handle_config_update` to hot-reload `VisionEngine` (normalizing `openai_compatible` → `openai_compat`; catch `VisionCancelledError` cleanly on barge-in) and `McpManager.configure(servers)` when `vision` / `mcp_servers` keys are present.
- Route dry-run GUI confirmations through `visual_annotation(kind="dry_run_click", request_id=confirm_id)` + existing pending confirmation map answered by `confirm_response`.
- Run `McpManager.shutdown()` inside `_handle_shutdown()`.
