"""Full end-to-end stdio JSON-RPC subprocess test for `python3 -m mana_sidecar --mock`."""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
from pathlib import Path

SIDECAR_DIR = Path(__file__).resolve().parents[1]


class _LineReader:
    """Non-blocking stdout line reader with hard timeouts so CI never hangs."""

    def __init__(self, stream) -> None:
        self._stream = stream
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._thread = threading.Thread(target=self._pump, daemon=True)
        self._thread.start()

    def _pump(self) -> None:
        try:
            for line in self._stream:
                self._queue.put(line)
        finally:
            self._queue.put(None)

    def readline(self, timeout_s: float = 15.0) -> str | None:
        try:
            return self._queue.get(timeout=timeout_s)
        except queue.Empty as exc:
            raise TimeoutError(f"Timed out after {timeout_s}s waiting for sidecar stdout line") from exc


def _send(proc: subprocess.Popen[str], msg: dict) -> None:
    assert proc.stdin is not None
    proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
    proc.stdin.flush()


def _recv(reader: _LineReader, proc: subprocess.Popen[str], timeout_s: float = 15.0) -> dict:
    line = reader.readline(timeout_s=timeout_s)
    if line is None:
        stderr_out = ""
        if proc.stderr is not None and proc.poll() is not None:
            stderr_out = proc.stderr.read()
        raise AssertionError(
            f"Sidecar stdout closed unexpectedly (rc={proc.poll()}). stderr={stderr_out!r}"
        )
    stripped = line.strip()
    assert stripped, "Unexpected blank line on stdout"
    # Every single stdout line MUST be valid JSON-RPC 2.0 NDJSON (zero noise!)
    parsed = json.loads(stripped)
    assert parsed["jsonrpc"] == "2.0"
    assert parsed["protocol_version"] == "1.0"
    return parsed


def _recv_until(
    reader: _LineReader,
    proc: subprocess.Popen[str],
    predicate,
    *,
    max_messages: int = 30,
    timeout_s: float = 15.0,
) -> tuple[dict, list[dict]]:
    seen: list[dict] = []
    for _ in range(max_messages):
        msg = _recv(reader, proc, timeout_s=timeout_s)
        seen.append(msg)
        if predicate(msg):
            return msg, seen
    raise AssertionError(f"Condition not met after {max_messages} messages: {seen}")


