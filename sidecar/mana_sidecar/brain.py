"""OS-agnostic Mana v1.0 brain dispatching platform actions via JSON-RPC tool_call."""

from __future__ import annotations

import logging
import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .asr_fix import fix_asr
from .intent import Intent, classify
from .llm import TOOL_SCHEMAS, LlmProvider
from .memory import Memory
from .protocol import SENSITIVE_TOOLS, ToolResult
from .timers import TimerManager
from .web_and_files import (
    create_file,
    detect_file_type,
    extract_filename_from_persian,
    google_search_url,
    web_lookup,
)

logger = logging.getLogger(__name__)

ToolExecutor = Callable[[str, dict[str, Any], bool], ToolResult]
ConfirmEmitter = Callable[[str, str, dict[str, Any], str, str], None]

SYSTEM_PROMPT = (
    "You are Mana (مانا), a friendly Persian desktop companion and cross-platform voice assistant. "
    "The user speaks Persian. "
    "Default replies: 1-2 short spoken sentences. "
    "If greeting or small talk, DO NOT call tools — answer warmly. "
    "Always reply in spoken Persian only (no English words, no Latin letters, no emoji). "
    "If they ask for a computer action OR a fact from the web, USE tools. "
    "After tools, reply with one short Persian status line only. "
    "Use get_datetime / get_battery for ساعت و تاریخ و باتری. "
    "Use web_answer for دانش عمومی / خبر / «کیه» / «چیه». "
    "Use lock_screen, open_settings, type_text when asked. "
    "close_app/print_file/delete_file/sleep_pc/shutdown_pc/restart_pc/empty_recycle_bin need confirmation. "
    "Resolve pronouns using Recent focus. "
    "Never invent that you completed an action without calling a tool."
)

CAPABILITIES_FA = (
    "من مانا هستم، دستیار صوتی دسکتاپ تو. "
    "می‌تونم برنامه باز و بسته کنم، صدا و نور صفحه رو تنظیم کنم، "
    "فایل بسازم و پیدا کنم و پرینت بگیرم، سایت باز کنم، "
    "اسکرین‌شات و تایمر بذارم، ساعت و باتری بگم، "
    "صفحه رو قفل کنم، تنظیمات سیستم رو باز کنم، "
    "تو پنجره فعال برات تایپ کنم، از وب جواب پیدا کنم، "
    "و باهات حرف بزنم. بگو چی کار کنم."
)

PERSIAN_DIGITS = str.maketrans("۰۱۲۳۴۵۶۷۸۹", "0123456789")

NUMBER_WORDS: dict[str, int] = {
    "صفر": 0,
    "یک": 1,
    "دو": 2,
    "سه": 3,
    "چهار": 4,
    "پنج": 5,
    "شش": 6,
    "هفت": 7,
    "هشت": 8,
    "نه": 9,
    "ده": 10,
    "یازده": 11,
    "دوازده": 12,
    "سیزده": 13,
    "چهارده": 14,
    "پانزده": 15,
    "شانزده": 16,
    "هفده": 17,
    "هجده": 18,
    "نوزده": 19,
    "بیست": 20,
    "سی": 30,
    "چهل": 40,
    "پنجاه": 50,
    "شصت": 60,
    "هفتاد": 70,
    "هشتاد": 80,
    "نود": 90,
    "صد": 100,
}

APP_ALIASES: dict[str, str] = {
    "کروم": "Google Chrome",
    "گوگل کروم": "Google Chrome",
    "chrome": "Google Chrome",
    "google chrome": "Google Chrome",
    "فایرفاکس": "Firefox",
    "firefox": "Firefox",
    "ادج": "Microsoft Edge",
    "مایکروسافت ادج": "Microsoft Edge",
    "edge": "Microsoft Edge",
    "تلگرام": "Telegram",
    "telegram": "Telegram",
    "واتساپ": "WhatsApp",
    "واتس اپ": "WhatsApp",
    "ورد": "Word",
    "وورد": "Word",
    "word": "Word",
    "اکسل": "Excel",
    "excel": "Excel",
    "پاورپوینت": "PowerPoint",
    "وی اس کد": "Visual Studio Code",
    "ویژوال استودیو کد": "Visual Studio Code",
    "vscode": "Visual Studio Code",
    "vs code": "Visual Studio Code",
    "ماشین حساب": "Calculator",
    "calculator": "Calculator",
    "calc": "Calculator",
    "نوت پد": "Notepad",
    "نوتپد": "Notepad",
    "notepad": "Notepad",
    "ترمینال": "Terminal",
    "تنظیمات": "Settings",
    "وی ال سی": "VLC media player",
    "vlc": "VLC media player",
    "دیسکورد": "Discord",
    "اسپاتیفای": "Spotify",
}

