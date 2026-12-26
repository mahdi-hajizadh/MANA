"""Tests for Persian ASR normalizer and deterministic intent router."""

from __future__ import annotations

import sys
from pathlib import Path

SIDECAR_DIR = Path(__file__).resolve().parents[1]
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from mana_sidecar.asr_fix import fix_asr  # noqa: E402
from mana_sidecar.intent import classify, is_no, is_yes, ordinal_index, wants_quit  # noqa: E402


def test_fix_asr_normalizes_persian_commands() -> None:
    assert fix_asr("صفحه رو غفل كن") == "صفحه رو قفل کن"
    assert fix_asr("خموش شو") == "خاموش شو"
    assert fix_asr("روی دکستاب بذار") == "روی دسکتاپ بذار"
    assert fix_asr("اسکرین شات بگیر") == "اسکرین‌شات بگیر"
    assert fix_asr("  ي ك  ") == "ی ک"


def test_close_app_is_not_mistaken_for_quit() -> None:
    assert not wants_quit("کروم رو ببند")
    assert not wants_quit("تلگرام رو ببند")
    assert not wants_quit("فایرفاکس رو ببند")
    assert wants_quit("خداحافظ")
    assert wants_quit("مانا رو ببند")


def test_classify_actions_chat_and_confirm() -> None:
    assert classify("صدا رو بذار روی ۵۰").kind == "action"
    assert classify("کروم رو ببند").kind == "action"
    assert classify("سلام چطوری").kind == "chat"
    assert classify("قابلیت هات رو بگو").kind == "capability"
    assert classify("بس کن").kind == "stop"

    assert classify("بله", has_pending=True).kind == "confirm_yes"
    assert classify("آره حتما", has_pending=True).kind == "confirm_yes"
    assert classify("نه لغو کن", has_pending=True).kind == "confirm_no"
    assert classify("نمیدونم", has_pending=True).kind == "confirm_wait"

    focus = classify("دومی رو پرینت بگیر", has_hits=True)
    assert focus.kind == "focus"
    assert focus.ordinal == 2
    assert focus.wants_print is True


def test_yes_no_and_ordinals() -> None:
    assert is_yes("بله")
    assert is_yes("باشه انجام بده")
    assert not is_yes("بلهنه")
    assert is_no("نه")
    assert is_no("لغو")
    assert ordinal_index("اولی") == 1
    assert ordinal_index("سومی") == 3
    assert ordinal_index("۵") == 5


def test_v1_1_screen_and_gui_intents_route_to_action() -> None:
    for utterance in (
        "روی صفحه چی نوشته؟",
        "این ارور چیه؟",
        "صفحه رو ببین",
        "دکمه تنظیمات کجاست؟",
        "روی دکمه ارسال کلیک کن",
        "اینجا کلیک کن",
        "اسکرول کن پایین",
        "کلید ترکیبی Ctrl+C بزن",
    ):
        assert classify(utterance).kind == "action", f"Expected action for: {utterance}"

    # Native commands & chat stay unaffected
    assert classify("سلام چطوری").kind == "chat"
    assert classify("قابلیت هات رو بگو").kind == "capability"
    assert classify("اسکرین‌شات بگیر").kind == "action"
    assert classify("کروم رو ببند").kind == "action"


def test_v1_2_multi_step_gui_workflow_intents() -> None:
    for utterance in (
        "برو تو تنظیمات و وای‌فای رو خاموش کن",
        "تنظیمات شبکه رو باز کن و وای‌فای رو خاموش کن",
        "مراحل ثبت سفارش رو انجام بده",
        "خودت این کار رو انجام بده",
        "روی تنظیمات کلیک کن و بعد روی شبکه کلیک کن",
        "گام به گام فرم را پر کن",
    ):
        assert classify(utterance).kind == "action", f"Expected action for: {utterance}"
