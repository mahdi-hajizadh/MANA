"""Tests for ManaBrain tool dispatch, confirmation enforcement, and pronoun focus."""

from __future__ import annotations

import sys
import threading
from pathlib import Path
from unittest.mock import MagicMock

import pytest

SIDECAR_DIR = Path(__file__).resolve().parents[1]
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from mana_sidecar.brain import ManaBrain, is_multi_step_gui_goal  # noqa: E402
from mana_sidecar.llm import LlmResponse, LlmToolCall, MockLlmProvider  # noqa: E402
from mana_sidecar.mcp_client import McpCallResult, McpManager, McpServerConfig, McpToolInfo  # noqa: E402
from mana_sidecar.protocol import SENSITIVE_TOOLS, ToolResult  # noqa: E402
from mana_sidecar.vision import (  # noqa: E402
    GuiActionPlan,
    ScreenAnalysis,
    VisionCancelledError,
    VisionConfig,
    VisionEngine,
    VisualAnnotationSpec,
)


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


def test_describe_screen_and_visual_guide_emit_annotations_and_tolerate_partial_failure(tmp_path: Path) -> None:
    executed: list[tuple[str, dict, bool]] = []
    annotations: list[tuple[str, list, list | None, int | None, int | None]] = []

    def _exec(tool: str, args: dict, confirmed: bool) -> ToolResult:
        executed.append((tool, dict(args), confirmed))
        if tool == "inspect_ui_tree":
            return ToolResult(
                call_id="tc-ui",
                ok=True,
                message_fa="درخت UI آماده است.",
                data={
                    "app_name": "Demo",
                    "window_title": "Settings",
                    "screen_width": 1920,
                    "screen_height": 1080,
                    "elements": [
                        {
                            "name": "تنظیمات",
                            "role": "button",
                            "bounds": {"x": 100, "y": 200, "width": 120, "height": 40},
                        }
                    ],
                },
            )
        if tool == "capture_screen":
            # Simulate Wayland/unsupported screenshot failure — must still succeed via UI tree!
            return ToolResult(call_id="tc-cap", ok=False, message_fa="پشتیبانی نمی‌شود", error_code=-32003)
        return ToolResult(call_id="tc-1", ok=True, message_fa="ok")

    def _on_ann(op, items, clear_ids, sw, sh):
        annotations.append((op, items, clear_ids, sw, sh))

    fake_vision = MagicMock(spec=VisionEngine)
    fake_vision.config = VisionConfig(enabled=True, dry_run_gui_actions=True)
    fake_vision.analyze_screen.return_value = ScreenAnalysis(
        spoken_reply_fa="دکمه تنظیمات در سمت چپ بالا قرار دارد.",
        summary="Settings button at (100, 200).",
        annotations=[
            VisualAnnotationSpec(
                id="ann-settings",
                kind="box",
                x=100,
                y=200,
                width=120,
                height=40,
                screen_width=1920,
                screen_height=1080,
                label="تنظیمات",
            )
        ],
    )

    brain = ManaBrain(
        execute_tool=_exec,
        vision=fake_vision,
        on_visual_annotation=_on_ann,
        base_home=tmp_path,
    )
    br = brain.process("دکمه تنظیمات کجاست؟")
    assert br.intent == "action"
    assert "تنظیمات" in br.reply
    assert [e[0] for e in executed] == ["inspect_ui_tree", "capture_screen"]
    assert fake_vision.analyze_screen.called
    assert len(annotations) == 1
    op, items, _clear_ids, sw, sh = annotations[0]
    assert op == "show"
    assert sw == 1920 and sh == 1080
    assert items[0]["id"] == "ann-settings"
    assert items[0]["kind"] == "box"
    assert items[0]["normalized"] is False
    assert items[0]["screen_width"] == 1920


