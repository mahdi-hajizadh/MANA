from pathlib import Path

import ollama

from actions import (close_app, get_volume, google, resolve_close_processes,
                     set_brightness, set_volume, take_screenshot)
from config import get
from files import create_file, find_file, open_folder, open_path, print_file
from installed_apps import find_app, launch
from memory import MEM
from timers import cancel_timers, set_timer
from windows_ctx import (
    get_active_window_title,
    get_clipboard_text,
    maximize_active,
    media_next,
    media_play_pause,
    media_prev,
    minimize_active,
    restore_active,
    set_clipboard_text,
)

MODEL = get("ollama_model", "qwen3:8b")
CHAT_MODEL = get("chat_model", MODEL)

SYSTEM = (
    "You are Mana, a Windows voice assistant. The user speaks Persian. "
    "Use tools for computer actions. You may call multiple tools in one turn for multi-step requests. "
    "Resolve pronouns using Recent focus in the system context (e.g. «بازش کن» → open the focused file/app). "
    "Convert Persian numbers to digits. "
    "For casual chat with no tool, reply briefly in clear Persian. "
    "Never invent that you completed an action without calling a tool."
)

SENSITIVE = {"close_app_tool", "print_file_tool", "delete_file_tool"}

YES = {"بله", "آره", "آری", "بلی", "yes", "y", "ok", "okay", "باشه", "حتما", "انجام بده", "مطمئنم"}
NO = {"نه", "نخیر", "no", "n", "لغو", "بیخیال", "نکن", "صرف نظر"}


def open_app(name: str):
    """
    Open an application installed on the computer.

    Args:
        name: application name in English if known (e.g. Telegram, Word)
    """


def close_app_tool(name: str):
    """
    Close a running application (sensitive — will ask confirmation).

    Args:
        name: application name (e.g. Chrome, Firefox)
    """


def set_volume_tool(level: int):
    """
    Set system volume to an exact percentage 0-100.

    Args:
        level: volume percent
    """


def change_volume(delta: int):
    """
    Raise or lower volume by a delta.

    Args:
        delta: positive to raise, negative to lower
    """


def set_brightness_tool(level: int):
    """
    Set screen brightness 0-100.

    Args:
        level: brightness percent
    """


def take_screenshot_tool():
    """Take a screenshot."""


def open_website(site: str):
    """
    Open a website via Google Feeling Lucky.

    Args:
        site: website name
    """


def create_file_tool(name: str, content: str = "", folder: str = "desktop"):
    """
    Create a text file and open it.

    Args:
        name: file name
        content: optional text
        folder: desktop, documents, or downloads
    """


def print_file_tool(name: str, copies: int = 1):
    """
    Print a file on the default printer (sensitive — will ask confirmation).

    Args:
        name: file name to find
        copies: number of copies (1-10)
    """


def open_file_tool(name: str):
    """
    Open an existing file.

    Args:
        name: file name
    """


def open_folder_tool(folder: str = "desktop"):
    """
    Open a user folder in Explorer.

    Args:
        folder: desktop, documents, downloads, pictures, music, videos
    """


def clipboard_summarize():
    """Summarize the current clipboard text in Persian."""


def clipboard_translate():
    """Translate clipboard text to Persian (or to English if already Persian)."""


def read_active_window():
    """Return the title of the active window."""


def set_timer_tool(minutes: float = 0, seconds: float = 0, message: str = ""):
    """
    Set a timer / reminder. Mana will speak when it fires.

    Args:
        minutes: minutes to wait
        seconds: extra seconds
        message: what to say when done (Persian ok)
    """


def cancel_timers_tool():
    """Cancel all active timers."""


def media_control(action: str):
    """
    Control system media.

    Args:
        action: play_pause, next, or previous
    """


def window_control(action: str):
    """
    Control the foreground window.

    Args:
        action: minimize, maximize, or restore
    """


TOOLS = [
    open_app, close_app_tool, set_volume_tool, change_volume,
    set_brightness_tool, take_screenshot_tool, open_website,
    create_file_tool, print_file_tool, open_file_tool, open_folder_tool,
    clipboard_summarize, clipboard_translate, read_active_window,
    set_timer_tool, cancel_timers_tool, media_control, window_control,
]


def _focus_context() -> str:
    f = MEM.focus
    pending = ""
    if MEM.pending:
        pending = f" Pending confirmation: {MEM.pending.summary}."
    if not f.kind:
        return "Recent focus: none." + pending
    return f"Recent focus: {f.kind}={f.value}." + pending


