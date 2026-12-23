import ctypes
import datetime
import os
import re
import subprocess
import urllib.parse
import webbrowser

try:
    from PIL import ImageGrab
except Exception:
    ImageGrab = None

try:
    from pycaw.utils import AudioUtilities
except Exception:
    AudioUtilities = None

try:
    import screen_brightness_control as sbc
except Exception:
    sbc = None

from files import (
    create_file,
    extract_filename_from_persian,
    find_file,
    open_folder,
    open_path,
)
from installed_apps import find_app, launch
from memory import MEM

VK_VOLUME_MUTE = 0xAD
KEYEVENTF_KEYUP = 0x0002

if hasattr(ctypes, "windll"):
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
    if not hasattr(ctypes, "windll"):
        return
    for _ in range(times):
        ctypes.windll.user32.keybd_event(vk, 0, 0, 0)
        ctypes.windll.user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)


def take_screenshot():
    if ImageGrab is None:
        raise RuntimeError("ImageGrab is not available on this platform.")
    os.makedirs(SCREENSHOT_DIR, exist_ok=True)
    name = datetime.datetime.now().strftime("screenshot_%Y%m%d_%H%M%S.png")
    path = os.path.join(SCREENSHOT_DIR, name)
    ImageGrab.grab(all_screens=True).save(path)
    return path


def normalize(text):
    from asr_fix import fix_asr

    text = fix_asr(text)
    # Normalize Arabic letter forms to Persian
    text = text.replace("ي", "ی").replace("ك", "ک")
    text = text.replace("\u200c", " ")
    text = re.sub(r"[^\w\s]", " ", text)
    return " ".join(text.split())


def open_target(target):
    if str(target).strip().lower().startswith(("http://", "https://")):
        webbrowser.open(target)
    else:
        os.startfile(target)


def close_app(processes):
    closed = False
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    for p in processes:
        r = subprocess.run(["taskkill", "/IM", p], capture_output=True,
                           creationflags=flags)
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
    if sbc is None:
        raise RuntimeError("screen_brightness_control is not available on this platform.")
    levels = sbc.get_brightness()
    return levels[0] if levels else 50


def set_brightness(percent):
    if sbc is None:
        raise RuntimeError("screen_brightness_control is not available on this platform.")
    sbc.set_brightness(max(0, min(100, int(percent))))


def get_volume():
    if AudioUtilities is None:
        raise RuntimeError("pycaw is not available on this platform.")
    return AudioUtilities.GetSpeakers().volume_percent


def set_volume(percent):
    if AudioUtilities is None:
        raise RuntimeError("pycaw is not available on this platform.")
    AudioUtilities.GetSpeakers().volume_percent = max(0, min(100, float(percent)))


