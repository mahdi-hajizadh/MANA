"""Jarvis-like Windows system helpers: clock, battery, lock, power, settings, web Q&A."""

from __future__ import annotations

import ctypes
import json
import subprocess
import urllib.parse
import urllib.request
from datetime import datetime

# Persian weekday / month names
_WEEKDAYS = (
    "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه", "شنبه", "یکشنبه",
)
# datetime: Mon=0 … Sun=6 → map to Persian starting Saturday? Use simple ISO weekday
_WEEKDAYS_PY = (
    "دوشنبه", "سه‌شنبه", "چهارشنبه", "پنجشنبه", "جمعه", "شنبه", "یکشنبه",
)
_MONTHS = (
    "", "ژانویه", "فوریه", "مارس", "آوریل", "مه", "ژوئن",
    "ژوئیه", "اوت", "سپتامبر", "اکتبر", "نوامبر", "دسامبر",
)


def _fa_digits(s: str) -> str:
    return str(s).translate(str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹"))


def speakable_now() -> str:
    now = datetime.now()
    wd = _WEEKDAYS_PY[now.weekday()]
    h, m = now.hour, now.minute
    date = f"{_fa_digits(now.day)} {_MONTHS[now.month]} {_fa_digits(now.year)}"
    time = f"{_fa_digits(h)} و {_fa_digits(m)} دقیقه"
    return f"الان {wd}، {date}، ساعت {time} است."


def speakable_time() -> str:
    now = datetime.now()
    return f"ساعت {_fa_digits(now.hour)} و {_fa_digits(now.minute)} دقیقه است."


def speakable_date() -> str:
    now = datetime.now()
    wd = _WEEKDAYS_PY[now.weekday()]
    return f"امروز {wd}، {_fa_digits(now.day)} {_MONTHS[now.month]} {_fa_digits(now.year)} است."


def speakable_battery() -> str:
    class SYSTEM_POWER_STATUS(ctypes.Structure):
        _fields_ = [
            ("ACLineStatus", ctypes.c_byte),
            ("BatteryFlag", ctypes.c_byte),
            ("BatteryLifePercent", ctypes.c_byte),
            ("SystemStatusFlag", ctypes.c_byte),
            ("BatteryLifeTime", ctypes.c_ulong),
            ("BatteryFullLifeTime", ctypes.c_ulong),
        ]

    status = SYSTEM_POWER_STATUS()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status)):
        return "وضعیت باتری را نتوانستم بخوانم."
    pct = status.BatteryLifePercent
    if pct == 255:
        return "این دستگاه باتری گزارش نمی‌دهد."
    plugged = status.ACLineStatus == 1
    plug = "و به برق وصل است" if plugged else "و روی باتری کار می‌کند"
    return f"شارژ باتری حدود {_fa_digits(pct)} درصد است {plug}."