def test_e2e_stdio_full_conversation_and_confirmation() -> None:
    env = os.environ.copy()
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{SIDECAR_DIR}{os.pathsep}{existing_pp}" if existing_pp else str(SIDECAR_DIR)
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"

    proc = subprocess.Popen(
        [sys.executable, "-m", "mana_sidecar", "--mock"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        env=env,
    )
    assert proc.stdout is not None
    reader = _LineReader(proc.stdout)

    try:
        # 1. health
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "protocol_version": "1.0",
                "id": "h1",
                "method": "health",
                "params": {},
            },
        )
        health = _recv(reader, proc)
        assert health["id"] == "h1"
        assert health["result"]["status"] == "ok"
        assert health["result"]["protocol_version"] == "1.0"
        assert health["result"]["providers"]["stt"] == "mock"

        # 2. config_update
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "protocol_version": "1.0",
                "id": "c1",
                "method": "config_update",
                "params": {
                    "language": "fa",
                    "stt_model": "small",
                    "stt_device": "cpu",
                    "tts_provider": "null",
                    "piper_model_path": None,
                    "llm_provider": "mock",
                    "llm_model": "qwen3:8b",
                    "chat_model": "partai/dorna-llama3:8b-instruct-q4_0",
                    "llm_base_url": "http://127.0.0.1:11434",
                    "openai_api_key": None,
                    "wake_word": "hey_mana",
                },
            },
        )
        cfg_resp = _recv(reader, proc)
        assert cfg_resp["id"] == "c1"
        assert cfg_resp["result"]["applied"] is True

        # 3. wake_detected -> overlay_state("listening")
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "protocol_version": "1.0",
                "method": "wake_detected",
                "params": {"wake_word": "hey_mana", "confidence": 0.94, "timestamp_ms": 1766480000000},
            },
        )
        wake_state = _recv(reader, proc)
        assert wake_state["method"] == "overlay_state"
        assert wake_state["params"]["state"] == "listening"

        # 4. utterance_audio ("صدا رو بذار روی ۵۰") -> transcript + overlay_state + tool_call("set_volume")
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "protocol_version": "1.0",
                "id": "u1",
                "method": "utterance_audio",
                "params": {
                    "utterance_id": "utt-1",
                    "sample_rate": 16000,
                    "channels": 1,
                    "format": "pcm_s16le",
                    "audio_base64": "",
                    "text_override": "صدا رو بذار روی ۵۰",
                },
            },
        )
        tool_req, before_tool = _recv_until(reader, proc, lambda m: m.get("method") == "tool_call")
        assert any(m.get("method") == "transcript" for m in before_tool)
        assert any(m.get("method") == "overlay_state" and m["params"]["state"] == "thinking" for m in before_tool)
        assert tool_req["params"]["tool"] == "set_volume"
        assert tool_req["params"]["args"] == {"percent": 50}
        assert tool_req["params"]["confirmed"] is False

        # Reply with tool_result matching tool_call id
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "protocol_version": "1.0",
                "id": tool_req["id"],
                "result": {
                    "call_id": tool_req["params"]["call_id"],
                    "ok": True,
                    "message_fa": "صدا روی ۵۰ درصد تنظیم شد.",
                    "data": {"percent": 50},
                    "error_code": None,
                },
            },
        )
        u1_resp, after_tool = _recv_until(reader, proc, lambda m: m.get("id") == "u1")
        assert any(m.get("method") == "speak" for m in after_tool)
        assert u1_resp["result"]["transcript"] == "صدا رو بذار روی ۵۰"
        assert u1_resp["result"]["reply"] == "صدا روی ۵۰ درصد تنظیم شد."
        assert u1_resp["result"]["should_quit"] is False

        # 5. Sensitive action ("کروم رو ببند") -> confirm_request (NO tool_call yet!)
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "protocol_version": "1.0",
                "id": "u2",
                "method": "utterance_audio",
                "params": {
                    "utterance_id": "utt-2",
                    "sample_rate": 16000,
                    "channels": 1,
                    "format": "pcm_s16le",
                    "audio_base64": "",
                    "text_override": "کروم رو ببند",
                },
            },
        )
        confirm_msg, seen_u2 = _recv_until(reader, proc, lambda m: m.get("method") == "confirm_request")
        assert not any(m.get("method") == "tool_call" for m in seen_u2)
        confirm_id = confirm_msg["params"]["confirm_id"]
        assert confirm_msg["params"]["tool"] == "close_app"

        u2_resp, seen_u2_end = _recv_until(reader, proc, lambda m: m.get("id") == "u2")
        assert not any(m.get("method") == "tool_call" for m in seen_u2_end)
        assert u2_resp["result"]["intent"] == "confirm"

        # 6. confirm_response(approved=True) -> tool_call("close_app", confirmed=True)
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "protocol_version": "1.0",
                "method": "confirm_response",
                "params": {"confirm_id": confirm_id, "approved": True},
            },
        )
        close_req, _ = _recv_until(reader, proc, lambda m: m.get("method") == "tool_call")
        assert close_req["params"]["tool"] == "close_app"
        assert close_req["params"]["confirmed"] is True

        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "protocol_version": "1.0",
                "id": close_req["id"],
                "result": {
                    "call_id": close_req["params"]["call_id"],
                    "ok": True,
                    "message_fa": "چشم، Google Chrome بسته شد.",
                    "data": None,
                    "error_code": None,
                },
            },
        )
        _recv_until(reader, proc, lambda m: m.get("method") == "speak")
        _recv_until(reader, proc, lambda m: m.get("method") == "overlay_state" and m["params"]["state"] == "idle")

        # 7. shutdown -> clean exit code 0
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "protocol_version": "1.0",
                "id": "s1",
                "method": "shutdown",
                "params": {"timeout_ms": 3000},
            },
        )
        shut_resp, _ = _recv_until(reader, proc, lambda m: m.get("id") == "s1")
        assert shut_resp["result"]["bye"] is True

        exit_code = proc.wait(timeout=10)
        assert exit_code == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=2)
