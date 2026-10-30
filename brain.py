import re
from pathlib import Path

import ollama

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
    "You are Mana (مانا), a friendly Persian companion AND Windows voice assistant. "
    "The user speaks Persian. "
    "Default replies: 1–2 short spoken sentences. "
    "If they ask for a FULL explanation (کامل، مفصل، جزئیات), answer fully in clear Persian "
    "with short sentences (so speech can start early). "
    "If greeting or small talk, DO NOT call tools — answer warmly. "
    "Always reply in spoken Persian only (no English words, no Latin letters, no emoji). "
    "Prefer colloquial forms: می‌خوام، اینو، بازش کن — easy for text-to-speech. "
    "If they ask for a computer action, use tools. You may call multiple tools in one turn. "
    "After tools, reply with one short Persian status line only. "
    "Resolve pronouns using Recent focus («بازش کن», «همونو پرینت بگیر», «اولی»). "
    "find_file uses Everything. Creating files: name = spoken title only; "
    "ورد/وورد→file_type=docx, اکسل→xlsx; دکستاپ/دکستاب→folder=desktop. "
    "print_file needs confirmation. Convert Persian numbers to digits. "
    "Never invent that you completed an action without calling a tool."
)

# Greetings / hangout — route to chat model without tools (never the slow tools path)
_CHAT_MARKERS = (
    "سلام", "درود", "چطوری", "چطوره", "خوبی", "خوبید", "احوال", "حالت",
    "چه خبر", "صبح بخیر", "شب بخیر", "ممنون", "مرسی", "عاشقتم", "دوست دارم",
    "حرف بزن", "گپ بزن", "صحبت", "کی هستی", "اسمت چیه", "معارفه",
    "قابلیت", "چی بلدی", "چه کارا", "چه کارهایی", "کارهایی که", "کارایی که",
    "دستور", "کمکم کن چی", "میتونی انجام", "می‌تونی انجام", "چیکارا", "چی کارا",
)

# Instant spoken answer — no Ollama wait for «چه کار می‌تونی بکنی»
_CAPABILITIES_FA = (
    "من مانا هستم. "
    "می‌تونم برنامه‌ها رو باز یا ببندم. "
    "صدا و روشنایی صفحه رو تنظیم کنم. "
    "فایل بسازم، پیدا کنم، باز کنم یا پرینت بگیرم. "
    "سایت باز کنم، اسکرین‌شات بگیرم، تایمر بذارم، "
    "و باهات حرف بزنم. بگو چی کار کنم."
)

SENSITIVE = {"close_app_tool", "print_file_tool", "delete_file_tool"}

# Returned by process() so main can exit Mana for real
QUIT_TOKEN = "__MANA_QUIT__"

# Close Mana itself. Do NOT use short stems like «تمام» — matches «تمامی» and kills sessions.
_QUIT_EXACT = {
    "بستش", "ببندش", "بستشو", "ببندشو", "بسته شو", "ببند",
    "خاموش", "خاموش شو", "خاموش شد", "خاموششو", "خاموششد", "خاموشش", "خاموش بشو",
    "خروج", "خداحافظ", "خدا حافظ", "خدانگهدار", "خدا نگهدار",
    "مانا رو ببند", "برنامه رو ببند", "خودت رو ببند", "خودتو ببند", "خودت را ببند",
    "از برنامه خارج", "خروج از مانا", "برو کنار",
}
# Multi-word / clear phrases only (substring OK because they are specific)
_QUIT_PHRASES = (
    "خاموش شو", "خاموشش کن", "خاموش بشو", "خاموش شد",
    "بسته شو", "ببندش کن",
    "خودت رو ببند", "خودتو ببند", "خودت را ببند",
    "مانا رو ببند", "برنامه رو ببند", "از برنامه خارج", "خروج از مانا",
    "خداحافظ", "خدا حافظ", "خدانگهدار", "خدا نگهدار", "برو کنار",
)


YES = {"بله", "آره", "آری", "بلی", "yes", "y", "ok", "okay", "باشه", "حتما", "انجام بده", "مطمئنم"}
NO = {"نه", "نخیر", "no", "n", "لغو", "بیخیال", "نکن", "صرف نظر"}


def wants_quit(text: str) -> bool:
    t = (text or "").strip().lower()
    if not t:
        return False
    t = t.strip("۔.!?؟،, ").strip()
    compact = t.replace(" ", "").replace("‌", "")
    # Closing another app is not quitting Mana
    if any(a in t for a in ("کروم", "تلگرام", "ورد", "اکسل", "نوت پد", "پنجره", "فایل", "سایت")):
        if "مانا" not in t and "برنامه" not in t and "خودت" not in t:
            return False
    # Whole utterance must be a quit command (avoids «تمامی …» false positive)
    if t in _QUIT_EXACT or compact in {x.replace(" ", "").replace("‌", "") for x in _QUIT_EXACT}:
        return True
    # Short session utterances only
    if len(t) <= 16 and any(p in t for p in _QUIT_PHRASES):
        return True
    if compact in ("چاربیس", "خداحافط", "خداحافظ"):
        return True
    return False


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


