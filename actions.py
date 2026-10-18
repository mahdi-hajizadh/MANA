import ctypes

VK_VOLUME_MUTE = 0xAD
VK_VOLUME_DOWN = 0xAE
VK_VOLUME_UP = 0xAF
KEYEVENTF_KEYUP = 0x0002


def press_key(vk, times=1):
    for _ in range(times):
        ctypes.windll.user32.keybd_event(vk, 0, 0, 0)               # دکمه را بزن
        ctypes.windll.user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)  # دکمه را ول کن
        
import datetime
import os
from PIL import ImageGrab
import re
import subprocess
from pycaw.utils import AudioUtilities
import screen_brightness_control as sbc
import urllib.parse
import webbrowser
from installed_apps import find_app, launch
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)   # بدون این، روی صفحه‌های بزرگ‌شده ممکن است عکس بریده شود
except Exception:
    pass

SCREENSHOT_DIR = os.path.join(os.path.expanduser("~"), "Pictures", "Jarvis")


def take_screenshot():
    os.makedirs(SCREENSHOT_DIR, exist_ok=True)
    name = datetime.datetime.now().strftime("screenshot_%Y%m%d_%H%M%S.png")
    path = os.path.join(SCREENSHOT_DIR, name)
    ImageGrab.grab(all_screens=True).save(path)
    return path

# هر برنامه: (اسم‌هایی که ممکن است بگویی، چیزی که ویندوز باید باز کند)
# (اسم‌هایی که می‌گویی, چیزی که باز می‌شود, اسم پردازش برای بستن)
APPS = [
    (["کروم", "گوگل کروم"], "chrome", ["chrome.exe"]),
    (["یوتیوب"], "https://www.youtube.com", None),
    (["نوت پد", "نوتپد"], "notepad", ["notepad.exe"]),
    (["ماشین حساب"], "calc", ["CalculatorApp.exe", "Calculator.exe", "calc.exe"]),
]

CLOSE_WORDS = ["ببند", "ببندش", "ببندید"]

# کلمه‌هایی که یعنی «باز کن» (باس را هم گذاشتم چون Whisper گاهی اشتباه می‌شنود)
OPEN_WORDS = ["باز", "باس", "اجرا"]


def normalize(text):
    text = text.replace("ي", "ی").replace("ك", "ک")   # حروف عربی را فارسی کن
    text = text.replace("\u200c", " ")                  # نیم‌فاصله ← فاصله
    text = re.sub(r"[^\w\s]", " ", text)                # علامت‌ها را حذف کن
    return " ".join(text.split())


def open_target(target):
    subprocess.Popen(["cmd", "/c", "start", "", target],
                     creationflags=subprocess.CREATE_NO_WINDOW)
    
