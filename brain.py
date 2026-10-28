import ollama

from actions import (close_app, get_volume, google, resolve_close_processes,
                     set_brightness, set_volume, take_screenshot)
from config import get
from files import create_file, find_file, open_folder, open_path, print_file
from installed_apps import find_app, launch

MODEL = get("ollama_model", "qwen3:8b")

SYSTEM = (
    "You control a Windows computer by voice. The user speaks Persian. "
    "Choose the right tool and fill in its arguments (convert Persian numbers to digits). "
    "For file names, use Latin letters when the user said a Latin name (e.g. x, notes, report). "
    "Default folder for new files is desktop unless the user says documents/downloads. "
    "If no tool fits, answer briefly in English."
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


def create_file_tool(name: str, content: str = "", folder: str = "desktop"):
    """
    Create a new text file on the computer and open it.

    Args:
        name: file name, e.g. notes or report.txt
        content: optional initial text to write into the file
        folder: where to create it: desktop, documents, or downloads
    """


def print_file_tool(name: str):
    """
    Print a file on the default Windows printer.

    Args:
        name: file name to find and print (e.g. notes.txt or report)
    """


def open_file_tool(name: str):
    """
    Open an existing file with the default Windows app.

    Args:
        name: file name to find and open
    """


def open_folder_tool(folder: str = "desktop"):
    """
    Open a user folder in File Explorer.

    Args:
        folder: desktop, documents, downloads, pictures, music, or videos
    """


TOOLS = [
    open_app, close_app_tool, set_volume_tool, change_volume,
    set_brightness_tool, take_screenshot_tool, open_website,
    create_file_tool, print_file_tool, open_file_tool, open_folder_tool,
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
            return f"OK, opened {spoken}"
        return "I could not find that app"

    if name == "close_app_tool":
        target = args.get("name", "")
        procs = resolve_close_processes(target)
        if not procs:
            procs = [target.replace(" ", "") + ".exe"]
        if close_app(procs):
            return f"OK, closed {target}"
        return f"{target} is not running"

    if name == "set_volume_tool":
        p = clamp(args.get("level", 0))
        set_volume(p)
        return f"OK, volume set to {p}"

    if name == "change_volume":
        p = clamp(get_volume() + int(args.get("delta", 0)))
        set_volume(p)
        return f"OK, volume set to {p}"

    if name == "set_brightness_tool":
        p = clamp(args.get("level", 0))
        try:
            set_brightness(p)
            return f"OK, brightness set to {p}"
        except Exception:
            return "Brightness is not adjustable on this display"

    if name == "take_screenshot_tool":
        take_screenshot()
        return "OK, screenshot taken"

    if name == "open_website":
        site = args.get("site", "")
        google(site, lucky=True)
        return f"OK, opening site {site}"

    if name == "create_file_tool":
        try:
            path = create_file(
                args.get("name", "untitled"),
                content=args.get("content", "") or "",
                folder=args.get("folder", "desktop") or "desktop",
                open_after=True,
            )
            return f"OK, created {path}"
        except Exception as e:
            return f"Could not create file: {e}"

    if name == "print_file_tool":
        target = args.get("name", "")
        found = find_file(target)
        if not found:
            return f"I could not find file {target}"
        try:
            print_file(found)
            return f"OK, sent {found.name} to the printer"
        except Exception as e:
            return f"Could not print: {e}"

    if name == "open_file_tool":
        target = args.get("name", "")
        found = find_file(target)
        if not found:
            return f"I could not find file {target}"
        try:
            open_path(found)
            return f"OK, opened {found.name}"
        except Exception as e:
            return f"Could not open file: {e}"

    if name == "open_folder_tool":
        try:
            path = open_folder(args.get("folder", "desktop") or "desktop")
            return f"OK, opened folder {path}"
        except Exception as e:
            return f"Could not open folder: {e}"

    return None


def process(text: str):
    """Send text to the brain; run a tool or return a text reply."""
    msg = think(text)
    if msg.tool_calls:
        return run_tool(msg.tool_calls[0])
    content = (msg.content or "").strip()
    return content or None


if __name__ == "__main__":
    for sample in (
        "یه فایل بساز اسمش x",
        "فایل x رو پرینت کن",
        "فایل notes رو باز کن",
    ):
        msg = think(sample)
        print(sample, "->", msg.tool_calls or msg.content)
        if msg.tool_calls:
            print(" ", run_tool(msg.tool_calls[0]))
