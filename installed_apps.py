import json
import subprocess
import time
import os
import difflib
def load_installed_apps():
    """فهرست برنامه‌های منوی Start: {اسم: شناسه}"""
    cmd = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json"
    r = subprocess.run(["powershell", "-NoProfile", "-Command", cmd],
                       capture_output=True, text=True, encoding="utf-8",
                       creationflags=subprocess.CREATE_NO_WINDOW)
    data = json.loads(r.stdout)
    if isinstance(data, dict):          # اگر فقط یک برنامه بود
        data = [data]
    return {item["Name"]: item["AppID"] for item in data}


def launch(app_id):
    subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app_id}"])

BLOCKED = ["uninstall ", "install additional", "help", "manual", "documentation",
           "website", "homepage", "release notes", "license", "faq",
           "on the web", "guide", "what is new", "reset preferences"]

ALIASES_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app_aliases.json")


def _norm(text):
    text = text.replace("ي", "ی").replace("ك", "ک").replace("\u200c", " ")
    return " ".join(text.split())


def _load():
    apps = {n: i for n, i in load_installed_apps().items()
            if not any(b in n.lower() for b in BLOCKED)}       # برنامه‌های خطرناک یا بی‌ربط را حذف کن
    with open(ALIASES_PATH, encoding="utf-8") as f:
        raw = json.load(f)
    aliases = {}
    for alias, target in raw.items():
        if target in apps:
            aliases[_norm(alias).lower()] = target
        else:
            print(f"[apps] هشدار: «{target}» در برنامه‌های نصب‌شده نیست (alias: {alias})")
    return apps, aliases


APPS, ALIASES = _load()

# کلمه‌هایی که جزو اسم برنامه نیستند
FILLER = {"رو", "را", "باز", "کن", "کنید", "برو", "تو", "توی", "به", "بیار",
          "بالا", "یه", "یک", "لطفا", "برنامه", "اجرا", "بزن"}

def find_app(t):
    """t: متن نرمال‌شده. خروجی: (اسم برای گفتن, شناسه) یا None"""
    padded = f" {t} ".lower()

    # ۱) تطبیق دقیق
    for alias in sorted(ALIASES, key=len, reverse=True):       # اسم‌های بلندتر اول
        if f" {alias} " in padded:
            return alias, APPS[ALIASES[alias]]
    for name in sorted(APPS, key=len, reverse=True):
        if f" {name.lower()} " in padded:
            return name, APPS[name]

    # ۲) تطبیق تقریبی: برای املای ناقص یا چسبیده Whisper
    query = " ".join(w for w in t.lower().split() if w not in FILLER)
    if query:
        close = difflib.get_close_matches(query, list(ALIASES), n=1, cutoff=0.75)
        if close:
            return close[0], APPS[ALIASES[close[0]]]
    return None
if __name__ == "__main__":
    t = time.perf_counter()
    apps = load_installed_apps()
    print(f"{len(apps)} برنامه پیدا شد ({time.perf_counter() - t:.1f} ثانیه)\n")
    for name in sorted(apps, key=str.lower):
        print(name)