def test_gui_click_dry_run_annotation_confirm_deny_and_approve(tmp_path: Path) -> None:
    executed: list[tuple[str, dict, bool]] = []
    confirms: list[tuple[str, str, dict, str, str]] = []
    annotations: list[tuple[str, list]] = []

    def _exec(tool: str, args: dict, confirmed: bool) -> ToolResult:
        executed.append((tool, dict(args), confirmed))
        if tool == "inspect_ui_tree":
            return ToolResult(
                call_id="tc-ui",
                ok=True,
                message_fa="ok",
                data={
                    "screen_width": 1280,
                    "screen_height": 720,
                    "elements": [
                        {
                            "name": "ارسال",
                            "role": "button",
                            "bounds": {"x": 500, "y": 400, "width": 100, "height": 40},
                        }
                    ],
                },
            )
        if tool == "capture_screen":
            return ToolResult(call_id="tc-cap", ok=False, message_fa="skip")
        return ToolResult(call_id="tc-act", ok=True, message_fa="کلیک انجام شد.")

    brain = ManaBrain(
        execute_tool=_exec,
        vision=VisionEngine(VisionConfig(enabled=True, dry_run_gui_actions=True)),
        on_confirm_request=lambda cid, tool, args, summary, prompt: confirms.append(
            (cid, tool, args, summary, prompt)
        ),
        on_visual_annotation=lambda op, items, *_rest: annotations.append((op, items)),
        base_home=tmp_path,
    )

    # Attempt 1: Deny -> annotation shown, confirm_request shares request_id, cleared, NO click_at!
    r1 = brain.process("روی دکمه ارسال کلیک کن")
    assert r1.awaiting_confirm is True
    assert not any(t == "click_at" for t, _, _ in executed)
    assert len(confirms) == 1
    cid1, tool1, args1, summary1, _ = confirms[0]
    assert cid1.startswith("cfm-dry-")
    assert tool1 == "click_at"
    assert args1["x"] == 550 and args1["y"] == 420
    assert annotations[-1][0] == "show"
    ann_item = annotations[-1][1][0]
    assert ann_item["kind"] == "dry_run_click"
    assert ann_item["request_id"] == cid1
    assert ann_item["action_summary"] == summary1
    assert ann_item["risk_level"] == "high"

    r_no = brain.handle_confirm_response(cid1, False)
    assert r_no.intent == "confirm_no"
    assert annotations[-1][0] == "clear"
    assert not any(t == "click_at" for t, _, _ in executed)

    # Attempt 2: Approve -> clears annotation, then calls click_at with confirmed=True!
    r2 = brain.process("روی دکمه ارسال کلیک کن")
    assert r2.awaiting_confirm is True
    cid2 = confirms[1][0]
    clear_count_before = sum(1 for op, _ in annotations if op == "clear")
    r_yes = brain.handle_confirm_response(cid2, True)
    assert r_yes.intent == "confirm_yes"
    assert sum(1 for op, _ in annotations if op == "clear") == clear_count_before + 1
    click_calls = [(t, a, c) for t, a, c in executed if t == "click_at"]
    assert len(click_calls) == 1
    assert click_calls[0][2] is True


