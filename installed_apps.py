import difflib
import json
import os
import subprocess
import threading
import time

import paths

ALIASES_PATH = str(paths.resource_path("app_aliases.json"))

BLOCKED = [
    "uninstall ", "install additional", "help", "manual", "documentation",
    "website", "homepage", "release notes", "license", "faq",
    "on the web", "guide", "what is new", "reset preferences",
]

# Persian filler words stripped from spoken queries
FILLER = {
    "رو", "را", "باز", "کن", "کنید", "برو", "تو", "توی", "به", "بیار",
    "بالا", "یه", "یک", "لطفا", "برنامه", "اجرا", "بزن",
}


def load_installed_apps():
    """Return Start menu apps as {name: app_id}."""
    cmd = "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ConvertTo-Json"
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", cmd],
            capture_output=True, text=True, encoding="utf-8",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=60,
        )
    except Exception as e:
        print(f"[apps] PowerShell error: {e}")
        return {}

    raw = (r.stdout or "").strip()
    if not raw:
        print("[apps] warning: empty app list from PowerShell")
        return {}

    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        print(f"[apps] JSON error: {e}")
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
        print(f"[apps] failed to load apps: {e}")
        apps = {}

    aliases = {}
    try:
        aliases_path = paths.resource_path("app_aliases.json")
        with open(aliases_path, encoding="utf-8") as f:
            raw = json.load(f)
        for alias, target in raw.items():
            if target in apps:
                aliases[_norm(alias).lower()] = target
            else:
                print(f"[apps] warning: '{target}' not installed (alias: {alias})")
    except Exception as e:
        print(f"[apps] failed to read aliases: {e}")

    return apps, aliases


_load_lock = threading.Lock()
_loaded = False
APPS: dict[str, str] = {}
ALIASES: dict[str, str] = {}


def _ensure_loaded() -> None:
    """Lazily load installed apps and aliases once (thread-safe)."""
    global _loaded
    if _loaded:
        return
    with _load_lock:
        if not _loaded:
            apps, aliases = _load()
            APPS.clear()
            APPS.update(apps)
            ALIASES.clear()
            ALIASES.update(aliases)
            _loaded = True


def refresh_apps() -> tuple[dict[str, str], dict[str, str]]:
    """Reload installed Start menu apps and aliases on demand."""
    global _loaded
    with _load_lock:
        apps, aliases = _load()
        APPS.clear()
        APPS.update(apps)
        ALIASES.clear()
        ALIASES.update(aliases)
        _loaded = True
        return dict(APPS), dict(ALIASES)


def find_app(t):
    """Match normalized/spoken text to (spoken label, app_id), or None."""
    _ensure_loaded()
    with _load_lock:
        apps = dict(APPS)
        aliases = dict(ALIASES)

    padded = f" {_norm(t)} ".lower()

    for alias in sorted(aliases, key=len, reverse=True):
        if f" {alias} " in padded:
            return alias, apps[aliases[alias]]

    for name in sorted(apps, key=len, reverse=True):
        if f" {name.lower()} " in padded:
            return name, apps[name]

    query = " ".join(w for w in _norm(t).lower().split() if w not in FILLER)
    if not query:
        return None

    close = difflib.get_close_matches(query, list(aliases), n=1, cutoff=0.75)
    if close:
        return close[0], apps[aliases[close[0]]]

    app_names_lower = {name.lower(): name for name in apps}
    close = difflib.get_close_matches(query, list(app_names_lower), n=1, cutoff=0.75)
    if close:
        real = app_names_lower[close[0]]
        return real, apps[real]

    return None


if __name__ == "__main__":
    t0 = time.perf_counter()
    apps = load_installed_apps()
    print(f"{len(apps)} apps found ({time.perf_counter() - t0:.1f}s)\n")
    for name in sorted(apps, key=str.lower):
        print(name)