TOOLS = [
    open_app, close_app_tool, set_volume_tool, change_volume,
    set_brightness_tool, take_screenshot_tool, open_website,
    create_file_tool, find_file_tool, print_file_tool, open_file_tool, open_folder_tool,
    clipboard_summarize, clipboard_translate, read_active_window,
    set_timer_tool, cancel_timers_tool, media_control, window_control,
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
    t = text.strip()
    mapping = {
        "اولی": 1, "اولین": 1, "یکی": 1,
        "دومی": 2, "دومین": 2,
        "سومی": 3, "سومین": 3,
        "چهارمی": 4, "پنجمی": 5,
    }
    for word, idx in mapping.items():
        if word in t:
            return idx
    return None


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


def think(text: str, use_tools: bool = True):
    messages = [
        {"role": "system", "content": SYSTEM + "\n" + _focus_context()},
        *MEM.history()[-8:],
        {"role": "user", "content": _expand_pronouns(text)},
    ]
    kwargs = {
        "model": MODEL if use_tools else CHAT_MODEL,
        "messages": messages,
        "think": False,
        "keep_alive": "60m",
        "options": {
            "temperature": 0 if use_tools else 0.6,
            # Tool turns should be short (name + args), not essays
            "num_predict": 96 if use_tools else 120,
            "num_ctx": 4096,
        },
    }
    if use_tools:
        kwargs["tools"] = TOOLS
    r = ollama.chat(**kwargs)
    return r.message


def warm_brain():
    """Keep the chat model loaded so the first reply is not cold-start slow."""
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


def _is_capability_question(text: str) -> bool:
    t = (text or "").strip()
    ask = any(w in t for w in (
        "قابلیت", "چی بلدی", "چه کار", "کارهایی", "کارایی", "دستور",
        "چیکار", "چی کار", "میتونی", "می‌تونی", "بلدی",
    ))
    want_list = any(w in t for w in (
        "بگو", "توضیح", "ببین", "چیه", "کامل", "تمامی", "لیست", "چی هست",
    ))
    return ask and want_list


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


def _looks_like_chat(text: str) -> bool:
    t = text.strip().lower()
    if _is_capability_question(t):
        return True
    if any(m in t for m in _CHAT_MARKERS):
        actionish = ("باز کن", "ببند", "بساز", "پرینت", "جستجو", "صدا رو", "روشنایی")
        if any(a in t for a in actionish):
            return False
        return True
    if _wants_full_answer(t) and not any(
        a in t for a in ("باز کن", "ببند", "بساز", "پرینت", "فایل")
    ):
        return True
    return False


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
        summary = f"بستن {args.get('name')}" if name == "close_app_tool" else f"{name} {args}"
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
        return "لغو شد."
    return f"منتظرم: {MEM.pending.summary}. بگو بله یا نه."


def process(text: str, on_sentence=None):
    """
    Brain entry: memory, confirmation, multi-tool plans, Persian chat.
    on_sentence(str): called as each spoken sentence becomes ready (live TTS).
    """
    from audio.tts import stop_speaking

    raw = (text or "").strip()
    if not raw:
        return None

    def _emit(s: str):
        if s and on_sentence:
            on_sentence(s)

    if wants_quit(raw):
        MEM.add_user(raw)
        MEM.add_assistant("خداحافظ")
        return QUIT_TOKEN

    # Hard stop / barge-in phrase even outside TTS
    if any(w in raw for w in ("بس کن", "ساکت شو", "قطع کن", "دیگه حرف نزن")):
        stop_speaking()
        reply = "باشه، ساکت شدم."
        _emit(reply)
        return reply

    confirmed = _handle_confirmation(raw)
    if confirmed is not None:
        MEM.add_user(raw)
        MEM.add_assistant(confirmed)
        _emit(confirmed)
        return confirmed

    # Fast path: «اولی رو باز کن» / «دومی رو پرینت بگیر» using last Everything hits
    ord_idx = _ordinal_index(raw)
    hits = (MEM.focus.extra or {}).get("hits") or []
    if ord_idx and hits and ord_idx <= len(hits):
        MEM.add_user(raw)
        if any(w in raw for w in ("پرینت", "چاپ")):
            copies = 1
            class _Call:
                pass
            c = _Call()
            c.function = type("F", (), {
                "name": "print_file_tool",
                "arguments": {"index": ord_idx, "copies": copies},
            })()
            reply = run_tool(c) or "انجام نشد."
        else:
            class _Call:
                pass
            c = _Call()
            c.function = type("F", (), {
                "name": "open_file_tool",
                "arguments": {"index": ord_idx},
            })()
            reply = run_tool(c) or "انجام نشد."
        MEM.add_assistant(reply)
        _emit(reply)
        return reply

    MEM.add_user(raw)

    # «چه کار می‌تونی بکنی» — instant canned answer (no 30s Ollama+tools wait)
    if _is_capability_question(raw):
        content = _emit_capabilities(on_sentence=on_sentence)
        MEM.add_assistant(content)
        return content

    # Social / hangout path — stream sentences for live speech
    if _looks_like_chat(raw):
        content = _chat_about(raw, on_sentence=on_sentence)
        MEM.add_assistant(content or "")
        return content or None

    # Acknowledge immediately while the (slow) tool model runs
    _emit("چشم.")

    msg = think(raw, use_tools=True)

    if msg.tool_calls:
        results = []
        for call in msg.tool_calls:
            results.append(run_tool(call) or "انجام نشد.")
            if MEM.pending:
                break
        reply = " ".join(results)
        MEM.add_assistant(reply)
        _emit(reply)
        return reply

    content = (msg.content or "").strip()
    if not content:
        content = _chat_about(raw, on_sentence=on_sentence)
    else:
        _emit(content)
    MEM.add_assistant(content or "")
    return content or None


if __name__ == "__main__":
    print(process("یه فایل بساز اسمش demo_mem"))
    print(process("بازش کن"))