def lock_workstation() -> str:
    """
    Lock the interactive session.
    Direct LockWorkStation() from some Python hosts silently fails;
    rundll32 is the reliable path on Windows.
    """
    try:
        subprocess.Popen(
            ["rundll32.exe", "user32.dll,LockWorkStation"],
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        return "صفحه قفل شد."
    except Exception:
        try:
            if ctypes.windll.user32.LockWorkStation():
                return "صفحه قفل شد."
        except Exception:
            pass
        return "نتونستم صفحه را قفل کنم."


def open_settings(page: str = "") -> str:
    """Open Windows Settings. page examples: system, bluetooth, display, network."""
    uri = "ms-settings:"
    key = (page or "").strip().lower()
    map_pages = {
        "": "ms-settings:",
        "system": "ms-settings:system",
        "display": "ms-settings:display",
        "bluetooth": "ms-settings:bluetooth",
        "network": "ms-settings:network",
        "wifi": "ms-settings:network-wifi",
        "sound": "ms-settings:sound",
        "apps": "ms-settings:appsfeatures",
        "update": "ms-settings:windowsupdate",
        "personalization": "ms-settings:personalization",
    }
    uri = map_pages.get(key, "ms-settings:")
    subprocess.Popen(
        ["cmd", "/c", "start", "", uri],
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return "تنظیمات ویندوز باز شد."


def sleep_pc() -> str:
    # Sleep — requires privilege; often works without confirm on user session
    ctypes.windll.powrprof.SetSuspendState(0, 1, 0)
    return "دارم سیستم را می‌خوابانم."


def shutdown_pc(restart: bool = False) -> str:
    flag = "/r" if restart else "/s"
    subprocess.Popen(
        ["shutdown", flag, "/t", "3"],
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    return "سیستم تا چند ثانیه دیگر ری‌استارت می‌شود." if restart else "سیستم تا چند ثانیه دیگر خاموش می‌شود."


def empty_recycle_bin() -> str:
    # SHERB_NOCONFIRMATION = 0x1, SHERB_NOPROGRESSUI = 0x2, SHERB_NOSOUND = 0x4
    flags = 0x1 | 0x2 | 0x4
    hr = ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, flags)
    if hr == 0:
        return "سطل زباله خالی شد."
    return "سطل زباله خالی نشد."


def type_into_foreground(text: str) -> str:
    """Type Unicode text into the focused window (clipboard paste method)."""
    text = (text or "").strip()
    if not text:
        return "متنی برای نوشتن نگفتی."
    # Use clipboard + Ctrl+V — most reliable for Persian
    import time
    from windows_ctx import set_clipboard_text

    set_clipboard_text(text)
    time.sleep(0.15)
    user32 = ctypes.windll.user32
    VK_CONTROL, VK_V = 0x11, 0x56
    KEYUP = 0x0002
    user32.keybd_event(VK_CONTROL, 0, 0, 0)
    user32.keybd_event(VK_V, 0, 0, 0)
    user32.keybd_event(VK_V, 0, KEYUP, 0)
    user32.keybd_event(VK_CONTROL, 0, KEYUP, 0)
    return "متن را در پنجره فعال نوشتم."


def web_lookup(query: str, max_chars: int = 700) -> str:
    """
    Quick factual lookup via DuckDuckGo Instant Answer + Wikipedia FA fallback.
    Returns plain Persian-friendly text (may be English snippet — caller can rephrase).
    """
    q = (query or "").strip()
    if not q:
        return "چی را جستجو کنم؟"

    # 1) DuckDuckGo instant answer
    try:
        url = "https://api.duckduckgo.com/?" + urllib.parse.urlencode({
            "q": q,
            "format": "json",
            "no_html": 1,
            "skip_disambig": 1,
        })
        req = urllib.request.Request(url, headers={"User-Agent": "ManaAssistant/0.3"})
        with urllib.request.urlopen(req, timeout=6) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        abstract = (data.get("AbstractText") or "").strip()
        answer = (data.get("Answer") or "").strip()
        if answer:
            return answer[:max_chars]
        if abstract:
            src = data.get("AbstractSource") or "وب"
            return f"{abstract[:max_chars]} (منبع: {src})"
        related = data.get("RelatedTopics") or []
        if related and isinstance(related[0], dict) and related[0].get("Text"):
            return related[0]["Text"][:max_chars]
    except Exception:
        pass

    # 2) Wikipedia Persian opensearch + summary
    try:
        search_url = "https://fa.wikipedia.org/w/api.php?" + urllib.parse.urlencode({
            "action": "opensearch",
            "search": q,
            "limit": 1,
            "namespace": 0,
            "format": "json",
        })
        req = urllib.request.Request(search_url, headers={"User-Agent": "ManaAssistant/0.3"})
        with urllib.request.urlopen(req, timeout=6) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="ignore"))
        titles = payload[1] if isinstance(payload, list) and len(payload) > 1 else []
        if titles:
            title = titles[0]
            sum_url = "https://fa.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(title)
            req2 = urllib.request.Request(sum_url, headers={"User-Agent": "ManaAssistant/0.3"})
            with urllib.request.urlopen(req2, timeout=6) as resp2:
                summary = json.loads(resp2.read().decode("utf-8", errors="ignore"))
            extract = (summary.get("extract") or "").strip()
            if extract:
                return extract[:max_chars]
    except Exception:
        pass

    # 3) Last resort: open a Google search for the user
    try:
        g = "https://www.google.com/search?" + urllib.parse.urlencode({"q": q})
        subprocess.Popen(
            ["cmd", "/c", "start", "", g],
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        return "چیزی خلاصه پیدا نکردم؛ جستجوی گوگل را باز کردم."
    except Exception:
        return "جستجو انجام نشد."
