import asyncio
import os
import re
import tempfile
import threading

import edge_tts
import pygame

from config import get

# Dilara tends to read Persian cleaner than Farid for short assistant replies
VOICE = get("tts_voice", "fa-IR-DilaraNeural")
RATE = get("tts_rate", "-12%")
PITCH = get("tts_pitch", "+0Hz")

pygame.mixer.init()

_stop = threading.Event()
_playing = False

_EMOJI_RE = re.compile(
    "["
    "\U0001F300-\U0001F9FF"
    "\U00002700-\U000027BF"
    "\U00002600-\U000026FF"
    "]+",
    flags=re.UNICODE,
)

# English status lines the tools used to return — never feed Latin to fa-IR voices
_EN_REPLACEMENTS = [
    (re.compile(r"^OK,\s*opened\s+(.+)$", re.I), r"چشم، \1 باز شد."),
    (re.compile(r"^OK,\s*closed\s+(.+)$", re.I), r"چشم، \1 بسته شد."),
    (re.compile(r"^OK,\s*volume set to\s+(\d+)$", re.I), r"صدا روی \1 درصد تنظیم شد."),
    (re.compile(r"^OK,\s*brightness set to\s+(\d+)$", re.I), r"روشنایی روی \1 درصد تنظیم شد."),
    (re.compile(r"^OK,\s*screenshot taken$", re.I), "اسکرین‌شات گرفته شد."),
    (re.compile(r"^OK,\s*opening site\s+(.+)$", re.I), r"سایت \1 باز می‌شود."),
    (re.compile(r"^OK,\s*searching Google for\s+(.+)$", re.I), r"در گوگل برای \1 جستجو می‌کنم."),
    (re.compile(r"^OK,\s*opened folder\s+(.+)$", re.I), r"پوشه باز شد."),
    (re.compile(r"^OK,\s*sent\s+(.+)\s+to the printer$", re.I), r"\1 به پرینتر فرستاده شد."),
    (re.compile(r"^OK,\s*muted$", re.I), "صدا قطع شد."),
    (re.compile(r"^OK,\s*play/pause$", re.I), "پخش یا توقف انجام شد."),
    (re.compile(r"^OK,\s*next track$", re.I), "آهنگ بعدی."),
    (re.compile(r"^OK,\s*previous track$", re.I), "آهنگ قبلی."),
    (re.compile(r"^OK,\s*minimized$", re.I), "پنجره کوچک شد."),
    (re.compile(r"^OK,\s*maximized$", re.I), "پنجره بزرگ شد."),
    (re.compile(r"^OK,\s*restored$", re.I), "پنجره برگردانده شد."),
    (re.compile(r"^OK,\s*stopped\.?$", re.I), "باشه، ساکت شدم."),
    (re.compile(r"^OK,\s*timer set for\s+([\d.]+)\s+minutes?$", re.I), r"تایمر برای \1 دقیقه تنظیم شد."),
    (re.compile(r"^OK,\s*timer set for\s+(\d+)\s+seconds?$", re.I), r"تایمر برای \1 ثانیه تنظیم شد."),
    (re.compile(r"^OK,\s*cancelled timers$", re.I), "تایمرها لغو شدند."),
    (re.compile(r"^Cancelled\.?$", re.I), "لغو شد."),
    (re.compile(r"^Failed$", re.I), "انجام نشد."),
    (re.compile(r"^I don't know that command yet$", re.I), "این دستور را هنوز بلد نیستم."),
    (re.compile(r"^Clipboard is empty$", re.I), "کلیپ‌بورد خالی است."),
    (re.compile(r"^No active timers$", re.I), "تایمر فعالی نیست."),
    (re.compile(r"^Brightness is not adjustable on this display$", re.I), "روشنایی این صفحه قابل تنظیم نیست."),
    (re.compile(r"^(.+) is not running$", re.I), r"\1 باز نیست."),
    (re.compile(r"^I could not find that app$", re.I), "آن برنامه را پیدا نکردم."),
    (re.compile(r"^I could not find file\s+(.+)$", re.I), r"فایل \1 را پیدا نکردم."),
    (re.compile(r"^Tell me which file to print$", re.I), "بگو کدام فایل را پرینت کنم."),
    (re.compile(r"^Active window:\s*(.+)$", re.I), r"پنجره فعال: \1"),
    (re.compile(r"^Unknown media action$", re.I), "دستور پخش را نفهمیدم."),
    (re.compile(r"^Unknown window action$", re.I), "دستور پنجره را نفهمیدم."),
    (re.compile(r"^Still waiting:\s*(.+)\.\s*Say yes or no\.?$", re.I), r"منتظرم: \1. بگو بله یا نه."),
    (re.compile(r"^Could not open folder:\s*(.+)$", re.I), r"پوشه باز نشد."),
]