OPEN_SHORTCUTS: list[tuple[tuple[str, ...], str, str]] = [
    (("یوتیوب", "youtube"), "YouTube", "https://www.youtube.com"),
]

OPEN_WORDS: tuple[str, ...] = ("باز", "باس", "اجرا")
CLOSE_WORDS: tuple[str, ...] = ("ببند", "ببندش", "ببندید")
FILLER_WORDS: frozenset[str] = frozenset(
    {
        "سایت",
        "وب",
        "رو",
        "را",
        "باز",
        "کن",
        "برو",
        "تو",
        "توی",
        "به",
        "بیار",
        "بالا",
        "یه",
        "یک",
        "لطفا",
        "گوگل",
        "بزن",
        "جستجو",
        "سرچ",
        "کنید",
    }
)


@dataclass(frozen=True)
class BrainReply:
    """Structured output from processing a single utterance or confirmation."""

    reply: str
    intent: str
    should_quit: bool = False
    awaiting_confirm: bool = False


def clamp_percent(value: Any) -> int:
    try:
        n = int(round(float(value)))
    except (TypeError, ValueError):
        n = 0
    return max(0, min(100, n))


def _norm_cmd(text: str) -> str:
    t = fix_asr(text or "")
    t = t.replace("ي", "ی").replace("ك", "ک").replace("\u200c", " ")
    t = re.sub(r"[^\w\s]", " ", t)
    return " ".join(t.split()).lower()


def extract_number(text: str) -> int | None:
    t = (text or "").translate(PERSIAN_DIGITS)
    match = re.search(r"-?\d+", t)
    if match:
        return int(match.group())
    total = 0
    found = False
    for word in t.split():
        if word in NUMBER_WORDS:
            total += NUMBER_WORDS[word]
            found = True
    return total if found else None


def _detect_folder(t: str) -> str:
    for alias, key in (
        ("دسکتاپ", "desktop"),
        ("دکستاپ", "desktop"),
        ("دکستاب", "desktop"),
        ("میز کار", "desktop"),
        ("اسناد", "documents"),
        ("داکیومنت", "documents"),
        ("دانلود", "downloads"),
        ("عکس", "pictures"),
        ("موسیقی", "music"),
        ("ویدیو", "videos"),
    ):
        if alias in t:
            return key
    return "desktop"


def _resolve_app_label(text: str) -> str | None:
    norm = _norm_cmd(text)
    for alias in sorted(APP_ALIASES, key=len, reverse=True):
        if alias.lower() in norm:
            return APP_ALIASES[alias]
    return None


def _extract_query(t: str) -> str:
    return " ".join(w for w in t.split() if w not in FILLER_WORDS).strip()


def _confirm_summary(tool: str, args: dict[str, Any]) -> str:
    if tool == "close_app":
        return f"بستن {args.get('name', 'برنامه')}"
    if tool == "print_file":
        raw_path = str(args.get("path") or args.get("name") or "فایل")
        copies = int(args.get("copies", 1) or 1)
        return f"پرینت {Path(raw_path).name} به تعداد {copies}"
    if tool == "delete_file":
        raw_path = str(args.get("path") or args.get("name") or "فایل")
        return f"حذف {Path(raw_path).name}"
    if tool == "sleep_pc":
        return "خواباندن سیستم"
    if tool == "shutdown_pc":
        return "خاموش کردن سیستم"
    if tool == "restart_pc":
        return "ری‌استارت سیستم"
    if tool == "empty_recycle_bin":
        return "خالی کردن سطل زباله"
    return f"اجرای {tool}"


