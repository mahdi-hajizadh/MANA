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


def _spawn_mock_sidecar() -> tuple[subprocess.Popen[str], _LineReader]:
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
    return proc, _LineReader(proc.stdout)


def test_e2e_stdio_v1_1_dry_run_interrupt_vision_and_mcp(tmp_path: Path) -> None:
    # Minimal real stdio MCP server script for end-to-end config_update + mcp_status + list_mcp_tools
    mcp_script = tmp_path / "mini_mcp.py"
    mcp_script.write_text(
        """
import json, sys
for line in sys.stdin:
    line = line.strip()
    if not line:
        continue
    msg = json.loads(line)
    mid = msg.get("id")
    method = msg.get("method")
    if method == "initialize":
        resp = {
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "mini", "version": "1.0"},
            },
        }
    elif method == "tools/list":
        resp = {
            "jsonrpc": "2.0",
            "id": mid,
            "result": {
                "tools": [
                    {
                        "name": "list_items",
                        "description": "List demo items",
                        "inputSchema": {"type": "object", "properties": {}},
                        "annotations": {"readOnlyHint": True},
                    }
                ]
            },
        }
    elif method == "tools/call":
        resp = {
            "jsonrpc": "2.0",
            "id": mid,
            "result": {"content": [{"type": "text", "text": "ok"}]},
        }
    else:
        continue
    sys.stdout.write(json.dumps(resp) + "\\n")
    sys.stdout.flush()
""",
        encoding="utf-8",
    )

    proc, reader = _spawn_mock_sidecar()
    try:
        # 1. config_update with vision (openai_compatible alias) and mcp_servers
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "protocol_version": "1.0",
                "id": "cfg1",
                "method": "config_update",
                "params": {
                    "language": "fa",
                    "stt_model": "small",
                    "stt_device": "cpu",
                    "tts_provider": "null",
                    "llm_provider": "mock",
                    "llm_model": "qwen3:8b",
                    "chat_model": "partai/dorna-llama3:8b-instruct-q4_0",
                    "llm_base_url": "http://127.0.0.1:11434",
                    "wake_word": "hey_mana",
                    "vision": {
                        "enabled": True,
                        "provider": "openai_compatible",
                        "base_url": "http://127.0.0.1:1234/v1",
                        "model": "qwen2.5vl",
                        "api_key": None,
                        "timeout_s": 15.0,
                        "max_image_width": 1280,
                        "dry_run_gui_actions": True,
                        "ocr_fallback": True,
                    },
                    "mcp_servers": [
                        {
                            "id": "mini",
                            "name": "Mini MCP",
                            "transport": "stdio",
                            "command": sys.executable,
                            "args": [str(mcp_script)],
                            "enabled": True,
                            "require_confirmation": True,
                            "trusted_tools": ["list_items"],
                            "timeout_s": 10.0,
                        }
                    ],
                },
            },
        )
        cfg_resp, _ = _recv_until(reader, proc, lambda m: m.get("id") == "cfg1")
        assert cfg_resp["result"]["applied"] is True

        # 2. mcp_status returns exact McpServerStatus shape with transport field
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "protocol_version": "1.0",
                "id": "ms1",
                "method": "mcp_status",
                "params": {},
            },
        )
        ms_resp, _ = _recv_until(reader, proc, lambda m: m.get("id") == "ms1")
        servers = ms_resp["result"]["servers"]
        assert len(servers) == 1
        assert servers[0]["id"] == "mini"
        assert servers[0]["transport"] == "stdio"
        assert servers[0]["enabled"] is True

        # 3. list_mcp_tools returns valid ListMcpToolsResult
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "protocol_version": "1.0",
                "id": "mt1",
                "method": "list_mcp_tools",
                "params": {"server_id": "mini"},
            },
        )
        mt_resp, _ = _recv_until(reader, proc, lambda m: m.get("id") == "mt1")
        assert mt_resp["result"]["tools"] == []

        # 4. Dry-run GUI click flow via deterministic UI tree match (zero VLM calls)
        def _answer_screen_tools(utt_id: str, text: str) -> tuple[dict, list[dict]]:
            _send(
                proc,
                {
                    "jsonrpc": "2.0",
                    "protocol_version": "1.0",
                    "id": utt_id,
                    "method": "utterance_audio",
                    "params": {
                        "utterance_id": utt_id,
                        "sample_rate": 16000,
                        "channels": 1,
                        "format": "pcm_s16le",
                        "audio_base64": "",
                        "text_override": text,
                    },
                },
            )
            all_seen: list[dict] = []
            while True:
                msg = _recv(reader, proc)
                all_seen.append(msg)
                if msg.get("method") == "tool_call":
                    tname = msg["params"]["tool"]
                    if tname == "inspect_ui_tree":
                        _send(
                            proc,
                            {
                                "jsonrpc": "2.0",
                                "protocol_version": "1.0",
                                "id": msg["id"],
                                "result": {
                                    "call_id": msg["params"]["call_id"],
                                    "ok": True,
                                    "message_fa": "ok",
                                    "data": {
                                        "screen_width": 1920,
                                        "screen_height": 1080,
                                        "elements": [
                                            {
                                                "name": "ارسال",
                                                "role": "button",
                                                "bounds": {"x": 600, "y": 400, "width": 120, "height": 44},
                                            }
                                        ],
                                    },
                                    "error_code": None,
                                },
                            },
                        )
                    elif tname == "capture_screen":
                        _send(
                            proc,
                            {
                                "jsonrpc": "2.0",
                                "protocol_version": "1.0",
                                "id": msg["id"],
                                "result": {
                                    "call_id": msg["params"]["call_id"],
                                    "ok": False,
                                    "message_fa": "skip",
                                    "data": None,
                                    "error_code": -32003,
                                },
                            },
                        )
                elif msg.get("id") == utt_id:
                    return msg, all_seen

        u_dry, seen_dry = _answer_screen_tools("u-dry-1", "روی دکمه ارسال کلیک کن")
        assert u_dry["result"]["intent"] == "confirm"
        ann_msgs = [m for m in seen_dry if m.get("method") == "visual_annotation"]
        cfm_msgs = [m for m in seen_dry if m.get("method") == "confirm_request"]
        assert len(ann_msgs) == 1 and len(cfm_msgs) == 1
        assert ann_msgs[0]["params"]["op"] == "show"
        item = ann_msgs[0]["params"]["annotations"][0]
        confirm_id = cfm_msgs[0]["params"]["confirm_id"]
        assert item["kind"] == "dry_run_click"
        assert item["request_id"] == confirm_id
        assert item["risk_level"] == "high"
        assert not any(
            m.get("method") == "tool_call" and m["params"]["tool"] == "click_at"
            for m in seen_dry
        )

        # Deny -> clears annotation and NEVER calls click_at
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "protocol_version": "1.0",
                "id": "cr-no",
                "method": "confirm_response",
                "params": {"confirm_id": confirm_id, "approved": False},
            },
        )
        cr_no_resp, seen_no = _recv_until(reader, proc, lambda m: m.get("id") == "cr-no")
        assert cr_no_resp["result"]["intent"] == "confirm_no"
        assert any(
            m.get("method") == "visual_annotation" and m["params"]["op"] == "clear"
            for m in seen_no
        )
        assert not any(m.get("method") == "tool_call" for m in seen_no)

        # Re-request -> interrupt(esc_double_tap) cancels pending confirmation & clears annotations
        _u_dry2, seen_dry2 = _answer_screen_tools("u-dry-2", "روی دکمه ارسال کلیک کن")
        confirm_id_2 = [m for m in seen_dry2 if m.get("method") == "confirm_request"][0]["params"]["confirm_id"]
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "protocol_version": "1.0",
                "id": "int-1",
                "method": "interrupt",
                "params": {
                    "reason": "esc_double_tap",
                    "cancel_tts": True,
                    "cancel_actions": True,
                    "clear_annotations": True,
                },
            },
        )
        int_resp, seen_int = _recv_until(reader, proc, lambda m: m.get("id") == "int-1")
        assert int_resp["result"]["interrupted"] is True
        assert int_resp["result"]["reason"] == "esc_double_tap"
        assert int_resp["result"]["cleared_annotations"] is True
        assert int_resp["result"]["overlay_state"] == "idle"
        assert any(
            m.get("method") == "visual_annotation" and m["params"]["op"] == "clear"
            for m in seen_int
        )

        # Late approve for cancelled confirm_id_2 MUST NOT click!
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "protocol_version": "1.0",
                "id": "cr-stale",
                "method": "confirm_response",
                "params": {"confirm_id": confirm_id_2, "approved": True},
            },
        )
        _stale_resp, seen_stale = _recv_until(reader, proc, lambda m: m.get("id") == "cr-stale")
        assert not any(m.get("method") == "tool_call" for m in seen_stale)

        # Barge-in defaults next overlay_state to "listening"
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "protocol_version": "1.0",
                "id": "int-2",
                "method": "interrupt",
                "params": {"reason": "barge_in"},
            },
        )
        int2_resp, seen_int2 = _recv_until(reader, proc, lambda m: m.get("id") == "int-2")
        assert int2_resp["result"]["overlay_state"] == "listening"
        assert any(
            m.get("method") == "overlay_state" and m["params"]["state"] == "listening"
            for m in seen_int2
        )

        # Approve flow -> clears annotation and calls click_at(confirmed=True)
        _u_dry3, seen_dry3 = _answer_screen_tools("u-dry-3", "روی دکمه ارسال کلیک کن")
        confirm_id_3 = [m for m in seen_dry3 if m.get("method") == "confirm_request"][0]["params"]["confirm_id"]
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "protocol_version": "1.0",
                "id": "cr-yes",
                "method": "confirm_response",
                "params": {"confirm_id": confirm_id_3, "approved": True},
            },
        )
        click_req, seen_yes_pre = _recv_until(reader, proc, lambda m: m.get("method") == "tool_call")
        assert any(
            m.get("method") == "visual_annotation" and m["params"]["op"] == "clear"
            for m in seen_yes_pre
        )
        assert click_req["params"]["tool"] == "click_at"
        assert click_req["params"]["confirmed"] is True
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "protocol_version": "1.0",
                "id": click_req["id"],
                "result": {
                    "call_id": click_req["params"]["call_id"],
                    "ok": True,
                    "message_fa": "کلیک انجام شد.",
                    "data": None,
                    "error_code": None,
                },
            },
        )
        cr_yes_resp, _ = _recv_until(reader, proc, lambda m: m.get("id") == "cr-yes")
        assert cr_yes_resp["result"]["intent"] == "confirm_yes"

        # 6. Inline interrupt preempts an in-flight utterance blocked on tool_call!
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "protocol_version": "1.0",
                "id": "u-inflight",
                "method": "utterance_audio",
                "params": {
                    "utterance_id": "utt-inflight",
                    "sample_rate": 16000,
                    "channels": 1,
                    "format": "pcm_s16le",
                    "audio_base64": "",
                    "text_override": "صدا رو بذار روی ۷۰",
                },
            },
        )
        _inflight_tc, _ = _recv_until(reader, proc, lambda m: m.get("method") == "tool_call")
        # Deliberately DO NOT reply to tool_call — send interrupt inline!
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "protocol_version": "1.0",
                "id": "int-live",
                "method": "interrupt",
                "params": {
                    "reason": "barge_in",
                    "cancel_tts": True,
                    "cancel_actions": True,
                    "clear_annotations": True,
                },
            },
        )
        live_int_resp, live_seen = _recv_until(reader, proc, lambda m: m.get("id") == "int-live")
        assert live_int_resp["result"]["interrupted"] is True
        assert live_int_resp["result"]["cancelled_utterances"] >= 1
        assert live_int_resp["result"]["cancelled_actions"] >= 1
        assert live_int_resp["result"]["overlay_state"] == "listening"
        u_inflight_resp = next(
            (m for m in live_seen if m.get("id") == "u-inflight"),
            None,
        )
        if u_inflight_resp is None:
            u_inflight_resp, _ = _recv_until(reader, proc, lambda m: m.get("id") == "u-inflight")
        assert u_inflight_resp["result"]["intent"] == "cancelled"

        # Clean shutdown
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "protocol_version": "1.0",
                "id": "s-v11",
                "method": "shutdown",
                "params": {"timeout_ms": 3000},
            },
        )
        shut_resp, _ = _recv_until(reader, proc, lambda m: m.get("id") == "s-v11")
        assert shut_resp["result"]["bye"] is True
        assert proc.wait(timeout=10) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=2)


