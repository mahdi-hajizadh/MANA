"""Base TTS provider abstraction and Persian speech text normalizer."""

from __future__ import annotations

import os
import re
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass


class TtsCancelledError(Exception):
    """Raised when TTS synthesis is cooperatively cancelled."""

_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001FAFF"
    "\U00002700-\U000027BF"
    "\U00002600-\U000026FF"
    "]+",
    flags=re.UNICODE,
)

_AR_TO_FA = str.maketrans(
    {
        "ي": "ی",
        "ك": "ک",
        "ة": "ه",
        "ؤ": "و",
        "إ": "ا",
        "أ": "ا",
    }
)

_FA_TO_ASCII_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")

_WIN_PATH_RE = re.compile(r"[A-Za-z]:\\[^\s]+")
_POSIX_PATH_RE = re.compile(r"(?<!\S)/(?:[\w.\-]+/)+[\w.\-]*")
_URL_RE = re.compile(r"https?://\S+", re.IGNORECASE)

_WORD_FIXES: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bMana\b", re.IGNORECASE), "مانا"),
    (re.compile(r"\bOK\b", re.IGNORECASE), "باشه"),
    (re.compile(r"\bChrome\b", re.IGNORECASE), "کِروم"),
    (re.compile(r"\bGoogle\b", re.IGNORECASE), "گوگِل"),
    (re.compile(r"\bTelegram\b", re.IGNORECASE), "تِلِگرام"),
    (re.compile(r"\bWord\b", re.IGNORECASE), "وُرد"),
    (re.compile(r"\bExcel\b", re.IGNORECASE), "اِکسِل"),
    (re.compile(r"(?<!\w)کروم(?!\w)"), "کِروم"),
    (re.compile(r"(?<!\w)پرینت(?!\w)"), "پِرینت"),
    (re.compile(r"(?<!\w)خداحافظ(?!\w)"), "خُداحافِظ"),
)

_ONES = (
    "صفر",
    "یک",
    "دو",
    "سه",
    "چهار",
    "پنج",
    "شش",
    "هفت",
    "هشت",
    "نه",
    "ده",
    "یازده",
    "دوازده",
    "سیزده",
    "چهارده",
    "پانزده",
    "شانزده",
    "هفده",
    "هجده",
    "نوزده",
)
_TENS = ("", "", "بیست", "سی", "چهل", "پنجاه", "شصت", "هفتاد", "هشتاد", "نود")
_HUNDREDS = (
    "",
    "صد",
    "دویست",
    "سیصد",
    "چهارصد",
    "پانصد",
    "ششصد",
    "هفتصد",
    "هشتصد",
    "نهصد",
)


def cleanup_temp_file(path: str | None) -> None:
    """Safely remove a temporary synthesized audio file if present."""
    if not path:
        return
    try:
        os.remove(path)
    except OSError:
        pass


@dataclass
class SynthResult:
    """Result returned by a TTS provider."""

    provider: str
    text: str
    audio_path: str | None = None
    mime_type: str | None = None
    cleanup_required: bool = False

    def cleanup(self) -> None:
        if self.cleanup_required and self.audio_path:
            cleanup_temp_file(self.audio_path)
            self.audio_path = None
            self.cleanup_required = False


def expand_number_fa(n: int) -> str | None:
    """Convert an integer in [0, 999] to spoken Persian words."""
    if n < 0 or n > 999:
        return None
    if n < 20:
        return _ONES[n]
    if n < 100:
        t, o = divmod(n, 10)
        return _TENS[t] if o == 0 else f"{_TENS[t]} و {_ONES[o]}"
    h, rem = divmod(n, 100)
    if rem == 0:
        return _HUNDREDS[h]
    rest = expand_number_fa(rem)
    return f"{_HUNDREDS[h]} و {rest}" if rest else _HUNDREDS[h]


def numbers_to_persian_words(text: str) -> str:
    """Replace 1–3 digit ASCII or Persian numerals with Persian words."""

    def _repl(match: re.Match[str]) -> str:
        raw = match.group(0).translate(_FA_TO_ASCII_DIGITS)
        try:
            n = int(raw)
        except ValueError:
            return match.group(0)
        spoken = expand_number_fa(n)
        return spoken if spoken is not None else match.group(0)

    return re.sub(r"[0-9۰-۹]{1,3}", _repl, text)


def normalize_persian(text: str) -> str:
    """Normalize Arabic glyphs, punctuation spacing, and Persian ZWNJs."""
    out = text.translate(_AR_TO_FA)
    out = out.replace("ـ", "").replace("?", "؟").replace(",", "،")
    out = re.sub(r"\bمی\s+", "می\u200c", out)
    out = re.sub(r"\bنمی\s+", "نمی\u200c", out)
    out = re.sub(r"\s+ها\b", "\u200cها", out)
    out = re.sub(r"\s+([،؛:؟!])", r"\1", out)
    out = re.sub(r"([،؛:؟!])(\S)", r"\1 \2", out)
    return out


def normalize_for_speech(text: str) -> str:
    """Clean text for natural Persian speech synthesis."""
    cleaned = _EMOJI_RE.sub("", str(text or ""))
    cleaned = " ".join(cleaned.split()).strip()
    if not cleaned:
        return ""
    # Replace URLs and file paths before Persian colon spacing modifies them.
    cleaned = _URL_RE.sub("لینک", cleaned)
    cleaned = _WIN_PATH_RE.sub("مسیر فایل", cleaned)
    cleaned = _POSIX_PATH_RE.sub("مسیر فایل", cleaned)
    cleaned = normalize_persian(cleaned)
    for rx, rep in _WORD_FIXES:
        cleaned = rx.sub(rep, cleaned)
    cleaned = numbers_to_persian_words(cleaned)
    return " ".join(cleaned.split()).strip()


def split_sentences(text: str, max_chars: int = 280, max_chunks: int = 3) -> list[str]:
    """Normalize and split text into speakable sentence chunks."""
    normalized = normalize_for_speech(text)
    if not normalized:
        return []
    if len(normalized) <= max_chars:
        return [normalized]
    parts = [p.strip() for p in re.split(r"(?<=[.!?…؟!])\s+", normalized) if p.strip()]
    merged: list[str] = []
    buf = ""
    target = max(60, max_chars - 60)
    for part in parts:
        if not buf:
            buf = part
        elif len(buf) + 1 + len(part) <= target:
            buf = f"{buf} {part}"
        else:
            merged.append(buf)
            buf = part
    if buf:
        merged.append(buf)
    return merged[:max_chunks] or [normalized]


class TtsProvider(ABC):
    """Abstract text-to-speech provider."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Short provider identifier (e.g. 'piper', 'edge', 'null')."""

    @abstractmethod
    def is_available(self) -> bool:
        """Return True when the provider binary/library/model is ready."""

    @abstractmethod
    def synthesize(
        self,
        text: str,
        *,
        cancel_event: threading.Event | None = None,
    ) -> SynthResult:
        """Synthesize spoken Persian audio for text."""

    def cancel(self) -> None:
        """Best-effort abort hook for any in-flight synthesis subprocess/task."""
        return None
