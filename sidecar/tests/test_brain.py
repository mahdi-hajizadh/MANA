"""Tests for ManaBrain tool dispatch, confirmation enforcement, and pronoun focus."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

SIDECAR_DIR = Path(__file__).resolve().parents[1]
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from mana_sidecar.brain import ManaBrain  # noqa: E402
from mana_sidecar.llm import LlmResponse, LlmToolCall, MockLlmProvider  # noqa: E402
from mana_sidecar.protocol import SENSITIVE_TOOLS, ToolResult  # noqa: E402


def _make_brain(tmp_path: Path):
    executed: list[tuple[str, dict, bool]] = []
    confirms: list[tuple[str, str, dict, str, str]] = []

    def _exec(tool: str, args: dict, confirmed: bool) -> ToolResult:
        executed.append((tool, dict(args), confirmed))
        if tool == "find_files":
            return ToolResult(
                call_id="tc-1",
                ok=True,
                message_fa="دو فایل پیدا شد.",
                data={"hits": ["/tmp/a.pdf", "/tmp/b.docx"]},
            )
        return ToolResult(call_id="tc-1", ok=True, message_fa=f"اجرا شد: {tool}")

    def _on_confirm(confirm_id: str, tool: str, args: dict, summary: str, prompt: str) -> None:
        confirms.append((confirm_id, tool, args, summary, prompt))

    llm = MockLlmProvider()
    brain = ManaBrain(
        execute_tool=_exec,
        llm=llm,
        on_confirm_request=_on_confirm,
        base_home=tmp_path,
    )
    return brain, executed, confirms, llm


def test_deterministic_volume_tool_dispatch(tmp_path: Path) -> None:
    brain, executed, confirms, _ = _make_brain(tmp_path)
    reply = brain.process("صدا رو بذار روی ۵۰")
    assert reply.intent == "action"
    assert not confirms
    assert executed == [("set_volume", {"percent": 50}, False)]


def test_sensitive_close_app_requires_voice_or_ui_confirmation(tmp_path: Path) -> None:
    brain, executed, confirms, _ = _make_brain(tmp_path)
    # Step 1: request close_app -> MUST NOT execute yet
    r1 = brain.process("کروم رو ببند")
    assert r1.awaiting_confirm is True
    assert executed == []
    assert len(confirms) == 1
    confirm_id, tool, args, _summary, _prompt = confirms[0]
    assert tool == "close_app"
    assert args == {"name": "Google Chrome"}

    # Step 2: reject via voice -> MUST NOT execute
    r_no = brain.process("نه")
    assert r_no.intent == "confirm_no"
    assert executed == []

    # Step 3: request again and approve via UI confirm_response
    r2 = brain.process("کروم رو ببند")
    assert r2.awaiting_confirm is True
    confirm_id_2 = confirms[1][0]
    r_yes = brain.handle_confirm_response(confirm_id_2, True)
    assert r_yes.intent == "confirm_yes"
    assert executed == [("close_app", {"name": "Google Chrome"}, True)]


@pytest.mark.parametrize("tool_name", sorted(SENSITIVE_TOOLS))
def test_all_sensitive_tools_blocked_without_confirmation(tmp_path: Path, tool_name: str) -> None:
    brain, executed, confirms, llm = _make_brain(tmp_path)
    args = {"path": "/tmp/demo.txt"} if tool_name in ("print_file", "delete_file") else {"name": "Chrome"}
    llm.queue_response(LlmResponse(tool_calls=[LlmToolCall(name=tool_name, arguments=args)]))

    br = brain.run_tool(tool_name, args, confirmed=False)
    assert br.awaiting_confirm is True
    assert executed == []
    assert confirms and confirms[-1][1] == tool_name

    # Confirm executes with confirmed=True
    res = brain.handle_confirm_response(confirms[-1][0], True)
    assert res.intent == "confirm_yes"
    assert len(executed) == 1
    assert executed[0][0] == tool_name
    assert executed[0][2] is True


def test_pronoun_and_search_hit_ordinal_focus(tmp_path: Path) -> None:
    brain, executed, confirms, _ = _make_brain(tmp_path)
    brain.run_tool("find_files", {"query": "گزارش"})
    assert brain.memory.focus.extra["hits"] == ["/tmp/a.pdf", "/tmp/b.docx"]

    # Open second hit ("دومی")
    brain.process("دومی رو باز کن")
    assert executed[-1] == ("open_path", {"path": "/tmp/b.docx"}, False)

    # Pronoun "بازش کن" re-opens focused file
    brain.process("بازش کن")
    assert executed[-1] == ("open_path", {"path": "/tmp/b.docx"}, False)

    # Print first hit ("اولی رو پرینت بگیر") triggers confirmation with resolved path
    r = brain.process("اولی رو پرینت بگیر")
    assert r.awaiting_confirm is True
    assert confirms[-1][1] == "print_file"
    assert confirms[-1][2]["path"] == "/tmp/a.pdf"


def test_create_file_uses_base_home_and_calls_open_path(tmp_path: Path) -> None:
    brain, executed, _, _ = _make_brain(tmp_path)
    br = brain.run_tool("create_file", {"name": "گزارش", "file_type": "docx", "folder": "desktop"})
    assert "گزارش.docx" in br.reply
    created_file = tmp_path / "Desktop" / "گزارش.docx"
    assert created_file.is_file()
    assert executed[-1] == ("open_path", {"path": str(created_file)}, False)


def test_find_files_handles_rust_file_hit_dicts_and_legacy_full_path(tmp_path: Path) -> None:
    def _exec(tool: str, args: dict, confirmed: bool) -> ToolResult:
        return ToolResult(
            call_id="tc-hits",
            ok=True,
            message_fa="پیدا شد.",
            data={
                "hits": [
                    {
                        "path": "/home/user/Docs/report.pdf",
                        "name": "report.pdf",
                        "size_bytes": 1024,
                        "modified_unix": 1700000000,
                    },
                    {"full_path": "/home/user/Docs/notes.docx", "name": "notes.docx"},
                    {"name": "missing-path.txt"},
                    "",
                ]
            },
        )

    brain = ManaBrain(execute_tool=_exec, base_home=tmp_path)
    brain.run_tool("find_files", {"query": "report"})
    assert brain.memory.focus.kind == "file"
    assert brain.memory.focus.value == "/home/user/Docs/report.pdf"
    assert brain.memory.focus.extra["hits"] == [
        "/home/user/Docs/report.pdf",
        "/home/user/Docs/notes.docx",
    ]