def test_gui_click_high_risk_still_gated_when_dry_run_false(tmp_path: Path) -> None:
    executed: list[tuple[str, dict, bool]] = []
    confirms: list[tuple[str, str]] = []
    annotations: list[str] = []

    def _exec(tool: str, args: dict, confirmed: bool) -> ToolResult:
        executed.append((tool, dict(args), confirmed))
        if tool == "inspect_ui_tree":
            return ToolResult(
                call_id="tc-ui",
                ok=True,
                message_fa="ok",
                data={
                    "screen_width": 1280,
                    "screen_height": 720,
                    "elements": [
                        {
                            "name": "ذخیره پیش‌نویس",
                            "role": "button",
                            "bounds": {"x": 50, "y": 50, "width": 120, "height": 40},
                        },
                        {
                            "name": "حذف",
                            "role": "button",
                            "bounds": {"x": 300, "y": 50, "width": 80, "height": 40},
                        },
                    ],
                },
            )
        return ToolResult(call_id="tc-act", ok=True, message_fa="انجام شد.")

    brain = ManaBrain(
        execute_tool=_exec,
        vision=VisionEngine(VisionConfig(enabled=True, dry_run_gui_actions=False)),
        on_confirm_request=lambda cid, tool, *_rest: confirms.append((cid, tool)),
        on_visual_annotation=lambda op, *_rest: annotations.append(op),
        base_home=tmp_path,
    )

    # High-risk click ("حذف") MUST still require dry-run preview & confirm!
    r_high = brain.process("روی دکمه حذف کلیک کن")
    assert r_high.awaiting_confirm is True
    assert not any(t == "click_at" for t, _, _ in executed)
    assert annotations[-1] == "show"
    brain.cancel_pending_confirmation(clear_annotations=True)
    assert annotations[-1] == "clear"

    # Low-risk click executes directly when dry_run_gui_actions=False with confirmed=True
    # (matching Rust dispatcher.rs / perception.rs fail-closed gate per V1_1_DESIGN.md).
    r_low = brain.process("روی دکمه ذخیره پیش‌نویس کلیک کن")
    assert r_low.awaiting_confirm is False
    click_calls = [(t, a, c) for t, a, c in executed if t == "click_at"]
    assert len(click_calls) == 1
    assert click_calls[0][1]["x"] == 110 and click_calls[0][2] is True

    # Direct click_at with dry_run_gui_actions=False also passes confirmed=True
    r_direct = brain.run_tool("click_at", {"x": 200, "y": 150, "button": "left", "kind": "single"})
    assert r_direct.awaiting_confirm is False
    assert executed[-1] == ("click_at", {"x": 200, "y": 150, "button": "left", "kind": "single"}, True)

    # Low-risk key combo with dry_run_gui_actions=False also passes confirmed=True
    r_copy = brain.process("کلید ترکیبی Ctrl+C بزن")
    assert r_copy.awaiting_confirm is False
    assert executed[-1] == ("press_key_combo", {"keys": ["ctrl", "c"]}, True)

    # High-risk key combo (Alt+F4) MUST also be gated when dry_run_gui_actions=False
    r_key = brain.process("کلید ترکیبی Alt+F4 بزن")
    assert r_key.awaiting_confirm is True
    assert not any(t == "press_key_combo" and a.get("keys") == ["alt", "f4"] for t, a, _ in executed)


def test_gui_scroll_uses_positive_delta_y_for_down(tmp_path: Path) -> None:
    executed: list[tuple[str, dict, bool]] = []

    def _exec(tool: str, args: dict, confirmed: bool) -> ToolResult:
        executed.append((tool, dict(args), confirmed))
        if tool == "get_cursor_position":
            return ToolResult(call_id="tc-c", ok=True, message_fa="ok", data={"x": 400, "y": 300})
        return ToolResult(call_id="tc-s", ok=True, message_fa="اسکرول شد.")

    brain = ManaBrain(execute_tool=_exec, base_home=tmp_path)
    brain.process("اسکرول کن پایین")
    assert executed[-1][0] == "scroll_at"
    assert executed[-1][1]["delta_y"] > 0
    assert executed[-1][1]["x"] == 400 and executed[-1][1]["y"] == 300

    brain.process("اسکرول کن بالا")
    assert executed[-1][0] == "scroll_at"
    assert executed[-1][1]["delta_y"] < 0


def test_vision_cancellation_returns_cancelled_intent(tmp_path: Path) -> None:
    fake_vision = MagicMock(spec=VisionEngine)
    fake_vision.config = VisionConfig(enabled=True, dry_run_gui_actions=True)
    fake_vision.analyze_screen.side_effect = VisionCancelledError("barge-in")

    brain = ManaBrain(
        execute_tool=lambda tool, args, c: ToolResult(
            call_id="tc",
            ok=True,
            message_fa="ok",
            data={"elements": [{"name": "OK", "role": "button", "bounds": {"x": 1, "y": 1, "width": 10, "height": 10}}]},
        ),
        vision=fake_vision,
        base_home=tmp_path,
    )
    br = brain.process("روی صفحه چی نوشته؟")
    assert br.intent == "cancelled"
    assert br.reply == ""


