"""Short-term conversation memory, focus, and pending confirmations."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any

MAX_TURNS = 14  # user+assistant messages


@dataclass
class PendingAction:
    tool_name: str
    args: dict[str, Any]
    summary: str


@dataclass
class Focus:
    kind: str = ""       # file | app | folder | volume | brightness | website | window
    value: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class TurnMeta:
    intent: str = ""
    via: str = ""  # deterministic | tools | chat | canned | confirm


class Memory:
    def __init__(self):
        self.messages: deque[dict] = deque(maxlen=MAX_TURNS * 2)
        self.focus = Focus()
        self.pending: PendingAction | None = None
        self.last_intent: str = ""
        self.last_via: str = ""
        self.last_user: str = ""
        self.tool_failures: int = 0

    def add_user(self, text: str):
        self.last_user = text
        self.messages.append({"role": "user", "content": text})

    def add_assistant(self, text: str):
        self.messages.append({"role": "assistant", "content": text})

    def history(self) -> list[dict]:
        return list(self.messages)

    def set_focus(self, kind: str, value: str, **extra):
        self.focus = Focus(kind=kind, value=value, extra=extra)

    def clear_pending(self):
        self.pending = None

    def set_pending(self, tool_name: str, args: dict, summary: str):
        self.pending = PendingAction(tool_name, args, summary)

    def note_turn(self, intent: str, via: str):
        self.last_intent = intent
        self.last_via = via

    def note_tool_failure(self):
        self.tool_failures += 1

    def note_tool_ok(self):
        self.tool_failures = 0


MEM = Memory()