class ManaBrain:
    """Refactored Mana brain routing Persian utterances to Rust host tools."""

    def __init__(
        self,
        execute_tool: ToolExecutor,
        *,
        llm: LlmProvider | None = None,
        timers: TimerManager | None = None,
        on_confirm_request: ConfirmEmitter | None = None,
        on_stop_speaking: Callable[[], None] | None = None,
        memory: Memory | None = None,
        base_home: Path | None = None,
    ) -> None:
        self.execute_tool = execute_tool
        self.llm = llm
        self.timers = timers or TimerManager()
        self.on_confirm_request = on_confirm_request
        self.on_stop_speaking = on_stop_speaking
        self.memory = memory or Memory()
        self.base_home = base_home

    def _call_host_tool(self, tool: str, args: dict[str, Any], *, confirmed: bool = False) -> ToolResult:
        if tool in SENSITIVE_TOOLS and not confirmed:
            raise PermissionError(f"Sensitive tool '{tool}' requires explicit confirmation")
        result = self.execute_tool(tool, args, confirmed)
        if result.ok:
            self.memory.note_tool_ok()
        else:
            self.memory.note_tool_failure()
        return result

    def _request_confirmation(self, tool: str, args: dict[str, Any], summary_fa: str = "") -> BrainReply:
        confirm_id = f"cfm-{uuid.uuid4().hex[:8]}"
        summary = summary_fa or _confirm_summary(tool, args)
        prompt = f"مطمئنی؟ {summary}. بگو بله یا نه."
        self.memory.set_pending(tool, args, summary, confirm_id=confirm_id)
        if self.on_confirm_request is not None:
            try:
                self.on_confirm_request(confirm_id, tool, dict(args), summary, prompt)
            except Exception:
                logger.exception("on_confirm_request emitter failed")
        return BrainReply(reply=prompt, intent="confirm", awaiting_confirm=True)

    def _focus_context(self) -> str:
        f = self.memory.focus
        pending = f" Pending confirmation: {self.memory.pending.summary}." if self.memory.pending else ""
        hits = (f.extra or {}).get("hits") or []
        hit_line = ""
        if hits:
            names = ", ".join(f"{i + 1}:{Path(p).name}" for i, p in enumerate(hits[:8]))
            hit_line = f" Last search hits: [{names}]."
        if not f.kind:
            return "Recent focus: none." + hit_line + pending
        return f"Recent focus: {f.kind}={f.value}." + hit_line + pending

    def _expand_pronouns(self, text: str) -> str:
        t = text.strip()
        f = self.memory.focus
        hints: list[str] = []
        if f.value and any(w in t for w in ("بازش", "باز کنش", "بازش کن", "همونو", "همینو", "همون")):
            hints.append(f"(focus {f.kind}: {f.value})")
        if f.value and any(w in t for w in ("ببندش", "ببندش کن")):
            hints.append(f"(focus {f.kind}: {f.value})")
        if "صداشو" in t or "صداش" in t:
            hints.append("(system volume)")
        hits = (f.extra or {}).get("hits") or []
        if hits and any(w in t for w in ("اولی", "دومی", "سومی", "چهارمی", "پنجمی")):
            hints.append("(use open_path/print_file with index into Last search hits)")
        return f"{text} {' '.join(hints)}" if hints else text

    def _resolve_hit_path(self, index: int = 0, explicit_path: str = "") -> str | None:
        hits = (self.memory.focus.extra or {}).get("hits") or []
        if index >= 1 and index <= len(hits):
            return str(hits[index - 1])
        if explicit_path:
            return explicit_path
        if self.memory.focus.kind == "file" and self.memory.focus.value:
            return self.memory.focus.value
        return None

    def run_tool(self, name: str, args: dict[str, Any] | None = None, *, confirmed: bool = False) -> BrainReply:
        """Dispatch a tool call by canonical v1.0 name, enforcing confirmation."""
        tool_args = dict(args or {})

        # Enforce confirmation gate for ALL sensitive tools
        if name in SENSITIVE_TOOLS and not confirmed:
            if name == "print_file":
                resolved = self._resolve_hit_path(
                    index=int(tool_args.get("index", 0) or 0),
                    explicit_path=str(tool_args.get("path") or tool_args.get("name") or ""),
                )
                if not resolved:
                    return BrainReply(reply="فایل را پیدا نکردم.", intent="action")
                copies = max(1, min(10, int(tool_args.get("copies", 1) or 1)))
                tool_args = {"path": resolved, "copies": copies}
            elif name == "delete_file":
                resolved = self._resolve_hit_path(
                    index=int(tool_args.get("index", 0) or 0),
                    explicit_path=str(tool_args.get("path") or tool_args.get("name") or ""),
                )
                if not resolved:
                    return BrainReply(reply="فایل را پیدا نکردم.", intent="action")
                tool_args = {"path": resolved}
            return self._request_confirmation(name, tool_args)

        # Sidecar-local tools (no host OS call required)
        if name == "set_timer":
            mins = float(tool_args.get("minutes", 0) or 0)
            secs = float(tool_args.get("seconds", 0) or 0)
            total = mins * 60.0 + secs
            if total <= 0:
                total = 60.0
            msg = str(tool_args.get("message") or "زمان‌سنج تمام شد")
            return BrainReply(reply=self.timers.set_timer(total, message=msg), intent="action")

        if name == "cancel_timers":
            return BrainReply(reply=self.timers.cancel_all(), intent="action")

        if name == "create_file":
            try:
                path = create_file(
                    str(tool_args.get("name") or ""),
                    content=str(tool_args.get("content") or ""),
                    folder=str(tool_args.get("folder") or "desktop"),
                    file_type=str(tool_args.get("file_type") or ""),
                    base_home=self.base_home,
                )
                self.memory.set_focus("file", path)
                self._call_host_tool("open_path", {"path": path}, confirmed=False)
                return BrainReply(reply=f"چشم، فایل {Path(path).name} ساخته شد.", intent="action")
            except Exception as exc:
                return BrainReply(reply=f"ساخته نشد: {exc}", intent="action")

        if name == "web_answer":
            query = str(tool_args.get("query") or "")
            answer, fallback_url = web_lookup(query)
            if fallback_url:
                self._call_host_tool("open_url", {"url": fallback_url}, confirmed=False)
                return BrainReply(reply=answer, intent="action")
            if self.llm and (len(answer) > 220 or any(c.isascii() and c.isalpha() for c in answer[:80])):
                summarized = self._chat_reply(
                    "این نتیجه جستجو را در حداکثر دو جمله کوتاه فارسی روان خلاصه کن:\n" + answer
                )
                if summarized:
                    return BrainReply(reply=summarized, intent="action")
            return BrainReply(reply=answer, intent="action")

        # Host OS tools via JSON-RPC tool_call
        res = self._call_host_tool(name, tool_args, confirmed=confirmed)
        self._update_focus_from_tool(name, tool_args, res)
        return BrainReply(
            reply=res.message_fa or ("انجام شد." if res.ok else "انجام نشد."),
            intent="action",
        )

    def _update_focus_from_tool(self, tool: str, args: dict[str, Any], res: ToolResult) -> None:
        if not res.ok:
            return
        if tool == "open_app" and args.get("name"):
            self.memory.set_focus("app", str(args["name"]))
        elif tool == "close_app" and args.get("name"):
            self.memory.set_focus("app", str(args["name"]))
        elif tool == "set_volume" and "percent" in args:
            self.memory.set_focus("volume", str(args["percent"]))
        elif tool == "change_volume" and res.data and "percent" in res.data:
            self.memory.set_focus("volume", str(res.data["percent"]))
        elif tool == "set_brightness" and "percent" in args:
            self.memory.set_focus("brightness", str(args["percent"]))
        elif tool == "open_url" and args.get("url"):
            self.memory.set_focus("website", str(args["url"]))
        elif tool == "open_folder" and args.get("folder"):
            self.memory.set_focus("folder", str(args["folder"]))
        elif tool == "open_path" and args.get("path"):
            hits = (self.memory.focus.extra or {}).get("hits") or []
            self.memory.set_focus("file", str(args["path"]), hits=hits)
        elif tool == "find_files" and res.data:
            raw_hits = res.data.get("hits") or []
            paths: list[str] = []
            for h in raw_hits:
                if isinstance(h, dict):
                    p = h.get("path") or h.get("full_path")
                    if p:
                        paths.append(str(p))
                elif h:
                    paths.append(str(h))
            if paths:
                self.memory.set_focus("file", paths[0], hits=paths)
        elif tool == "get_active_window" and res.data and res.data.get("title"):
            self.memory.set_focus("window", str(res.data["title"]))

    def handle_confirm_response(self, confirm_id: str, approved: bool) -> BrainReply:
        """Handle confirmation decision from UI button click (or voice)."""
        pending = self.memory.pending
        if pending is None:
            return BrainReply(reply="عملیات در انتظار تایید وجود ندارد.", intent="confirm")
        if confirm_id and pending.confirm_id and confirm_id != pending.confirm_id:
            return BrainReply(reply="این درخواست تایید دیگر معتبر نیست.", intent="confirm")

        self.memory.clear_pending()
        if not approved:
            reply = "لغو شد."
            self.memory.add_assistant(reply)
            self.memory.note_turn("confirm_no", "confirm")
            return BrainReply(reply=reply, intent="confirm_no")

        result = self.run_tool(pending.tool_name, pending.args, confirmed=True)
        self.memory.add_assistant(result.reply)
        self.memory.note_turn("confirm_yes", "confirm")
        return BrainReply(reply=result.reply, intent="confirm_yes")

    def _try_deterministic(self, text: str) -> BrainReply | None:
        t = _norm_cmd(text)
        words = t.split()

        # Clock / date / battery
        if any(w in t for w in ("ساعت چنده", "ساعت چند", "چند ساعت", "ساعت رو بگو")) or (
            "ساعت" in t and any(w in t for w in ("بگو", "چند", "چیه"))
        ):
            return self.run_tool("get_datetime", {"what": "time"})
        if any(w in t for w in ("تاریخ", "امروز چندمه", "چه روزیه", "چه روزی")):
            return self.run_tool("get_datetime", {"what": "date"})
        if "باتری" in t or ("شارژ" in t and "چند" in t):
            return self.run_tool("get_battery", {})

        # Lock screen
        if any(
            w in t
            for w in (
                "قفل کن",
                "قفلش کن",
                "لاک کن",
                "صفحه رو قفل",
                "صفحه قفل",
                "قفل صفحه",
                "سیستم رو قفل",
            )
        ) or ("قفل" in t and any(w in t for w in ("صفحه", "سیستم", "کن"))):
            return self.run_tool("lock_screen", {})

        # Power actions (sensitive)
        if any(w in t for w in ("ری استارت", "ریستارت")):
            return self.run_tool("restart_pc", {})
        if any(w in t for w in ("سیستم رو خاموش", "خاموش کن سیستم", "کامپیوتر رو خاموش")):
            return self.run_tool("shutdown_pc", {})
        if any(w in t for w in ("بخواب", "خواباند", "اسلیپ")):
            return self.run_tool("sleep_pc", {})
        if "سطل زباله" in t:
            return self.run_tool("empty_recycle_bin", {})

        # Settings
        if "تنظیمات" in t and any(w in words for w in OPEN_WORDS + ("بیار", "برو")):
            page = ""
            if "بلوتوث" in t:
                page = "bluetooth"
            elif "وای فای" in t or "wifi" in t:
                page = "wifi"
            elif "صدا" in t:
                page = "sound"
            elif "نمایش" in t or "صفحه" in t:
                page = "display"
            return self.run_tool("open_settings", {"page": page})

        # Timers
        if any(w in t for w in ("تایمر", "یادآور", "آلارم")):
            if any(w in t for w in ("لغو", "کنسل", "ببند", "کنسلش")):
                return self.run_tool("cancel_timers", {})
            n = extract_number(t)
            seconds = 60.0
            if n is not None:
                if "ثانیه" in t:
                    seconds = float(n)
                elif "ساعت" in t:
                    seconds = float(n) * 3600.0
                elif "دقیقه" in t:
                    seconds = float(n) * 60.0
                else:
                    seconds = float(n) * 60.0 if n <= 60 else float(n)
            return self.run_tool("set_timer", {"seconds": seconds})

        # Media control
        if any(w in t for w in ("پخش", "pause", "موزیک", "آهنگ")) and any(
            w in t for w in ("قطع", "ادامه", "پخش", "بعدی", "قبلی", "توقف")
        ):
            if "بعدی" in t:
                return self.run_tool("media_control", {"action": "next"})
            if "قبلی" in t:
                return self.run_tool("media_control", {"action": "previous"})
            return self.run_tool("media_control", {"action": "play_pause"})

        # Window control
        if any(w in t for w in ("کوچک کن", "مینیمایز")):
            return self.run_tool("window_control", {"action": "minimize"})
        if any(w in t for w in ("بزرگ کن", "ماکسیمایز")):
            return self.run_tool("window_control", {"action": "maximize"})

        # Active window
        if "پنجره فعال" in t:
            return self.run_tool("get_active_window", {})

        # Clipboard summarize / translate
        if "کلیپ بورد" in t or "کلیپبورد" in t:
            res = self._call_host_tool("get_clipboard", {}, confirmed=False)
            clip = str((res.data or {}).get("text") or "").strip()
            if not clip:
                return BrainReply(reply="کلیپ‌بورد خالی است.", intent="action")
            if self.llm and "خلاصه" in t:
                return BrainReply(
                    reply=self._chat_reply("این متن را خلاصه کن:\n" + clip[:6000]),
                    intent="action",
                )
            if self.llm and "ترجمه" in t:
                return BrainReply(
                    reply=self._chat_reply("ترجمه کن، فقط ترجمه را بده:\n" + clip[:6000]),
                    intent="action",
                )
            return BrainReply(reply=clip[:250], intent="action")

        # Pronoun resolution against recent focus
        if self.memory.focus.value and any(w in t for w in ("بازش کن", "بازش", "همونو باز")):
            if self.memory.focus.kind == "file":
                return self.run_tool("open_path", {"path": self.memory.focus.value})
            if self.memory.focus.kind == "app":
                return self.run_tool("open_app", {"name": self.memory.focus.value})
            if self.memory.focus.kind == "folder":
                return self.run_tool("open_folder", {"folder": self.memory.focus.value})
        if self.memory.focus.value and "ببندش" in t and self.memory.focus.kind == "app":
            return self.run_tool("close_app", {"name": self.memory.focus.value})

        # Files: create / print / delete / find / open folder
        create_intent = any(
            w in t for w in ("بساز", "بسازید", "ایجاد", "درست کن", "بسازش", "بزار", "بذار", "بگذار")
        ) and any(
            w in t for w in ("فایل", "ورد", "وورد", "اکسل", "پی دی اف", "پاورپوینت", "سند")
        )
        if create_intent:
            name = extract_filename_from_persian(text) or ""
            folder = _detect_folder(t)
            ftype = detect_file_type(t)
            return self.run_tool(
                "create_file",
                {"name": name, "folder": folder, "file_type": ftype or t},
            )

        if any(w in t for w in ("پرینت", "چاپ")):
            name = extract_filename_from_persian(text)
            if name:
                return self.run_tool("print_file", {"path": name, "copies": 1})
            if self.memory.focus.kind == "file" and self.memory.focus.value:
                return self.run_tool("print_file", {"path": self.memory.focus.value, "copies": 1})
            return BrainReply(reply="بگو کدام فایل را پرینت کنم.", intent="action")

        if any(w in t for w in ("حذف", "پاک کن")) and "فایل" in t:
            name = extract_filename_from_persian(text)
            target = name or (self.memory.focus.value if self.memory.focus.kind == "file" else "")
            if not target:
                return BrainReply(reply="بگو کدام فایل را حذف کنم.", intent="action")
            return self.run_tool("delete_file", {"path": target})

        if "پیدا کن" in t and any(w in t for w in ("فایل", "سند", "پی دی اف", "ورد", "اکسل")):
            query = _extract_query(t.replace("پیدا", "").replace("فایل", ""))
            return self.run_tool("find_files", {"query": query or text})

        if any(w in t for w in ("پوشه", "فولدر")) and any(w in words for w in OPEN_WORDS):
            return self.run_tool("open_folder", {"folder": _detect_folder(t)})

        # Volume
        if "صدا" in t or "ولوم" in t:
            if any(w in t for w in ("بی صدا", "میوت", "قطع")):
                return self.run_tool("toggle_mute", {})
            n = extract_number(t)
            more = any(w in t for w in ("زیاد", "بلند", "بیشتر", "بالا"))
            less = any(w in t for w in ("کم", "آهسته", "کمتر", "پایین"))
            if more or less:
                step = n if n is not None else 10
                delta = step if more else -step
                return self.run_tool("change_volume", {"delta": delta})
            if n is not None:
                return self.run_tool("set_volume", {"percent": clamp_percent(n)})

        # Brightness
        if "روشنایی" in t or "نور" in t:
            n = extract_number(t)
            more = any(w in t for w in ("زیاد", "بیشتر", "بالا"))
            less = any(w in t for w in ("کم", "کمتر", "پایین"))
            if more or less:
                cur = self._call_host_tool("get_brightness", {}, confirmed=False)
                current_val = int((cur.data or {}).get("percent", 50))
                step = n if n is not None else 10
                return self.run_tool(
                    "set_brightness",
                    {"percent": clamp_percent(current_val + (step if more else -step))},
                )
            if n is not None:
                return self.run_tool("set_brightness", {"percent": clamp_percent(n)})

        # Screenshot
        if "اسکرین" in t or "عکس از صفحه" in t:
            return self.run_tool("take_screenshot", {})

        # Websites / web search
        if "سایت" in words:
            query = _extract_query(t)
            if query:
                return self.run_tool("open_url", {"url": google_search_url(query, lucky=True)})

        if "جستجو" in words or "سرچ" in words:
            query = _extract_query(t)
            if query:
                return self.run_tool("open_url", {"url": google_search_url(query, lucky=False)})

        # Close app (SENSITIVE -> confirmation flow!)
        if any(w in words for w in CLOSE_WORDS):
            label = _resolve_app_label(t)
            if label:
                return self.run_tool("close_app", {"name": label})

        # Open app / shortcut
        if any(w in words for w in OPEN_WORDS):
            label = _resolve_app_label(t)
            if label:
                return self.run_tool("open_app", {"name": label})
            for aliases, name_label, url in OPEN_SHORTCUTS:
                if any(a in t for a in aliases):
                    res = self._call_host_tool("open_url", {"url": url}, confirmed=False)
                    if res.ok:
                        self.memory.set_focus("website", name_label)
                    return BrainReply(reply=res.message_fa or f"چشم، {name_label} باز شد.", intent="action")

        return None

    def _run_focus_hit(self, it: Intent) -> BrainReply:
        if it.wants_print:
            return self.run_tool("print_file", {"index": it.ordinal, "copies": 1})
        path = self._resolve_hit_path(index=it.ordinal or 0)
        if not path:
            return BrainReply(reply="فایل را پیدا نکردم.", intent="focus")
        return self.run_tool("open_path", {"path": path})

    def _chat_reply(self, prompt: str) -> str:
        if self.llm is None:
            return "الان به مدل گفتگو متصل نیستم."
        try:
            resp = self.llm.chat(
                [
                    {
                        "role": "system",
                        "content": (
                            "تو مانا هستی؛ دوست صمیمی. فقط فارسی، حداکثر دو جمله کوتاه. "
                            "ایموجی و حروف انگلیسی نگذار."
                        ),
                    },
                    *self.memory.history()[-4:],
                    {"role": "user", "content": prompt},
                ],
                use_chat_model=True,
                temperature=0.6,
                max_tokens=100,
            )
            return resp.content.strip() or "متوجه نشدم."
        except Exception:
            logger.exception("LLM chat failed")
            return "الان به مدل گفتگو وصل نشدم. دوباره بگو."

    def _run_tools_llm(self, raw: str) -> BrainReply:
        if self.llm is None:
            return BrainReply(reply="این دستور را هنوز بلد نیستم.", intent="action")
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT + "\n" + self._focus_context()},
            *self.memory.history()[-8:],
            {"role": "user", "content": self._expand_pronouns(raw)},
        ]
        try:
            resp = self.llm.chat(
                messages,
                tools=TOOL_SCHEMAS,
                use_chat_model=False,
                temperature=0.0,
                max_tokens=96,
            )
        except Exception:
            logger.exception("LLM tool call failed")
            return BrainReply(reply="الان به مغز وصل نشدم. دوباره بگو.", intent="action")

        if resp.tool_calls:
            replies: list[str] = []
            awaiting = False
            for tc in resp.tool_calls:
                br = self.run_tool(tc.name, tc.arguments, confirmed=False)
                replies.append(br.reply)
                if br.awaiting_confirm:
                    awaiting = True
                    break
            return BrainReply(
                reply=" ".join(r for r in replies if r).strip(),
                intent="confirm" if awaiting else "action",
                awaiting_confirm=awaiting,
            )

        if resp.content:
            return BrainReply(reply=resp.content, intent="chat")

        return BrainReply(reply=self._chat_reply(raw), intent="chat")

    def process(self, text: str) -> BrainReply:
        """Process a single Persian utterance and return a structured BrainReply."""
        raw = fix_asr((text or "").strip())
        if not raw:
            return BrainReply(reply="", intent="unknown")

        hits = (self.memory.focus.extra or {}).get("hits") or []
        it = classify(raw, has_pending=bool(self.memory.pending), has_hits=bool(hits))

        if it.kind == "quit":
            self.memory.add_user(raw)
            self.memory.add_assistant("خداحافظ.")
            self.memory.note_turn("quit", "router")
            return BrainReply(reply="خداحافظ.", intent="quit", should_quit=True)

        if it.kind == "stop":
            if self.on_stop_speaking is not None:
                try:
                    self.on_stop_speaking()
                except Exception:
                    pass
            reply = "باشه، ساکت شدم."
            self.memory.add_user(raw)
            self.memory.add_assistant(reply)
            self.memory.note_turn("stop", "router")
            return BrainReply(reply=reply, intent="stop")

        if it.kind == "confirm_yes" and self.memory.pending:
            self.memory.add_user(raw)
            return self.handle_confirm_response(self.memory.pending.confirm_id, True)

        if it.kind == "confirm_no" and self.memory.pending:
            self.memory.add_user(raw)
            return self.handle_confirm_response(self.memory.pending.confirm_id, False)

        if it.kind == "confirm_wait" and self.memory.pending:
            reply = f"منتظرم: {self.memory.pending.summary}. بگو بله یا نه."
            self.memory.add_user(raw)
            self.memory.add_assistant(reply)
            self.memory.note_turn("confirm_wait", "confirm")
            return BrainReply(reply=reply, intent="confirm_wait", awaiting_confirm=True)

        if it.kind == "focus" and it.ordinal:
            self.memory.add_user(raw)
            br = self._run_focus_hit(it)
            self.memory.add_assistant(br.reply)
            self.memory.note_turn("focus", "deterministic")
            return br

        # Clear stale confirmation when the user issues a fresh action.
        if it.kind == "action" and self.memory.pending:
            self.memory.clear_pending()

        self.memory.add_user(raw)

        if it.kind == "capability":
            self.memory.add_assistant(CAPABILITIES_FA)
            self.memory.note_turn("capability", "canned")
            return BrainReply(reply=CAPABILITIES_FA, intent="capability")

        if it.kind == "chat":
            content = self._chat_reply(raw)
            self.memory.add_assistant(content)
            self.memory.note_turn("chat", "chat")
            return BrainReply(reply=content, intent="chat")

        fast = self._try_deterministic(raw)
        if fast is not None:
            self.memory.add_assistant(fast.reply)
            self.memory.note_turn(fast.intent, "deterministic")
            return fast

        br = self._run_tools_llm(raw)
        self.memory.add_assistant(br.reply)
        self.memory.note_turn(br.intent, "tools")
        return br
