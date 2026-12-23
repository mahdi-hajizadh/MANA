import re
from pathlib import Path

try:
    import ollama
except ImportError:
    ollama = None

from actions import (close_app, get_volume, google, resolve_close_processes,
                     set_brightness, set_volume, take_screenshot)
from config import get
from everything_search import (
    EverythingError,
    format_hits_fa,
    search as everything_search,
)
from files import create_file, find_file, open_folder, open_path, print_file
from installed_apps import find_app, launch
import intent as intent_mod
from intent import Intent, classify, wants_quit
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
# Persian-tuned Dorna (HF: PartAI/Dorna-Llama3-8B-Instruct) via Ollama
CHAT_MODEL = get("chat_model", "partai/dorna-llama3:8b-instruct-q4_0")


def _chat_model_ready() -> str:
    """Prefer Dorna for Persian chat; fall back to tools model if not pulled yet."""
    want = CHAT_MODEL
    if ollama is None:
        return MODEL
    try:
        listed = ollama.list()
        models = listed.get("models") if isinstance(listed, dict) else getattr(listed, "models", None)
        names = set()
        for m in models or []:
            name = m.get("name") if isinstance(m, dict) else getattr(m, "model", None) or getattr(m, "name", None)
            if name:
                names.add(name)
                names.add(name.split(":")[0])
        if want in names or want.split(":")[0] in names or any(want in n for n in names):
            return want
    except Exception:
        pass
    return MODEL

SYSTEM = (
    "You are Mana (مانا), a Jarvis-like Persian companion AND Windows voice assistant. "
    "The user speaks Persian. "
    "Default replies: 1–2 short spoken sentences. "
    "If greeting or small talk, DO NOT call tools — answer warmly. "
    "Always reply in spoken Persian only (no English words, no Latin letters, no emoji). "
    "If they ask for a computer action OR a fact from the web, USE tools. "
    "You may call multiple tools in one turn for multi-step requests "
    "(e.g. open Chrome then open a site). "
    "After tools, reply with one short Persian status line only. "
    "Use get_datetime_info / get_battery_info for ساعت و تاریخ و باتری. "
    "Use web_answer for دانش عمومی / خبر / «کیه» / «چیه». "
    "Use lock_pc, open_settings_tool, type_text_tool when asked. "
    "sleep/shutdown/empty recycle need confirmation. "
    "Resolve pronouns using Recent focus. "
    "find_file uses Everything. Creating files: name = spoken title only; "
    "ورد/وورد→file_type=docx, اکسل→xlsx; دکستاپ/دکستاب→folder=desktop. "
    "Convert Persian numbers to digits. "
    "Never invent that you completed an action without calling a tool."
)

# Answer capability questions immediately without waiting for Ollama.
_CAPABILITIES_FA = (
    "من مانا هستم، دستیار صوتی ویندوزت. "
    "می‌تونم برنامه باز و بسته کنم، صدا و نور صفحه رو تنظیم کنم، "
    "فایل بسازم و پیدا کنم و پرینت بگیرم، سایت باز کنم، "
    "اسکرین‌شات و تایمر بذارم، ساعت و باتری بگم، "
    "صفحه رو قفل کنم، تنظیمات ویندوز رو باز کنم، "
    "تو پنجره فعال برات تایپ کنم، از وب جواب پیدا کنم، "
    "و باهات حرف بزنم. بگو چی کار کنم."
)

SENSITIVE = {
    "close_app_tool", "print_file_tool",
    "sleep_pc_tool", "shutdown_pc_tool", "empty_recycle_bin_tool",
}

# Returned by process() so main can exit Mana for real
QUIT_TOKEN = "__MANA_QUIT__"

YES = intent_mod.YES
NO = intent_mod.NO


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


def create_file_tool(name: str = "", content: str = "", folder: str = "desktop",
                     file_type: str = ""):
    """
    Create a new file and open it. Use file_type for Office docs.

    Args:
        name: file name without requiring extension (optional; auto name if empty)
        content: optional initial text
        folder: desktop, documents, or downloads
        file_type: ورد/word/docx, اکسل/xlsx, پی دی اف/pdf, متن/txt — Word must be docx not txt
    """


