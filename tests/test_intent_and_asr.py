"""Tests for asr_fix.py and intent.py."""

from __future__ import annotations

import pytest

import asr_fix
import intent


class TestAsrFix:
    @pytest.mark.parametrize(
        "raw,expected",
        [
            ("", ""),
            ("   ", ""),
            ("غفل", "قفل"),
            ("صفحه رو غفل کن", "صفحه رو قفل کن"),
            ("صفحه رو گفل کن", "صفحه رو قفل کن"),
            ("خموش شو", "خاموش شو"),
            ("خامش شو", "خاموش شو"),
            ("خامششو", "خاموش شو"),
            ("بسیت شو", "بسته شو"),
            ("دسکتاب", "دسکتاپ"),
            ("دکستاپ", "دسکتاپ"),
            ("دکستاب", "دسکتاپ"),
            ("اسکرین شات", "اسکرین‌شات"),
        ],
    )
    def test_known_persian_fixes(self, raw, expected):
        assert asr_fix.fix_asr(raw) == expected

    def test_arabic_letter_normalization(self):
        # Arabic Yeh (ي) and Kaf (ك) -> Persian ی and ک
        assert asr_fix.fix_asr("كليد يوتيوب") == "کلید یوتیوب"

    def test_fuzzy_khamoosh(self):
        assert "خاموش" in asr_fix.fix_asr("خمش شو") or asr_fix.fix_asr("خوموش شو") == "خاموش شو"
        assert asr_fix.fix_asr("خوموش شو") == "خاموش شو"
        assert asr_fix.fix_asr("خموش شو") == "خاموش شو"

    def test_fuzzy_lock_screen(self):
        assert "قفل" in asr_fix.fix_asr("صفحه رو گفل کن")
        assert "قفل" in asr_fix.fix_asr("غفل کن")

    def test_preserves_normal_text(self):
        assert asr_fix.fix_asr("کروم رو باز کن") == "کروم رو باز کن"


class TestIntentWantsQuit:
    @pytest.mark.parametrize(
        "phrase",
        [
            "خاموش شو",
            "خداحافظ",
            "مانا رو ببند",
            "خروج",
            "بسته شو",
            "خودتو ببند",
            "خموش شو",
        ],
    )
    def test_quits_on_expected_phrases(self, phrase):
        assert intent.wants_quit(phrase) is True

    @pytest.mark.parametrize(
        "phrase",
        [
            "چاربیس",
            "کروم رو ببند",
            "تمامی",
            "تلگرام رو ببند",
            "پنجره رو ببند",
            "",
            "سلام مانا",
        ],
    )
    def test_does_not_false_quit(self, phrase):
        assert intent.wants_quit(phrase) is False


class TestIntentYesNo:
    @pytest.mark.parametrize(
        "phrase",
        ["بله", "آره", "آری", "بلی", "yes", "ok", "okay", "باشه", "حتما", "انجام بده", "مطمئنم"],
    )
    def test_is_yes_matches(self, phrase):
        assert intent.is_yes(phrase) is True

    @pytest.mark.parametrize(
        "phrase",
        ["نه", "نخیر", "no", "لغو", "بیخیال", "نکن", "صرف نظر"],
    )
    def test_is_no_matches(self, phrase):
        assert intent.is_no(phrase) is True

    @pytest.mark.parametrize(
        "phrase",
        ["خانه", "نمونه", "دانه", "notepad", "knowing", "another", "پروانه", "برنامه"],
    )
    def test_is_no_does_not_false_match_substrings(self, phrase):
        assert intent.is_no(phrase) is False

    @pytest.mark.parametrize(
        "phrase",
        ["خانه", "نمونه", "دانه", "notepad", "knowing", "okayama", "yesterday", "book"],
    )
    def test_is_yes_does_not_false_match_substrings(self, phrase):
        assert intent.is_yes(phrase) is False

    def test_multiword_yes_no_with_surrounding_words(self):
        assert intent.is_yes("باشه انجام بده") is True
        assert intent.is_no("نه صرف نظر کن") is True


class TestIntentClassify:
    def test_empty_is_unknown(self):
        assert intent.classify("").kind == "unknown"
        assert intent.classify("   ").kind == "unknown"

    def test_quit(self):
        res = intent.classify("خاموش شو")
        assert res.kind == "quit"

    def test_stop(self):
        res = intent.classify("بس کن")
        assert res.kind == "stop"

    def test_confirm_yes(self):
        res = intent.classify("بله", has_pending=True)
        assert res.kind == "confirm_yes"

    def test_confirm_no(self):
        res = intent.classify("نه", has_pending=True)
        assert res.kind == "confirm_no"

    def test_confirm_no_does_not_trigger_on_notepad(self):
        res = intent.classify("notepad", has_pending=True)
        assert res.kind != "confirm_no"

    def test_confirm_wait_on_ambiguous_reply(self):
        res = intent.classify("چیز دیگه", has_pending=True)
        assert res.kind == "confirm_wait"

    def test_focus_ordinal(self):
        res = intent.classify("دومی رو باز کن", has_hits=True)
        assert res.kind == "focus"
        assert res.ordinal == 2
        assert res.wants_print is False

    def test_focus_ordinal_with_print(self):
        res = intent.classify("اولی را پرینت کن", has_hits=True)
        assert res.kind == "focus"
        assert res.ordinal == 1
        assert res.wants_print is True

    def test_capability(self):
        res = intent.classify("قابلیت هات رو بگو")
        assert res.kind == "capability"

    def test_action(self):
        res = intent.classify("کروم رو باز کن")
        assert res.kind == "action"

    def test_chat(self):
        res = intent.classify("سلام چطوری")
        assert res.kind == "chat"