def test_mcp_tool_schema_merge_confirmation_gate_and_cancel_event(tmp_path: Path) -> None:
    confirms: list[tuple[str, str]] = []
    seen_tools: list[list[str]] = []

    class _CapturingLlm(MockLlmProvider):
        def chat(self, messages, *, tools=None, use_chat_model=False, temperature=0.0, max_tokens=128):
            if tools:
                seen_tools.append([t["function"]["name"] for t in tools])
            return super().chat(
                messages,
                tools=tools,
                use_chat_model=use_chat_model,
                temperature=temperature,
                max_tokens=max_tokens,
            )

    fake_mcp = MagicMock(spec=McpManager)
    fake_mcp.is_mcp_tool.side_effect = lambda name: name.startswith("mcp__")
    fake_mcp.openai_tool_schemas.return_value = [
        {
            "type": "function",
            "function": {
                "name": "mcp__github__create_issue",
                "description": "Create issue",
                "parameters": {"type": "object", "properties": {"title": {"type": "string"}}},
            },
        }
    ]
    fake_mcp.requires_confirmation.side_effect = lambda name: name == "mcp__github__create_issue"
    fake_mcp.call_tool.return_value = McpCallResult(
        ok=True,
        server_id="github",
        tool_name="create_issue",
        namespaced_name="mcp__github__create_issue",
        content_text="Issue #42 created.",
    )

    llm = _CapturingLlm(
        responses=[
            LlmResponse(
                tool_calls=[
                    LlmToolCall(
                        name="mcp__github__create_issue",
                        arguments={"title": "Test bug"},
                    )
                ]
            )
        ]
    )
    brain = ManaBrain(
        execute_tool=lambda t, a, c: ToolResult(call_id="tc", ok=True, message_fa="ok"),
        llm=llm,
        mcp=fake_mcp,
        on_confirm_request=lambda cid, tool, *_rest: confirms.append((cid, tool)),
        base_home=tmp_path,
    )

    ev = threading.Event()
    br = brain.process("یه ایشو جدید بساز توی گیتهاب برای باگ تست", cancel_event=ev)
    assert "mcp__github__create_issue" in seen_tools[0]
    assert br.awaiting_confirm is True
    assert not fake_mcp.call_tool.called
    assert confirms[0][1] == "mcp__github__create_issue"

    # Approve -> now invokes call_tool with cancel_event
    r_yes = brain.handle_confirm_response(confirms[0][0], True, cancel_event=ev)
    assert r_yes.intent == "confirm_yes"
    assert "Issue #42 created." in r_yes.reply
    fake_mcp.call_tool.assert_called_once_with(
        "mcp__github__create_issue",
        {"title": "Test bug"},
        cancel_event=ev,
    )


def test_v1_2_is_multi_step_gui_goal_keeps_native_tools_first_class() -> None:
    # Multi-step goals
    assert is_multi_step_gui_goal("برو تو تنظیمات و وای‌فای رو خاموش کن")
    assert is_multi_step_gui_goal("تنظیمات شبکه رو باز کن و وای‌فای رو خاموش کن")
    assert is_multi_step_gui_goal("مراحل ثبت سفارش رو انجام بده")
    assert is_multi_step_gui_goal("خودت فرم رو پر کن")
    assert is_multi_step_gui_goal("روی دکمه منو کلیک کن و بعد روی ذخیره کلیک کن")

    # Single-step native commands & chat must NOT be hijacked
    assert not is_multi_step_gui_goal("تنظیمات رو باز کن")
    assert not is_multi_step_gui_goal("تنظیمات وای فای رو باز کن")
    assert not is_multi_step_gui_goal("صدا رو بذار روی ۵۰")
    assert not is_multi_step_gui_goal("کروم رو ببند")
    assert not is_multi_step_gui_goal("روی دکمه ارسال کلیک کن")
    assert not is_multi_step_gui_goal("برو تو سایت یوتیوب")
    assert not is_multi_step_gui_goal("سلام و چطوری")


