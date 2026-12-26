"""Pluggable LLM providers using pure stdlib HTTP (Ollama + OpenAI-compatible)."""

from __future__ import annotations

import json
import logging
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Callable

logger = logging.getLogger(__name__)

# Canonical Mana v1.0 tool schemas for function-calling models.
TOOL_SCHEMAS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "open_app",
            "description": "Open an installed application on the computer.",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string", "description": "Application name"}},
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "close_app",
            "description": "Close a running application (requires confirmation).",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string", "description": "Application name"}},
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_volume",
            "description": "Set system output volume to an exact percent (0-100).",
            "parameters": {
                "type": "object",
                "properties": {"percent": {"type": "integer", "minimum": 0, "maximum": 100}},
                "required": ["percent"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "change_volume",
            "description": "Adjust system output volume by a positive or negative delta.",
            "parameters": {
                "type": "object",
                "properties": {"delta": {"type": "integer"}},
                "required": ["delta"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "toggle_mute",
            "description": "Mute or unmute system audio output.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_brightness",
            "description": "Set screen brightness percent (0-100).",
            "parameters": {
                "type": "object",
                "properties": {"percent": {"type": "integer", "minimum": 0, "maximum": 100}},
                "required": ["percent"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "take_screenshot",
            "description": "Capture a screenshot of the screen.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_url",
            "description": "Open a URL in the default browser.",
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "find_files",
            "description": "Search files on the computer using the native Rust indexer.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "extension": {"type": "string"},
                    "max_results": {"type": "integer"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_path",
            "description": "Open a file with the OS default application.",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_folder",
            "description": "Open a standard user folder (desktop, documents, downloads, etc.).",
            "parameters": {
                "type": "object",
                "properties": {"folder": {"type": "string"}},
                "required": ["folder"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "print_file",
            "description": "Print a file (requires confirmation).",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "copies": {"type": "integer", "minimum": 1, "maximum": 10},
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delete_file",
            "description": "Delete a file (requires confirmation).",
            "parameters": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_file",
            "description": "Create a document (txt, docx, xlsx, pptx, pdf) under user home.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "content": {"type": "string"},
                    "folder": {"type": "string"},
                    "file_type": {"type": "string"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_datetime",
            "description": "Get the current Persian Jalali date and time.",
            "parameters": {
                "type": "object",
                "properties": {"what": {"type": "string", "enum": ["time", "date", "now"]}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_battery",
            "description": "Get battery charge percentage and charging status.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "lock_screen",
            "description": "Lock the desktop session.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_settings",
            "description": "Open OS system settings.",
            "parameters": {
                "type": "object",
                "properties": {"page": {"type": "string"}},
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "sleep_pc",
            "description": "Suspend the computer (requires confirmation).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "shutdown_pc",
            "description": "Power off the computer (requires confirmation).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "restart_pc",
            "description": "Restart the computer (requires confirmation).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "empty_recycle_bin",
            "description": "Empty the recycle bin / trash (requires confirmation).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "type_text",
            "description": "Type or paste text into the active window.",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_active_window",
            "description": "Return the title of the currently focused window.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "window_control",
            "description": "Minimize, maximize, or restore the active window.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["minimize", "maximize", "restore"]}
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "media_control",
            "description": "Control media playback.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["play_pause", "next", "previous"]}
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_timer",
            "description": "Set a reminder timer.",
            "parameters": {
                "type": "object",
                "properties": {
                    "minutes": {"type": "number"},
                    "seconds": {"type": "number"},
                    "message": {"type": "string"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cancel_timers",
            "description": "Cancel all active timers.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_answer",
            "description": "Look up a factual question online via DuckDuckGo / Wikipedia FA.",
            "parameters": {
                "type": "object",
                "properties": {"query": {"type": "string"}},
                "required": ["query"],
            },
        },
    },
    # v1.1 on-demand screen awareness, visual guide & GUI automation tools
    {
        "type": "function",
        "function": {
            "name": "describe_screen",
            "description": "On-demand only: capture the screen and UI tree to read text, explain errors, or describe what is currently visible.",
            "parameters": {
                "type": "object",
                "properties": {"question": {"type": "string", "description": "User question about the screen"}},
                "required": ["question"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "guide_on_screen",
            "description": "On-demand only: locate a UI element or button on screen and highlight it visually on the overlay.",
            "parameters": {
                "type": "object",
                "properties": {"question": {"type": "string", "description": "What element to find and highlight"}},
                "required": ["question"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "gui_click",
            "description": "On-demand only when no native OS tool covers it: plan and preview/confirm a click on a GUI element described by goal or coordinates.",
            "parameters": {
                "type": "object",
                "properties": {
                    "goal": {"type": "string", "description": "GUI element or action goal in Persian or English"},
                    "x": {"type": "integer"},
                    "y": {"type": "integer"},
                    "button": {"type": "string", "enum": ["left", "right", "middle"]},
                    "kind": {"type": "string", "enum": ["single", "double"]},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "gui_scroll",
            "description": "Scroll at a screen position (positive delta_y scrolls down, negative scrolls up).",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {"type": "integer"},
                    "y": {"type": "integer"},
                    "delta_x": {"type": "integer"},
                    "delta_y": {"type": "integer"},
                },
                "required": ["delta_y"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "gui_key_combo",
            "description": "Press a keyboard shortcut combo (e.g. ['ctrl', 'c']). High-risk combos or dry-run mode require confirmation.",
            "parameters": {
                "type": "object",
                "properties": {
                    "keys": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["keys"],
            },
        },
    },
    # v1.2 autonomous multi-step GUI workflow tool
    {
        "type": "function",
        "function": {
            "name": "run_gui_workflow",
            "description": "On-demand only when no single native OS tool covers a multi-step GUI task: execute a bounded autonomous Plan -> Act -> Observe -> Verify GUI workflow on screen.",
            "parameters": {
                "type": "object",
                "properties": {
                    "goal": {"type": "string", "description": "Multi-step GUI task goal in Persian or English"},
                    "max_steps": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": 20,
                        "description": "Optional maximum number of workflow steps (clamped to VisionConfig.max_gui_steps)",
                    },
                },
                "required": ["goal"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "capture_screen",
            "description": "Low-level host tool: capture a PNG screenshot of the primary display.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "inspect_ui_tree",
            "description": "Low-level host tool: inspect the active window accessibility UI element tree.",
            "parameters": {
                "type": "object",
                "properties": {
                    "max_depth": {"type": "integer"},
                    "max_elements": {"type": "integer"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "click_at",
            "description": "Low-level host tool: click at screen coordinates (respects dry-run and high-risk confirmation).",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {"type": "integer"},
                    "y": {"type": "integer"},
                    "button": {"type": "string", "enum": ["left", "right", "middle"]},
                    "kind": {"type": "string", "enum": ["single", "double"]},
                },
                "required": ["x", "y"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "scroll_at",
            "description": "Low-level host tool: scroll at screen coordinates (positive delta_y scrolls down).",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {"type": "integer"},
                    "y": {"type": "integer"},
                    "delta_x": {"type": "integer"},
                    "delta_y": {"type": "integer"},
                },
                "required": ["x", "y", "delta_y"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "press_key_combo",
            "description": "Low-level host tool: press a key combination (respects dry-run and high-risk confirmation).",
            "parameters": {
                "type": "object",
                "properties": {
                    "keys": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["keys"],
            },
        },
    },
]


def merge_tool_schemas(
    base_tools: list[dict[str, Any]],
    extra_tools: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Merge dynamic MCP tool schemas with Mana's built-in tool schemas without duplicates."""
    merged: list[dict[str, Any]] = list(base_tools)
    seen: set[str] = set()
    for schema in base_tools:
        fn = schema.get("function") if isinstance(schema, dict) else None
        if isinstance(fn, dict) and fn.get("name"):
            seen.add(str(fn["name"]))
    for schema in extra_tools or []:
        if not isinstance(schema, dict):
            continue
        fn = schema.get("function")
        name = str(fn.get("name") or "") if isinstance(fn, dict) else ""
        if name and name not in seen:
            seen.add(name)
            merged.append(schema)
    return merged


@dataclass
class LlmToolCall:
    """Normalized function/tool call emitted by an LLM provider."""

    name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    id: str = ""


@dataclass
class LlmResponse:
    """Normalized response returned by an LLM provider."""

    content: str = ""
    tool_calls: list[LlmToolCall] = field(default_factory=list)


def _parse_tool_arguments(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        raw = raw.strip()
        if not raw:
            return {}
        try:
            parsed = json.loads(raw)
            return parsed if isinstance(parsed, dict) else {}
        except json.JSONDecodeError:
            return {}
    return {}


def _post_json(
    url: str,
    payload: dict[str, Any],
    *,
    headers: dict[str, str] | None = None,
    timeout_s: float = 30.0,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req_headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=body, headers=req_headers, method="POST")
    open_fn = opener or urllib.request.urlopen
    with open_fn(req, timeout=timeout_s) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip() else {}


def _get_json(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout_s: float = 5.0,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    req_headers = {"Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers, method="GET")
    open_fn = opener or urllib.request.urlopen
    with open_fn(req, timeout=timeout_s) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip() else {}


class LlmProvider(ABC):
    """Abstract chat and tool-calling LLM backend."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Short identifier reported in health responses."""

    @abstractmethod
    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        use_chat_model: bool = False,
        temperature: float = 0.0,
        max_tokens: int = 128,
    ) -> LlmResponse:
        """Send a chat completion request and return text and/or tool calls."""

    def is_available(self) -> bool:
        return True


class OllamaProvider(LlmProvider):
    """Local Ollama HTTP /api/chat provider using stdlib urllib."""

    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:11434",
        model: str = "qwen3:8b",
        chat_model: str = "partai/dorna-llama3:8b-instruct-q4_0",
        timeout_s: float = 45.0,
        opener: Callable[..., Any] | None = None,
    ) -> None:
        self.base_url = (base_url or "http://127.0.0.1:11434").rstrip("/")
        self.model = model or "qwen3:8b"
        self.chat_model = chat_model or self.model
        self.timeout_s = timeout_s
        self._opener = opener

    @property
    def name(self) -> str:
        return "ollama"

    def list_models(self) -> list[str]:
        try:
            data = _get_json(
                f"{self.base_url}/api/tags",
                timeout_s=3.0,
                opener=self._opener,
            )
            models = data.get("models") or []
            return [str(m.get("name")) for m in models if isinstance(m, dict) and m.get("name")]
        except Exception:
            return []

    def is_available(self) -> bool:
        return bool(self.list_models())

    def _select_model(self, use_chat_model: bool) -> str:
        if not use_chat_model or not self.chat_model or self.chat_model == self.model:
            return self.model
        available = self.list_models()
        want_base = self.chat_model.split(":")[0]
        if any(m == self.chat_model or m.split(":")[0] == want_base for m in available):
            return self.chat_model
        return self.model

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        use_chat_model: bool = False,
        temperature: float = 0.0,
        max_tokens: int = 128,
    ) -> LlmResponse:
        chosen_model = self._select_model(use_chat_model)
        payload: dict[str, Any] = {
            "model": chosen_model,
            "messages": messages,
            "stream": False,
            "think": False,
            "keep_alive": "60m",
            "options": {
                "temperature": temperature,
                "num_predict": max_tokens,
                "num_ctx": 4096 if tools else 2048,
            },
        }
        if tools:
            payload["tools"] = tools

        data = _post_json(
            f"{self.base_url}/api/chat",
            payload,
            timeout_s=self.timeout_s,
            opener=self._opener,
        )
        message = data.get("message") or {}
        content = str(message.get("content") or "").strip()
        raw_calls = message.get("tool_calls") or []
        calls: list[LlmToolCall] = []
        for idx, tc in enumerate(raw_calls):
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function") or tc
            name = str(fn.get("name") or "")
            if not name:
                continue
            args = _parse_tool_arguments(fn.get("arguments"))
            calls.append(LlmToolCall(name=name, arguments=args, id=str(tc.get("id") or f"call-{idx}")))
        return LlmResponse(content=content, tool_calls=calls)


class OpenAICompatibleProvider(LlmProvider):
    """OpenAI-compatible /v1/chat/completions provider (OpenAI, OpenRouter, vLLM, LM Studio, Groq, DeepSeek)."""

    def __init__(
        self,
        *,
        base_url: str = "https://api.openai.com",
        model: str = "gpt-4o-mini",
        api_key: str | None = None,
        timeout_s: float = 45.0,
        opener: Callable[..., Any] | None = None,
    ) -> None:
        self.base_url = (base_url or "https://api.openai.com").rstrip("/")
        self.model = model or "gpt-4o-mini"
        self.api_key = api_key
        self.timeout_s = timeout_s
        self._opener = opener

    @property
    def name(self) -> str:
        return "openai-compatible"

    def _endpoint_url(self) -> str:
        if self.base_url.endswith("/chat/completions"):
            return self.base_url
        if self.base_url.endswith("/v1"):
            return f"{self.base_url}/chat/completions"
        return f"{self.base_url}/v1/chat/completions"

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        use_chat_model: bool = False,
        temperature: float = 0.0,
        max_tokens: int = 128,
    ) -> LlmResponse:
        del use_chat_model
        payload: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": False,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"

        headers: dict[str, str] = {}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"

        data = _post_json(
            self._endpoint_url(),
            payload,
            headers=headers,
            timeout_s=self.timeout_s,
            opener=self._opener,
        )
        choices = data.get("choices") or []
        if not choices or not isinstance(choices[0], dict):
            return LlmResponse()
        message = choices[0].get("message") or {}
        content = str(message.get("content") or "").strip()
        raw_calls = message.get("tool_calls") or []
        calls: list[LlmToolCall] = []
        for idx, tc in enumerate(raw_calls):
            if not isinstance(tc, dict):
                continue
            fn = tc.get("function") or {}
            name = str(fn.get("name") or "")
            if not name:
                continue
            args = _parse_tool_arguments(fn.get("arguments"))
            calls.append(
                LlmToolCall(
                    name=name,
                    arguments=args,
                    id=str(tc.get("id") or f"call-{idx}"),
                )
            )
        return LlmResponse(content=content, tool_calls=calls)


class MockLlmProvider(LlmProvider):
    """Deterministic LLM provider for unit tests and --mock mode."""

    def __init__(
        self,
        *,
        default_reply: str = "سلام، من مانا هستم. چطور می‌تونم کمکت کنم؟",
        responses: list[LlmResponse] | None = None,
    ) -> None:
        self.default_reply = default_reply
        self._queue: list[LlmResponse] = list(responses or [])
        self.calls: list[dict[str, Any]] = []

    @property
    def name(self) -> str:
        return "mock"

    def queue_response(self, response: LlmResponse) -> None:
        self._queue.append(response)

    def chat(
        self,
        messages: list[dict[str, Any]],
        *,
        tools: list[dict[str, Any]] | None = None,
        use_chat_model: bool = False,
        temperature: float = 0.0,
        max_tokens: int = 128,
    ) -> LlmResponse:
        self.calls.append(
            {
                "messages": list(messages),
                "has_tools": bool(tools),
                "use_chat_model": use_chat_model,
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
        )
        if self._queue:
            return self._queue.pop(0)
        return LlmResponse(content=self.default_reply)


def create_llm_provider(
    *,
    provider: str = "ollama",
    base_url: str | None = None,
    model: str | None = None,
    chat_model: str | None = None,
    api_key: str | None = None,
    mock: bool = False,
) -> LlmProvider:
    """Create the configured LLM provider instance."""
    choice = (provider or "ollama").strip().lower()
    if mock or choice == "mock":
        return MockLlmProvider()
    if choice in (
        "openai",
        "openai-compatible",
        "openai_compatible",
        "openrouter",
        "vllm",
        "lmstudio",
        "deepseek",
        "groq",
    ):
        return OpenAICompatibleProvider(
            base_url=base_url or "https://api.openai.com",
            model=model or "gpt-4o-mini",
            api_key=api_key,
        )
    return OllamaProvider(
        base_url=base_url or "http://127.0.0.1:11434",
        model=model or "qwen3:8b",
        chat_model=chat_model or "partai/dorna-llama3:8b-instruct-q4_0",
    )
