"""Tests for Ollama and OpenAI-compatible HTTP LLM providers."""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

SIDECAR_DIR = Path(__file__).resolve().parents[1]
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from mana_sidecar.llm import (  # noqa: E402
    TOOL_SCHEMAS,
    OllamaProvider,
    OpenAICompatibleProvider,
    create_llm_provider,
    merge_tool_schemas,
)


class _FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()


def test_ollama_provider_sends_payload_and_parses_tool_calls() -> None:
    captured: list[tuple[str, dict]] = []

    def _fake_opener(req, timeout=0):
        body = json.loads(req.data.decode("utf-8")) if req.data else {}
        captured.append((req.full_url, body))
        if req.full_url.endswith("/api/tags"):
            return _FakeResponse(json.dumps({"models": [{"name": "partai/dorna-llama3:8b"}]}).encode())
        return _FakeResponse(
            json.dumps(
                {
                    "message": {
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "tc1",
                                "function": {
                                    "name": "set_volume",
                                    "arguments": {"percent": 40},
                                },
                            }
                        ],
                    }
                }
            ).encode()
        )

    provider = OllamaProvider(
        base_url="http://127.0.0.1:11434",
        model="qwen3:8b",
        chat_model="partai/dorna-llama3:8b",
        opener=_fake_opener,
    )
    resp = provider.chat(
        [{"role": "user", "content": "صدا رو کم کن"}],
        tools=TOOL_SCHEMAS,
    )
    assert captured[-1][0] == "http://127.0.0.1:11434/api/chat"
    assert captured[-1][1]["model"] == "qwen3:8b"
    assert captured[-1][1]["tools"] == TOOL_SCHEMAS
    assert len(resp.tool_calls) == 1
    assert resp.tool_calls[0].name == "set_volume"
    assert resp.tool_calls[0].arguments == {"percent": 40}

    # Chat mode selects pulled Dorna model
    provider.chat([{"role": "user", "content": "سلام"}], use_chat_model=True)
    assert captured[-1][1]["model"] == "partai/dorna-llama3:8b"


def test_openai_compatible_provider_handles_url_auth_and_tool_calls() -> None:
    captured: list[tuple[str, dict, dict]] = []

    def _fake_opener(req, timeout=0):
        body = json.loads(req.data.decode("utf-8"))
        captured.append((req.full_url, dict(req.headers), body))
        return _FakeResponse(
            json.dumps(
                {
                    "choices": [
                        {
                            "message": {
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "call_abc",
                                        "type": "function",
                                        "function": {
                                            "name": "close_app",
                                            "arguments": '{"name": "Google Chrome"}',
                                        },
                                    }
                                ],
                            }
                        }
                    ]
                }
            ).encode()
        )

    provider = OpenAICompatibleProvider(
        base_url="http://127.0.0.1:8080/v1",
        model="local-model",
        api_key="test-key-not-real",
        opener=_fake_opener,
    )
    resp = provider.chat(
        [{"role": "user", "content": "کروم رو ببند"}],
        tools=TOOL_SCHEMAS,
    )
    assert len(captured) == 1
    url, headers, body = captured[0]
    assert url == "http://127.0.0.1:8080/v1/chat/completions"
    assert headers.get("Authorization") == "Bearer test-key-not-real"
    assert body["model"] == "local-model"
    assert body["tool_choice"] == "auto"
    assert len(resp.tool_calls) == 1
    assert resp.tool_calls[0].name == "close_app"
    assert resp.tool_calls[0].arguments == {"name": "Google Chrome"}

    # Base URL without trailing /v1 gets /v1/chat/completions
    p2 = OpenAICompatibleProvider(base_url="https://api.example.com", opener=_fake_opener)
    assert p2._endpoint_url() == "https://api.example.com/v1/chat/completions"


def test_factory_creates_expected_providers() -> None:
    assert create_llm_provider(mock=True).name == "mock"
    assert create_llm_provider(provider="ollama").name == "ollama"
    assert create_llm_provider(provider="openai-compatible").name == "openai-compatible"
    assert create_llm_provider(provider="openai_compatible").name == "openai-compatible"
    assert create_llm_provider(provider="openrouter", base_url="https://openrouter.ai/api/v1").name == "openai-compatible"
    assert create_llm_provider(provider="lmstudio", base_url="http://127.0.0.1:1234/v1").name == "openai-compatible"


def test_v1_1_tool_schemas_and_merge_deduplication() -> None:
    names = {s["function"]["name"] for s in TOOL_SCHEMAS}
    for expected in (
        "describe_screen",
        "guide_on_screen",
        "gui_click",
        "gui_scroll",
        "gui_key_combo",
        "capture_screen",
        "inspect_ui_tree",
        "click_at",
        "scroll_at",
        "press_key_combo",
    ):
        assert expected in names

    extra = [
        {
            "type": "function",
            "function": {"name": "open_app", "description": "dup should be ignored", "parameters": {"type": "object"}},
        },
        {
            "type": "function",
            "function": {"name": "mcp__demo__ping", "description": "ping", "parameters": {"type": "object"}},
        },
    ]
    merged = merge_tool_schemas(TOOL_SCHEMAS, extra)
    merged_names = [s["function"]["name"] for s in merged]
    assert merged_names.count("open_app") == 1
    assert "mcp__demo__ping" in merged_names
    assert len(merged) == len(TOOL_SCHEMAS) + 1


def test_v1_2_run_gui_workflow_tool_schema() -> None:
    by_name = {s["function"]["name"]: s["function"] for s in TOOL_SCHEMAS}
    assert "run_gui_workflow" in by_name
    fn = by_name["run_gui_workflow"]
    params = fn["parameters"]
    assert params["required"] == ["goal"]
    assert "goal" in params["properties"]
    assert "max_steps" in params["properties"]
    assert params["properties"]["max_steps"]["minimum"] == 1
    assert params["properties"]["max_steps"]["maximum"] == 20
