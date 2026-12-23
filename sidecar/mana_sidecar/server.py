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
from .memory import Memory
from .protocol import (
    ERR_INTERNAL_ERROR,
    ERR_INVALID_PARAMS,
    ERR_METHOD_NOT_FOUND,
    ERR_TOOL_EXECUTION_ERROR,
    METHOD_CANCEL,
    METHOD_CONFIG_UPDATE,
    METHOD_CONFIRM_REQUEST,
    METHOD_CONFIRM_RESPONSE,
    METHOD_HEALTH,
    METHOD_OVERLAY_STATE,
    METHOD_SHUTDOWN,
    METHOD_SPEAK,
    METHOD_TOOL_CALL,
    METHOD_TRANSCRIPT,
    METHOD_UTTERANCE_AUDIO,
    METHOD_WAKE_DETECTED,
    PROTOCOL_VERSION,
    SIDECAR_VERSION,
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
from .tts import TtsProvider, create_tts_provider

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
        self._cancelled = threading.Event()
        self._shutdown_event = threading.Event()
        self._workers_lock = threading.Lock()
        self._workers: list[threading.Thread] = []

        self._config: dict[str, Any] = dict(config or {})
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

        self._brain = ManaBrain(
            execute_tool=self._execute_tool_rpc,
            llm=self._llm,
            timers=self._timers,
            on_confirm_request=self._emit_confirm_request,
            on_stop_speaking=self._handle_stop_speaking,
            memory=self._memory,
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

    def _emit_speak(self, utterance_id: str, text: str) -> None:
        if not text:
            return
        with self._config_lock:
            tts = self._tts
        audio_path: str | None = None
        provider_name = tts.name
        try:
            res = tts.synthesize(text)
            audio_path = res.audio_path
            provider_name = res.provider
        except Exception:
            logger.exception("TTS synthesis failed; emitting text-only speak event")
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
        slot = _PendingCall(event=threading.Event())
        with self._pending_lock:
            self._pending_calls[call_id] = slot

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
        return {"applied": True}

    def _handle_wake_detected(self, params: dict[str, Any]) -> None:
        wake_word = str(params.get("wake_word") or "hey_mana")
        logger.debug("Wake detected: %s", wake_word)
        self._cancelled.clear()
        self.emit_overlay_state("listening", "گوش می‌دم", "بگو دستورت را")

    def _handle_utterance_audio(self, params: dict[str, Any]) -> dict[str, Any]:
        self._cancelled.clear()
        utterance_id = str(params.get("utterance_id") or f"utt-{uuid.uuid4().hex[:8]}")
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

        brain_reply = self._brain.process(transcript)

        if self._cancelled.is_set():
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
                self._emit_speak(utterance_id, brain_reply.reply)
        else:
            if brain_reply.reply:
                self.emit_overlay_state("speaking", "در حال پاسخ دادن", brain_reply.reply)
                self._emit_speak(utterance_id, brain_reply.reply)
            self.emit_overlay_state("idle", "", "")

        return {
            "utterance_id": utterance_id,
            "transcript": transcript,
            "reply": brain_reply.reply,
            "intent": brain_reply.intent,
            "should_quit": brain_reply.should_quit,
        }

    def _handle_confirm_response(self, params: dict[str, Any]) -> dict[str, Any]:
        confirm_id = str(params.get("confirm_id") or "")
        approved = bool(params.get("approved", False))
        brain_reply = self._brain.handle_confirm_response(confirm_id, approved)
        if brain_reply.reply:
            self.emit_overlay_state("speaking", "در حال پاسخ دادن", brain_reply.reply)
            self._emit_speak(confirm_id or f"cfm-{uuid.uuid4().hex[:6]}", brain_reply.reply)
        self.emit_overlay_state("idle", "", "")
        return {"handled": True, "reply": brain_reply.reply, "intent": brain_reply.intent}

    def _handle_cancel(self, params: dict[str, Any]) -> None:
        logger.debug("Cancel received: %s", params.get("reason"))
        self._cancelled.set()
        self.emit_overlay_state("idle", "", "")

    def _handle_shutdown(self, _params: dict[str, Any]) -> dict[str, Any]:
        self._timers.shutdown()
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
            elif method == METHOD_WAKE_DETECTED:
                self._handle_wake_detected(params)
                result = None
            elif method == METHOD_UTTERANCE_AUDIO:
                result = self._handle_utterance_audio(params)
            elif method == METHOD_CONFIRM_RESPONSE:
                result = self._handle_confirm_response(params)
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
                # Fast control messages run inline on the reader loop.
                if method in (METHOD_HEALTH, METHOD_CANCEL, METHOD_WAKE_DETECTED):
                    self._dispatch_message(msg)
                    continue
                if method == METHOD_SHUTDOWN:
                    self._dispatch_message(msg)
                    break

                # Potentially blocking handlers run on worker threads so stdin
                # stays free to receive tool_result responses, cancel, or shutdown.
                self._spawn_worker(msg)
        except KeyboardInterrupt:
            pass
        finally:
            self._timers.shutdown()
            self._fail_all_pending("Sidecar exited")
            with self._workers_lock:
                workers = list(self._workers)
            for t in workers:
                t.join(timeout=1.0)
        return 0
