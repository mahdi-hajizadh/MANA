"""Bidirectional NDJSON JSON-RPC 2.0 stdio server for the Mana v1.0 sidecar."""

from __future__ import annotations

import base64
import logging
import sys
import threading
import uuid
from dataclasses import dataclass
from typing import Any, TextIO

from .brain import ManaBrain
from .hardware import detect_hardware
from .llm import LlmProvider, create_llm_provider
from .mcp_client import McpCancelledError, McpManager, McpServerConfig
from .memory import Memory
from .protocol import (
    ERR_INTERNAL_ERROR,
    ERR_INVALID_PARAMS,
    ERR_METHOD_NOT_FOUND,
    ERR_TOOL_EXECUTION_ERROR,
    INTERRUPT_REASONS,
    METHOD_CANCEL,
    METHOD_CONFIG_UPDATE,
    METHOD_CONFIRM_REQUEST,
    METHOD_CONFIRM_RESPONSE,
    METHOD_GUI_WORKFLOW_PROGRESS,
    METHOD_HEALTH,
    METHOD_INTERRUPT,
    METHOD_LIST_MCP_TOOLS,
    METHOD_MCP_STATUS,
    METHOD_OVERLAY_STATE,
    METHOD_SHUTDOWN,
    METHOD_SPEAK,
    METHOD_TOOL_CALL,
    METHOD_TRANSCRIPT,
    METHOD_UTTERANCE_AUDIO,
    METHOD_VISUAL_ANNOTATION,
    METHOD_WAKE_DETECTED,
    OVERLAY_STATES,
    PROTOCOL_VERSION,
    SIDECAR_VERSION,
    InterruptResult,
    McpServerStatus,
    McpToolDescriptor,
    ProtocolError,
    ToolResult,
    decode_message,
    encode_message,
    is_response,
    make_error_response,
    make_notification,
    make_request,
    make_response,
)
from .stt import SttProvider, create_stt_provider
from .timers import TimerManager
from .tts import TtsCancelledError, TtsProvider, create_tts_provider
from .vision import VisionCancelledError, VisionConfig, VisionEngine

logger = logging.getLogger(__name__)


@dataclass
class _PendingCall:
    event: threading.Event
    response: dict[str, Any] | None = None