def _detect_folder(t: str) -> str:
    for alias, key in (
        ("دسکتاپ", "desktop"),
        ("دکستاپ", "desktop"),
        ("دکستاب", "desktop"),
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
        return "باشه، ساکت شدم."

    # Clock / date / battery (fast path — no LLM)
    if any(w in t for w in ("ساعت چنده", "ساعت چند", "چند ساعت", "ساعت رو بگو")) or (
        "ساعت" in t and any(w in t for w in ("بگو", "چند", "چیه"))
    ):
        from system_ops import speakable_time
        return speakable_time()
    if any(w in t for w in ("تاریخ", "امروز چندمه", "چه روزیه", "چه روزی")):
        from system_ops import speakable_date
        return speakable_date()
    if "باتری" in t or ("شارژ" in t and "چند" in t):
        from system_ops import speakable_battery
        return speakable_battery()

    if any(w in t for w in (
        "قفل کن", "قفلش کن", "لاک کن", "صفحه رو قفل", "صفحه قفل",
        "قفل صفحه", "سیستم رو قفل", "ویندوز رو قفل",
    )) or (("قفل" in t) and any(w in t for w in ("صفحه", "سیستم", "ویندوز", "کن"))):
        from system_ops import lock_workstation
        return lock_workstation()

    if "تنظیمات" in t and any(w in words for w in OPEN_WORDS + ["بیار", "برو"]):
        from system_ops import open_settings
        page = ""
        if "بلوتوث" in t:
            page = "bluetooth"
        elif "وای فای" in t or "وای‌فای" in t or "wifi" in t:
            page = "wifi"
        elif "صدا" in t:
            page = "sound"
        elif "نمایش" in t or "صفحه" in t:
            page = "display"
        return open_settings(page)

    # Timers (keyword fallback)
    if "تایمر" in t or "یادآور" in t or "آلارم" in t:
        from timers import cancel_timers, set_timer
        if any(w in t for w in ("لغو", "کنسل", "ببند", "کنسلش")):
            return cancel_timers()
        n = extract_number(t)
        seconds = 60
        if n is not None:
            if "ثانیه" in t:
                seconds = n
            elif "ساعت" in t:
                seconds = n * 3600
            elif "دقیقه" in t:
                seconds = n * 60
            else:
                seconds = n * 60 if n <= 60 else n
        return set_timer(seconds, message="زمان‌سنج تمام شد")

    if any(w in t for w in ("پخش", "pause", "موزیک", "آهنگ")) and any(
        w in t for w in ("قطع", "ادامه", "پخش", "بعدی", "قبلی", "توقف")
    ):
        from windows_ctx import media_next, media_play_pause, media_prev
        if "بعدی" in t:
            media_next()
            return "آهنگ بعدی."
        if "قبلی" in t:
            media_prev()
            return "آهنگ قبلی."
        media_play_pause()
        return "پخش یا توقف انجام شد."

    if "کلیپ بورد" in t or "کلیپبورد" in t or "کلیپ‌بورد" in t:
        from windows_ctx import get_clipboard_text
        clip = get_clipboard_text()
        if not clip.strip():
            return "کلیپ‌بورد خالی است."
        if "خلاصه" in t:
            from brain import _chat_about
            return _chat_about("این متن را خلاصه کن:\n" + clip[:6000])
        if "ترجمه" in t:
            from brain import _chat_about
            return _chat_about("ترجمه کن، فقط ترجمه را بده:\n" + clip[:6000])

    # --- Files: create / print / open ---
    print_intent = any(w in t for w in ["پرینت", "چاپ"])
    create_intent = any(
        w in t for w in ["بساز", "بسازید", "ایجاد", "درست کن", "بسازش", "بزار", "بذار", "بگذار"]
    ) and (
        "فایل" in t
        or "ورد" in t
        or "وورد" in t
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
        folder = _detect_folder(t)
        ftype = detect_file_type(t)
        path = create_file(name, folder=folder, open_after=True, file_type=ftype or t)
        MEM.set_focus("file", path)
        from pathlib import Path as _P
        return f"چشم، فایل {_P(path).name} ساخته شد."

    if print_intent:
        name = extract_filename_from_persian(t)
        if not name:
            return "بگو کدام فایل را پرینت کنم."
        found = find_file(name)
        if not found:
            from everything_search import (
                EverythingError,
                format_hits_fa,
                search as everything_search,
            )
            try:
                hits = everything_search(name, max_results=5)
            except EverythingError:
                return f"فایل {name} را پیدا نکردم."
            if not hits:
                return f"فایل {name} را پیدا نکردم."
            if len(hits) > 1:
                paths = [h.full_path for h in hits]
                MEM.set_focus("file", paths[0], hits=paths)
                return format_hits_fa(hits) + " کدوم را می‌خواهی؟ بگو اولی، دومی، …"
            from pathlib import Path as _P
            found = _P(hits[0].full_path)
        MEM.set_focus("file", str(found), hits=(MEM.focus.extra or {}).get("hits") or [])
        MEM.set_pending(
            "print_file_tool",
            {"name": str(found), "copies": 1, "index": 0},
            f"پرینت {found.name} به تعداد 1",
        )
        return f"مطمئنی؟ پرینت {found.name} به تعداد 1. بگو بله یا نه."

    if open_file_intent:
        name = extract_filename_from_persian(t)
        if name:
            found = find_file(name)
            if found:
                open_path(found)
                MEM.set_focus("file", str(found), hits=(MEM.focus.extra or {}).get("hits") or [])
                return f"چشم، {found.name} باز شد."
            return f"فایل {name} را پیدا نکردم."

    if any(w in t for w in ["پوشه", "فولدر"]) and any(w in words for w in OPEN_WORDS):
        folder = _detect_folder(t)
        path = open_folder(folder)
        MEM.set_focus("folder", path or folder)
        return "پوشه باز شد."

    if "صدا" in t:
        if any(w in t for w in ["بی صدا", "میوت", "قطع"]):
            press_key(VK_VOLUME_MUTE)
            MEM.set_focus("volume", "0")
            return "صدا قطع شد."

        n = extract_number(t)
        more = any(w in t for w in ["زیاد", "بلند", "بیشتر"])
        less = any(w in t for w in ["کم", "آهسته", "کمتر"])

        if more or less:
            step = n if n is not None else 10
            new = max(0, min(100, get_volume() + (step if more else -step)))
            set_volume(new)
            MEM.set_focus("volume", str(round(new)))
            return f"صدا روی {round(new)} درصد تنظیم شد."

        if n is not None:
            p = max(0, min(100, n))
            set_volume(p)
            MEM.set_focus("volume", str(p))
            return f"صدا روی {p} درصد تنظیم شد."

    if "روشنایی" in t or "نور" in t:
        n = extract_number(t)
        more = any(w in t for w in ["زیاد", "بیشتر", "بالا"])
        less = any(w in t for w in ["کم", "کمتر", "پایین"])

        try:
            if more or less:
                step = n if n is not None else 10
                new = max(0, min(100, get_brightness() + (step if more else -step)))
                set_brightness(new)
                MEM.set_focus("brightness", str(round(new)))
                return f"روشنایی روی {round(new)} درصد تنظیم شد."

            if n is not None:
                p = max(0, min(100, n))
                set_brightness(p)
                MEM.set_focus("brightness", str(p))
                return f"روشنایی روی {p} درصد تنظیم شد."
        except Exception:
            return "روشنایی این صفحه قابل تنظیم نیست."

    if "اسکرین" in t or "عکس از صفحه" in t:
        take_screenshot()
        return "اسکرین‌شات گرفته شد."

    if "سایت" in words:
        query = extract_query(t)
        if query:
            google(query, lucky=True)
            MEM.set_focus("website", query)
            return f"سایت {query} باز می‌شود."

    if "جستجو" in words or "سرچ" in words:
        query = extract_query(t)
        if query:
            google(query, lucky=False)
            return f"در گوگل برای {query} جستجو می‌کنم."

    if any(w in words for w in CLOSE_WORDS):
        for names, procs in CLOSE_APPS:
            if any(n in t for n in names):
                label = _english_label(names)
                MEM.set_pending("close_app_tool", {"name": label}, f"بستن {label}")
                return f"مطمئنی؟ بستن {label}. بگو بله یا نه."

    if any(w in words for w in OPEN_WORDS):
        found = find_app(t)
        if found:
            spoken, app_id = found
            launch(app_id)
            MEM.set_focus("app", spoken)
            return f"چشم، {spoken} باز شد."
        for names, url in OPEN_SHORTCUTS:
            if any(n in t for n in names):
                label = _english_label(names)
                open_target(url)
                MEM.set_focus("website", label)
                return f"چشم، {label} باز شد."

    return None