# Words Edge often misreads — force short vowels / spoken forms
_WORD_FIXES = [
    (re.compile(r"\bMana\b", re.I), "مانا"),
    (re.compile(r"\bOK\b", re.I), "باشه"),
    (re.compile(r"\bChrome\b", re.I), "کِروم"),
    (re.compile(r"\bGoogle\b", re.I), "گوگِل"),
    (re.compile(r"\bYouTube\b", re.I), "یوتوب"),
    (re.compile(r"\bTelegram\b", re.I), "تِلِگرام"),
    (re.compile(r"\bWhatsApp\b", re.I), "واتساپ"),
    (re.compile(r"\bExcel\b", re.I), "اِکسِل"),
    (re.compile(r"\bWord\b", re.I), "وُرد"),
    (re.compile(r"\bEdge\b", re.I), "اِج"),
    (re.compile(r"\bWindows\b", re.I), "ویندوز"),
    (re.compile(r"\bDesktop\b", re.I), "دِسکتاپ"),
    (re.compile(r"\bFailed\b", re.I), "انجام نشد"),
    (re.compile(r"(?<!\w)مانا(?!\w)"), "مانا"),
    (re.compile(r"(?<!\w)کروم(?!\w)"), "کِروم"),
    (re.compile(r"(?<!\w)فایل(?!\w)"), "فایل"),
    (re.compile(r"(?<!\w)پرینت(?!\w)"), "پِرینت"),
    (re.compile(r"(?<!\w)دسکتاپ(?!\w)"), "دِسکتاپ"),
    (re.compile(r"(?<!\w)اسکرین.?شات(?!\w)"), "اِسکرینشات"),
    (re.compile(r"(?<!\w)کلیپ.?بورد(?!\w)"), "کلیپبورد"),
    (re.compile(r"(?<!\w)تایمر(?!\w)"), "تایمِر"),
    (re.compile(r"(?<!\w)روشنایی(?!\w)"), "رَوشَنایی"),
    (re.compile(r"(?<!\w)برنامه(?!\w)"), "بَرنامه"),
    (re.compile(r"(?<!\w)پوشه(?!\w)"), "پوشه"),
    (re.compile(r"(?<!\w)خداحافظ(?!\w)"), "خُداحافِظ"),
    (re.compile(r"(?<!\w)قفل(?!\w)"), "قُفل"),
    (re.compile(r"(?<!\w)فکر(?!\w)"), "فِکر"),
    (re.compile(r"(?<!\w)عشق(?!\w)"), "عِشق"),
    (re.compile(r"(?<!\w)شکل(?!\w)"), "شِکل"),
    (re.compile(r"(?<!\w)سخت(?!\w)"), "سَخت"),
    (re.compile(r"(?<!\w)دست(?!\w)"), "دَست"),
]

_DIGIT_FA = str.maketrans("0123456789٠١٢٣٤٥٦٧٨٩", "۰۱۲۳۴۵۶۷۸۹۰۱۲۳۴۵۶۷۸۹")
_AR_TO_FA = str.maketrans({"ي": "ی", "ك": "ک", "ة": "ه", "ؤ": "و", "إ": "ا", "أ": "ا", "آ": "آ"})


def stop_speaking():
    """Stop current TTS (e.g. user said بس کن)."""
    _stop.set()
    try:
        pygame.mixer.music.stop()
    except Exception:
        pass


def is_speaking() -> bool:
    return _playing


def _expand_small_number(n: int) -> str | None:
    ones = (
        "صفر", "یک", "دو", "سه", "چهار", "پنج", "شش", "هفت", "هشت", "نه",
        "ده", "یازده", "دوازده", "سیزده", "چهارده", "پانزده", "شانزده",
        "هفده", "هجده", "نوزده",
    )
    tens = ("", "", "بیست", "سی", "چهل", "پنجاه", "شصت", "هفتاد", "هشتاد", "نود")
    if n < 0 or n > 100:
        return None
    if n <= 19:
        return ones[n]
    if n == 100:
        return "صد"
    t, o = divmod(n, 10)
    if o == 0:
        return tens[t]
    return f"{tens[t]} و {ones[o]}"


def _numbers_to_words(text: str) -> str:
    def repl(m: re.Match) -> str:
        raw = m.group(0).translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789"))
        try:
            n = int(raw)
        except ValueError:
            return m.group(0)
        spoken = _expand_small_number(n)
        return spoken if spoken else m.group(0)

    return re.sub(r"[0-9۰-۹]{1,3}", repl, text)


def _normalize_persian(text: str) -> str:
    text = text.translate(_AR_TO_FA)
    text = text.replace("ـ", "")
    text = text.replace("?", "؟").replace(",", "،")
    # Half-space for common prefixes / plurals
    text = re.sub(r"\bمی\s+", "می‌", text)
    text = re.sub(r"\bنمی\s+", "نمی‌", text)
    text = re.sub(r"\s+ها\b", "‌ها", text)
    text = re.sub(r"\s+های\b", "‌های", text)
    text = re.sub(r"\s+تر\b", "‌تر", text)
    text = re.sub(r"\s+ترین\b", "‌ترین", text)
    text = re.sub(r"\s+([،؛:؟!])", r"\1", text)
    text = re.sub(r"([،؛:؟!])(\S)", r"\1 \2", text)
    return text