def test_v1_2_gui_workflow_completes_in_3_steps_with_progress_and_cursor_highlight(tmp_path: Path) -> None:
    executed: list[tuple[str, dict, bool]] = []
    progress_events: list[dict] = []
    annotations: list[tuple[str, list]] = []
    step_counter = {"n": 0}

    def _exec(tool: str, args: dict, confirmed: bool) -> ToolResult:
        executed.append((tool, dict(args), confirmed))
        if tool == "inspect_ui_tree":
            return ToolResult(
                call_id="tc-ui",
                ok=True,
                message_fa="ok",
                data={
                    "app_name": "Settings",
                    "window_title": f"Screen-{step_counter['n']}",
                    "screen_width": 1280,
                    "screen_height": 720,
                    "elements": [
                        {
                            "name": f"Btn-{step_counter['n']}",
                            "role": "button",
                            "bounds": {"x": 100, "y": 100, "width": 80, "height": 40},
                        }
                    ],
                },
            )
        if tool == "capture_screen":
            return ToolResult(call_id="tc-cap", ok=False, message_fa="skip")
        step_counter["n"] += 1
        return ToolResult(call_id="tc-act", ok=True, message_fa="انجام شد.")

    fake_vision = MagicMock(spec=VisionEngine)
    fake_vision.config = VisionConfig(
        enabled=True,
        dry_run_gui_actions=False,
        max_gui_steps=6,
        step_delay_ms=0,
    )
    fake_vision.plan_gui_action.side_effect = [
        GuiActionPlan(
            action="click",
            x=140,
            y=120,
            bounds={"x": 100, "y": 100, "width": 80, "height": 40},
            label_fa="کلیک روی بخش شبکه",
            risk_level="low",
            confidence=0.95,
        ),
        GuiActionPlan(
            action="click",
            x=400,
            y=220,
            bounds={"x": 360, "y": 200, "width": 80, "height": 40},
            label_fa="خاموش کردن وای‌فای",
            risk_level="low",
            confidence=0.96,
        ),
        GuiActionPlan(
            action="done",
            label_fa="وای‌فای با موفقیت خاموش شد.",
            risk_level="low",
            confidence=0.99,
        ),
    ]

    brain = ManaBrain(
        execute_tool=_exec,
        vision=fake_vision,
        on_visual_annotation=lambda op, items, *_rest: annotations.append((op, items)),
        on_gui_workflow_progress=lambda payload: progress_events.append(payload),
        base_home=tmp_path,
    )

    br = brain.process("تنظیمات شبکه رو باز کن و وای‌فای رو خاموش کن")
    assert br.intent == "action"
    assert br.awaiting_confirm is False
    assert "وای‌فای با موفقیت خاموش شد." in br.reply

    # Two low-risk clicks executed with confirmed=True (matching fail-closed Rust gate)
    click_calls = [(t, a, c) for t, a, c in executed if t == "click_at"]
    assert len(click_calls) == 2
    assert click_calls[0] == ("click_at", {"x": 140, "y": 120, "button": "left", "kind": "single"}, True)
    assert click_calls[1] == ("click_at", {"x": 400, "y": 220, "button": "left", "kind": "single"}, True)

    # Brief cursor_target highlight shown before each low-risk action, cleared at end
    show_anns = [items[0] for op, items in annotations if op == "show" and items]
    assert len(show_anns) == 2
    assert all(a["kind"] == "cursor_target" and a["duration_ms"] == 800 for a in show_anns)
    assert annotations[-1][0] == "clear"

    # Progress phase sequence verified
    phases = [ev["phase"] for ev in progress_events]
    assert phases == [
        "observing",
        "planning",
        "executing",
        "observing",
        "planning",
        "executing",
        "observing",
        "planning",
        "done",
    ]
    assert len({ev["workflow_id"] for ev in progress_events}) == 1
    assert progress_events[-1]["step_index"] == 3
    assert progress_events[-1]["max_steps"] == 6
    assert progress_events[-1]["completed_steps"] == ["کلیک روی بخش شبکه", "خاموش کردن وای‌فای"]