def _expand_pronouns(text: str) -> str:
    """Lightweight pronoun hint for the model using focus."""
    t = text.strip()
    f = MEM.focus
    if not f.value:
        return text
    hints = []
    if any(w in t for w in ("بازش", "باز کنش", "بازش کن", "بازشکن")):
        hints.append(f"(focus {f.kind}: {f.value})")
    if any(w in t for w in ("ببندش", "ببندش کن", "ببندشکن")):
        hints.append(f"(focus {f.kind}: {f.value})")
    if "صداشو" in t or "صداش" in t:
        hints.append("(system volume)")
    if hints:
        return text + " " + " ".join(hints)
    return text


def think(text: str, use_tools: bool = True):
    messages = [
        {"role": "system", "content": SYSTEM + "\n" + _focus_context()},
        *MEM.history(),
        {"role": "user", "content": _expand_pronouns(text)},
    ]
    kwargs = {
        "model": MODEL if use_tools else CHAT_MODEL,
        "messages": messages,
        "think": False,
        "options": {"temperature": 0 if use_tools else 0.6},
    }
    if use_tools:
        kwargs["tools"] = TOOLS
    r = ollama.chat(**kwargs)
    return r.message


def clamp(n):
    return max(0, min(100, int(n)))


def _chat_about(prompt: str) -> str:
    r = ollama.chat(
        model=CHAT_MODEL,
        messages=[
            {"role": "system", "content": "Reply briefly in clear Persian."},
            {"role": "user", "content": prompt},
        ],
        think=False,
        options={"temperature": 0.5},
    )
    return (r.message.content or "").strip()


def run_tool(call, *, confirmed: bool = False):
    name = call.function.name if hasattr(call, "function") else call["name"]
    args = (call.function.arguments if hasattr(call, "function") else call.get("arguments")) or {}
    if isinstance(args, str):
        import json
        try:
            args = json.loads(args)
        except Exception:
            args = {}

    if name in SENSITIVE and not confirmed:
        summary = f"{name} {args}"
        if name == "print_file_tool":
            summary = f"print {args.get('name')} x{args.get('copies', 1)}"
        elif name == "close_app_tool":
            summary = f"close {args.get('name')}"
        MEM.set_pending(name, dict(args), summary)
        return f"Are you sure? {summary}. Say yes or no."

    if name == "open_app":
        found = find_app(args.get("name", ""))
        if found:
            spoken, app_id = found
            launch(app_id)
            MEM.set_focus("app", spoken)
            return f"OK, opened {spoken}"
        return "I could not find that app"

    if name == "close_app_tool":
        target = args.get("name", "")
        procs = resolve_close_processes(target)
        if not procs:
            procs = [target.replace(" ", "") + ".exe"]
        if close_app(procs):
            MEM.set_focus("app", target)
            return f"OK, closed {target}"
        return f"{target} is not running"

    if name == "set_volume_tool":
        p = clamp(args.get("level", 0))
        set_volume(p)
        MEM.set_focus("volume", str(p))
        return f"OK, volume set to {p}"

    if name == "change_volume":
        p = clamp(get_volume() + int(args.get("delta", 0)))
        set_volume(p)
        MEM.set_focus("volume", str(p))
        return f"OK, volume set to {p}"

    if name == "set_brightness_tool":
        p = clamp(args.get("level", 0))
        try:
            set_brightness(p)
            MEM.set_focus("brightness", str(p))
            return f"OK, brightness set to {p}"
        except Exception:
            return "Brightness is not adjustable on this display"

    if name == "take_screenshot_tool":
        take_screenshot()
        return "OK, screenshot taken"

    if name == "open_website":
        site = args.get("site", "")
        google(site, lucky=True)
        MEM.set_focus("website", site)
        return f"OK, opening site {site}"

    if name == "create_file_tool":
        try:
            path = create_file(
                args.get("name", "untitled"),
                content=args.get("content", "") or "",
                folder=args.get("folder", "desktop") or "desktop",
                open_after=True,
            )
            MEM.set_focus("file", path)
            return f"OK, created {path}"
        except Exception as e:
            return f"Could not create file: {e}"

    if name == "print_file_tool":
        target = args.get("name", "")
        copies = int(args.get("copies", 1) or 1)
        found = find_file(target)
        if not found and MEM.focus.kind == "file" and MEM.focus.value:
            focused = Path(MEM.focus.value)
            found = find_file(MEM.focus.value) or (focused if focused.exists() else None)
        if not found:
            return f"I could not find file {target}"
        try:
            print_file(found, copies=copies)
            MEM.set_focus("file", str(found))
            return f"OK, sent {found.name} to the printer ({copies}x)"
        except Exception as e:
            return f"Could not print: {e}"

    if name == "open_file_tool":
        target = args.get("name", "") or (MEM.focus.value if MEM.focus.kind == "file" else "")
        found = find_file(target)
        if not found:
            return f"I could not find file {target}"
        try:
            open_path(found)
            MEM.set_focus("file", str(found))
            return f"OK, opened {found.name}"
        except Exception as e:
            return f"Could not open file: {e}"

    if name == "open_folder_tool":
        try:
            path = open_folder(args.get("folder", "desktop") or "desktop")
            MEM.set_focus("folder", path)
            return f"OK, opened folder {path}"
        except Exception as e:
            return f"Could not open folder: {e}"

    if name == "clipboard_summarize":
        clip = get_clipboard_text()
        if not clip.strip():
            return "Clipboard is empty"
        return _chat_about("این متن کلیپ‌بورد را خلاصه کن:\n" + clip[:6000])

    if name == "clipboard_translate":
        clip = get_clipboard_text()
        if not clip.strip():
            return "Clipboard is empty"
        return _chat_about(
            "اگر متن فارسی است به انگلیسی، وگرنه به فارسی روان ترجمه کن. فقط ترجمه را بده:\n"
            + clip[:6000]
        )

    if name == "read_active_window":
        title = get_active_window_title() or "(unknown)"
        MEM.set_focus("window", title)
        return f"Active window: {title}"

    if name == "set_timer_tool":
        mins = float(args.get("minutes", 0) or 0)
        secs = float(args.get("seconds", 0) or 0)
        total = mins * 60 + secs
        if total <= 0:
            total = 60
        msg = args.get("message") or "زمان‌سنج تمام شد"
        return set_timer(total, message=msg)

    if name == "cancel_timers_tool":
        return cancel_timers()

    if name == "media_control":
        action = (args.get("action") or "").lower()
        if action in ("play_pause", "play", "pause", "toggle"):
            media_play_pause()
            return "OK, play/pause"
        if action in ("next",):
            media_next()
            return "OK, next track"
        if action in ("previous", "prev"):
            media_prev()
            return "OK, previous track"
        return "Unknown media action"

    if name == "window_control":
        action = (args.get("action") or "").lower()
        if action == "minimize":
            minimize_active()
            return "OK, minimized"
        if action == "maximize":
            maximize_active()
            return "OK, maximized"
        if action == "restore":
            restore_active()
            return "OK, restored"
        return "Unknown window action"

    return None


