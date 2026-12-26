"""Normalize common Whisper ASR mishears in Persian command speech."""

from __future__ import annotations

import re

# (wrong, right) — applied as ordered substring replacements
_FIXES: tuple[tuple[str, str], ...] = (
    ("غفل", "قفل"),
    ("خموش", "خاموش"),
    ("خامش شو", "خاموش شو"),
    ("خامششو", "خاموش شو"),
    ("بسیت شو", "بسته شو"),
    ("اسکرین شات", "اسکرین‌شات"),
    ("دسکتاب", "دسکتاپ"),
    ("دکستاپ", "دسکتاپ"),
    ("دکستاب", "دسکتاپ"),
    ("پو شه", "پوشه"),
    ("گوگل کرم", "گوگل کروم"),
    ("استدیو", "استودیو"),
    ("یوتوب", "یوتیوب"),
    ("باطری", "باتری"),
    ("سفحه", "صفحه"),
    ("در صد", "درصد"),
    ("باس کن", "باز کن"),
)


def fix_asr(text: str) -> str:
    """Normalize Arabic letters and repair common Persian ASR command errors."""
    t = (text or "").strip()
    if not t:
        return t
    t = t.replace("ي", "ی").replace("ك", "ک")
    for bad, good in _FIXES:
        if bad in t:
            t = t.replace(bad, good)
    # Word-boundary repair for "سدا" -> "صدا" (avoiding substrings inside other words).
    t = re.sub(r"(?<!\w)سدا(?!\w)", "صدا", t)
    # Recognize the screen-lock command when a consonant is misheard.
    if re.search(r"صفحه.{0,8}[غقگ]فل", t) or re.search(r"[غقگ]فل\s*کن", t):
        t = re.sub(r"[غقگ]فل", "قفل", t)
    # Recognize the quit phrase when a letter is dropped/altered.
    if re.search(r"خ\w{0,2}موش", t):
        t = re.sub(r"خ\w{0,2}موش", "خاموش", t)
    return t
