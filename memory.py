"""Short-term conversation memory and pending confirmations."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any

MAX_TURNS = 12  # user+assistant pairs roughly via message count


@dataclass
class PendingAction:
    tool_name: str
    args: dict[str, Any]
    summary: str


@dataclass
class Focus:
    kind: str = ""       # file | app | folder | volume | brightness | website
    value: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


class Memory:
    def __init__(self):
        self.messages: deque[dict] = deque(maxlen=MAX_TURNS * 2)
        self.focus = Focus()
        self.pending: PendingAction | None = None

    def add_user(self, text: str):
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


MEM = Memory()