def test_e2e_stdio_v1_2_gui_workflow_and_mouse_override_interrupt() -> None:
    proc, reader = _spawn_mock_sidecar()
    try:
        # 1. config_update with new v1.2 VisionConfig fields
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "protocol_version": "1.0",
                "id": "cfg-v12",
                "method": "config_update",
                "params": {
                    "language": "fa",
                    "stt_model": "small",
                    "stt_device": "cpu",
                    "tts_provider": "null",
                    "llm_provider": "mock",
                    "llm_model": "qwen3:8b",
                    "chat_model": "partai/dorna-llama3:8b-instruct-q4_0",
                    "llm_base_url": "http://127.0.0.1:11434",
                    "wake_word": "hey_mana",
                    "vision": {
                        "enabled": True,
                        "provider": "ollama",
                        "base_url": "http://127.0.0.1:11434",
                        "model": "qwen2.5vl:7b",
                        "dry_run_gui_actions": True,
                        "ocr_fallback": False,
                        "max_gui_steps": 4,
                        "step_delay_ms": 200,
                        "mouse_override_enabled": True,
                        "mouse_override_threshold_px": 50,
                    },
                },
            },
        )
        cfg_resp, _ = _recv_until(reader, proc, lambda m: m.get("id") == "cfg-v12")
        assert cfg_resp["result"]["applied"] is True

        # 2. Trigger multi-step workflow via Persian utterance.
        #    When inspect_ui_tree returns a deterministic match, step 1 emits
        #    observing -> planning -> waiting_confirm + dry_run_click + confirm_request!
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "protocol_version": "1.0",
                "id": "wf-u1",
                "method": "utterance_audio",
                "params": {
                    "utterance_id": "utt-wf-1",
                    "sample_rate": 16000,
                    "channels": 1,
                    "format": "pcm_s16le",
                    "audio_base64": "",
                    "text_override": "خودت روی دکمه Settings کلیک کن و انجام بده",
                },
            },
        )
        wf_seen: list[dict] = []
        while True:
            msg = _recv(reader, proc)
            wf_seen.append(msg)
            if msg.get("method") == "tool_call":
                tname = msg["params"]["tool"]
                if tname == "inspect_ui_tree":
                    _send(
                        proc,
                        {
                            "jsonrpc": "2.0",
                            "protocol_version": "1.0",
                            "id": msg["id"],
                            "result": {
                                "call_id": msg["params"]["call_id"],
                                "ok": True,
                                "message_fa": "ok",
                                "data": {
                                    "screen_width": 1920,
                                    "screen_height": 1080,
                                    "elements": [
                                        {
                                            "name": "Settings",
                                            "role": "button",
                                            "bounds": {"x": 100, "y": 100, "width": 120, "height": 40},
                                        }
                                    ],
                                },
                                "error_code": None,
                            },
                        },
                    )
                elif tname == "capture_screen":
                    _send(
                        proc,
                        {
                            "jsonrpc": "2.0",
                            "protocol_version": "1.0",
                            "id": msg["id"],
                            "result": {
                                "call_id": msg["params"]["call_id"],
                                "ok": False,
                                "message_fa": "skip",
                                "data": None,
                                "error_code": -32003,
                            },
                        },
                    )
            elif msg.get("id") == "wf-u1":
                break

        progress_msgs = [m for m in wf_seen if m.get("method") == "gui_workflow_progress"]
        assert [m["params"]["phase"] for m in progress_msgs] == [
            "observing",
            "planning",
            "waiting_confirm",
        ]
        # Clamped to VisionConfig.max_gui_steps = 4
        assert progress_msgs[0]["params"]["max_steps"] == 4
        assert progress_msgs[0]["params"]["step_index"] == 1
        assert progress_msgs[-1]["params"]["workflow_id"] == progress_msgs[0]["params"]["workflow_id"]

        # 3. Interrupt with reason="mouse_override" clears annotations, cancels workflow,
        #    sets overlay_state="idle" with Persian message!
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "protocol_version": "1.0",
                "id": "int-mo-1",
                "method": "interrupt",
                "params": {
                    "reason": "mouse_override",
                    "cancel_tts": True,
                    "cancel_actions": True,
                    "clear_annotations": True,
                },
            },
        )
        mo_resp, mo_seen = _recv_until(reader, proc, lambda m: m.get("id") == "int-mo-1")
        assert mo_resp["result"]["interrupted"] is True
        assert mo_resp["result"]["reason"] == "mouse_override"
        assert mo_resp["result"]["cleared_annotations"] is True
        assert mo_resp["result"]["overlay_state"] == "idle"
        assert mo_resp["result"]["cancelled_actions"] >= 1
        assert any(
            m.get("method") == "gui_workflow_progress" and m["params"]["phase"] == "cancelled"
            for m in mo_seen
        )
        assert any(
            m.get("method") == "visual_annotation" and m["params"]["op"] == "clear"
            for m in mo_seen
        )
        assert any(
            m.get("method") == "overlay_state"
            and m["params"]["state"] == "idle"
            and "کنترل ماوس به کاربر بازگردانده شد" in m["params"].get("body", "")
            for m in mo_seen
        )

        # 4. In-flight interrupt(reason="mouse_override") while blocked on inspect_ui_tree
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "protocol_version": "1.0",
                "id": "wf-u2",
                "method": "utterance_audio",
                "params": {
                    "utterance_id": "utt-wf-2",
                    "sample_rate": 16000,
                    "channels": 1,
                    "format": "pcm_s16le",
                    "audio_base64": "",
                    "text_override": "مراحل تنظیم شبکه رو انجام بده",
                },
            },
        )
        _obs_msg, _ = _recv_until(
            reader,
            proc,
            lambda m: m.get("method") == "gui_workflow_progress" and m["params"]["phase"] == "observing",
        )
        _tc_msg, _ = _recv_until(reader, proc, lambda m: m.get("method") == "tool_call")

        # Do NOT reply to tool_call — preempt inline with mouse_override!
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "protocol_version": "1.0",
                "id": "int-mo-2",
                "method": "interrupt",
                "params": {"reason": "mouse_override"},
            },
        )
        mo2_resp, mo2_seen = _recv_until(reader, proc, lambda m: m.get("id") == "int-mo-2")
        assert mo2_resp["result"]["interrupted"] is True
        assert mo2_resp["result"]["overlay_state"] == "idle"
        assert any(
            m.get("method") == "gui_workflow_progress" and m["params"]["phase"] == "cancelled"
            for m in mo2_seen
        )
        u2_resp = next((m for m in mo2_seen if m.get("id") == "wf-u2"), None)
        if u2_resp is None:
            u2_resp, _ = _recv_until(reader, proc, lambda m: m.get("id") == "wf-u2")
        assert u2_resp["result"]["intent"] == "cancelled"

        # Clean shutdown
        _send(
            proc,
            {
                "jsonrpc": "2.0",
                "protocol_version": "1.0",
                "id": "s-v12",
                "method": "shutdown",
                "params": {"timeout_ms": 3000},
            },
        )
        shut_resp, _ = _recv_until(reader, proc, lambda m: m.get("id") == "s-v12")
        assert shut_resp["result"]["bye"] is True
        assert proc.wait(timeout=10) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=2)