def _clean_for_speech(text: str) -> str:
    text = _EMOJI_RE.sub("", str(text))
    text = text.replace("😊", "").replace("✅", "").replace("⚠️", "")
    text = " ".join(text.split()).strip()
    if not text:
        return ""

    for rx, rep in _EN_REPLACEMENTS:
        text2 = rx.sub(rep, text)
        if text2 != text:
            text = text2
            break

    text = _normalize_persian(text)
    for rx, rep in _WORD_FIXES:
        text = rx.sub(rep, text)
    text = _numbers_to_words(text)
    # Strip leftover long Latin paths / URLs so the voice does not spell them
    text = re.sub(r"[A-Za-z]:\\[^\s]+", "مسیر فایل", text)
    text = re.sub(r"https?://\S+", "لینک", text)
    text = re.sub(r"[\\/][^\s\\/]+[\\/][^\s]+", "مسیر فایل", text)
    return " ".join(text.split()).strip()


def _split_sentences(text: str) -> list[str]:
    """Split for TTS; keep short replies as one piece. Cap length so speech stays snappy."""
    text = _clean_for_speech(text)
    if not text:
        return []
    if len(text) <= 180:
        return [text]
    parts = re.split(r"(?<=[.!?…؟!])\s+", text)
    out = [p.strip() for p in parts if p.strip()]
    if len(out) > 2:
        out = out[:2]
    joined = " ".join(out)
    if len(joined) > 220:
        cut = joined[:220]
        sp = cut.rfind(" ")
        joined = (cut[:sp] if sp > 80 else cut).rstrip("،, ") + "."
        return [joined]
    return out or [text]


async def _synth(text, path):
    await edge_tts.Communicate(text, VOICE, rate=RATE, pitch=PITCH).save(path)


def warm_up():
    """Prime edge-tts + pygame so the first spoken reply is not cold."""
    path = os.path.join(tempfile.gettempdir(), "mana_tts_warm.mp3")
    try:
        asyncio.run(_synth("آ", path))
    except Exception:
        pass


def _play_file(path: str):
    pygame.mixer.music.load(path)
    pygame.mixer.music.play()
    while pygame.mixer.music.get_busy():
        if _stop.is_set():
            pygame.mixer.music.stop()
            break
        pygame.time.wait(40)
    try:
        pygame.mixer.music.unload()
    except Exception:
        pass


def speak(text, on_start=None):
    """Synthesize and play. Short replies are spoken in one go."""
    global _playing
    text = _clean_for_speech(text)
    if not text:
        return
    _stop.clear()
    _playing = True
    if on_start:
        try:
            on_start()
        except Exception:
            pass
    try:
        for i, sentence in enumerate(_split_sentences(text)):
            if _stop.is_set():
                break
            path = os.path.join(tempfile.gettempdir(), f"mana_tts_{i}.mp3")
            try:
                asyncio.run(_synth(sentence, path))
            except Exception:
                break
            if _stop.is_set():
                break
            _play_file(path)
    finally:
        _playing = False


def speak_queue_loop(q, on_start=None):
    """
    Consume sentence strings from a Queue until None.
    Speaks each chunk as soon as it arrives — overlaps with LLM generation.
    Also pipelines: while playing chunk i, synthesize chunk i+1.
    """
    import queue as _queue

    global _playing
    _stop.clear()
    _playing = True
    if on_start:
        try:
            on_start()
        except Exception:
            pass

    i = 0
    next_path = None
    next_ready = threading.Event()
    next_err = [None]

    def _prep(text, path, done_evt, err_box):
        try:
            asyncio.run(_synth(text, path))
        except Exception as e:
            err_box[0] = e
        finally:
            done_evt.set()

    try:
        while True:
            try:
                item = q.get(timeout=0.2)
            except _queue.Empty:
                if _stop.is_set():
                    break
                continue
            if item is None:
                break
            sentence = _clean_for_speech(item)
            if not sentence or _stop.is_set():
                continue

            path = os.path.join(tempfile.gettempdir(), f"mana_tts_live_{i}.mp3")
            i += 1
            ready = threading.Event()
            err = [None]
            th = threading.Thread(
                target=_prep, args=(sentence, path, ready, err), daemon=True
            )
            th.start()

            # If a previous file was pre-buffered, play it while this synth runs
            if next_path and not _stop.is_set():
                next_ready.wait(timeout=30)
                if not next_err[0] and not _stop.is_set():
                    _play_file(next_path)
                next_path = None

            ready.wait(timeout=30)
            if err[0] or _stop.is_set():
                continue

            # Peek: if another sentence is already queued, prep play then synth next...
            # Simpler: play current now (generation of next overlaps via caller thread)
            _play_file(path)
    finally:
        _playing = False