def test_v1_2_gui_workflow_dry_run_deny_aborts_with_zero_clicks(tmp_path: Path) -> None:
    executed: list[tuple[str, dict, bool]] = []
    confirms: list[tuple[str, str, dict, str, str]] = []
    annotations: list[tuple[str, list]] = []
    progress_events: list[dict] = []

    def _exec(tool: str, args: dict, confirmed: bool) -> ToolResult:
        executed.append((tool, dict(args), confirmed))
        if tool == "inspect_ui_tree":
            return ToolResult(
                call_id="tc-ui",
                ok=True,
                message_fa="ok",
                data={"screen_width": 1280, "screen_height": 720, "elements": []},
            )
        return ToolResult(call_id="tc-act", ok=True, message_fa="انجام شد.")

    fake_vision = MagicMock(spec=VisionEngine)
    fake_vision.config = VisionConfig(enabled=True, dry_run_gui_actions=True, max_gui_steps=5, step_delay_ms=0)
    fake_vision.plan_gui_action.return_value = GuiActionPlan(
        action="click",
        x=640,
        y=360,
        bounds={"x": 600, "y": 340, "width": 80, "height": 40},
        label_fa="کلیک روی دکمه ارسال",
        risk_level="high",
        confidence=0.95,
    )

    brain = ManaBrain(
        execute_tool=_exec,
        vision=fake_vision,
        on_confirm_request=lambda cid, tool, args, summary, prompt: confirms.append(
            (cid, tool, args, summary, prompt)
        ),
        on_visual_annotation=lambda op, items, *_rest: annotations.append((op, items)),
        on_gui_workflow_progress=lambda payload: progress_events.append(payload),
        base_home=tmp_path,
    )

    r1 = brain.run_tool("run_gui_workflow", {"goal": "فرم رو ارسال کن", "max_steps": 4})
    assert r1.awaiting_confirm is True
    assert not any(t == "click_at" for t, _, _ in executed)
    assert len(confirms) == 1
    cid = confirms[0][0]
    assert annotations[-1][0] == "show"
    assert annotations[-1][1][0]["kind"] == "dry_run_click"
    assert annotations[-1][1][0]["request_id"] == cid
    assert progress_events[-1]["phase"] == "waiting_confirm"
    assert progress_events[-1]["action_label_fa"] == "کلیک روی دکمه ارسال"

    # Deny aborts workflow cleanly with ZERO clicks
    r_no = brain.handle_confirm_response(cid, False)
    assert r_no.intent == "confirm_no"
    assert not any(t == "click_at" for t, _, _ in executed)
    assert any(op == "clear" for op, _ in annotations)
    assert progress_events[-1]["phase"] == "cancelled"
    assert len([ev for ev in progress_events if ev["phase"] == "cancelled"]) == 1


