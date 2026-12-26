# Mana v1.2 — Architecture & Integration Spec

> **Single source of truth** for Mana v1.2's three runtime upgrades closing the remaining gap with OpenAI Skydive, extending v1.0 (`docs/ARCHITECTURE.md`) and v1.1 (`docs/V1_1_DESIGN.md`) with **100% backward-compatible** IPC additions (`protocol_version` remains `"1.0"`).

---

## 1. Overview of the 3 Upgrades

| # | Upgrade | Rust Core / Host | Python Sidecar | UI (`app/src`) |
|---|---|---|---|---|
| 1 | **Live Background Audio Capture + Real-Time VAD Barge-in Loop** | `crates/mana-audio` (`AudioRuntimeController`, `AudioRuntimeStatus`, `open_default_capture_source`) wired into `app/src-tauri` `SidecarManager` `ActivitySink`, wake detection, utterance streaming, and `BargeInDetected` | Existing `wake_detected`, `utterance_audio`, inline `interrupt` | Live audio runtime status indicator (`audio-status`) |
| 2 | **OS-Wide Global Kill Switch (`Esc × 2`) & Human Mouse Override** | `crates/mana-platform` (`GlobalEscapeMonitor`, `GlobalEscapeCapability`, `MouseOverrideGuard`, `MouseOverrideConfig`, `MouseOverrideEvent`, `InputGuardStatus`, `RisingEdgeTracker`) wired into `app/src-tauri` | Handles `InterruptReason::MouseOverride` (`"mouse_override"`) identically to kill switch: cancels workflow, clears annotations, transitions overlay to `idle` | Displays `mouse_override` reason toast/banner + global escape hook capability badge + settings toggles |
| 3 | **Multi-Step Autonomous GUI Workflow Engine (`Plan → Act → Observe → Verify`)** | `app/src-tauri` forwards `gui_workflow_progress` → Tauri event `"gui-workflow-progress"`, arms/disarms `MouseOverrideGuard` across workflow lifecycle | `gui_workflow_progress` notification from bounded multi-step loop in `vision.py` / `brain.py` / `server.py` | Compact RTL workflow step progress HUD (cancelable via `interrupt`) + Settings fields |

---

## 2. Protocol Delta (v1.1 → v1.2)

Canonical JSON-RPC definitions live in:
- Rust: `crates/mana-protocol/src/{methods.rs, messages.rs, lib.rs}`
- JSON Schema: `crates/mana-protocol/schemas/protocol.schema.json`
- Python mirror: `sidecar/mana_sidecar/protocol.py`
- Wire spec: `docs/IPC_PROTOCOL.md`

### 2.1 New JSON-RPC Method (17 → 18 total)

| Method | Direction | Kind | Rust Types (`mana-protocol`) | Python Constants/Classes |
|---|---|---|---|---|
| `gui_workflow_progress` | Sidecar → Rust | Notification | `methods::GUI_WORKFLOW_PROGRESS`, `GuiWorkflowPhase`, `GuiWorkflowProgressParams` | `METHOD_GUI_WORKFLOW_PROGRESS`, `GUI_WORKFLOW_PHASES`, `GuiWorkflowProgressParams` |

**`GuiWorkflowPhase`** (`snake_case`):
`"observing" | "planning" | "waiting_confirm" | "executing" | "done" | "cancelled" | "stuck" | "error"`

**`GuiWorkflowProgressParams`**:
```ts
{
  workflow_id: string;
  goal: string;
  step_index: number;
  max_steps: number;
  phase: GuiWorkflowPhase;
  action_label_fa?: string | null;
  completed_steps: string[]; // defaults to []
  message_fa?: string | null;
  error?: string | null;
}
```

### 2.2 Extended `InterruptReason`

| Rust Variant | Python / Wire / TS Value | Default Target Overlay State | Trigger |
|---|---|---|---|
| `InterruptReason::MouseOverride` | `"mouse_override"` | `"idle"` | Human moved pointer `> mouse_override_threshold_px` outside agent move grace window during an active GUI workflow |

