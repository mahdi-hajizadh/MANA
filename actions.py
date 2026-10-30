import ctypes
import datetime
import os
import re
import subprocess
import urllib.parse
import webbrowser

from PIL import ImageGrab
from pycaw.utils import AudioUtilities
import screen_brightness_control as sbc

from files import (
    create_file,
    extract_filename_from_persian,
    find_file,
    open_folder,
    open_path,
    print_file,
)
from installed_apps import find_app, launch

VK_VOLUME_MUTE = 0xAD
KEYEVENTF_KEYUP = 0x0002

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

SCREENSHOT_DIR = os.path.join(os.path.expanduser("~"), "Pictures", "Mana")

# Close targets: (spoken Persian/English names, process names)
CLOSE_APPS = [
    (["کروم", "گوگل کروم", "chrome", "google chrome"], ["chrome.exe"]),
    (["فایرفاکس", "firefox"], ["firefox.exe"]),
    (["ادج", "edge", "microsoft edge"], ["msedge.exe"]),
    (["نوت پد", "نوتپد", "notepad"], ["notepad.exe"]),
    (["ماشین حساب", "calculator", "calc"],
     ["CalculatorApp.exe", "Calculator.exe", "calc.exe"]),
    (["تلگرام", "telegram"], ["Telegram.exe"]),
]

# Shortcuts that may not appear in Start Apps (e.g. URLs)
OPEN_SHORTCUTS = [
    (["یوتیوب", "youtube"], "https://www.youtube.com"),
]

# Persian speech vocabulary (user commands stay Persian)
CLOSE_WORDS = ["ببند", "ببندش", "ببندید"]
OPEN_WORDS = ["باز", "باس", "اجرا"]

FILLER_WORDS = {
    "سایت", "وب", "رو", "را", "باز", "کن", "برو", "تو", "توی", "به", "بیار",
    "بالا", "یه", "یک", "لطفا", "گوگل", "بزن", "جستجو", "سرچ", "کنید",
}

PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")

NUMBER_WORDS = {
    "صفر": 0, "یک": 1, "دو": 2, "سه": 3, "چهار": 4, "پنج": 5,
    "شش": 6, "هفت": 7, "هشت": 8, "نه": 9, "ده": 10,
    "یازده": 11, "دوازده": 12, "سیزده": 13, "چهارده": 14, "پانزده": 15,
    "شانزده": 16, "هفده": 17, "هجده": 18, "نوزده": 19,
    "بیست": 20, "سی": 30, "چهل": 40, "پنجاه": 50,
    "شصت": 60, "هفتاد": 70, "هشتاد": 80, "نود": 90, "صد": 100,
}


def press_key(vk, times=1):
    for _ in range(times):
        ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
        ctypes.windll.user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)


def take_screenshot():
    os.makedirs(SCREENSHOT_DIR, exist_ok=True)
    name = datetime.datetime.now().strftime("screenshot_%Y%m%d_%H%M%S.png")
    path = os.path.join(SCREENSHOT_DIR, name)
    ImageGrab.grab(all_screens=True).save(path)
    return path


def normalize(text):
    # Normalize Arabic letter forms to Persian
    text = text.replace("ي", "ی").replace("ك", "ک")
    text = text.replace("\u200c", " ")
    text = re.sub(r"[^\w\s]", " ", text)
    return " ".join(text.split())


def open_target(target):
    subprocess.Popen(["cmd", "/c", "start", "", target],
                     creationflags=subprocess.CREATE_NO_WINDOW)


