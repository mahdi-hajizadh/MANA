import time

import ollama


# Tool stubs only; the model reads names, docs, and args from these.
def open_app(name: str):
    """
    Open an application installed on the computer.

    Args:
        name: the application's name, in English if you know it (e.g. Telegram, Word)
    """


def close_app(name: str):
    """
    Close a running application.

    Args:
        name: the application's name
    """


def set_volume(level: int):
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


def set_brightness(level: int):
    """
    Set the screen brightness to an exact percentage.

    Args:
        level: brightness from 0 to 100
    """


def take_screenshot():
    """Take a screenshot of the screen."""


def open_website(site: str):
    """
    Open a website by searching for its name on Google.

    Args:
        site: the website's name
    """


SYSTEM = (
    "You control a Windows computer by voice. The user speaks Persian. "
    "Choose the right tool and fill in its arguments (convert Persian numbers to digits). "
    "If no tool fits, answer briefly in English."
)

TOOLS = [open_app, close_app, set_volume, change_volume, set_brightness,
         take_screenshot, open_website]

# Sample Persian voice commands for tool-calling checks
TESTS = [
    "تلگرام رو باز کن",
    "صدا رو بذار روی ۵۰",
    "صدا رو ده تا زیاد کن",
    "روشنایی رو کم کن",
    "یه عکس از صفحه بگیر",
    "سایت دیجی کالا رو باز کن",
    "کروم رو ببند",
    "امروز هوا چطوره",
]

for text in TESTS:
    t = time.perf_counter()
    r = ollama.chat(
        model="qwen3:8b",
        messages=[{"role": "system", "content": SYSTEM},
                  {"role": "user", "content": text}],
        tools=TOOLS,
        think=False,
        options={"temperature": 0},
    )
    dt = time.perf_counter() - t
    print(f"\n{text!r}   ({dt:.1f}s)")
    if r.message.tool_calls:
        for c in r.message.tool_calls:
            print(f"   <- {c.function.name}({dict(c.function.arguments)})")
    else:
        print(f"   <- (no tool) {r.message.content}")