Existing variants (`"barge_in"`, `"kill_switch"`, `"user_cancel"`, `"esc_double_tap"`) are unchanged.

### 2.3 Backward-Compatible Extensions to `VisionConfig`

All 4 new fields carry `#[serde(default = "...")]` in Rust and defaults in Python so v1.1 JSON payloads omitting them continue to deserialize cleanly:

| Field | Rust Type | Default | Description |
|---|---|---|---|
| `max_gui_steps` | `u32` | `8` | Maximum `Plan → Act → Observe → Verify` iterations per workflow |
| `step_delay_ms` | `u64` | `450` | Wait duration after executing a GUI action before re-observing |
| `mouse_override_enabled` | `bool` | `true` | Enable automatic `mouse_override` interrupt during active GUI workflows |
| `mouse_override_threshold_px` | `u32` | `45` | Minimum Euclidean pixel delta from expected cursor position to trigger override |

---

## 3. Tauri Host Runtime DTOs, Commands & Events

> **Single source of truth note:** To avoid duplicate Rust structs across crates, `AudioRuntimeStatus` is exported by `crates/mana-audio` and `InputGuardStatus` / `GlobalEscapeCapability` are exported by `crates/mana-platform`. They are **Tauri Host ↔ Frontend** DTOs (not sidecar JSON-RPC messages).

### 3.1 `AudioRuntimeStatus` (`mana_audio::AudioRuntimeStatus`)
```ts
export type AssistantActivity = "Idle" | "Listening" | "Speaking" | "Acting";

export interface AudioRuntimeStatus {
  running: boolean;
  listening: boolean;
  backend: string; // e.g. "pipewire (pw-record)", "pulseaudio (parec)", "alsa (arecord)", "cpal", "mock", "unavailable"
  device_name: string | null;
  activity: AssistantActivity;
  barge_in_enabled: boolean;
  last_rms: number;
  last_error: string | null;
}
```

### 3.2 `GlobalEscapeCapability` & `InputGuardStatus` (`mana_platform`)
```ts
// Serde: #[serde(tag = "kind", rename_all = "snake_case")]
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
```

### 3.3 New Tauri Commands & Events

| Kind | Name | Signature / Payload |
|---|---|---|
| Command | `get_audio_runtime_status` | `() -> AudioRuntimeStatus` |
| Command | `get_input_guard_status` | `() -> InputGuardStatus` |
| Event | `"gui-workflow-progress"` | `GuiWorkflowProgressParams` (forwarded 1:1 from sidecar `gui_workflow_progress`) |
| Event | `"audio-status"` | `AudioRuntimeStatus` (emitted on start/stop/error/activity transitions, throttled RMS updates) |

Existing commands reused: `toggle_listening`, `test_wake_word`, `trigger_interrupt`, `record_kill_switch_key`, `save_settings`, `respond_confirmation`.

---

## 4. Runtime Data Flows

### 4.1 Live Audio Capture + VAD Barge-in
```text
app/src-tauri setup():
  AudioRuntimeController::start_default(device_name, on_event)
    ├─ Uses cpal when enabled, else pw-record / parec / arecord subprocess fallback
    └─ If unavailable (headless / no mic): records last_error, emits "audio-status", never panics
  SidecarManager registers ActivitySink -> controller.set_assistant_activity(activity)
  On PipelineEvent::WakeDetected      -> sidecar.send_wake_detected(...) + overlay "listening"
  On PipelineEvent::UtteranceCaptured -> sidecar.send_utterance_audio(...)
  On PipelineEvent::BargeInDetected   -> stop TTS + sidecar.send_interrupt(InterruptReason::BargeIn)
  On save_settings (barge_in changed) -> controller.update_barge_in_config(...)
  On toggle_listening / test_wake_word -> controller.force_trigger_wake()
```

