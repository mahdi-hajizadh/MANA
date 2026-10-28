import ollama

from actions import (close_app, get_volume, google, resolve_close_processes,
                     set_brightness, set_volume, take_screenshot)
from config import get
from installed_apps import find_app, launch

MODEL = get("ollama_model", "qwen3:8b")

SYSTEM = (
    "You control a Windows computer by voice. The user speaks Persian. "
    "Choose the right tool and fill in its arguments (convert Persian numbers to digits). "
    "If no tool fits, answer briefly in Persian."
)


def open_app(name: str):
    """
    Open an application installed on the computer.

    Args:
        name: the application's name, in English if you know it (e.g. Telegram, Word)
    """


def close_app_tool(name: str):
    """
    Close a running application.

    Args:
        name: the application's name, in English if you know it (e.g. Chrome, Firefox)
    """


def set_volume_tool(level: int):
    """
    Set the system volume to an exact percentage.

    Args:
        level: volume from 0 to 100
    """


def change_volume(delta: int):
    """
    Raise or lower the system volume by some amount.

    Args:
        delta: positive number to raise, negative to lower
    """


def set_brightness_tool(level: int):
    """
    Set the screen brightness to an exact percentage.

    Args:
        level: brightness from 0 to 100
    """


def take_screenshot_tool():
    """Take a screenshot of the screen."""


def open_website(site: str):
    """
    Open a website by searching for its name on Google.

    Args:
        site: the website's name
    """


TOOLS = [
    open_app, close_app_tool, set_volume_tool, change_volume,
    set_brightness_tool, take_screenshot_tool, open_website,
]


def think(text: str):
    r = ollama.chat(
        model=MODEL,
        messages=[
            {"role": "system", "content": SYSTEM},
            {"role": "user", "content": text},
        ],
        tools=TOOLS,
        think=False,
        options={"temperature": 0},
    )
    return r.message


def clamp(n):
    return max(0, min(100, int(n)))


def run_tool(call):
    name = call.function.name
    args = call.function.arguments or {}

    if name == "open_app":
        found = find_app(args.get("name", ""))
        if found:
            spoken, app_id = found
            launch(app_id)
            return f"چشم، {spoken} باز شد"
        return "این برنامه را پیدا نکردم"

    if name == "close_app_tool":
        target = args.get("name", "")
        procs = resolve_close_processes(target)
        if not procs:
            procs = [target.replace(" ", "") + ".exe"]
        if close_app(procs):
            return f"چشم، {target} بسته شد"
        return f"{target} باز نیست"

    if name == "set_volume_tool":
        p = clamp(args.get("level", 0))
        set_volume(p)
        return f"چشم، صدا روی {p} شد"

    if name == "change_volume":
        p = clamp(get_volume() + int(args.get("delta", 0)))
        set_volume(p)
        return f"چشم، صدا روی {p} شد"

    if name == "set_brightness_tool":
        p = clamp(args.get("level", 0))
        try:
            set_brightness(p)
            return f"چشم، روشنایی روی {p} شد"
        except Exception:
            return "روشنایی این نمایشگر قابل تنظیم نیست"

    if name == "take_screenshot_tool":
        take_screenshot()
        return "چشم، اسکرین‌شات گرفته شد"

    if name == "open_website":
        site = args.get("site", "")
        google(site, lucky=True)
        return f"چشم، سایت {site} را باز می‌کنم"

    return None


def process(text: str):
    """جمله را به مغز می‌دهد؛ ابزار را اجرا می‌کند یا پاسخ متنی برمی‌گرداند."""
    msg = think(text)
    if msg.tool_calls:
        return run_tool(msg.tool_calls[0])
    content = (msg.content or "").strip()
    return content or None


if __name__ == "__main__":
    msg = think("فایرفاکس رو ببند")
    print(msg.tool_calls or msg.content)
    if msg.tool_calls:
        print(run_tool(msg.tool_calls[0]))