def find_file_tool(query: str, extension: str = ""):
    """
    Search the whole PC with Everything for files. Returns top matches by name.
    Use before open/print when the user asks to find a document.

    Args:
        query: file name or keywords (Persian or English), e.g. قرارداد
        extension: optional type word or ext: ورد, اکسل, پی دی اف, پاورپوینت, pdf, docx
    """


def print_file_tool(name: str = "", copies: int = 1, index: int = 0):
    """
    Print a file (sensitive — asks confirmation first).
    Prefer a full path, or a previous find_file result index, or a search query.

    Args:
        name: full path, file name, or empty to use focused / indexed hit
        copies: number of copies (1-10)
        index: 1-based index into the last find_file results (اولی=1)
    """


def open_file_tool(name: str = "", index: int = 0):
    """
    Open a file with its default app.
    Prefer full path, last focus, find_file index, or search query.

    Args:
        name: full path, file name, or empty when using index/focus
        index: 1-based index into the last find_file results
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


def get_datetime_info(what: str = "now"):
    """
    Tell the current time and/or date in Persian.

    Args:
        what: time, date, or now (both)
    """


def get_battery_info():
    """Report laptop battery percent and charging status in Persian."""


def lock_pc():
    """Lock the Windows session (Win+L)."""


def open_settings_tool(page: str = ""):
    """
    Open Windows Settings.

    Args:
        page: optional — system, display, bluetooth, wifi, sound, apps, update
    """


def sleep_pc_tool():
    """Put the PC to sleep. Requires confirmation."""


def shutdown_pc_tool(restart: bool = False):
    """
    Shut down or restart Windows. Requires confirmation.

    Args:
        restart: if true, restart instead of shut down
    """


def empty_recycle_bin_tool():
    """Empty the Recycle Bin. Requires confirmation."""


def type_text_tool(text: str):
    """
    Type / paste Persian or English text into the focused window.

    Args:
        text: the exact text to insert
    """


def web_answer(query: str):
    """
    Look up a factual question on the web (DuckDuckGo / Wikipedia FA) and answer briefly.

    Args:
        query: the question or topic in Persian or English
    """


TOOLS = [
    open_app, close_app_tool, set_volume_tool, change_volume,
    set_brightness_tool, take_screenshot_tool, open_website,
    create_file_tool, find_file_tool, print_file_tool, open_file_tool, open_folder_tool,
    clipboard_summarize, clipboard_translate, read_active_window,
    set_timer_tool, cancel_timers_tool, media_control, window_control,
    get_datetime_info, get_battery_info, lock_pc, open_settings_tool,
    sleep_pc_tool, shutdown_pc_tool, empty_recycle_bin_tool,
    type_text_tool, web_answer,
]


def _focus_context() -> str:
    f = MEM.focus
    pending = ""
    if MEM.pending:
        pending = f" Pending confirmation: {MEM.pending.summary}."
    hits = (f.extra or {}).get("hits") or []
    hit_line = ""
    if hits:
        names = ", ".join(f"{i+1}:{Path(p).name}" for i, p in enumerate(hits[:8]))
        hit_line = f" Last search hits: [{names}]."
    if not f.kind:
        return "Recent focus: none." + hit_line + pending
    return f"Recent focus: {f.kind}={f.value}." + hit_line + pending


def _expand_pronouns(text: str) -> str:
    """Lightweight pronoun hint for the model using focus."""
    t = text.strip()
    f = MEM.focus
    hints = []
    if f.value and any(w in t for w in ("بازش", "باز کنش", "بازش کن", "بازشکن", "همونو", "همینو", "همون")):
        hints.append(f"(focus {f.kind}: {f.value})")
    if f.value and any(w in t for w in ("ببندش", "ببندش کن", "ببندشکن")):
        hints.append(f"(focus {f.kind}: {f.value})")
    if "صداشو" in t or "صداش" in t:
        hints.append("(system volume)")
    hits = (f.extra or {}).get("hits") or []
    if hits and any(w in t for w in ("اولی", "دومی", "سومی", "چهارمی", "پنجمی")):
        hints.append("(use open_file/print_file with index into Last search hits)")
    if hints:
        return text + " " + " ".join(hints)
    return text


def _ordinal_index(text: str) -> int | None:
    return intent_mod.ordinal_index(text)


def _resolve_path_from_args(name: str = "", index: int = 0) -> Path | None:
    """Resolve path from explicit path, hit index, focus, local find, or Everything."""
    name = (name or "").strip()
    index = int(index or 0)
    hits = (MEM.focus.extra or {}).get("hits") or []

    if index >= 1 and hits and index <= len(hits):
        return Path(hits[index - 1])

    if name and Path(name).is_file():
        return Path(name)

    # Pronouns / empty → focused file
    if (not name or name in ("همون", "همین", "این", "focus")) and MEM.focus.kind == "file" and MEM.focus.value:
        p = Path(MEM.focus.value)
        if p.is_file():
            return p

    if name:
        local = find_file(name)
        if local:
            return local
        try:
            results = everything_search(name, max_results=5)
        except EverythingError:
            raise
        if len(results) == 1:
            return Path(results[0].full_path)
        if results:
            MEM.set_focus("file", results[0].full_path,
                          hits=[h.full_path for h in results])
            raise EverythingError(
                format_hits_fa(results) + " کدوم را می‌خواهی؟ بگو اولی، دومی، …"
            )
    return None


def think(text: str, use_tools: bool = True, retries: int = 2):
    """Call the tools/chat model with light retries (Ollama flakiness)."""
    if ollama is None:
        raise RuntimeError("ollama is not installed")
    messages = [
        {"role": "system", "content": SYSTEM + "\n" + _focus_context()},
        *MEM.history()[-8:],
        {"role": "user", "content": _expand_pronouns(text)},
    ]
    kwargs = {
        "model": MODEL if use_tools else _chat_model_ready(),
        "messages": messages,
        "think": False,
        "keep_alive": "60m",
        "options": {
            "temperature": 0 if use_tools else 0.6,
            "num_predict": 96 if use_tools else 120,
            "num_ctx": 4096,
        },
    }
    if use_tools:
        kwargs["tools"] = TOOLS
    last_err = None
    for attempt in range(max(1, retries)):
        try:
            r = ollama.chat(**kwargs)
            return r.message
        except Exception as e:
            last_err = e
            logging = __import__("logging")
            logging.warning("ollama think failed (%s/%s): %s", attempt + 1, retries, e)
    if last_err:
        raise last_err
    return type("M", (), {"content": "", "tool_calls": None})()


def warm_brain():
    """Keep the chat model loaded so the first reply is not cold-start slow."""
    if ollama is None:
        return
    try:
        ollama.chat(
            model=_chat_model_ready(),
            messages=[{"role": "user", "content": "سلام"}],
            think=False,
            keep_alive="60m",
            options={"num_predict": 1, "temperature": 0},
        )
    except Exception:
        pass


def clamp(n):
    return max(0, min(100, int(n)))


def _wants_full_answer(prompt: str) -> bool:
    t = prompt or ""
    return any(w in t for w in ("کامل", "مفصل", "جزئیات", "همه", "تمامی", "توضیح بده", "توضیحش بده"))


def _chat_system_for(prompt: str) -> str:
    if _wants_full_answer(prompt):
        return (
            "تو مانا هستی؛ دستیار ویندوز. "
            "جمله‌های خیلی کوتاه فارسی بگو (هر جمله زیر ۱۵ کلمه). "
            "همان اول با یک جملهٔ کوتاه شروع کن. ایموجی و انگلیسی نگذار."
        )
    return (
        "تو مانا هستی؛ دوست صمیمی. "
        "فقط فارسی، حداکثر دو جملهٔ کوتاه. اولین کلمات را سریع بگو. "
        "ایموجی نگذار."
    )


def _iter_stream_sentences(stream, on_sentence=None):
    """Stream tokens; flush the FIRST chunk ASAP so TTS can start (~1s, not 30s)."""
    buf = ""
    full = []
    first_sent = True

    def _emit(sent: str):
        nonlocal first_sent
        sent = sent.strip()
        if not sent:
            return
        full.append(sent)
        if on_sentence:
            on_sentence(sent)
        first_sent = False

    for chunk in stream:
        msg = getattr(chunk, "message", None)
        piece = (getattr(msg, "content", None) or "") if msg is not None else ""
        if not piece and isinstance(chunk, dict):
            piece = ((chunk.get("message") or {}).get("content")) or ""
        if not piece:
            continue
        buf += piece
        while True:
            m = re.search(r"[.!?…؟!]\s*", buf)
            if m:
                _emit(buf[: m.end()])
                buf = buf[m.end() :]
                continue
            # Larger chunks → fewer edge-tts round-trips (was 5–10s gap per tiny clause)
            threshold = 70 if first_sent else 110
            if len(buf) >= threshold:
                cut_at = None
                for sep in ("،", "؛", ".", "!", "؟", " "):
                    idx = buf.find(sep, 40 if first_sent else 55)
                    if idx != -1 and idx + 1 >= (45 if first_sent else 60):
                        cut_at = idx + (1 if sep != " " else 0)
                        break
                if cut_at:
                    _emit(buf[:cut_at])
                    buf = buf[cut_at:].lstrip()
                    continue
            break
    if buf.strip():
        _emit(buf)
    return " ".join(full).strip()


def _chat_about(prompt: str, on_sentence=None) -> str:
    if ollama is None:
        raise RuntimeError("ollama is not installed")
    long = _wants_full_answer(prompt)
    stream = ollama.chat(
        model=_chat_model_ready(),
        messages=[
            {"role": "system", "content": _chat_system_for(prompt)},
            *MEM.history()[-4:],
            {"role": "user", "content": prompt},
        ],
        think=False,
        stream=True,
        keep_alive="60m",
        options={
            "temperature": 0.6,
            "num_predict": 280 if long else 80,
            "num_ctx": 2048,
        },
    )
    return _iter_stream_sentences(stream, on_sentence=on_sentence)


def _emit_capabilities(on_sentence=None) -> str:
    """One continuous utterance — avoids 5–10s gaps between tiny TTS calls."""
    text = _CAPABILITIES_FA
    if on_sentence:
        on_sentence(text)
    return text


def run_tool(call, *, confirmed: bool = False):
    name = call.function.name if hasattr(call, "function") else call["name"]
    args = (call.function.arguments if hasattr(call, "function") else call.get("arguments")) or {}
    if isinstance(args, str):
        import json
        try:
            args = json.loads(args)
        except Exception:
            args = {}

    # Print: resolve the real path first, then ask confirmation with the file name
    if name == "print_file_tool" and not confirmed:
        copies = int(args.get("copies", 1) or 1)
        try:
            found = _resolve_path_from_args(args.get("name", ""), args.get("index", 0))
        except EverythingError as e:
            return e.message
        if not found:
            return "فایل را پیدا نکردم."
        pending_args = {"name": str(found), "copies": copies, "index": 0}
        MEM.set_pending("print_file_tool", pending_args,
                        f"پرینت {found.name} به تعداد {copies}")
        return f"مطمئنی؟ پرینت {found.name} به تعداد {copies}. بگو بله یا نه."

    if name in SENSITIVE and not confirmed:
        if name == "close_app_tool":
            summary = f"بستن {args.get('name')}"
        elif name == "sleep_pc_tool":
            summary = "خواباندن سیستم"
        elif name == "shutdown_pc_tool":
            summary = "ری‌استارت سیستم" if args.get("restart") else "خاموش کردن سیستم"
        elif name == "empty_recycle_bin_tool":
            summary = "خالی کردن سطل زباله"
        else:
            summary = f"{name} {args}"
        MEM.set_pending(name, dict(args), summary)
        return f"مطمئنی؟ {summary}. بگو بله یا نه."

    if name == "open_app":
        found = find_app(args.get("name", ""))
        if found:
            spoken, app_id = found
            launch(app_id)
            MEM.set_focus("app", spoken)
            return f"چشم، {spoken} باز شد."
        return "آن برنامه را پیدا نکردم."

    if name == "close_app_tool":
        target = args.get("name", "")
        procs = resolve_close_processes(target)
        if not procs:
            procs = [target.replace(" ", "") + ".exe"]
        if close_app(procs):
            MEM.set_focus("app", target)
            return f"چشم، {target} بسته شد."
        return f"{target} باز نیست."

    if name == "set_volume_tool":
        p = clamp(args.get("level", 0))
        set_volume(p)
        MEM.set_focus("volume", str(p))
        return f"صدا روی {p} درصد تنظیم شد."

    if name == "change_volume":
        p = clamp(get_volume() + int(args.get("delta", 0)))
        set_volume(p)
        MEM.set_focus("volume", str(p))
        return f"صدا روی {p} درصد تنظیم شد."

    if name == "set_brightness_tool":
        p = clamp(args.get("level", 0))
        try:
            set_brightness(p)
            MEM.set_focus("brightness", str(p))
            return f"روشنایی روی {p} درصد تنظیم شد."
        except Exception:
            return "روشنایی این صفحه قابل تنظیم نیست."

    if name == "take_screenshot_tool":
        take_screenshot()
        return "اسکرین‌شات گرفته شد."

    if name == "open_website":
        site = args.get("site", "")
        google(site, lucky=True)
        MEM.set_focus("website", site)
        return f"سایت {site} باز می‌شود."

    if name == "create_file_tool":
        try:
            path = create_file(
                args.get("name", "") or "",
                content=args.get("content", "") or "",
                folder=args.get("folder", "desktop") or "desktop",
                open_after=True,
                file_type=args.get("file_type", "") or args.get("name", "") or "",
            )
            MEM.set_focus("file", path)
            from pathlib import Path as _P
            return f"چشم، فایل {_P(path).name} ساخته شد."
        except Exception as e:
            return f"ساخته نشد: {e}"

    if name == "find_file_tool":
        query = args.get("query", "") or args.get("name", "")
        extension = args.get("extension", "") or ""
        try:
            hits = everything_search(query, max_results=8, extension=extension or None)
        except EverythingError as e:
            return e.message
        if not hits:
            return "چیزی با این مشخصات پیدا نشد."
        paths = [h.full_path for h in hits]
        MEM.set_focus("file", paths[0], hits=paths)
        if len(hits) == 1:
            return f"پیدا شد: {hits[0].name}"
        return format_hits_fa(hits) + " کدوم را می‌خواهی؟ بگو اولی، دومی، …"

    if name == "print_file_tool":
        copies = int(args.get("copies", 1) or 1)
        try:
            found = _resolve_path_from_args(args.get("name", ""), args.get("index", 0))
        except EverythingError as e:
            return e.message
        if not found:
            return "فایل را پیدا نکردم."
        try:
            print_file(found, copies=copies)
            MEM.set_focus("file", str(found), hits=(MEM.focus.extra or {}).get("hits") or [])
            return f"چشم، {found.name} را {copies} بار به پرینتر فرستادم."
        except Exception as e:
            return f"پرینت نشد: {e}"

    if name == "open_file_tool":
        try:
            found = _resolve_path_from_args(args.get("name", ""), args.get("index", 0))
        except EverythingError as e:
            return e.message
        if not found:
            return "فایل را پیدا نکردم."
        try:
            open_path(found)
            MEM.set_focus("file", str(found), hits=(MEM.focus.extra or {}).get("hits") or [])
            return f"چشم، {found.name} باز شد."
        except Exception as e:
            return f"باز نشد: {e}"

    if name == "open_folder_tool":
        try:
            path = open_folder(args.get("folder", "desktop") or "desktop")
            MEM.set_focus("folder", path)
            return "پوشه باز شد."
        except Exception as e:
            return f"پوشه باز نشد: {e}"

    if name == "clipboard_summarize":
        clip = get_clipboard_text()
        if not clip.strip():
            return "کلیپ‌بورد خالی است."
        return _chat_about("این متن کلیپ‌بورد را خلاصه کن:\n" + clip[:6000])

    if name == "clipboard_translate":
        clip = get_clipboard_text()
        if not clip.strip():
            return "کلیپ‌بورد خالی است."
        return _chat_about(
            "اگر متن فارسی است به انگلیسی، وگرنه به فارسی روان ترجمه کن. فقط ترجمه را بده:\n"
            + clip[:6000]
        )

    if name == "read_active_window":
        title = get_active_window_title() or "نامشخص"
        MEM.set_focus("window", title)
        return f"پنجره فعال: {title}"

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
            return "پخش یا توقف انجام شد."
        if action in ("next",):
            media_next()
            return "آهنگ بعدی."
        if action in ("previous", "prev"):
            media_prev()
            return "آهنگ قبلی."
        return "دستور پخش را نفهمیدم."

    if name == "window_control":
        action = (args.get("action") or "").lower()
        if action == "minimize":
            minimize_active()
            return "پنجره کوچک شد."
        if action == "maximize":
            maximize_active()
            return "پنجره بزرگ شد."
        if action == "restore":
            restore_active()
            return "پنجره برگردانده شد."
        return "دستور پنجره را نفهمیدم."

    if name == "get_datetime_info":
        from system_ops import speakable_date, speakable_now, speakable_time
        what = (args.get("what") or "now").lower()
        if what == "time":
            return speakable_time()
        if what == "date":
            return speakable_date()
        return speakable_now()

    if name == "get_battery_info":
        from system_ops import speakable_battery
        return speakable_battery()

    if name == "lock_pc":
        from system_ops import lock_workstation
        return lock_workstation()

    if name == "open_settings_tool":
        from system_ops import open_settings
        return open_settings(args.get("page", "") or "")

    if name == "sleep_pc_tool":
        from system_ops import sleep_pc
        return sleep_pc()

    if name == "shutdown_pc_tool":
        from system_ops import shutdown_pc
        return shutdown_pc(restart=bool(args.get("restart")))

    if name == "empty_recycle_bin_tool":
        from system_ops import empty_recycle_bin
        return empty_recycle_bin()

    if name == "type_text_tool":
        from system_ops import type_into_foreground
        return type_into_foreground(args.get("text", "") or "")

    if name == "web_answer":
        from system_ops import web_lookup
        raw_ans = web_lookup(args.get("query", "") or "")
        # Rephrase to short spoken Persian when the snippet is long/English
        if len(raw_ans) > 220 or any(c.isascii() and c.isalpha() for c in raw_ans[:80]):
            return _chat_about(
                "این نتیجه جستجو را در حداکثر دو جملهٔ کوتاه فارسی روان برای گفتن با صدا خلاصه کن:\n"
                + raw_ans
            )
        return raw_ans

    return None


def _run_focus_hit(it: Intent) -> str:
    class _Call:
        pass

    c = _Call()
    if it.wants_print:
        c.function = type("F", (), {
            "name": "print_file_tool",
            "arguments": {"index": it.ordinal, "copies": 1},
        })()
    else:
        c.function = type("F", (), {
            "name": "open_file_tool",
            "arguments": {"index": it.ordinal},
        })()
    return run_tool(c) or "انجام نشد."


def _run_tools_llm(raw: str, emit) -> str:
    """LLM tool path with ack + fallback to deterministic actions / chat."""
    from actions import handle

    emit("چشم.")
    try:
        msg = think(raw, use_tools=True)
    except Exception:
        MEM.note_tool_failure()
        fast = handle(raw)
        if fast:
            emit(fast)
            return fast
        reply = "الان به مغز وصل نشدم. دوباره بگو."
        emit(reply)
        return reply

    if getattr(msg, "tool_calls", None):
        results = []
        for call in msg.tool_calls:
            out = run_tool(call) or "انجام نشد."
            results.append(out)
            if out == "انجام نشد.":
                MEM.note_tool_failure()
            else:
                MEM.note_tool_ok()
            if MEM.pending:
                break
        reply = " ".join(results)
        emit(reply)
        return reply

    content = (getattr(msg, "content", None) or "").strip()
    if content:
        emit(content)
        return content

    # Model returned nothing useful → keyword actions, then chat
    fast = handle(raw)
    if fast:
        emit(fast)
        return fast
    return _chat_about(raw, on_sentence=emit) or "متوجه نشدم."


def process(text: str, on_sentence=None):
    """
    Brain entry: intent router → fast path / tools / Persian chat.
    on_sentence(str): called as each spoken sentence becomes ready (live TTS).
    """
    from actions import handle
    from audio.tts import stop_speaking

    from asr_fix import fix_asr

    raw = fix_asr((text or "").strip())
    if not raw:
        return None

    def _emit(s: str):
        if s and on_sentence:
            on_sentence(s)

    hits = (MEM.focus.extra or {}).get("hits") or []
    it = classify(raw, has_pending=bool(MEM.pending), has_hits=bool(hits))

    if it.kind == "quit":
        MEM.add_user(raw)
        MEM.add_assistant("خداحافظ")
        MEM.note_turn("quit", "router")
        return QUIT_TOKEN

    if it.kind == "stop":
        stop_speaking()
        reply = "باشه، ساکت شدم."
        MEM.add_user(raw)
        MEM.add_assistant(reply)
        MEM.note_turn("stop", "router")
        _emit(reply)
        return reply

    if it.kind == "confirm_yes" and MEM.pending:
        pending = MEM.pending
        MEM.clear_pending()
        class _Call:
            pass
        c = _Call()
        c.function = type("F", (), {"name": pending.tool_name, "arguments": pending.args})()
        reply = run_tool(c, confirmed=True) or "انجام نشد."
        MEM.add_user(raw)
        MEM.add_assistant(reply)
        MEM.note_turn("confirm_yes", "confirm")
        _emit(reply)
        return reply

    if it.kind == "confirm_no" and MEM.pending:
        MEM.clear_pending()
        reply = "لغو شد."
        MEM.add_user(raw)
        MEM.add_assistant(reply)
        MEM.note_turn("confirm_no", "confirm")
        _emit(reply)
        return reply

    if it.kind == "confirm_wait" and MEM.pending:
        reply = f"منتظرم: {MEM.pending.summary}. بگو بله یا نه."
        MEM.add_user(raw)
        MEM.add_assistant(reply)
        MEM.note_turn("confirm_wait", "confirm")
        _emit(reply)
        return reply

    if it.kind == "focus" and it.ordinal:
        MEM.add_user(raw)
        reply = _run_focus_hit(it)
        MEM.add_assistant(reply)
        MEM.note_turn("focus", "deterministic")
        _emit(reply)
        return reply

    # New clear action cancels a stale confirmation prompt
    if it.kind == "action" and MEM.pending:
        MEM.clear_pending()

    MEM.add_user(raw)

    if it.kind == "capability":
        content = _emit_capabilities(on_sentence=on_sentence)
        MEM.add_assistant(content)
        MEM.note_turn("capability", "canned")
        return content

    if it.kind == "chat":
        content = _chat_about(raw, on_sentence=on_sentence)
        MEM.add_assistant(content or "")
        MEM.note_turn("chat", "chat")
        return content or None

    # ACTION / UNKNOWN — try fast keyword engine before expensive tool LLM
    if it.confidence >= 0.8 or it.kind == "action":
        fast = handle(raw)
        if fast:
            MEM.add_assistant(fast)
            MEM.note_turn(it.kind, "deterministic")
            _emit(fast)
            return fast

    reply = _run_tools_llm(raw, _emit)
    MEM.add_assistant(reply)
    MEM.note_turn(it.kind, "tools")
    return reply


if __name__ == "__main__":
    print(process("یه فایل بساز اسمش demo_mem"))
    print(process("بازش کن"))