def _is_yes(t: str) -> bool:
    t = t.strip().lower()
    if t in YES:
        return True
    return any(p in t for p in ("بله", "آره", "باشه", "حتما", "انجام بده", "yes", "ok", "okay"))


def _is_no(t: str) -> bool:
    t = t.strip().lower()
    if t in NO:
        return True
    return any(p in t for p in ("نه", "نخیر", "لغو", "بیخیال", "نکن", "no"))


def _handle_confirmation(text: str) -> str | None:
    if not MEM.pending:
        return None
    if _is_yes(text):
        pending = MEM.pending
        MEM.clear_pending()

        class _Call:
            pass

        c = _Call()
        c.function = type("F", (), {"name": pending.tool_name, "arguments": pending.args})()
        return run_tool(c, confirmed=True)
    if _is_no(text):
        MEM.clear_pending()
        return "Cancelled."
    return f"Still waiting: {MEM.pending.summary}. Say yes or no."


def process(text: str):
    """Brain entry: memory, confirmation, multi-tool plans, Persian chat."""
    from audio.tts import stop_speaking

    raw = (text or "").strip()
    if not raw:
        return None

    # Hard stop / barge-in phrase even outside TTS
    if any(w in raw for w in ("بس کن", "ساکت شو", "قطع کن", "دیگه حرف نزن")):
        stop_speaking()
        return "OK, stopped."

    confirmed = _handle_confirmation(raw)
    if confirmed is not None:
        MEM.add_user(raw)
        MEM.add_assistant(confirmed)
        return confirmed

    MEM.add_user(raw)
    msg = think(raw, use_tools=True)

    if msg.tool_calls:
        results = []
        for call in msg.tool_calls:
            results.append(run_tool(call) or "Failed")
            # If we just asked for confirmation, stop the plan
            if MEM.pending:
                break
        reply = " ".join(results)
        MEM.add_assistant(reply)
        return reply

    content = (msg.content or "").strip()
    if not content:
        # Retry as pure Persian chat without tools
        content = _chat_about(raw)
    MEM.add_assistant(content or "")
    return content or None


if __name__ == "__main__":
    print(process("یه فایل بساز اسمش demo_mem"))
    print(process("بازش کن"))
