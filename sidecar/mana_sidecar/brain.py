"""OS-agnostic Mana v1.0 brain dispatching platform actions via JSON-RPC tool_call."""

from __future__ import annotations

import logging
import re
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .asr_fix import fix_asr
from .intent import Intent, classify
from .llm import TOOL_SCHEMAS, LlmProvider, merge_tool_schemas
from .mcp_client import McpCancelledError, McpManager
from .memory import Memory
from .protocol import SENSITIVE_TOOLS, ToolResult
from .timers import TimerManager
from .vision import (
    GuiActionPlan,
    VisionCancelledError,
    VisionEngine,
    VisualAnnotationSpec,
    classify_risk,
    is_visual_guide_question,
)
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
VisualAnnotationEmitter = Callable[..., None]

SYSTEM_PROMPT = (
    "You are Mana (مانا), a friendly Persian desktop companion and cross-platform voice assistant. "
    "The user speaks Persian. "
    "Default replies: 1-2 short spoken sentences. "
    "If greeting or small talk, DO NOT call tools — answer warmly. "
    "Always reply in spoken Persian only (no English words, no Latin letters, no emoji). "
    "If they ask for a computer action OR a fact from the web, USE tools. "
    "Prefer native OS tools first. Use describe_screen / guide_on_screen ONLY when the user asks "
    "about what is on screen or where an element is. Use gui_click / gui_scroll / gui_key_combo "
    "ONLY when native OS tools cannot perform the GUI interaction. "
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
    if tool == "click_at":
        return f"کلیک روی مختصات ({args.get('x', 0)}, {args.get('y', 0)})"
    if tool == "press_key_combo":
        keys = args.get("keys") or []
        combo = "+".join(str(k) for k in keys) if isinstance(keys, list) else str(keys)
        return f"فشردن کلید ترکیبی {combo}"
    if tool.startswith("mcp__"):
        return f"اجرای ابزار {tool}"
    return f"اجرای {tool}"


_KEY_NAME_MAP: dict[str, str] = {
    "کنترل": "ctrl",
    "کنتورل": "ctrl",
    "ctrl": "ctrl",
    "control": "ctrl",
    "آلت": "alt",
    "الت": "alt",
    "alt": "alt",
    "شیفت": "shift",
    "shift": "shift",
    "سوپر": "super",
    "ویندوز": "super",
    "win": "super",
    "super": "super",
    "اینتر": "enter",
    "enter": "enter",
    "اسکیپ": "escape",
    "escape": "escape",
    "esc": "escape",
    "تب": "tab",
    "tab": "tab",
    "اسپیس": "space",
    "فاصله": "space",
    "space": "space",
    "بک اسپیس": "backspace",
    "backspace": "backspace",
    "دیلیت": "delete",
    "delete": "delete",
    "اف ۱": "f1",
    "اف ۲": "f2",
    "اف ۳": "f3",
    "اف ۴": "f4",
    "اف ۵": "f5",
    "اف ۶": "f6",
    "اف ۷": "f7",
    "اف ۸": "f8",
    "اف ۹": "f9",
    "اف ۱۰": "f10",
    "اف ۱۱": "f11",
    "اف ۱۲": "f12",
    "سی": "c",
    "وی": "v",
    "ایکس": "x",
    "زد": "z",
    "اس": "s",
    "ای": "a",
    "اف": "f",
    "دبلیو": "w",
    "تی": "t",
    "کیو": "q",
    "ال": "l",
}


def _parse_key_combo(text: str) -> list[str]:
    """Parse a key combination like 'Ctrl+C', 'Alt+F4', or 'کنترل سی' into normalized keys."""
    raw = (text or "").translate(PERSIAN_DIGITS)
    # First check explicit ASCII/plus notation like Ctrl+Shift+T or Alt+F4
    plus_match = re.search(
        r"([A-Za-z0-9]+(?:\s*\+\s*[A-Za-z0-9]+)+)",
        raw,
    )
    if plus_match:
        parts = [p.strip().lower() for p in plus_match.group(1).split("+") if p.strip()]
        return [_KEY_NAME_MAP.get(p, p) for p in parts]

    norm = _norm_cmd(raw)
    for prefix in ("کلید ترکیبی", "ترکیب کلید", "کلیدهای", "کلید", "بزن", "فشار بده", "رو"):
        norm = norm.replace(prefix, " ")
    norm = re.sub(r"اف\s+(\d+)", r"f\1", norm)
    tokens = [tok for tok in norm.split() if tok]
    keys: list[str] = []
    for tok in tokens:
        mapped = _KEY_NAME_MAP.get(tok)
        if mapped:
            keys.append(mapped)
        elif re.fullmatch(r"f(?:[1-9]|1[0-2])", tok) or (len(tok) == 1 and tok.isascii() and tok.isalnum()):
            keys.append(tok)
    return keys


def _spec_to_annotation_item(
    spec: VisualAnnotationSpec,
    *,
    screen_width: int = 0,
    screen_height: int = 0,
    request_id: str | None = None,
    action_summary: str | None = None,
    risk_level: str | None = None,
    kind_override: str | None = None,
    color_override: str | None = None,
) -> dict[str, Any]:
    """Convert a VisionEngine VisualAnnotationSpec into the IPC VisualAnnotationItem dict."""
    sw = int(spec.screen_width or screen_width or 0)
    sh = int(spec.screen_height or screen_height or 0)
    return {
        "id": str(spec.id),
        "kind": str(kind_override or spec.kind),
        "x": float(spec.x),
        "y": float(spec.y),
        "width": float(spec.width) if spec.width else None,
        "height": float(spec.height) if spec.height else None,
        "screen_width": sw,
        "screen_height": sh,
        "normalized": False,
        "label": spec.label or None,
        "color": color_override or spec.color or None,
        "duration_ms": spec.duration_ms,
        "request_id": request_id,
        "action_summary": action_summary,
        "risk_level": risk_level,
    }


def _is_cancelled(cancel_event: threading.Event | None) -> bool:
    return cancel_event is not None and cancel_event.is_set()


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
        vision: VisionEngine | None = None,
        mcp: McpManager | None = None,
        on_visual_annotation: VisualAnnotationEmitter | None = None,
    ) -> None:
        self.execute_tool = execute_tool
        self.llm = llm
        self.timers = timers or TimerManager()
        self.on_confirm_request = on_confirm_request
        self.on_stop_speaking = on_stop_speaking
        self.memory = memory or Memory()
        self.base_home = base_home
        self.vision = vision
        self.mcp = mcp
        self.on_visual_annotation = on_visual_annotation
        self._pending_has_annotation = False

    def _emit_annotations(
        self,
        op: str,
        annotations: list[dict[str, Any]] | None = None,
        *,
        clear_ids: list[str] | None = None,
        screen_width: int | None = None,
        screen_height: int | None = None,
    ) -> None:
        if self.on_visual_annotation is None:
            return
        try:
            self.on_visual_annotation(
                op,
                list(annotations or []),
                clear_ids,
                screen_width,
                screen_height,
            )
        except Exception:
            logger.exception("on_visual_annotation emitter failed")

    def clear_visual_annotations(self) -> None:
        """Clear any active visual guide or dry-run overlay annotations."""
        self._pending_has_annotation = False
        self._emit_annotations("clear", [])

    def cancel_pending_confirmation(self, *, clear_annotations: bool = True) -> bool:
        """Cancel any pending confirmation request; returns True if one was active."""
        had_pending = self.memory.pending is not None
        had_ann = self._pending_has_annotation
        self.memory.clear_pending()
        self._pending_has_annotation = False
        if clear_annotations and had_ann:
            self._emit_annotations("clear", [])
        return had_pending

    def _dry_run_enabled(self) -> bool:
        if self.vision is None:
            return True
        return bool(self.vision.config.dry_run_gui_actions)

    def _call_host_tool(self, tool: str, args: dict[str, Any], *, confirmed: bool = False) -> ToolResult:
        if tool in SENSITIVE_TOOLS and not confirmed:
            raise PermissionError(f"Sensitive tool '{tool}' requires explicit confirmation")
        result = self.execute_tool(tool, args, confirmed)
        if result.ok:
            self.memory.note_tool_ok()
        else:
            self.memory.note_tool_failure()
        return result

    def _request_confirmation(
        self,
        tool: str,
        args: dict[str, Any],
        summary_fa: str = "",
        *,
        confirm_id: str | None = None,
        is_dry_run: bool = False,
    ) -> BrainReply:
        cid = confirm_id or f"cfm-{uuid.uuid4().hex[:8]}"
        summary = summary_fa or _confirm_summary(tool, args)
        prompt = f"مطمئنی؟ {summary}. بگو بله یا نه."
        self.memory.set_pending(tool, args, summary, confirm_id=cid)
        self._pending_has_annotation = is_dry_run
        if self.on_confirm_request is not None:
            try:
                self.on_confirm_request(cid, tool, dict(args), summary, prompt)
            except Exception:
                logger.exception("on_confirm_request emitter failed")
        return BrainReply(reply=prompt, intent="confirm", awaiting_confirm=True)

    def _request_gui_dry_run_confirm(
        self,
        host_tool: str,
        host_args: dict[str, Any],
        *,
        label_fa: str,
        risk_level: str,
        x: int = 0,
        y: int = 0,
        width: int = 0,
        height: int = 0,
        screen_width: int = 0,
        screen_height: int = 0,
        spec: VisualAnnotationSpec | None = None,
    ) -> BrainReply:
        confirm_id = f"cfm-dry-{uuid.uuid4().hex[:8]}"
        color = "#f59e0b" if risk_level == "high" else "#38bdf8"
        if spec is not None:
            item = _spec_to_annotation_item(
                spec,
                screen_width=screen_width,
                screen_height=screen_height,
                request_id=confirm_id,
                action_summary=label_fa,
                risk_level=risk_level,
                kind_override="dry_run_click",
                color_override=color,
            )
        else:
            item = {
                "id": f"dry-{uuid.uuid4().hex[:8]}",
                "kind": "dry_run_click",
                "x": float(x),
                "y": float(y),
                "width": float(width) if width else None,
                "height": float(height) if height else None,
                "screen_width": int(screen_width or 0),
                "screen_height": int(screen_height or 0),
                "normalized": False,
                "label": label_fa or None,
                "color": color,
                "duration_ms": None,
                "request_id": confirm_id,
                "action_summary": label_fa,
                "risk_level": risk_level,
            }
        self._emit_annotations(
            "show",
            [item],
            screen_width=screen_width or None,
            screen_height=screen_height or None,
        )
        return self._request_confirmation(
            host_tool,
            host_args,
            summary_fa=label_fa,
            confirm_id=confirm_id,
            is_dry_run=True,
        )

    def _gather_screen_context(
        self,
        *,
        cancel_event: threading.Event | None = None,
    ) -> tuple[str | None, dict[str, Any] | None, int, int]:
        """Collect UI tree and screenshot from host gracefully; tolerate partial failure."""
        ui_tree: dict[str, Any] | None = None
        screenshot_b64: str | None = None
        sw = 0
        sh = 0

        if _is_cancelled(cancel_event):
            raise VisionCancelledError("Cancelled before screen context capture")

        try:
            tree_res = self._call_host_tool(
                "inspect_ui_tree",
                {"max_depth": 6, "max_elements": 150},
                confirmed=False,
            )
            if tree_res.ok and isinstance(tree_res.data, dict):
                ui_tree = tree_res.data
                sw = int(ui_tree.get("screen_width") or 0)
                sh = int(ui_tree.get("screen_height") or 0)
        except Exception:
            logger.debug("inspect_ui_tree failed; continuing without UI tree", exc_info=True)

        if _is_cancelled(cancel_event):
            raise VisionCancelledError("Cancelled before screenshot capture")

        try:
            cap_res = self._call_host_tool("capture_screen", {}, confirmed=False)
            if cap_res.ok and isinstance(cap_res.data, dict):
                raw_b64 = cap_res.data.get("png_base64") or cap_res.data.get("image_base64")
                if isinstance(raw_b64, str) and raw_b64.strip():
                    screenshot_b64 = raw_b64
                if cap_res.data.get("width"):
                    sw = int(cap_res.data["width"])
                if cap_res.data.get("height"):
                    sh = int(cap_res.data["height"])
        except Exception:
            logger.debug("capture_screen failed; continuing without screenshot", exc_info=True)

        return screenshot_b64, ui_tree, sw, sh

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

    def run_tool(
        self,
        name: str,
        args: dict[str, Any] | None = None,
        *,
        confirmed: bool = False,
        cancel_event: threading.Event | None = None,
    ) -> BrainReply:
        """Dispatch a tool call by canonical name, enforcing confirmations and cancellation."""
        if _is_cancelled(cancel_event):
            return BrainReply(reply="", intent="cancelled")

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

        # v1.1 MCP tool calls (safe-by-default confirmation gate)
        if self.mcp is not None and self.mcp.is_mcp_tool(name):
            if not confirmed and self.mcp.requires_confirmation(name):
                return self._request_confirmation(name, tool_args, summary_fa=f"اجرای ابزار {name}")
            try:
                mcp_res = self.mcp.call_tool(name, tool_args, cancel_event=cancel_event)
            except McpCancelledError:
                return BrainReply(reply="", intent="cancelled")
            if _is_cancelled(cancel_event):
                return BrainReply(reply="", intent="cancelled")
            if not mcp_res.ok:
                err_text = str(mcp_res.error or "خطای نامشخص")
                if "cancelled" in err_text.lower():
                    return BrainReply(reply="", intent="cancelled")
                return BrainReply(reply=f"اجرای ابزار ناموفق بود: {err_text}", intent="action")
            text = mcp_res.content_text.strip()
            if text:
                return BrainReply(reply=text[:400], intent="action")
            return BrainReply(reply="انجام شد.", intent="action")

        # v1.1 high-level screen awareness & visual guide tools
        if name in ("describe_screen", "guide_on_screen"):
            if self.vision is None:
                return BrainReply(reply="قابلیت دیدن صفحه الان فعال نیست.", intent="action")
            question = str(tool_args.get("question") or "روی صفحه چی نوشته؟").strip()
            try:
                screenshot_b64, ui_tree, sw, sh = self._gather_screen_context(
                    cancel_event=cancel_event
                )
                if screenshot_b64 is None and not (ui_tree and ui_tree.get("elements")):
                    return BrainReply(
                        reply="الان نتوانستم تصویر یا ساختار صفحه را بگیرم.",
                        intent="action",
                    )
                analysis = self.vision.analyze_screen(
                    question,
                    screenshot_b64=screenshot_b64,
                    ui_tree=ui_tree,
                    cancel_event=cancel_event,
                )
            except VisionCancelledError:
                return BrainReply(reply="", intent="cancelled")
            if _is_cancelled(cancel_event):
                return BrainReply(reply="", intent="cancelled")
            if analysis.annotations:
                items = [
                    _spec_to_annotation_item(spec, screen_width=sw, screen_height=sh)
                    for spec in analysis.annotations
                ]
                self._emit_annotations(
                    "show",
                    items,
                    screen_width=sw or None,
                    screen_height=sh or None,
                )
            reply_text = analysis.spoken_reply_fa.strip() or analysis.summary.strip() or "صفحه بررسی شد."
            return BrainReply(reply=reply_text, intent="action")

        # v1.1 high-level GUI click planning + dry-run preview & confirmation
        if name == "gui_click":
            goal = str(tool_args.get("goal") or "").strip()
            has_coords = tool_args.get("x") is not None and tool_args.get("y") is not None
            try:
                screenshot_b64, ui_tree, sw, sh = (
                    (None, None, 0, 0)
                    if has_coords and not goal
                    else self._gather_screen_context(cancel_event=cancel_event)
                )
                if has_coords and not goal:
                    tx = int(tool_args["x"])
                    ty = int(tool_args["y"])
                    btn = str(tool_args.get("button") or "left")
                    kind = str(tool_args.get("kind") or "single")
                    plan_action = "double_click" if kind == "double" else ("right_click" if btn == "right" else "click")
                    plan = GuiActionPlan(
                        action=plan_action,  # type: ignore[arg-type]
                        x=tx,
                        y=ty,
                        label_fa=f"کلیک روی مختصات ({tx}, {ty})",
                        risk_level=classify_risk(
                            action=plan_action,
                            goal="",
                            label_fa="",
                        ),
                        confidence=1.0,
                        source="direct",
                    )
                else:
                    if self.vision is None:
                        return BrainReply(reply="قابلیت کنترل تصویری صفحه فعال نیست.", intent="action")
                    plan = self.vision.plan_gui_action(
                        goal or "کلیک روی عنصر خواسته‌شده",
                        screenshot_b64=screenshot_b64,
                        ui_tree=ui_tree,
                        cancel_event=cancel_event,
                    )
            except VisionCancelledError:
                return BrainReply(reply="", intent="cancelled")
            if _is_cancelled(cancel_event):
                return BrainReply(reply="", intent="cancelled")

            if plan.action == "done":
                return BrainReply(reply=plan.label_fa or "انجام شد.", intent="action")
            if plan.action == "cannot_complete":
                return BrainReply(
                    reply=plan.label_fa or "عنصر مورد نظر روی صفحه پیدا نشد.",
                    intent="action",
                )
            if plan.action == "annotate_only":
                if plan.annotations:
                    items = [
                        _spec_to_annotation_item(spec, screen_width=sw, screen_height=sh)
                        for spec in plan.annotations
                    ]
                    self._emit_annotations("show", items, screen_width=sw or None, screen_height=sh or None)
                return BrainReply(reply=plan.label_fa or "روی صفحه مشخص کردم.", intent="action")

            host_tool = "click_at"
            host_args: dict[str, Any]
            if plan.action in ("click", "double_click", "right_click"):
                btn = "right" if plan.action == "right_click" else str(tool_args.get("button") or "left")
                ckind = "double" if plan.action == "double_click" else str(tool_args.get("kind") or "single")
                host_args = {
                    "x": int(plan.x or 0),
                    "y": int(plan.y or 0),
                    "button": btn,
                    "kind": ckind,
                }
            elif plan.action == "scroll":
                host_tool = "scroll_at"
                host_args = {
                    "x": int(plan.x if plan.x is not None else (sw // 2 if sw else 0)),
                    "y": int(plan.y if plan.y is not None else (sh // 2 if sh else 0)),
                    "delta_x": int(plan.delta_x or 0),
                    "delta_y": int(plan.delta_y or 0),
                }
            elif plan.action == "key_combo":
                host_tool = "press_key_combo"
                host_args = {"keys": list(plan.keys or [])}
            elif plan.action == "type":
                host_tool = "type_text"
                host_args = {"text": str(plan.text or "")}
            else:
                return BrainReply(reply=plan.label_fa or "این عمل پشتیبانی نمی‌شود.", intent="action")

            needs_confirm = (
                not confirmed
                and (self._dry_run_enabled() or plan.risk_level == "high")
                and host_tool in ("click_at", "press_key_combo", "scroll_at", "type_text")
            )
            if needs_confirm:
                first_spec = plan.annotations[0] if plan.annotations else None
                bx = int(plan.bounds["x"]) if isinstance(plan.bounds, dict) and plan.bounds.get("x") is not None else int(plan.x or 0)
                by = int(plan.bounds["y"]) if isinstance(plan.bounds, dict) and plan.bounds.get("y") is not None else int(plan.y or 0)
                bw = int(plan.bounds.get("width") or 0) if isinstance(plan.bounds, dict) else 0
                bh = int(plan.bounds.get("height") or 0) if isinstance(plan.bounds, dict) else 0
                return self._request_gui_dry_run_confirm(
                    host_tool,
                    host_args,
                    label_fa=plan.label_fa or _confirm_summary(host_tool, host_args),
                    risk_level=plan.risk_level,
                    x=bx,
                    y=by,
                    width=bw,
                    height=bh,
                    screen_width=sw,
                    screen_height=sh,
                    spec=first_spec,
                )

            effective_confirmed = confirmed or (
                host_tool in ("click_at", "press_key_combo")
                and not self._dry_run_enabled()
                and plan.risk_level == "low"
            )
            res = self._call_host_tool(host_tool, host_args, confirmed=effective_confirmed)
            self._update_focus_from_tool(host_tool, host_args, res)
            return BrainReply(
                reply=res.message_fa or ("انجام شد." if res.ok else "انجام نشد."),
                intent="action",
            )

        # v1.1 GUI scroll helper
        if name == "gui_scroll":
            tx = tool_args.get("x")
            ty = tool_args.get("y")
            if tx is None or ty is None:
                try:
                    cur = self._call_host_tool("get_cursor_position", {}, confirmed=False)
                    if cur.ok and isinstance(cur.data, dict):
                        tx = cur.data.get("x", 0) if tx is None else tx
                        ty = cur.data.get("y", 0) if ty is None else ty
                except Exception:
                    pass
            scroll_args = {
                "x": int(tx or 0),
                "y": int(ty or 0),
                "delta_x": int(tool_args.get("delta_x") or 0),
                "delta_y": int(tool_args.get("delta_y") or 0),
            }
            res = self._call_host_tool("scroll_at", scroll_args, confirmed=confirmed)
            return BrainReply(
                reply=res.message_fa or ("انجام شد." if res.ok else "انجام نشد."),
                intent="action",
            )

        # v1.1 GUI key combo helper (respects dry-run & high-risk confirmation)
        if name == "gui_key_combo":
            raw_keys = tool_args.get("keys") or []
            keys = [str(k) for k in raw_keys] if isinstance(raw_keys, list) else _parse_key_combo(str(raw_keys))
            if not keys:
                return BrainReply(reply="کلید ترکیبی مشخص نیست.", intent="action")
            risk = classify_risk(action="key_combo", keys=keys)
            host_args = {"keys": keys}
            if not confirmed and (self._dry_run_enabled() or risk == "high"):
                return self._request_gui_dry_run_confirm(
                    "press_key_combo",
                    host_args,
                    label_fa=_confirm_summary("press_key_combo", host_args),
                    risk_level=risk,
                )
            effective_confirmed = confirmed or (not self._dry_run_enabled() and risk == "low")
            res = self._call_host_tool("press_key_combo", host_args, confirmed=effective_confirmed)
            return BrainReply(
                reply=res.message_fa or ("انجام شد." if res.ok else "انجام نشد."),
                intent="action",
            )

        # Direct host GUI actions: enforce dry-run & high-risk safety gate when unconfirmed
        if name in ("click_at", "press_key_combo") and not confirmed:
            keys = tool_args.get("keys") if name == "press_key_combo" else None
            risk = classify_risk(
                action="key_combo" if name == "press_key_combo" else "click",
                keys=keys if isinstance(keys, list) else None,
            )
            if self._dry_run_enabled() or risk == "high":
                return self._request_gui_dry_run_confirm(
                    name,
                    tool_args,
                    label_fa=_confirm_summary(name, tool_args),
                    risk_level=risk,
                    x=int(tool_args.get("x") or 0),
                    y=int(tool_args.get("y") or 0),
                )
            # Low-risk GUI action with dry-run disabled: satisfy Rust dispatcher's fail-closed gate.
            confirmed = True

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

    def handle_confirm_response(
        self,
        confirm_id: str,
        approved: bool,
        *,
        cancel_event: threading.Event | None = None,
    ) -> BrainReply:
        """Handle confirmation decision from UI button click (or voice)."""
        pending = self.memory.pending
        if pending is None:
            return BrainReply(reply="عملیات در انتظار تایید وجود ندارد.", intent="confirm")
        if confirm_id and pending.confirm_id and confirm_id != pending.confirm_id:
            return BrainReply(reply="این درخواست تایید دیگر معتبر نیست.", intent="confirm")

        had_annotation = self._pending_has_annotation
        self._pending_has_annotation = False
        self.memory.clear_pending()

        if had_annotation:
            self._emit_annotations("clear", [])

        if not approved:
            reply = "لغو شد."
            self.memory.add_assistant(reply)
            self.memory.note_turn("confirm_no", "confirm")
            return BrainReply(reply=reply, intent="confirm_no")

        if _is_cancelled(cancel_event):
            return BrainReply(reply="", intent="cancelled")

        result = self.run_tool(
            pending.tool_name,
            pending.args,
            confirmed=True,
            cancel_event=cancel_event,
        )
        if result.intent == "cancelled":
            return result
        self.memory.add_assistant(result.reply)
        self.memory.note_turn("confirm_yes", "confirm")
        return BrainReply(reply=result.reply, intent="confirm_yes")

    def _try_deterministic(
        self,
        text: str,
        *,
        cancel_event: threading.Event | None = None,
    ) -> BrainReply | None:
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

        # v1.1 on-demand GUI automation & screen awareness (ONLY after native OS tools above)
        if any(p in t for p in ("کلید ترکیبی", "ترکیب کلید")):
            keys = _parse_key_combo(text)
            if keys:
                return self.run_tool("gui_key_combo", {"keys": keys}, cancel_event=cancel_event)

        if "اسکرول" in t or "بکش پایین" in t or "بکش بالا" in t:
            up = "بالا" in t
            # Platform convention (mana-platform): positive delta_y scrolls DOWN, negative scrolls UP.
            return self.run_tool(
                "gui_scroll",
                {"delta_x": 0, "delta_y": -3 if up else 3},
                cancel_event=cancel_event,
            )

        if "اینجا کلیک" in t:
            try:
                cur = self._call_host_tool("get_cursor_position", {}, confirmed=False)
                if cur.ok and isinstance(cur.data, dict):
                    return self.run_tool(
                        "gui_click",
                        {"x": int(cur.data.get("x", 0)), "y": int(cur.data.get("y", 0))},
                        cancel_event=cancel_event,
                    )
            except Exception:
                pass
            return self.run_tool("gui_click", {"goal": text}, cancel_event=cancel_event)

        if "کلیک" in t or "بزن روش" in t:
            return self.run_tool("gui_click", {"goal": text}, cancel_event=cancel_event)

        if is_visual_guide_question(text):
            return self.run_tool("guide_on_screen", {"question": text}, cancel_event=cancel_event)

        if any(
            p in t
            for p in (
                "روی صفحه",
                "رو صفحه",
                "تو صفحه",
                "صفحه رو ببین",
                "این ارور",
                "این خطا",
                "ارور چیه",
                "خطا چیه",
            )
        ):
            return self.run_tool("describe_screen", {"question": text}, cancel_event=cancel_event)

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

    def _run_tools_llm(
        self,
        raw: str,
        *,
        cancel_event: threading.Event | None = None,
    ) -> BrainReply:
        if _is_cancelled(cancel_event):
            return BrainReply(reply="", intent="cancelled")
        if self.llm is None:
            return BrainReply(reply="این دستور را هنوز بلد نیستم.", intent="action")
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT + "\n" + self._focus_context()},
            *self.memory.history()[-8:],
            {"role": "user", "content": self._expand_pronouns(raw)},
        ]
        extra_tools = self.mcp.openai_tool_schemas() if self.mcp is not None else None
        all_tools = merge_tool_schemas(TOOL_SCHEMAS, extra_tools)
        try:
            resp = self.llm.chat(
                messages,
                tools=all_tools,
                use_chat_model=False,
                temperature=0.0,
                max_tokens=96,
            )
        except Exception:
            logger.exception("LLM tool call failed")
            return BrainReply(reply="الان به مغز وصل نشدم. دوباره بگو.", intent="action")

        if _is_cancelled(cancel_event):
            return BrainReply(reply="", intent="cancelled")

        if resp.tool_calls:
            replies: list[str] = []
            awaiting = False
            for tc in resp.tool_calls:
                if _is_cancelled(cancel_event):
                    return BrainReply(reply="", intent="cancelled")
                br = self.run_tool(
                    tc.name,
                    tc.arguments,
                    confirmed=False,
                    cancel_event=cancel_event,
                )
                if br.intent == "cancelled":
                    return br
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

        if _is_cancelled(cancel_event):
            return BrainReply(reply="", intent="cancelled")

        return BrainReply(reply=self._chat_reply(raw), intent="chat")

    def process(
        self,
        text: str,
        *,
        cancel_event: threading.Event | None = None,
    ) -> BrainReply:
        """Process a single Persian utterance and return a structured BrainReply."""
        if _is_cancelled(cancel_event):
            return BrainReply(reply="", intent="cancelled")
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
            return self.handle_confirm_response(
                self.memory.pending.confirm_id,
                True,
                cancel_event=cancel_event,
            )

        if it.kind == "confirm_no" and self.memory.pending:
            self.memory.add_user(raw)
            return self.handle_confirm_response(
                self.memory.pending.confirm_id,
                False,
                cancel_event=cancel_event,
            )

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

        # Clear stale confirmation (and any dry-run overlay) when the user issues a fresh action.
        if it.kind == "action" and self.memory.pending:
            self.cancel_pending_confirmation(clear_annotations=True)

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

        fast = self._try_deterministic(raw, cancel_event=cancel_event)
        if fast is not None:
            if fast.intent == "cancelled":
                return fast
            self.memory.add_assistant(fast.reply)
            self.memory.note_turn(fast.intent, "deterministic")
            return fast

        br = self._run_tools_llm(raw, cancel_event=cancel_event)
        if br.intent == "cancelled":
            return br
        self.memory.add_assistant(br.reply)
        self.memory.note_turn(br.intent, "tools")
        return br
