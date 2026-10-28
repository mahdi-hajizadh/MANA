import difflib
import json
import os
import subprocess
import time

ALIASES_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "app_aliases.json")

BLOCKED = [
    "uninstall ", "install additional", "help", "manual", "documentation",
    "website", "homepage", "release notes", "license", "faq",
    "on the web", "guide", "what is new", "reset preferences",
]

FILLER = {
    "رو", "را", "باز", "کن", "کنید", "برو", "تو", "توی", "به", "بیار",
    "بالا", "یه", "یک", "لطفا", "برنامه", "اجرا", "بزن",
}


def load_installed_apps():
    """فهرست برنامه‌های منوی Start: {اسم: شناسه}"""
    cmd = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json"
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", cmd],
            capture_output=True, text=True, encoding="utf-8",
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=60,
        )
    except Exception as e:
        print(f"[apps] خطا در اجرای PowerShell: {e}")
        return {}

    raw = (r.stdout or "").strip()
    if not raw:
        print("[apps] هشدار: فهرستی از برنامه‌ها برنگشت")
        return {}

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        print(f"[apps] خطا در JSON برنامه‌ها: {e}")
        return {}

    if isinstance(data, dict):
        data = [data]
    return {item["Name"]: item["AppID"] for item in data if "Name" in item and "AppID" in item}


def launch(app_id):
    subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app_id}"])


def _norm(text):
    text = text.replace("ي", "ی").replace("ك", "ک").replace("\u200c", " ")
    return " ".join(text.split())


def _load():
    try:
        apps = {
            n: i for n, i in load_installed_apps().items()
            if not any(b in n.lower() for b in BLOCKED)
        }
    except Exception as e:
        print(f"[apps] خطا در بارگذاری برنامه‌ها: {e}")
        apps = {}

    aliases = {}
    try:
        with open(ALIASES_PATH, encoding="utf-8") as f:
            raw = json.load(f)
        for alias, target in raw.items():
            if target in apps:
                aliases[_norm(alias).lower()] = target
            else:
                print(f"[apps] هشدار: «{target}» در برنامه‌های نصب‌شده نیست (alias: {alias})")
    except Exception as e:
        print(f"[apps] خطا در خواندن aliasها: {e}")

    return apps, aliases


APPS, ALIASES = _load()


def find_app(t):
    """t: متن نرمال‌شده یا اسم انگلیسی مدل. خروجی: (اسم برای گفتن, شناسه) یا None"""
    padded = f" {_norm(t)} ".lower()

    for alias in sorted(ALIASES, key=len, reverse=True):
        if f" {alias} " in padded:
            return alias, APPS[ALIASES[alias]]

    for name in sorted(APPS, key=len, reverse=True):
        if f" {name.lower()} " in padded:
            return name, APPS[name]

    # تطبیق تقریبی روی alias و اسم‌های Start
    query = " ".join(w for w in _norm(t).lower().split() if w not in FILLER)
    if not query:
        return None

    close = difflib.get_close_matches(query, list(ALIASES), n=1, cutoff=0.75)
    if close:
        return close[0], APPS[ALIASES[close[0]]]

    app_names_lower = {name.lower(): name for name in APPS}
    close = difflib.get_close_matches(query, list(app_names_lower), n=1, cutoff=0.75)
    if close:
        real = app_names_lower[close[0]]
        return real, APPS[real]

    return None


if __name__ == "__main__":
    t0 = time.perf_counter()
    apps = load_installed_apps()
    print(f"{len(apps)} برنامه پیدا شد ({time.perf_counter() - t0:.1f} ثانیه)\n")
    for name in sorted(apps, key=str.lower):
        print(name)