def test_v1_2_gui_workflow_high_risk_approve_resumes_and_completes(tmp_path: Path) -> None:
    executed: list[tuple[str, dict, bool]] = []
    confirms: list[tuple[str, str]] = []
    progress_events: list[dict] = []
    screen_state = {"step": 0}

    def _exec(tool: str, args: dict, confirmed: bool) -> ToolResult:
        executed.append((tool, dict(args), confirmed))
        if tool == "inspect_ui_tree":
            return ToolResult(
                call_id="tc-ui",
                ok=True,
                message_fa="ok",
                data={
                    "window_title": f"Step-{screen_state['step']}",
                    "screen_width": 1280,
                    "screen_height": 720,
                    "elements": [],
                },
            )
        screen_state["step"] += 1
        return ToolResult(call_id="tc-act", ok=True, message_fa="کلیک انجام شد.")

    fake_vision = MagicMock(spec=VisionEngine)
    fake_vision.config = VisionConfig(enabled=True, dry_run_gui_actions=False, max_gui_steps=5, step_delay_ms=0)
    fake_vision.plan_gui_action.side_effect = [
        GuiActionPlan(
            action="click",
            x=500,
            y=400,
            label_fa="کلیک روی حذف پیام",
            risk_level="high",
            confidence=0.92,
        ),
        GuiActionPlan(
            action="done",
            label_fa="پیام حذف شد.",
            risk_level="low",
            confidence=0.99,
        ),
    ]

    brain = ManaBrain(
        execute_tool=_exec,
        vision=fake_vision,
        on_confirm_request=lambda cid, tool, *_rest: confirms.append((cid, tool)),
        on_gui_workflow_progress=lambda payload: progress_events.append(payload),
        base_home=tmp_path,
    )

    r1 = brain.run_tool("run_gui_workflow", {"goal": "پیام رو حذف کن"})
    assert r1.awaiting_confirm is True
    assert not any(t == "click_at" for t, _, _ in executed)

    r2 = brain.handle_confirm_response(confirms[0][0], True)
    assert r2.intent == "confirm_yes"
    assert "پیام حذف شد." in r2.reply
    clicks = [(t, a, c) for t, a, c in executed if t == "click_at"]
    assert len(clicks) == 1
    assert clicks[0][2] is True
    phases = [ev["phase"] for ev in progress_events]
    assert phases == [
        "observing",
        "planning",
        "waiting_confirm",
        "executing",
        "observing",
        "planning",
        "done",
    ]


def test_v1_2_gui_workflow_stuck_detection_stops_loop(tmp_path: Path) -> None:
    executed: list[tuple[str, dict, bool]] = []
    progress_events: list[dict] = []
    annotations: list[str] = []

    def _exec(tool: str, args: dict, confirmed: bool) -> ToolResult:
        executed.append((tool, dict(args), confirmed))
        if tool == "inspect_ui_tree":
            return ToolResult(
                call_id="tc-ui",
                ok=True,
                message_fa="ok",
                data={
                    "window_title": "Static Window",
                    "screen_width": 1280,
                    "screen_height": 720,
                    "elements": [{"name": "OK", "role": "button", "bounds": {"x": 100, "y": 100, "width": 50, "height": 30}}],
                },
            )
        return ToolResult(call_id="tc-act", ok=True, message_fa="ok")

    fake_vision = MagicMock(spec=VisionEngine)
    fake_vision.config = VisionConfig(enabled=True, dry_run_gui_actions=False, max_gui_steps=8, step_delay_ms=0)
    fake_vision.plan_gui_action.return_value = GuiActionPlan(
        action="click",
        x=125,
        y=115,
        label_fa="کلیک روی OK",
        risk_level="low",
        confidence=0.9,
    )

    brain = ManaBrain(
        execute_tool=_exec,
        vision=fake_vision,
        on_visual_annotation=lambda op, *_rest: annotations.append(op),
        on_gui_workflow_progress=lambda payload: progress_events.append(payload),
        base_home=tmp_path,
    )

    br = brain.run_tool("run_gui_workflow", {"goal": "روی دکمه بعدی برو"})
    assert br.intent == "action"
    assert "تغییر نکرد" in br.reply
    # Executes step 1, notices identical (fingerprint, action) on step 2, stops without clicking twice!
    assert len([t for t, _, _ in executed if t == "click_at"]) == 1
    assert progress_events[-1]["phase"] == "stuck"
    assert annotations[-1] == "clear"


