"""Fix common Whisper mishears in Persian command speech."""

from __future__ import annotations

import re

# (wrong, right) — applied as substring replaces (order matters)
_FIXES = (
    ("غفل", "قفل"),
    ("قفلش", "قفلش"),  # keep
    ("خموش", "خاموش"),
    ("خامش شو", "خاموش شو"),
    ("خامششو", "خاموش شو"),
    ("بسیت شو", "بسته شو"),
    ("بستشو", "بستشو"),
    ("پرینت", "پرینت"),
    ("اسکرین شات", "اسکرین‌شات"),
    ("دسکتاب", "دسکتاپ"),
    ("دکستاپ", "دسکتاپ"),
    ("دکستاب", "دسکتاپ"),
)


def fix_asr(text: str) -> str:
    t = (text or "").strip()
    if not t:
        return t
    t = t.replace("ي", "ی").replace("ك", "ک")
    for bad, good in _FIXES:
        if bad in t:
            t = t.replace(bad, good)
    # Recognize the screen-lock command with a missing consonant.
    if re.search(r"صفحه.{0,8}[غقگ]فل", t) or re.search(r"[غقگ]فل\s*کن", t):
        t = re.sub(r"[غقگ]فل", "قفل", t)
    # Recognize the quit phrase with a missing letter.
    if re.search(r"خ\w{0,2}موش", t):
        t = re.sub(r"خ\w{0,2}موش", "خاموش", t)
    return t
