import asyncio
import os
import queue
import re
import tempfile
import threading

import edge_tts
import pygame

from config import get

VOICE = get("tts_voice", "fa-IR-DilaraNeural")
RATE = get("tts_rate", "-5%")
PITCH = get("tts_pitch", "+0Hz")

# Merge tiny streamed fragments — one edge-tts round-trip is ~2–8s
_BATCH_CHARS = 150
_BATCH_WAIT_S = 0.15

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

_WORD_FIXES = [
    (re.compile(r"\bMana\b", re.I), "مانا"),
    (re.compile(r"\bOK\b", re.I), "باشه"),
    (re.compile(r"\bChrome\b", re.I), "کِروم"),
    (re.compile(r"\bGoogle\b", re.I), "گوگِل"),
    (re.compile(r"\bTelegram\b", re.I), "تِلِگرام"),
    (re.compile(r"\bWord\b", re.I), "وُرد"),
    (re.compile(r"\bExcel\b", re.I), "اِکسِل"),
    (re.compile(r"(?<!\w)کروم(?!\w)"), "کِروم"),
    (re.compile(r"(?<!\w)پرینت(?!\w)"), "پِرینت"),
    (re.compile(r"(?<!\w)خداحافظ(?!\w)"), "خُداحافِظ"),
]

_AR_TO_FA = str.maketrans({"ي": "ی", "ك": "ک", "ة": "ه", "ؤ": "و", "إ": "ا", "أ": "ا"})


def stop_speaking():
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
    text = text.replace("ـ", "").replace("?", "؟").replace(",", "،")
    text = re.sub(r"\bمی\s+", "می‌", text)
    text = re.sub(r"\bنمی\s+", "نمی‌", text)
    text = re.sub(r"\s+ها\b", "‌ها", text)
    text = re.sub(r"\s+([،؛:؟!])", r"\1", text)
    text = re.sub(r"([،؛:؟!])(\S)", r"\1 \2", text)
    return text


def _clean_for_speech(text: str) -> str:
    text = _EMOJI_RE.sub("", str(text))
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
    text = re.sub(r"[A-Za-z]:\\[^\s]+", "مسیر فایل", text)
    text = re.sub(r"https?://\S+", "لینک", text)
    return " ".join(text.split()).strip()


def _split_sentences(text: str) -> list[str]:
    text = _clean_for_speech(text)
    if not text:
        return []
    if len(text) <= 280:
        return [text]
    parts = [p.strip() for p in re.split(r"(?<=[.!?…؟!])\s+", text) if p.strip()]
    merged, buf = [], ""
    for p in parts:
        if not buf:
            buf = p
        elif len(buf) + 1 + len(p) <= 220:
            buf = f"{buf} {p}"
        else:
            merged.append(buf)
            buf = p
    if buf:
        merged.append(buf)
    return merged[:3] or [text]


async def _synth(text, path):
    await edge_tts.Communicate(text, VOICE, rate=RATE, pitch=PITCH).save(path)


def _synth_sync(text: str, path: str):
    asyncio.run(_synth(text, path))


def warm_up():
    path = os.path.join(tempfile.gettempdir(), "mana_tts_warm.mp3")
    try:
        _synth_sync("آ", path)
    except Exception:
        pass


def _play_file(path: str):
    pygame.mixer.music.load(path)
    pygame.mixer.music.play()
    while pygame.mixer.music.get_busy():
        if _stop.is_set():
            pygame.mixer.music.stop()
            break
        pygame.time.wait(25)
    try:
        pygame.mixer.music.unload()
    except Exception:
        pass


def speak(text, on_start=None):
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
        chunks = _split_sentences(text)
        next_th = None
        for i, sentence in enumerate(chunks):
            if _stop.is_set():
                break
            path = os.path.join(tempfile.gettempdir(), f"mana_tts_{i}.mp3")
            if next_th is None:
                try:
                    _synth_sync(sentence, path)
                except Exception:
                    break
            else:
                next_th.join(timeout=60)
                next_th = None
            if i + 1 < len(chunks) and not _stop.is_set():
                npath = os.path.join(tempfile.gettempdir(), f"mana_tts_{i + 1}.mp3")
                next_th = threading.Thread(
                    target=_synth_sync, args=(chunks[i + 1], npath), daemon=True
                )
                next_th.start()
            _play_file(path)
        if next_th:
            next_th.join(timeout=5)
    finally:
        _playing = False


def _iter_batches(text_q: queue.Queue):
    """Merge streamed fragments into fewer, larger TTS batches."""
    buf, n = [], 0
    done = False

    def flush():
        nonlocal buf, n
        if not buf:
            return None
        text = " ".join(buf).strip()
        buf, n = [], 0
        return text or None

    while not done and not _stop.is_set():
        try:
            item = text_q.get(timeout=_BATCH_WAIT_S)
        except queue.Empty:
            batch = flush()
            if batch:
                yield batch
            continue
        if item is None:
            done = True
            batch = flush()
            if batch:
                yield batch
            return
        sentence = _clean_for_speech(item)
        if not sentence:
            continue
        buf.append(sentence)
        n += len(sentence)
        ends = sentence.rstrip().endswith((".", "!", "؟", "…"))
        if n >= _BATCH_CHARS or (ends and n >= 60):
            batch = flush()
            if batch:
                yield batch


def speak_queue_loop(q, on_start=None):
    """
    Play with near-zero gaps: coalesce text, and always synthesize the *next*
    batch while the current audio is playing.
    """
    global _playing
    _stop.clear()
    _playing = True
    if on_start:
        try:
            on_start()
        except Exception:
            pass

    audio_q: queue.Queue = queue.Queue(maxsize=3)
    idx = {"i": 0}

    def synthesizer():
        try:
            for batch in _iter_batches(q):
                if _stop.is_set():
                    break
                path = os.path.join(
                    tempfile.gettempdir(), f"mana_tts_live_{idx['i']}.mp3"
                )
                idx["i"] += 1
                try:
                    _synth_sync(batch, path)
                    audio_q.put(path)
                except Exception:
                    continue
        finally:
            audio_q.put(None)

    th = threading.Thread(target=synthesizer, daemon=True)
    th.start()
    try:
        while not _stop.is_set():
            path = audio_q.get()
            if path is None:
                break
            _play_file(path)
    finally:
        _playing = False
        th.join(timeout=2)