### 4.2 Global `Esc × 2` Kill Switch & Mouse Override Guard
```text
app/src-tauri setup():
  GlobalEscapeMonitor::start(poll_ms, || feed KillSwitchDetector)
    ├─ Windows: GetAsyncKeyState(VK_ESCAPE) with RisingEdgeTracker
    ├─ Linux X11: xinput rising-edge keycode 9 (no root required)
    └─ Wayland / Headless: WindowFallbackOnly (idle, no failing subprocesses)
  When KillSwitchDetector triggers -> sidecar.send_interrupt(InterruptReason::EscDoubleTap)

During active GUI workflow (arm on gui_workflow_progress phase ∈ {observing, planning, waiting_confirm, executing}; disarm on {done, cancelled, stuck, error}):
  MouseOverrideGuard::begin_workflow(cursor)
  Before host executes click_at / scroll_at -> guard.record_agent_move(target, now_ms)
  Periodic cursor check (e.g. 50–80ms while active):
    if let Some(_ev) = guard.check_cursor(actual, now_ms):
      sidecar.send_interrupt(InterruptReason::MouseOverride)
      guard.end_workflow()
```

### 4.3 Multi-Step Autonomous GUI Workflow Engine
```text
User: "تنظیمات شبکه رو باز کن و وای‌فای رو خاموش کن"
  → Sidecar starts workflow_id = "wf-<id>", max_steps = vision.max_gui_steps
  → Loop step_index = 1..=max_steps:
      1. Emit gui_workflow_progress(phase="observing")
      2. Capture ui_tree (+ screenshot if needed) via tool_call
      3. Detect stuck state (identical screen hash / repeated identical action) → emit phase="stuck" & abort
      4. Emit gui_workflow_progress(phase="planning")
      5. Plan next action or completion via VisionEngine (checking cancel_event)
         - If goal satisfied → emit phase="done", break
      6. If dry_run_gui_actions || risk_level == "high":
         - Emit gui_workflow_progress(phase="waiting_confirm", action_label_fa=...)
         - Emit visual_annotation(kind="dry_run_click", request_id=confirm_id)
         - Wait confirm_response OR interrupt (if rejected/cancelled → phase="cancelled", break)
      7. Emit gui_workflow_progress(phase="executing", action_label_fa=...)
      8. Execute tool_call(click_at | scroll_at | press_key_combo | type_text)
      9. Append step summary to completed_steps, sleep vision.step_delay_ms (interruptible via cancel_event.wait)
  → Always clear annotations & emit terminal phase (done | cancelled | stuck | error)
```

---

## 5. Safety Invariants

1. **Bounded execution.** Workflows never exceed `vision.max_gui_steps` (clamped safely, default `8`) and abort with `phase="stuck"` on repeated identical UI states/actions.
2. **Human always wins.** Both `Esc × 2` (`esc_double_tap`) and human pointer movement (`mouse_override`) preempt workflows inline, clear dry-run/guide annotations, and disarm cleanly (single-shot per takeover).
3. **Agent moves never self-trigger.** `MouseOverrideGuard::record_agent_move` grants a `grace_after_agent_move_ms` window (default `150ms`) around host-initiated cursor moves.
4. **Dry-run & high-risk confirmation preserved per step.** Every step in a multi-step workflow obeys v1.1 safety invariants: `dry_run_gui_actions` and high-risk actions/key combos always pause in `waiting_confirm` until explicitly approved via `confirm_response`.
5. **Graceful headless/Wayland degradation.** Missing mic backends, missing `xinput`, or Wayland sessions report typed capability/error status without panicking, hanging, or spawning failing loops.
6. **Interruptible waits.** Step delays MUST use `cancel_event.wait(step_delay_ms / 1000)` — never uninterruptible `time.sleep(...)`.
7. **Zero breaking wire changes.** v1.0 and v1.1 JSON payloads deserialize unchanged under `protocol_version = "1.0"`.

---

## 6. Stage 2 Worker Checklists