def close_app(processes):
    closed = False
    for p in processes:
        r = subprocess.run(["taskkill", "/IM", p], capture_output=True,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        closed = closed or r.returncode == 0     # کد ۰ یعنی پیدا شد و درخواست بستن فرستاده شد
    return closed

# کلمه‌هایی که جزو اسم سایت نیستند و باید دور ریخته شوند
FILLER_WORDS = {
    "سایت", "وب", "رو", "را", "باز", "کن", "برو", "تو", "توی", "به", "بیار",
    "بالا", "یه", "یک", "لطفا", "گوگل", "بزن", "جستجو", "سرچ", "کنید",
}


def extract_query(t):
    return " ".join(w for w in t.split() if w not in FILLER_WORDS)


def google(query, lucky):
    url = "https://www.google.com/search?q=" + urllib.parse.quote(query)
    if lucky:
        url += "&btnI=1"          # «I'm Feeling Lucky»: مستقیم برو به اولین نتیجه
    webbrowser.open(url)

PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")

NUMBER_WORDS = {
    "صفر": 0, "یک": 1, "دو": 2, "سه": 3, "چهار": 4, "پنج": 5,
    "شش": 6, "هفت": 7, "هشت": 8, "نه": 9, "ده": 10,
    "یازده": 11, "دوازده": 12, "سیزده": 13, "چهارده": 14, "پانزده": 15,
    "شانزده": 16, "هفده": 17, "هجده": 18, "نوزده": 19,
    "بیست": 20, "سی": 30, "چهل": 40, "پنجاه": 50,
    "شصت": 60, "هفتاد": 70, "هشتاد": 80, "نود": 90, "صد": 100,
}


def extract_number(t):
    t = t.translate(PERSIAN_DIGITS)           # ۵۰ ← 50
    m = re.search(r"\d+", t)
    if m:
        return int(m.group())
    total, found = 0, False                   # «بیست و پنج» ← 20 + 5
    for w in t.split():
        if w in NUMBER_WORDS:
            total += NUMBER_WORDS[w]
            found = True
    return total if found else None


def get_brightness():
    return sbc.get_brightness()[0]            # فهرستی از نمایشگرهاست؛ اولی صفحه لپتاپ


def set_brightness(percent):
    sbc.set_brightness(max(0, min(100, percent)))


def get_volume():
    return AudioUtilities.GetSpeakers().volume_percent


def set_volume(percent):
    AudioUtilities.GetSpeakers().volume_percent = percent    # خودش بین ۰ تا ۱۰۰ نگه می‌دارد

def handle(text):
    t = normalize(text)

    if "صدا" in t:
        if any(w in t for w in ["بی صدا", "میوت", "قطع"]):
            press_key(VK_VOLUME_MUTE)
            return "چشم، صدا قطع شد"

        n = extract_number(t)
        more = any(w in t for w in ["زیاد", "بلند", "بیشتر"])
        less = any(w in t for w in ["کم", "آهسته", "کمتر"])

        if more or less:                      # «۱۰ تا زیاد کن» یا فقط «زیاد کن»
            step = n if n is not None else 10
            new = get_volume() + (step if more else -step)
            set_volume(new)
            return f"چشم، صدا روی {round(max(0, min(100, new)))} شد"

        if n is not None:                     # «بذار روی ۵۰»
            set_volume(n)
            return f"چشم، صدا روی {min(n, 100)} شد"
        
    if "روشنایی" in t or "نور" in t:
        n = extract_number(t)
        more = any(w in t for w in ["زیاد", "بیشتر", "بالا"])
        less = any(w in t for w in ["کم", "کمتر", "پایین"])

        if more or less:
            step = n if n is not None else 10
            new = get_brightness() + (step if more else -step)
            set_brightness(new)
            return f"چشم، روشنایی روی {round(max(0, min(100, new)))} شد"

        if n is not None:
            set_brightness(n)
            return f"چشم، روشنایی روی {min(n, 100)} شد"
    if "اسکرین" in t or "عکس از صفحه" in t:
        take_screenshot()
        return "چشم، اسکرین‌شات گرفته شد"
    
    words = t.split()
    if "سایت" in words:
        query = extract_query(t)
        if query:
            google(query, lucky=True)
            return f"چشم، سایت {query} را باز می‌کنم"

    if "جستجو" in words or "سرچ" in words:
        query = extract_query(t)
        if query:
            google(query, lucky=False)
            return f"چشم، {query} را در گوگل جستجو می‌کنم"
    
    if any(w in t.split() for w in CLOSE_WORDS):
        for names, target, procs in APPS:
            if procs and any(n in t for n in names):
                if close_app(procs):
                    return f"چشم، {names[0]} بسته شد"
                return f"{names[0]} باز نیست"

    if any(w in words for w in OPEN_WORDS):
        found = find_app(t)
        if found:
            spoken, app_id = found
            launch(app_id)
            return f"چشم، {spoken} باز شد"

    if any(w in t.split() for w in OPEN_WORDS):
        for names, target, procs in APPS:
            if any(n in t for n in names):
                open_target(target)
                return f"چشم، {names[0]} باز شد"
    return None