def close_app(processes):
    closed = False
    for p in processes:
        r = subprocess.run(["taskkill", "/IM", p], capture_output=True,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        closed = closed or r.returncode == 0
    return closed


def resolve_close_processes(name):
    """Map app name (Persian or English) to exe list, or None."""
    target = normalize(name).lower()
    for names, procs in CLOSE_APPS:
        if any(n.lower() in target or target in n.lower() for n in names):
            return procs
    return None


def _english_label(names):
    return next((n for n in names if n.isascii()), names[0])


def extract_query(t):
    return " ".join(w for w in t.split() if w not in FILLER_WORDS)


def google(query, lucky):
    url = "https://www.google.com/search?q=" + urllib.parse.quote(query)
    if lucky:
        url += "&btnI=1"
    webbrowser.open(url)


def extract_number(t):
    t = t.translate(PERSIAN_DIGITS)
    m = re.search(r"\d+", t)
    if m:
        return int(m.group())
    total, found = 0, False
    for w in t.split():
        if w in NUMBER_WORDS:
            total += NUMBER_WORDS[w]
            found = True
    return total if found else None


def get_brightness():
    levels = sbc.get_brightness()
    return levels[0] if levels else 50


def set_brightness(percent):
    sbc.set_brightness(max(0, min(100, int(percent))))


def get_volume():
    return AudioUtilities.GetSpeakers().volume_percent


def set_volume(percent):
    AudioUtilities.GetSpeakers().volume_percent = max(0, min(100, float(percent)))


def _detect_folder(t: str) -> str:
    for alias, key in (
        ("دسکتاپ", "desktop"),
        ("دکستاپ", "desktop"),
        ("میز کار", "desktop"),
        ("اسناد", "documents"),
        ("داکیومنت", "documents"),
        ("دانلود", "downloads"),
    ):
        if alias in t:
            return key
    return "desktop"


def handle(text):
    t = normalize(text)
    words = t.split()

    if any(w in t for w in ("بس کن", "ساکت شو", "قطع کن")):
        try:
            from audio.tts import stop_speaking
            stop_speaking()
        except Exception:
            pass
        return "OK, stopped."

    # Timers (keyword fallback)
    if "تایمر" in t or "یادآور" in t or "آلارم" in t:
        from timers import cancel_timers, set_timer
        if any(w in t for w in ("لغو", "کنسل", "ببند", "کنسلش")):
            return cancel_timers()
        n = extract_number(t)
        seconds = 60
        if n is not None:
            seconds = n * 60 if ("دقیقه" in t or n <= 180) and "ثانیه" not in t else n
            if "ثانیه" in t:
                seconds = n
            elif "دقیقه" in t:
                seconds = n * 60
        return set_timer(seconds, message="زمان‌سنج تمام شد")

    if any(w in t for w in ("پخش", "pause", "موزیک", "آهنگ")) and any(
        w in t for w in ("قطع", "ادامه", "پخش", "بعدی", "قبلی", "توقف")
    ):
        from windows_ctx import media_next, media_play_pause, media_prev
        if "بعدی" in t:
            media_next()
            return "OK, next track"
        if "قبلی" in t:
            media_prev()
            return "OK, previous track"
        media_play_pause()
        return "OK, play/pause"

    if "کلیپ بورد" in t or "کلیپبورد" in t or "کلیپ‌بورد" in t:
        from windows_ctx import get_clipboard_text
        clip = get_clipboard_text()
        if not clip.strip():
            return "Clipboard is empty"
        if "خلاصه" in t:
            from brain import _chat_about
            return _chat_about("این متن را خلاصه کن:\n" + clip[:6000])
        if "ترجمه" in t:
            from brain import _chat_about
            return _chat_about("ترجمه کن، فقط ترجمه را بده:\n" + clip[:6000])

    # --- Files: create / print / open ---
    print_intent = any(w in t for w in ["پرینت", "چاپ"])
    create_intent = any(w in t for w in ["بساز", "بسازید", "ایجاد", "درست کن", "بسازش"]) and (
        "فایل" in t
        or "ورد" in t
        or "اکسل" in t
        or "پی دی اف" in t
        or "پاورپوینت" in t
        or "سند" in t
    )
    open_file_intent = (
        "فایل" in t
        and any(w in words for w in OPEN_WORDS)
        and not create_intent
        and not print_intent
    )

    if create_intent:
        from files import detect_file_type
        name = extract_filename_from_persian(t) or ""
        # Don't treat type words as the file name
        if name.lower() in {"ورد", "word", "اکسل", "فایل", "سند", "پی", "دی", "اف"}:
            name = ""
        folder = _detect_folder(t)
        ftype = detect_file_type(t)
        path = create_file(name, folder=folder, open_after=True, file_type=ftype or t)
        return f"چشم، ساختم: {path}"

    if print_intent:
        name = extract_filename_from_persian(t)
        if not name:
            return "Tell me which file to print"
        found = find_file(name)
        if not found:
            return f"I could not find file {name}"
        print_file(found)
        return f"OK, sent {found.name} to the printer"

    if open_file_intent:
        name = extract_filename_from_persian(t)
        if name:
            found = find_file(name)
            if found:
                open_path(found)
                return f"OK, opened {found.name}"
            return f"I could not find file {name}"

    if any(w in t for w in ["پوشه", "فولدر"]) and any(w in words for w in OPEN_WORDS):
        folder = _detect_folder(t)
        path = open_folder(folder)
        return f"OK, opened folder {path}"

    if "صدا" in t:
        if any(w in t for w in ["بی صدا", "میوت", "قطع"]):
            press_key(VK_VOLUME_MUTE)
            return "OK, muted"

        n = extract_number(t)
        more = any(w in t for w in ["زیاد", "بلند", "بیشتر"])
        less = any(w in t for w in ["کم", "آهسته", "کمتر"])

        if more or less:
            step = n if n is not None else 10
            new = max(0, min(100, get_volume() + (step if more else -step)))
            set_volume(new)
            return f"OK, volume set to {round(new)}"

        if n is not None:
            p = max(0, min(100, n))
            set_volume(p)
            return f"OK, volume set to {p}"

    if "روشنایی" in t or "نور" in t:
        n = extract_number(t)
        more = any(w in t for w in ["زیاد", "بیشتر", "بالا"])
        less = any(w in t for w in ["کم", "کمتر", "پایین"])

        try:
            if more or less:
                step = n if n is not None else 10
                new = max(0, min(100, get_brightness() + (step if more else -step)))
                set_brightness(new)
                return f"OK, brightness set to {round(new)}"

            if n is not None:
                p = max(0, min(100, n))
                set_brightness(p)
                return f"OK, brightness set to {p}"
        except Exception:
            return "Brightness is not adjustable on this display"

    if "اسکرین" in t or "عکس از صفحه" in t:
        take_screenshot()
        return "OK, screenshot taken"

    if "سایت" in words:
        query = extract_query(t)
        if query:
            google(query, lucky=True)
            return f"OK, opening site {query}"

    if "جستجو" in words or "سرچ" in words:
        query = extract_query(t)
        if query:
            google(query, lucky=False)
            return f"OK, searching Google for {query}"

    if any(w in words for w in CLOSE_WORDS):
        for names, procs in CLOSE_APPS:
            if any(n in t for n in names):
                label = _english_label(names)
                if close_app(procs):
                    return f"OK, closed {label}"
                return f"{label} is not running"

    if any(w in words for w in OPEN_WORDS):
        found = find_app(t)
        if found:
            spoken, app_id = found
            launch(app_id)
            return f"OK, opened {spoken}"
        for names, url in OPEN_SHORTCUTS:
            if any(n in t for n in names):
                open_target(url)
                return f"OK, opened {_english_label(names)}"

    return None