def test_v1_2_gui_workflow_max_steps_exhaustion_and_clamping(tmp_path: Path) -> None:
    progress_events: list[dict] = []
    step_n = {"n": 0}

    def _exec(tool: str, args: dict, confirmed: bool) -> ToolResult:
        if tool == "inspect_ui_tree":
            return ToolResult(
                call_id="tc-ui",
                ok=True,
                message_fa="ok",
                data={"window_title": f"Page-{step_n['n']}", "screen_width": 1280, "screen_height": 720, "elements": []},
            )
        step_n["n"] += 1
        return ToolResult(call_id="tc-act", ok=True, message_fa="ok")

    fake_vision = MagicMock(spec=VisionEngine)
    fake_vision.config = VisionConfig(enabled=True, dry_run_gui_actions=False, max_gui_steps=3, step_delay_ms=0)
    fake_vision.plan_gui_action.side_effect = [
        GuiActionPlan(action="click", x=100 + i * 20, y=100, label_fa=f"گام {i + 1}", risk_level="low")
        for i in range(10)
    ]

    brain = ManaBrain(
        execute_tool=_exec,
        vision=fake_vision,
        on_gui_workflow_progress=lambda payload: progress_events.append(payload),
        base_home=tmp_path,
    )

    # Requesting max_steps=50 MUST be clamped to config.max_gui_steps=3
    br = brain.run_tool("run_gui_workflow", {"goal": "انجام کار طولانی", "max_steps": 50})
    assert "3" in br.reply
    assert progress_events[-1]["phase"] == "stuck"
    assert progress_events[-1]["max_steps"] == 3
    assert len(progress_events[-1]["completed_steps"]) == 3


def test_v1_2_gui_workflow_aborts_immediately_during_step_delay(tmp_path: Path) -> None:
    import time

    progress_events: list[dict] = []
    annotations: list[str] = []
    executing_reached = threading.Event()

    def _exec(tool: str, args: dict, confirmed: bool) -> ToolResult:
        if tool == "inspect_ui_tree":
            return ToolResult(
                call_id="tc-ui",
                ok=True,
                message_fa="ok",
                data={"window_title": "DelayTest", "screen_width": 1280, "screen_height": 720, "elements": []},
            )
        return ToolResult(call_id="tc-act", ok=True, message_fa="ok")

    def _on_progress(payload: dict) -> None:
        progress_events.append(payload)
        if payload["phase"] == "executing":
            executing_reached.set()

    fake_vision = MagicMock(spec=VisionEngine)
    fake_vision.config = VisionConfig(
        enabled=True,
        dry_run_gui_actions=False,
        max_gui_steps=5,
        step_delay_ms=5000,  # Long delay — abort must interrupt promptly!
    )
    fake_vision.plan_gui_action.return_value = GuiActionPlan(
        action="click",
        x=200,
        y=200,
        label_fa="کلیک اولیه",
        risk_level="low",
    )

    brain = ManaBrain(
        execute_tool=_exec,
        vision=fake_vision,
        on_visual_annotation=lambda op, *_rest: annotations.append(op),
        on_gui_workflow_progress=_on_progress,
        base_home=tmp_path,
    )

    cancel_ev = threading.Event()
    result_holder: list = []
    worker = threading.Thread(
        target=lambda: result_holder.append(
            brain.run_tool("run_gui_workflow", {"goal": "کار با تاخیر"}, cancel_event=cancel_ev)
        )
    )
    t0 = time.monotonic()
    worker.start()
    assert executing_reached.wait(timeout=2.0)
    time.sleep(0.05)
    cancel_ev.set()
    brain.cancel_active_workflow(reason="mouse_override", clear_annotations=True)
    worker.join(timeout=2.0)
    elapsed = time.monotonic() - t0

    assert not worker.is_alive()
    assert elapsed < 1.5
    assert result_holder[0].intent == "cancelled"
    cancelled_events = [ev for ev in progress_events if ev["phase"] == "cancelled"]
    assert len(cancelled_events) == 1
    assert "کنترل ماوس به کاربر بازگردانده شد" in (cancelled_events[0]["message_fa"] or "")
    assert annotations[-1] == "clear"