class SidecarServer:
    """Thread-safe NDJSON JSON-RPC event loop communicating over stdin/stdout."""

    def __init__(
        self,
        *,
        stdin: TextIO | None = None,
        stdout: TextIO | None = None,
        mock: bool = False,
        config: dict[str, Any] | None = None,
        tool_timeout_s: float = 30.0,
        vision_engine: VisionEngine | None = None,
        mcp_manager: McpManager | None = None,
    ) -> None:
        if stdin is None or stdout is None:
            for stream, err_mode in (
                (sys.stdin, "strict"),
                (sys.stdout, "strict"),
                (sys.stderr, "replace"),
            ):
                if hasattr(stream, "reconfigure"):
                    try:
                        stream.reconfigure(encoding="utf-8", errors=err_mode)
                    except Exception:
                        pass
        self._stdin = stdin if stdin is not None else sys.stdin
        self._stdout = stdout if stdout is not None else sys.stdout
        self._mock = mock
        self._tool_timeout_s = tool_timeout_s

        self._write_lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._pending_calls: dict[str, _PendingCall] = {}
        self._config_lock = threading.Lock()
        self._active_lock = threading.Lock()
        self._active_cancel_event: threading.Event | None = None
        self._active_utterances = 0
        self._active_actions = 0
        self._annotations_visible = False
        self._tts_cancel_event = threading.Event()
        self._cancelled = threading.Event()
        self._shutdown_event = threading.Event()
        self._workers_lock = threading.Lock()
        self._workers: list[threading.Thread] = []

        self._config: dict[str, Any] = dict(config or {})
        self._mcp_transports: dict[str, str] = {}
        self._hardware = detect_hardware(force_cpu=mock)
        self._memory = Memory()
        self._timers = TimerManager(on_fire=self._on_timer_fire)

        self._stt: SttProvider = create_stt_provider(
            model=str(self._config.get("stt_model", "auto")),
            device=str(self._config.get("stt_device", "auto")),
            mock=mock,
        )
        self._tts: TtsProvider = create_tts_provider(
            provider=str(self._config.get("tts_provider", "null" if mock else "piper")),
            piper_bin=str(self._config.get("piper_bin", "piper")),
            piper_model_path=str(self._config.get("piper_model_path", "")),
            piper_config_path=str(self._config.get("piper_config_path", "")),
        )
        self._llm: LlmProvider = create_llm_provider(
            provider=str(self._config.get("llm_provider", "mock" if mock else "ollama")),
            base_url=self._config.get("llm_base_url"),
            model=self._config.get("llm_model"),
            chat_model=self._config.get("chat_model"),
            api_key=self._config.get("openai_api_key"),
            mock=mock,
        )
        self._vision: VisionEngine = vision_engine or VisionEngine(
            VisionConfig.from_dict(self._config.get("vision"))
        )
        self._mcp: McpManager = mcp_manager or McpManager()
        if isinstance(self._config.get("mcp_servers"), list):
            try:
                self._apply_mcp_servers(self._config["mcp_servers"])
            except ProtocolError:
                logger.warning("Ignoring invalid initial mcp_servers config", exc_info=True)

        self._brain = ManaBrain(
            execute_tool=self._execute_tool_rpc,
            llm=self._llm,
            timers=self._timers,
            on_confirm_request=self._emit_confirm_request,
            on_stop_speaking=self._handle_stop_speaking,
            memory=self._memory,
            vision=self._vision,
            mcp=self._mcp,
            on_visual_annotation=self._emit_visual_annotation,
            on_gui_workflow_progress=self._emit_gui_workflow_progress,
        )

    # ------------------------------------------------------------------
    # Low-level NDJSON I/O helpers
    # ------------------------------------------------------------------

    def _send(self, message: dict[str, Any]) -> None:
        line = encode_message(message)
        with self._write_lock:
            self._stdout.write(line)
            self._stdout.flush()

    def emit_notification(self, method: str, params: dict[str, Any]) -> None:
        self._send(make_notification(method, params))

    def emit_overlay_state(
        self,
        state: str,
        title: str = "",
        body: str = "",
        auto_hide_ms: int | None = None,
    ) -> None:
        self.emit_notification(
            METHOD_OVERLAY_STATE,
            {
                "state": state,
                "title": title,
                "body": body,
                "auto_hide_ms": auto_hide_ms,
            },
        )

    def _emit_visual_annotation(
        self,
        op: str,
        annotations: list[dict[str, Any]] | None = None,
        clear_ids: list[str] | None = None,
        screen_width: int | None = None,
        screen_height: int | None = None,
    ) -> None:
        items = list(annotations or [])
        with self._active_lock:
            if op == "clear" and not clear_ids:
                self._annotations_visible = False
            elif op in ("show", "append") and items:
                self._annotations_visible = True
        self.emit_notification(
            METHOD_VISUAL_ANNOTATION,
            {
                "op": op,
                "annotations": items,
                "clear_ids": clear_ids,
                "screen_width": screen_width,
                "screen_height": screen_height,
            },
        )

    def _emit_gui_workflow_progress(self, payload: dict[str, Any]) -> None:
        self.emit_notification(METHOD_GUI_WORKFLOW_PROGRESS, payload)

    def _emit_speak(
        self,
        utterance_id: str,
        text: str,
        *,
        cancel_event: threading.Event | None = None,
    ) -> None:
        if not text:
            return
        if cancel_event is not None and cancel_event.is_set():
            return
        with self._config_lock:
            tts = self._tts
        with self._active_lock:
            tts_cancel = self._tts_cancel_event
        effective_cancel = cancel_event or tts_cancel
        if effective_cancel.is_set():
            return
        audio_path: str | None = None
        provider_name = tts.name
        try:
            res = tts.synthesize(text, cancel_event=effective_cancel)
            audio_path = res.audio_path
            provider_name = res.provider
        except TtsCancelledError:
            return
        except Exception:
            logger.exception("TTS synthesis failed; emitting text-only speak event")
        if effective_cancel.is_set() or self._cancelled.is_set():
            return
        self.emit_notification(
            METHOD_SPEAK,
            {
                "utterance_id": utterance_id,
                "text": text,
                "provider": provider_name,
                "audio_path": audio_path,
                "played_by_sidecar": False,
            },
        )

    def _on_timer_fire(self, message: str) -> None:
        if self._shutdown_event.is_set():
            return
        self._emit_speak(f"timer-{uuid.uuid4().hex[:6]}", message)

    def _handle_stop_speaking(self) -> None:
        self._cancelled.set()
        with self._active_lock:
            self._tts_cancel_event.set()
            active = self._active_cancel_event
        if active is not None:
            active.set()
        with self._config_lock:
            tts = self._tts
        try:
            tts.cancel()
        except Exception:
            pass
        self.emit_overlay_state("idle", "", "")

    def _emit_confirm_request(
        self,
        confirm_id: str,
        tool: str,
        args: dict[str, Any],
        summary_fa: str,
        prompt_fa: str,
    ) -> None:
        self.emit_notification(
            METHOD_CONFIRM_REQUEST,
            {
                "confirm_id": confirm_id,
                "tool": tool,
                "args": args,
                "summary_fa": summary_fa,
                "prompt_fa": prompt_fa,
            },
        )

    # ------------------------------------------------------------------
    # Outgoing RPC: tool_call -> await correlated response from host
    # ------------------------------------------------------------------

    def _execute_tool_rpc(
        self,
        tool: str,
        args: dict[str, Any],
        confirmed: bool,
    ) -> ToolResult:
        call_id = f"tc-{uuid.uuid4().hex[:8]}"
        if self._cancelled.is_set():
            return ToolResult(
                call_id=call_id,
                ok=False,
                message_fa="لغو شد.",
                error_code=ERR_TOOL_EXECUTION_ERROR,
            )
        slot = _PendingCall(event=threading.Event())
        with self._pending_lock:
            self._pending_calls[call_id] = slot
        with self._active_lock:
            self._active_actions += 1

        try:
            self._send(
                make_request(
                    call_id,
                    METHOD_TOOL_CALL,
                    {
                        "call_id": call_id,
                        "tool": tool,
                        "args": args,
                        "confirmed": confirmed,
                    },
                )
            )
            if not slot.event.wait(timeout=self._tool_timeout_s):
                return ToolResult(
                    call_id=call_id,
                    ok=False,
                    message_fa="پاسخی از میزبان دریافت نشد.",
                    error_code=ERR_TOOL_EXECUTION_ERROR,
                )
            resp = slot.response or {}
            if "error" in resp:
                err = resp["error"] if isinstance(resp["error"], dict) else {}
                return ToolResult(
                    call_id=call_id,
                    ok=False,
                    message_fa=str(err.get("message") or "خطا در اجرای ابزار."),
                    error_code=err.get("code", ERR_TOOL_EXECUTION_ERROR),
                )
            result = resp.get("result")
            if isinstance(result, dict):
                return ToolResult.from_dict(result, default_call_id=call_id)
            return ToolResult(call_id=call_id, ok=True, message_fa="انجام شد.")
        finally:
            with self._pending_lock:
                self._pending_calls.pop(call_id, None)
            with self._active_lock:
                self._active_actions = max(0, self._active_actions - 1)

    def _resolve_pending_response(self, msg: dict[str, Any]) -> None:
        req_id = str(msg.get("id"))
        with self._pending_lock:
            slot = self._pending_calls.get(req_id)
        if slot is not None:
            slot.response = msg
            slot.event.set()
        else:
            logger.debug("Ignoring unexpected response id=%s", req_id)

    def _fail_all_pending(self, reason: str) -> None:
        with self._pending_lock:
            pending = list(self._pending_calls.values())
            self._pending_calls.clear()
        for slot in pending:
            slot.response = {
                "error": {"code": ERR_TOOL_EXECUTION_ERROR, "message": reason}
            }
            slot.event.set()

    # ------------------------------------------------------------------
    # Incoming request & notification handlers
    # ------------------------------------------------------------------

    def _handle_health(self, _params: dict[str, Any]) -> dict[str, Any]:
        with self._config_lock:
            stt_name = self._stt.name
            tts_name = self._tts.name
            llm_name = self._llm.name
        return {
            "status": "ok",
            "sidecar_version": SIDECAR_VERSION,
            "protocol_version": PROTOCOL_VERSION,
            "hardware": self._hardware.to_dict(),
            "providers": {
                "stt": stt_name,
                "tts": tts_name,
                "llm": llm_name,
            },
        }

    def _apply_mcp_servers(self, raw_servers: Any) -> None:
        if not isinstance(raw_servers, list):
            raise ProtocolError(ERR_INVALID_PARAMS, "mcp_servers must be a list")
        configs: list[McpServerConfig] = []
        transports: dict[str, str] = {}
        try:
            for item in raw_servers:
                if not isinstance(item, dict):
                    raise ValueError("Each MCP server entry must be an object")
                cfg = McpServerConfig.from_dict(item)
                configs.append(cfg)
                transports[cfg.id] = cfg.transport
            self._mcp.configure(configs)
        except Exception as exc:
            raise ProtocolError(ERR_INVALID_PARAMS, f"Invalid mcp_servers config: {exc}") from exc
        with self._config_lock:
            self._mcp_transports = transports

    def _handle_config_update(self, params: dict[str, Any]) -> dict[str, Any]:
        with self._config_lock:
            self._config.update(params)
            cfg = dict(self._config)
            if not self._mock:
                self._stt = create_stt_provider(
                    model=str(cfg.get("stt_model", "auto")),
                    device=str(cfg.get("stt_device", "auto")),
                )
                self._tts = create_tts_provider(
                    provider=str(cfg.get("tts_provider", "piper")),
                    piper_bin=str(cfg.get("piper_bin", "piper")),
                    piper_model_path=str(cfg.get("piper_model_path", "")),
                    piper_config_path=str(cfg.get("piper_config_path", "")),
                )
                self._llm = create_llm_provider(
                    provider=str(cfg.get("llm_provider", "ollama")),
                    base_url=cfg.get("llm_base_url"),
                    model=cfg.get("llm_model"),
                    chat_model=cfg.get("chat_model"),
                    api_key=cfg.get("openai_api_key"),
                )
                self._brain.llm = self._llm

        # v1.1 Vision & MCP hot-reload applies in both real and --mock mode.
        if "vision" in params and params["vision"] is not None:
            if not isinstance(params["vision"], dict):
                raise ProtocolError(ERR_INVALID_PARAMS, "vision config must be an object")
            vcfg = VisionConfig.from_dict(params["vision"])
            self._vision.update_config(vcfg)
        if "mcp_servers" in params and params["mcp_servers"] is not None:
            self._apply_mcp_servers(params["mcp_servers"])

        return {"applied": True}

    def _handle_mcp_status(self, _params: dict[str, Any]) -> dict[str, Any]:
        summary = self._mcp.status_summary()
        with self._config_lock:
            transports = dict(self._mcp_transports)
        servers: list[dict[str, Any]] = []
        total_tools = 0
        for item in summary:
            sid = str(item.get("id") or "")
            tool_count = int(item.get("tool_count") or 0)
            total_tools += tool_count
            servers.append(
                McpServerStatus(
                    id=sid,
                    name=str(item.get("name") or sid),
                    transport=transports.get(sid, "stdio"),
                    enabled=bool(item.get("enabled", True)),
                    connected=bool(item.get("connected", False)),
                    tool_count=tool_count,
                    error=item.get("error"),
                ).to_dict()
            )
        return {"servers": servers, "total_tools": total_tools}

    def _handle_list_mcp_tools(self, params: dict[str, Any]) -> dict[str, Any]:
        filter_server_id = params.get("server_id")
        if filter_server_id is not None and not isinstance(filter_server_id, str):
            raise ProtocolError(ERR_INVALID_PARAMS, "server_id must be a string or null")
        tools: list[dict[str, Any]] = []
        for info in self._mcp.list_tools():
            if filter_server_id and info.server_id != filter_server_id:
                continue
            tools.append(
                McpToolDescriptor(
                    namespaced_name=info.namespaced_name,
                    server_id=info.server_id,
                    name=info.name,
                    description=info.description,
                    requires_confirmation=self._mcp.requires_confirmation(info.namespaced_name),
                    read_only_hint=info.read_only_hint,
                    input_schema=dict(info.input_schema),
                ).to_dict()
            )
        return {"tools": tools}

    def _handle_wake_detected(self, params: dict[str, Any]) -> None:
        wake_word = str(params.get("wake_word") or "hey_mana")
        logger.debug("Wake detected: %s", wake_word)
        self._cancelled.clear()
        with self._active_lock:
            self._tts_cancel_event = threading.Event()
        self.emit_overlay_state("listening", "گوش می‌دم", "بگو دستورت را")

    def _handle_utterance_audio(self, params: dict[str, Any]) -> dict[str, Any]:
        turn_cancel = threading.Event()
        self._cancelled.clear()
        with self._active_lock:
            self._active_cancel_event = turn_cancel
            self._tts_cancel_event = turn_cancel
            self._active_utterances += 1

        utterance_id = str(params.get("utterance_id") or f"utt-{uuid.uuid4().hex[:8]}")
        try:
            text_override = params.get("text_override")
            language = str(self._config.get("language", "fa"))

            if text_override is not None:
                transcript = str(text_override).strip()
                duration_ms = 0
            else:
                raw_b64 = params.get("audio_base64") or ""
                if not isinstance(raw_b64, str):
                    raise ProtocolError(ERR_INVALID_PARAMS, "audio_base64 must be a string")
                try:
                    pcm = base64.b64decode(raw_b64) if raw_b64 else b""
                except Exception as exc:
                    raise ProtocolError(ERR_INVALID_PARAMS, f"Invalid base64 audio: {exc}") from exc
                sample_rate = int(params.get("sample_rate") or 16000)
                with self._config_lock:
                    stt = self._stt
                stt_res = stt.transcribe(pcm, sample_rate=sample_rate, language=language)
                transcript = stt_res.text
                duration_ms = stt_res.duration_ms

            if turn_cancel.is_set() or self._cancelled.is_set():
                return {
                    "utterance_id": utterance_id,
                    "transcript": transcript,
                    "reply": "",
                    "intent": "cancelled",
                    "should_quit": False,
                }

            self.emit_notification(
                METHOD_TRANSCRIPT,
                {
                    "utterance_id": utterance_id,
                    "text": transcript,
                    "language": language,
                    "duration_ms": duration_ms,
                },
            )
            self.emit_overlay_state("thinking", "در حال فکر کردن…", transcript)

            try:
                brain_reply = self._brain.process(transcript, cancel_event=turn_cancel)
            except (VisionCancelledError, McpCancelledError, TtsCancelledError):
                return {
                    "utterance_id": utterance_id,
                    "transcript": transcript,
                    "reply": "",
                    "intent": "cancelled",
                    "should_quit": False,
                }

            if turn_cancel.is_set() or self._cancelled.is_set() or brain_reply.intent == "cancelled":
                return {
                    "utterance_id": utterance_id,
                    "transcript": transcript,
                    "reply": "",
                    "intent": "cancelled",
                    "should_quit": False,
                }

            if brain_reply.awaiting_confirm:
                self.emit_overlay_state("confirm", "نیاز به تایید", brain_reply.reply)
                if brain_reply.reply:
                    self._emit_speak(utterance_id, brain_reply.reply, cancel_event=turn_cancel)
            else:
                if brain_reply.reply:
                    self.emit_overlay_state("speaking", "در حال پاسخ دادن", brain_reply.reply)
                    self._emit_speak(utterance_id, brain_reply.reply, cancel_event=turn_cancel)
                if not turn_cancel.is_set() and not self._cancelled.is_set():
                    self.emit_overlay_state("idle", "", "")

            return {
                "utterance_id": utterance_id,
                "transcript": transcript,
                "reply": brain_reply.reply,
                "intent": brain_reply.intent,
                "should_quit": brain_reply.should_quit,
            }
        finally:
            with self._active_lock:
                self._active_utterances = max(0, self._active_utterances - 1)
                if self._active_cancel_event is turn_cancel:
                    self._active_cancel_event = None

    def _handle_confirm_response(self, params: dict[str, Any]) -> dict[str, Any]:
        confirm_id = str(params.get("confirm_id") or "")
        approved = bool(params.get("approved", False))
        turn_cancel = threading.Event()
        self._cancelled.clear()
        with self._active_lock:
            self._active_cancel_event = turn_cancel
            self._tts_cancel_event = turn_cancel
            self._active_utterances += 1
        try:
            try:
                brain_reply = self._brain.handle_confirm_response(
                    confirm_id,
                    approved,
                    cancel_event=turn_cancel,
                )
            except (VisionCancelledError, McpCancelledError, TtsCancelledError):
                return {"handled": True, "reply": "", "intent": "cancelled"}

            if turn_cancel.is_set() or self._cancelled.is_set() or brain_reply.intent == "cancelled":
                return {"handled": True, "reply": "", "intent": "cancelled"}

            if brain_reply.awaiting_confirm:
                self.emit_overlay_state("confirm", "نیاز به تایید", brain_reply.reply)
                if brain_reply.reply:
                    self._emit_speak(
                        confirm_id or f"cfm-{uuid.uuid4().hex[:6]}",
                        brain_reply.reply,
                        cancel_event=turn_cancel,
                    )
            else:
                if brain_reply.reply:
                    self.emit_overlay_state("speaking", "در حال پاسخ دادن", brain_reply.reply)
                    self._emit_speak(
                        confirm_id or f"cfm-{uuid.uuid4().hex[:6]}",
                        brain_reply.reply,
                        cancel_event=turn_cancel,
                    )
                if not turn_cancel.is_set() and not self._cancelled.is_set():
                    self.emit_overlay_state("idle", "", "")
            return {"handled": True, "reply": brain_reply.reply, "intent": brain_reply.intent}
        finally:
            with self._active_lock:
                self._active_utterances = max(0, self._active_utterances - 1)
                if self._active_cancel_event is turn_cancel:
                    self._active_cancel_event = None

    def _handle_interrupt(self, params: dict[str, Any]) -> dict[str, Any]:
        reason_raw = str(params.get("reason") or "user_cancel").strip()
        if reason_raw not in INTERRUPT_REASONS:
            raise ProtocolError(
                ERR_INVALID_PARAMS,
                f"Invalid interrupt reason: {reason_raw!r}",
            )
        cancel_tts = bool(params.get("cancel_tts", True))
        cancel_actions = bool(params.get("cancel_actions", True))
        clear_annotations = bool(params.get("clear_annotations", True))
        raw_next_state = params.get("next_overlay_state")
        if isinstance(raw_next_state, str) and raw_next_state in OVERLAY_STATES:
            next_state = raw_next_state
        else:
            next_state = "listening" if reason_raw == "barge_in" else "idle"

        with self._active_lock:
            cancelled_utterances = self._active_utterances
            cancelled_actions = self._active_actions
            active_cancel = self._active_cancel_event
            tts_cancel = self._tts_cancel_event
            if cancel_actions or cancel_tts:
                self._cancelled.set()
                if active_cancel is not None:
                    active_cancel.set()
            if cancel_tts:
                tts_cancel.set()

        if cancel_tts:
            with self._config_lock:
                tts = self._tts
            try:
                tts.cancel()
            except Exception:
                pass

        if cancel_actions:
            self._fail_all_pending(f"Interrupted: {reason_raw}")

        had_workflow = self._brain.cancel_active_workflow(
            reason=reason_raw,
            clear_annotations=False,
        )
        had_pending = self._brain.cancel_pending_confirmation(clear_annotations=False)
        if (had_pending or had_workflow) and cancelled_actions == 0:
            cancelled_actions = 1

        cleared_annotations = False
        if clear_annotations:
            self._emit_visual_annotation("clear", [])
            cleared_annotations = True

        if next_state == "listening":
            self.emit_overlay_state("listening", "گوش می‌دم", "بگو دستورت را")
        elif reason_raw == "mouse_override":
            self.emit_overlay_state(
                next_state,
                "توقف خودکار",
                "کنترل ماوس به کاربر بازگردانده شد.",
                auto_hide_ms=3000,
            )
        else:
            self.emit_overlay_state(next_state, "", "")

        return InterruptResult(
            interrupted=True,
            reason=reason_raw,
            cancelled_utterances=cancelled_utterances,
            cancelled_actions=cancelled_actions,
            cleared_annotations=cleared_annotations,
            overlay_state=next_state,
        ).to_dict()

    def _handle_cancel(self, params: dict[str, Any]) -> None:
        logger.debug("Cancel received: %s", params.get("reason"))
        with self._active_lock:
            self._cancelled.set()
            self._tts_cancel_event.set()
            active_cancel = self._active_cancel_event
            if active_cancel is not None:
                active_cancel.set()
            annotations_visible = self._annotations_visible
        with self._config_lock:
            tts = self._tts
        try:
            tts.cancel()
        except Exception:
            pass
        self._brain.cancel_active_workflow(
            reason=str(params.get("reason") or "user_cancel"),
            clear_annotations=False,
        )
        self._brain.cancel_pending_confirmation(clear_annotations=False)
        if annotations_visible:
            self._emit_visual_annotation("clear", [])
        self._fail_all_pending("Cancelled")
        self.emit_overlay_state("idle", "", "")

    def _handle_shutdown(self, _params: dict[str, Any]) -> dict[str, Any]:
        self._timers.shutdown()
        try:
            self._mcp.shutdown()
        except Exception:
            logger.exception("Error shutting down MCP manager")
        with self._config_lock:
            tts = self._tts
        try:
            tts.cancel()
        except Exception:
            pass
        self._fail_all_pending("Sidecar shutting down")
        self._shutdown_event.set()
        return {"bye": True}

    def _dispatch_message(self, msg: dict[str, Any]) -> None:
        method = msg.get("method")
        req_id = msg.get("id")
        params = msg.get("params") or {}
        if not isinstance(params, dict):
            if req_id is not None:
                self._send(make_error_response(req_id, ERR_INVALID_PARAMS, "params must be an object"))
            return

        try:
            if method == METHOD_HEALTH:
                result = self._handle_health(params)
            elif method == METHOD_CONFIG_UPDATE:
                result = self._handle_config_update(params)
            elif method == METHOD_MCP_STATUS:
                result = self._handle_mcp_status(params)
            elif method == METHOD_LIST_MCP_TOOLS:
                result = self._handle_list_mcp_tools(params)
            elif method == METHOD_WAKE_DETECTED:
                self._handle_wake_detected(params)
                result = None
            elif method == METHOD_UTTERANCE_AUDIO:
                result = self._handle_utterance_audio(params)
            elif method == METHOD_CONFIRM_RESPONSE:
                result = self._handle_confirm_response(params)
            elif method == METHOD_INTERRUPT:
                result = self._handle_interrupt(params)
            elif method == METHOD_CANCEL:
                self._handle_cancel(params)
                result = None
            elif method == METHOD_SHUTDOWN:
                result = self._handle_shutdown(params)
            else:
                if req_id is not None:
                    self._send(
                        make_error_response(
                            req_id,
                            ERR_METHOD_NOT_FOUND,
                            f"Unknown method: {method}",
                        )
                    )
                return

            if req_id is not None:
                self._send(make_response(req_id, result if result is not None else {"ok": True}))
        except ProtocolError as exc:
            if req_id is not None:
                self._send(make_error_response(req_id, exc.code, exc.message, exc.data))
        except Exception as exc:
            logger.exception("Unhandled error handling method=%s", method)
            if req_id is not None:
                self._send(
                    make_error_response(
                        req_id,
                        ERR_INTERNAL_ERROR,
                        f"Internal error: {exc}",
                    )
                )

    def _spawn_worker(self, msg: dict[str, Any]) -> None:
        def _run() -> None:
            try:
                self._dispatch_message(msg)
            finally:
                with self._workers_lock:
                    if thread in self._workers:
                        self._workers.remove(thread)

        thread = threading.Thread(
            target=_run,
            daemon=True,
            name=f"mana-rpc-{msg.get('method', 'unknown')}",
        )
        with self._workers_lock:
            self._workers.append(thread)
        thread.start()

    def serve_forever(self) -> int:
        """Read NDJSON lines from stdin until shutdown or EOF."""
        try:
            for raw_line in self._stdin:
                if not raw_line.strip():
                    continue
                try:
                    msg = decode_message(raw_line)
                except ProtocolError as exc:
                    self._send(make_error_response(None, exc.code, exc.message, exc.data))
                    continue

                if is_response(msg):
                    self._resolve_pending_response(msg)
                    continue

                method = msg.get("method")
                # Fast control messages run inline on the reader loop so interrupt
                # and cancel preempt in-flight LLM/VLM/MCP/GUI work immediately.
                if method in (
                    METHOD_HEALTH,
                    METHOD_CANCEL,
                    METHOD_INTERRUPT,
                    METHOD_WAKE_DETECTED,
                    METHOD_MCP_STATUS,
                    METHOD_LIST_MCP_TOOLS,
                ):
                    self._dispatch_message(msg)
                    continue
                if method == METHOD_SHUTDOWN:
                    self._dispatch_message(msg)
                    break

                # Potentially blocking handlers run on worker threads so stdin
                # stays free to receive tool_result responses, interrupt, cancel, or shutdown.
                self._spawn_worker(msg)
        except KeyboardInterrupt:
            pass
        finally:
            self._timers.shutdown()
            try:
                self._mcp.shutdown()
            except Exception:
                logger.exception("Error shutting down MCP manager")
            self._fail_all_pending("Sidecar exited")
            with self._workers_lock:
                workers = list(self._workers)
            for t in workers:
                t.join(timeout=1.0)
        return 0
