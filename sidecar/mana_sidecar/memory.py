"""Short-term conversation memory, focus tracking, and pending confirmations."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any

MAX_TURNS = 14  # user + assistant messages


@dataclass
class PendingAction:
    tool_name: str
    args: dict[str, Any]
    summary: str
    confirm_id: str = ""


@dataclass
class Focus:
    kind: str = ""  # file | app | folder | volume | brightness | website | window
    value: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class TurnMeta:
    intent: str = ""
    via: str = ""  # deterministic | tools | chat | canned | confirm


class Memory:
    """Thread-safe-enough in-process conversational state for one session."""

    def __init__(self, max_turns: int = MAX_TURNS) -> None:
        self.messages: deque[dict[str, str]] = deque(maxlen=max_turns * 2)
        self.focus = Focus()
        self.pending: PendingAction | None = None
        self.last_intent: str = ""
        self.last_via: str = ""
        self.last_user: str = ""
        self.tool_failures: int = 0

    def add_user(self, text: str) -> None:
        self.last_user = text
        self.messages.append({"role": "user", "content": text})

    def add_assistant(self, text: str) -> None:
        self.messages.append({"role": "assistant", "content": text})

    def history(self) -> list[dict[str, str]]:
        return list(self.messages)

    def set_focus(self, kind: str, value: str, **extra: Any) -> None:
        self.focus = Focus(kind=kind, value=value, extra=dict(extra))

    def clear_pending(self) -> None:
        self.pending = None

    def set_pending(
        self,
        tool_name: str,
        args: dict[str, Any],
        summary: str,
        confirm_id: str = "",
    ) -> PendingAction:
        self.pending = PendingAction(
            tool_name=tool_name,
            args=dict(args),
            summary=summary,
            confirm_id=confirm_id,
        )
        return self.pending

    def note_turn(self, intent: str, via: str) -> None:
        self.last_intent = intent
        self.last_via = via

    def note_tool_failure(self) -> None:
        self.tool_failures += 1

    def note_tool_ok(self) -> None:
        self.tool_failures = 0

    def reset(self) -> None:
        self.messages.clear()
        self.focus = Focus()
        self.pending = None
        self.last_intent = ""
        self.last_via = ""
        self.last_user = ""
        self.tool_failures = 0