### `v12-gui-agent` (`sidecar/mana_sidecar/**`)
- [ ] Extend `vision.py::VisionConfig` with `max_gui_steps=8`, `step_delay_ms=450`, `mouse_override_enabled=True`, `mouse_override_threshold_px=45` (backward-compatible `from_dict`).
- [ ] Implement bounded multi-step `Plan → Act → Observe → Verify` workflow loop emitting `METHOD_GUI_WORKFLOW_PROGRESS` notifications across all `GuiWorkflowPhase` values.
- [ ] Detect stuck loops (repeated UI/action fingerprint) and emit `phase="stuck"`.
- [ ] Use `cancel_event.wait(...)` for `step_delay_ms` and re-check `cancel_event` before every tool call and VLM call.
- [ ] Route dry-run/high-risk steps through `waiting_confirm` + `visual_annotation(kind="dry_run_click", request_id=confirm_id)` + `confirm_response`.
- [ ] Handle `mouse_override` in inline `_handle_interrupt` (same immediate preemption as `esc_double_tap`/`kill_switch`, clearing annotations, `overlay_state="idle"`).
- [ ] Add unit & integration tests covering completion, max_steps limit, stuck detection, cancel/barge-in/mouse_override mid-delay, and high-risk step confirmation.

### `v12-tauri-runtime` (`app/src-tauri/**`)
- [ ] Update exhaustive `match InterruptReason` arms in `app/src-tauri/src/sidecar.rs` (lines ~65, ~75, ~837) for `InterruptReason::MouseOverride` (default overlay state `OverlayState::Idle`, clear Persian message e.g. `"کنترل ماوس به کاربر بازگردانده شد."`).
- [ ] Update `VisionConfig` struct literal in `app/src-tauri/src/settings.rs` (~line 280) with the 4 new v1.2 fields.
- [ ] Wire `AudioRuntimeController` (`mana-audio`) into `app/src-tauri` startup, `ActivitySink`, `PipelineEvent` forwarding (`WakeDetected`, `UtteranceCaptured`, `BargeInDetected`), `save_settings` barge-in hot-reload, `toggle_listening`/`test_wake_word` (`force_trigger_wake`), and emit `"audio-status"` events.
- [ ] Wire `GlobalEscapeMonitor` (`mana-platform`) to feed `KillSwitchDetector` -> `send_interrupt(InterruptReason::EscDoubleTap)`.
- [ ] Wire `MouseOverrideGuard` (`mana-platform`): arm/disarm from `gui_workflow_progress` phase, call `record_agent_move` before host `click_at`/`scroll_at` execution, poll cursor while active, emit `send_interrupt(InterruptReason::MouseOverride)` on takeover.
- [ ] Forward sidecar `methods::GUI_WORKFLOW_PROGRESS` notifications as Tauri event `"gui-workflow-progress"`.
- [ ] Register Tauri commands `get_audio_runtime_status` and `get_input_guard_status`.
- [ ] Cleanly stop `AudioRuntimeController` and `GlobalEscapeMonitor` on app exit.

### `v12-ui-and-docs` (`app/src/**`, docs/README as assigned)
- [ ] Extend `app/src/types.ts` with `InterruptReason` (`"mouse_override"`), `VisionConfig` v1.2 fields, `GuiWorkflowPhase`, `GuiWorkflowProgressParams`, `AssistantActivity`, `AudioRuntimeStatus`, `GlobalEscapeCapability`, `InputGuardStatus`.
- [ ] Update `DEFAULT_VISION_CONFIG` in `app/src/tauri.ts` and add typed wrappers `getAudioRuntimeStatus()` and `getInputGuardStatus()`.
- [ ] Listen to `"gui-workflow-progress"` in overlay/HUD and render compact RTL workflow progress pill (goal, step `step_index / max_steps`, Persian `action_label_fa` / `message_fa`, phase badge, and Stop button invoking `triggerInterrupt("user_cancel")`).
- [ ] Listen to `"audio-status"` and show live mic/barge-in backend status + `InputGuardStatus` (`NativeOsHook` vs `WindowFallbackOnly`) in Settings.
- [ ] Add Settings controls for `max_gui_steps`, `step_delay_ms`, `mouse_override_enabled`, and `mouse_override_threshold_px`.
- [ ] Handle `"mouse_override"` label cleanly in `Overlay.tsx` interrupt banner.
