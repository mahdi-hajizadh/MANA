"""Hybrid Screen Awareness & Visual Grounding Engine for Mana v1.1.

Pairs on-demand screenshots + compact Accessibility UI trees with a local VLM
(Ollama, e.g. ``qwen2.5vl:7b`` / ``llama3.2-vision``) or an OpenAI-compatible
multimodal endpoint, with optional local ``tesseract`` OCR and UI-tree fallback.

Uses pure stdlib HTTP (matching ``mana_sidecar.llm``). Pillow (``PIL``) is used
opportunistically for image downscaling and gracefully skipped if absent.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Callable, Literal

logger = logging.getLogger(__name__)

ProviderKind = Literal["ollama", "openai_compat"]
AnnotationKind = Literal["box", "arrow", "label", "cursor_target", "dry_run_click"]
GuiActionKind = Literal[
    "click",
    "double_click",
    "right_click",
    "type",
    "scroll",
    "key_combo",
    "annotate_only",
    "done",
    "cannot_complete",
]
RiskLevel = Literal["low", "high"]

VALID_PROVIDERS: frozenset[str] = frozenset({"ollama", "openai_compat"})
VALID_ANNOTATION_KINDS: frozenset[str] = frozenset(
    {"box", "arrow", "label", "cursor_target", "dry_run_click"}
)
VALID_GUI_ACTIONS: frozenset[str] = frozenset(
    {
        "click",
        "double_click",
        "right_click",
        "type",
        "scroll",
        "key_combo",
        "annotate_only",
        "done",
        "cannot_complete",
    }
)
POINT_ACTIONS: frozenset[str] = frozenset({"click", "double_click", "right_click"})

_DATA_URL_PREFIX_RE = re.compile(r"^data:[^;]+;base64,", re.IGNORECASE)
_CODE_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL | re.IGNORECASE)

_VISUAL_GUIDE_PHRASES: tuple[str, ...] = (
    "کجاست",
    "کجا است",
    "کجا هست",
    "نشونم بده",
    "نشون بده",
    "نشانم بده",
    "نشان بده",
    "مشخص کن",
    "کدوم دکمه",
    "کدام دکمه",
    "کدوم گزینه",
    "کدام گزینه",
    "اشاره کن",
    "where is",
    "where's",
    "show me",
    "point to",
    "highlight",
    "locate",
)

# Risk keywords (English + Persian, matched on normalized lowercase text).
_HIGH_RISK_PHRASES_EN: tuple[str, ...] = (
    "send",
    "submit",
    "delete",
    "remove",
    "erase",
    "pay",
    "purchase",
    "buy now",
    "checkout",
    "place order",
    "transfer",
    "format",
    "factory reset",
    "wipe",
    "shutdown",
    "shut down",
    "restart",
    "reboot",
    "close",
    "quit",
    "uninstall",
    "overwrite",
    "empty trash",
    "empty recycle",
    "publish",
    "confirm payment",
    "permanently",
    "drop table",
)

_HIGH_RISK_PHRASES_FA: tuple[str, ...] = (
    "ارسال",
    "بفرست",
    "فرستادن",
    "ثبت نهایی",
    "تایید نهایی",
    "حذف",
    "پاک کردن",
    "پاک کن",
    "پرداخت",
    "خرید",
    "سفارش",
    "انتقال وجه",
    "واریز",
    "فرمت",
    "بازنشانی",
    "خاموش",
    "ریستارت",
    "راه اندازی مجدد",
    "بستن",
    "ببند",
    "خروج",
    "خالی کردن سطل",
    "انتشار",
    "لغو اشتراک",
    "حذف دائمی",
)

_HIGH_RISK_SINGLE_WORDS_EN: frozenset[str] = frozenset(
    {"buy", "order", "reset", "exit", "post", "drop", "truncate", "confirm"}
)

_KEY_ALIASES: dict[str, str] = {
    "control": "ctrl",
    "ctrl": "ctrl",
    "lctrl": "ctrl",
    "rctrl": "ctrl",
    "ctrl_l": "ctrl",
    "ctrl_r": "ctrl",
    "alt": "alt",
    "lalt": "alt",
    "ralt": "alt",
    "alt_l": "alt",
    "alt_r": "alt",
    "option": "alt",
    "menu": "alt",
    "shift": "shift",
    "lshift": "shift",
    "rshift": "shift",
    "shift_l": "shift",
    "shift_r": "shift",
    "super": "super",
    "super_l": "super",
    "super_r": "super",
    "win": "super",
    "lwin": "super",
    "rwin": "super",
    "meta": "super",
    "logo": "super",
    "cmd": "super",
    "command": "super",
    "return": "enter",
    "enter": "enter",
    "esc": "escape",
    "escape": "escape",
    "del": "delete",
    "delete": "delete",
    "bs": "backspace",
    "backspace": "backspace",
    "pgup": "pageup",
    "pageup": "pageup",
    "page_up": "pageup",
    "pgdn": "pagedown",
    "pagedown": "pagedown",
    "page_down": "pagedown",
    "spacebar": "space",
    "space": "space",
}


def _normalize_key_name(key: str) -> str:
    """Canonicalize a key name to match ``mana-platform::perception::normalize_key_name``."""
    lowered = key.strip().lower()
    return _KEY_ALIASES.get(lowered, lowered)


def _is_dangerous_key_combo(keys: list[str]) -> bool:
    """Mirror ``mana-platform::perception::is_dangerous_key_combo`` plus ``Shift+Delete``."""
    norm = {_normalize_key_name(k) for k in keys if k and k.strip()}
    if not norm:
        return False
    has_vt_fn = any(
        k.startswith("f") and k[1:].isdigit() and 1 <= int(k[1:]) <= 12
        for k in norm
    )
    if "alt" in norm and "f4" in norm:
        return True
    if "ctrl" in norm and ("w" in norm or "q" in norm):
        return True
    if "ctrl" in norm and "alt" in norm and ("delete" in norm or "backspace" in norm or has_vt_fn):
        return True
    if "ctrl" in norm and "shift" in norm and "delete" in norm:
        return True
    if "super" in norm and ("l" in norm or "q" in norm):
        return True
    if "super" in norm and "shift" in norm and "e" in norm:
        return True
    if "shift" in norm and "delete" in norm:
        return True
    return False

_STOP_WORDS: frozenset[str] = frozenset(
    {
        "روی",
        "رو",
        "را",
        "به",
        "در",
        "از",
        "با",
        "دکمه",
        "دکمه ی",
        "دکمه‌ی",
        "گزینه",
        "آیکون",
        "ایکون",
        "لینک",
        "تب",
        "زبانه",
        "منو",
        "منوی",
        "فیلد",
        "کادر",
        "بخش",
        "کلیک",
        "کن",
        "بزن",
        "فشار",
        "بده",
        "انتخاب",
        "باز",
        "ببند",
        "لطفا",
        "لطفاَ",
        "دوبار",
        "دابل",
        "راست",
        "چپ",
        "این",
        "آن",
        "اون",
        "click",
        "double",
        "right",
        "left",
        "on",
        "the",
        "a",
        "an",
        "button",
        "btn",
        "press",
        "tap",
        "hit",
        "select",
        "open",
        "link",
        "tab",
        "option",
        "menu",
        "item",
        "icon",
        "please",
        "me",
        "my",
        "this",
        "that",
    }
)

_NON_CLICK_INTENT_MARKERS: tuple[str, ...] = (
    "تایپ کن",
    "بنویس",
    "وارد کن",
    "اسکرول",
    "پیمایش",
    "بکش پایین",
    "بکش بالا",
    "ببر پایین",
    "ببر بالا",
    "و بعد",
    "سپس",
    "کلیدهای",
    "ترکیب کلید",
    "type ",
    "write ",
    "enter ",
    "scroll",
    " and then ",
    " then ",
    "press ctrl",
    "press alt",
    "hotkey",
    "shortcut",
)

_SCREEN_ANALYZE_SYSTEM_PROMPT = """\
تو «مانا» هستی، یک دستیار صوتی فارسی دسکتاپ.
کاربر یک سوال دربارهٔ صفحهٔ نمایش فعلی پرسیده است. تصویر صفحه (در صورت وجود) و ساختار فشردهٔ عناصر رابط کاربری (UI Tree) به تو داده می‌شود.
فقط یک شیء JSON معتبر برگردان (بدون متن اضافه بیرون از JSON) با این کلیدها:
{
  "spoken_reply_fa": "پاسخ کوتاه، طبیعی و محاوره‌ای به فارسی برای خواندن با صدا (حداکثر ۲ جمله)",
  "summary": "خلاصهٔ دقیق و فنی‌تر صفحه یا پاسخ",
  "annotations": [
    {
      "id": "ann-1",
      "kind": "box" | "arrow" | "label" | "cursor_target",
      "x": 0,
      "y": 0,
      "width": 100,
      "height": 40,
      "label": "برچسب کوتاه فارسی",
      "color": "#38bdf8"
    }
  ]
}
قوانین:
- اگر کاربر پرسید چیزی «کجاست»، «نشونم بده» یا «مشخص کن»، حتماً در annotations یک یا چند راهنمای بصری با مختصات پیکسلی دقیق نسبت به ابعاد صفحه بگذار.
- اگر نیازی به نشانه‌گذاری نبود، annotations را لیست خالی [] بگذار.
- مختصات باید عدد صحیح و داخل ابعاد صفحه باشد.
- هرگز ادعا نکن چیزی را می‌بینی که در تصویر یا UI Tree نیست.
"""

_GUI_PLAN_SYSTEM_PROMPT = """\
تو ماژول برنامه‌ریزی و هدف‌گیری GUI چندمرحله‌ای برای دستیار دسکتاپ «مانا» هستی.
بر اساس هدف کاربر، تصویر صفحه، ساختار فشردهٔ عناصر UI (با مختصات مرکز @ (cx, cy)) و تاریخچهٔ مراحل قبلی، **یک** گام بعدی مشخص را فقط در قالب JSON معتبر برگردان:
{
  "action": "click" | "double_click" | "right_click" | "type" | "scroll" | "key_combo" | "annotate_only" | "done" | "cannot_complete",
  "x": 0,
  "y": 0,
  "bounds": {"x": 0, "y": 0, "width": 0, "height": 0},
  "text": null,
  "keys": null,
  "delta_x": 0,
  "delta_y": 0,
  "label_fa": "توضیح کوتاه فارسی برای نمایش روی صفحه، مثل: کلیک روی دکمه ارسال",
  "risk_level": "low" | "high",
  "confidence": 0.0
}
قوانین:
- اگر عنصر در UI Tree مشخص است، دقیقاً از مختصات مرکز (cx, cy) و bounds آن استفاده کن.
- تاریخچهٔ مراحل قبلی و وضعیت فعلی صفحه را با هم مقایسه کن تا مطمئن شوی هر مرحله اثر داشته است؛ گام انجام‌شده را بی‌دلیل تکرار نکن.
- برای عملیات حساس یا غیرقابل بازگشت (ارسال، حذف، پرداخت، خرید، فرمت، ثبت نهایی، بستن) مقدار risk_level را "high" بگذار.
- به محض اینکه هدف کاربر در وضعیت فعلی صفحه محقق شده است، action="done" و در label_fa یک خلاصهٔ کوتاه فارسی از نتیجه برگردان.
- اگر انجام هدف امکان‌پذیر نیست یا عنصر مورد نظر روی صفحه وجود ندارد یا خطایی مانع ادامه است، action="cannot_complete" برگردان و دلیل را کوتاه به فارسی در label_fa بنویس.
- هیچ متنی خارج از شیء JSON ننویس.
"""


class VisionCancelledError(Exception):
    """Raised when a vision operation is aborted via ``cancel_event``."""


def _check_cancelled(cancel_event: threading.Event | None) -> None:
    if cancel_event is not None and cancel_event.is_set():
        raise VisionCancelledError("Vision operation cancelled")


def _normalize_text(text: str) -> str:
    """Normalize Persian/Arabic characters, ZWNJ, and case for matching."""
    out = (text or "").strip().lower()
    out = out.replace("ي", "ی").replace("ك", "ک").replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
    out = out.replace("ة", "ه").replace("ۀ", "ه")
    out = out.replace("\u200c", " ").replace("\u200f", "").replace("\u200e", "")
    out = re.sub(r"[\"'`«»“”()\[\]{}:;,.!?؟،!]+", " ", out)
    return re.sub(r"\s+", " ", out).strip()


def _normalize_provider(raw: str | None) -> ProviderKind:
    val = (raw or "ollama").strip().lower().replace("-", "_")
    if val in ("openai", "openai_compat", "openai_compatible", "openrouter", "vllm", "lmstudio", "deepseek", "groq"):
        return "openai_compat"
    return "ollama"


def _clamp_int(val: Any, lo: int, hi: int, default: int = 0) -> int:
    try:
        num = int(round(float(val)))
    except (TypeError, ValueError):
        num = default
    if hi < lo:
        return max(lo, num)
    return max(lo, min(hi, num))


def _clamp_float(val: Any, lo: float, hi: float, default: float = 0.0) -> float:
    try:
        num = float(val)
    except (TypeError, ValueError):
        num = default
    return max(lo, min(hi, num))


def _parse_screen_dims(
    ui_tree: dict[str, Any] | None,
    orig_image_size: tuple[int, int] | None = None,
) -> tuple[int | None, int | None]:
    sw: int | None = None
    sh: int | None = None
    if isinstance(ui_tree, dict):
        try:
            raw_w = int(ui_tree.get("screen_width") or 0)
            raw_h = int(ui_tree.get("screen_height") or 0)
            if raw_w > 0 and raw_h > 0:
                sw, sh = raw_w, raw_h
        except (TypeError, ValueError):
            pass
    if (sw is None or sh is None) and orig_image_size is not None:
        ow, oh = orig_image_size
        if ow > 0 and oh > 0:
            sw, sh = ow, oh
    return sw, sh


def _clamp_point(
    x: Any,
    y: Any,
    screen_width: int | None,
    screen_height: int | None,
) -> tuple[int | None, int | None]:
    if x is None or y is None:
        return None, None
    try:
        px = int(round(float(x)))
        py = int(round(float(y)))
    except (TypeError, ValueError):
        return None, None
    if screen_width and screen_width > 0:
        px = max(0, min(screen_width - 1, px))
    else:
        px = max(0, px)
    if screen_height and screen_height > 0:
        py = max(0, min(screen_height - 1, py))
    else:
        py = max(0, py)
    return px, py


def _clamp_bounds(
    raw_bounds: Any,
    screen_width: int | None,
    screen_height: int | None,
) -> dict[str, int] | None:
    if not isinstance(raw_bounds, dict):
        return None
    try:
        bx = int(round(float(raw_bounds["x"])))
        by = int(round(float(raw_bounds["y"])))
        bw = int(round(float(raw_bounds["width"])))
        bh = int(round(float(raw_bounds["height"])))
    except (KeyError, TypeError, ValueError):
        return None
    if bw < 0 or bh < 0:
        return None
    if screen_width and screen_width > 0:
        bx = max(0, min(screen_width - 1, bx))
        bw = max(0, min(screen_width - bx, bw))
    else:
        bx = max(0, bx)
    if screen_height and screen_height > 0:
        by = max(0, min(screen_height - 1, by))
        bh = max(0, min(screen_height - by, bh))
    else:
        by = max(0, by)
    return {"x": bx, "y": by, "width": bw, "height": bh}


def _strip_data_url_prefix(screenshot_b64: str) -> str:
    return _DATA_URL_PREFIX_RE.sub("", screenshot_b64.strip())


def downscale_screenshot_b64(
    screenshot_b64: str,
    max_width: int = 1280,
) -> tuple[str, tuple[int, int] | None, tuple[int, int] | None]:
    """Optionally downscale a base64 PNG/JPEG screenshot if Pillow is installed.

    Returns ``(encoded_b64, original_size, output_size)``. Gracefully passes
    through untouched bytes when Pillow is unavailable or decoding fails.
    """
    clean_b64 = _strip_data_url_prefix(screenshot_b64)
    if not clean_b64 or max_width <= 0:
        return clean_b64, None, None

    try:
        raw_bytes = base64.b64decode(clean_b64)
    except Exception:
        return clean_b64, None, None

    try:
        from PIL import Image  # type: ignore[import-not-found]
    except ImportError:
        return clean_b64, None, None

    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            orig_w, orig_h = img.size
            if orig_w <= max_width or orig_w <= 0 or orig_h <= 0:
                return clean_b64, (orig_w, orig_h), (orig_w, orig_h)
            scale = max_width / float(orig_w)
            new_w = max(1, int(round(orig_w * scale)))
            new_h = max(1, int(round(orig_h * scale)))
            resampling = getattr(Image, "Resampling", Image).LANCZOS
            resized = img.resize((new_w, new_h), resampling)
            out = io.BytesIO()
            resized.save(out, format="PNG", optimize=True)
            encoded = base64.b64encode(out.getvalue()).decode("ascii")
            return encoded, (orig_w, orig_h), (new_w, new_h)
    except Exception as exc:
        logger.debug("Screenshot downscale skipped: %s", exc)
        return clean_b64, None, None


@dataclass
class VisionConfig:
    """Configuration for the Hybrid Screen Awareness & Visual Grounding Engine."""

    enabled: bool = True
    provider: ProviderKind = "ollama"
    base_url: str = "http://127.0.0.1:11434"
    model: str = "qwen2.5vl:7b"
    api_key: str = ""
    timeout_s: float = 30.0
    max_image_width: int = 1280
    dry_run_gui_actions: bool = True
    ocr_fallback: bool = True
    max_gui_steps: int = 8
    step_delay_ms: int = 450
    mouse_override_enabled: bool = True
    mouse_override_threshold_px: int = 45

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "provider": self.provider,
            "base_url": self.base_url,
            "model": self.model,
            "api_key": self.api_key,
            "timeout_s": self.timeout_s,
            "max_image_width": self.max_image_width,
            "dry_run_gui_actions": self.dry_run_gui_actions,
            "ocr_fallback": self.ocr_fallback,
            "max_gui_steps": self.max_gui_steps,
            "step_delay_ms": self.step_delay_ms,
            "mouse_override_enabled": self.mouse_override_enabled,
            "mouse_override_threshold_px": self.mouse_override_threshold_px,
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any] | None) -> "VisionConfig":
        if not isinstance(raw, dict):
            return cls()
        provider = _normalize_provider(str(raw.get("provider") or "ollama"))
        default_url = "http://127.0.0.1:11434" if provider == "ollama" else "https://api.openai.com"
        default_model = "qwen2.5vl:7b" if provider == "ollama" else "gpt-4o-mini"
        timeout_raw = raw.get("timeout_s", 30.0)
        try:
            timeout_s = max(1.0, min(300.0, float(timeout_raw)))
        except (TypeError, ValueError):
            timeout_s = 30.0
        max_w_raw = raw.get("max_image_width", 1280)
        try:
            max_image_width = max(0, min(4096, int(max_w_raw)))
        except (TypeError, ValueError):
            max_image_width = 1280
        max_gui_steps = _clamp_int(raw.get("max_gui_steps", 8), 1, 20, 8)
        step_delay_ms = _clamp_int(raw.get("step_delay_ms", 450), 0, 5000, 450)
        mouse_override_threshold_px = _clamp_int(
            raw.get("mouse_override_threshold_px", 45), 10, 500, 45
        )
        return cls(
            enabled=bool(raw.get("enabled", True)),
            provider=provider,
            base_url=str(raw.get("base_url") or default_url).rstrip("/"),
            model=str(raw.get("model") or default_model).strip(),
            api_key=str(raw.get("api_key") or ""),
            timeout_s=timeout_s,
            max_image_width=max_image_width,
            dry_run_gui_actions=bool(raw.get("dry_run_gui_actions", True)),
            ocr_fallback=bool(raw.get("ocr_fallback", True)),
            max_gui_steps=max_gui_steps,
            step_delay_ms=step_delay_ms,
            mouse_override_enabled=bool(raw.get("mouse_override_enabled", True)),
            mouse_override_threshold_px=mouse_override_threshold_px,
        )


@dataclass
class VisualAnnotationSpec:
    """Visual Guide or Dry-Run overlay annotation specification."""

    id: str
    kind: AnnotationKind
    x: int
    y: int
    width: int = 0
    height: int = 0
    screen_width: int | None = None
    screen_height: int | None = None
    label: str = ""
    color: str = "#38bdf8"
    duration_ms: int | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "id": self.id,
            "kind": self.kind,
            "x": self.x,
            "y": self.y,
            "width": self.width,
            "height": self.height,
        }
        if self.screen_width is not None:
            payload["screen_width"] = self.screen_width
        if self.screen_height is not None:
            payload["screen_height"] = self.screen_height
        if self.label:
            payload["label"] = self.label
        if self.color:
            payload["color"] = self.color
        if self.duration_ms is not None:
            payload["duration_ms"] = self.duration_ms
        return payload

    @classmethod
    def from_dict(
        cls,
        raw: dict[str, Any],
        *,
        screen_width: int | None = None,
        screen_height: int | None = None,
        default_id: str = "ann-1",
    ) -> "VisualAnnotationSpec | None":
        if not isinstance(raw, dict):
            return None
        kind_raw = str(raw.get("kind") or "box").strip().lower()
        kind: AnnotationKind = kind_raw if kind_raw in VALID_ANNOTATION_KINDS else "box"  # type: ignore[assignment]
        sw = screen_width
        sh = screen_height
        if sw is None and raw.get("screen_width"):
            try:
                sw = int(raw["screen_width"])
            except (TypeError, ValueError):
                sw = None
        if sh is None and raw.get("screen_height"):
            try:
                sh = int(raw["screen_height"])
            except (TypeError, ValueError):
                sh = None
        px, py = _clamp_point(raw.get("x", 0), raw.get("y", 0), sw, sh)
        if px is None or py is None:
            return None
        bw = _clamp_int(raw.get("width", 0), 0, (sw - px) if sw and sw > px else 10000, 0)
        bh = _clamp_int(raw.get("height", 0), 0, (sh - py) if sh and sh > py else 10000, 0)
        duration_ms: int | None = None
        if raw.get("duration_ms") is not None:
            try:
                d = int(raw["duration_ms"])
                if d > 0:
                    duration_ms = d
            except (TypeError, ValueError):
                pass
        return cls(
            id=str(raw.get("id") or default_id),
            kind=kind,
            x=px,
            y=py,
            width=bw,
            height=bh,
            screen_width=sw,
            screen_height=sh,
            label=str(raw.get("label") or "").strip(),
            color=str(raw.get("color") or "#38bdf8").strip() or "#38bdf8",
            duration_ms=duration_ms,
        )


@dataclass
class ScreenAnalysis:
    """Result of analyzing the current screen for a user question."""

    spoken_reply_fa: str
    summary: str
    annotations: list[VisualAnnotationSpec] = field(default_factory=list)
    used_fallback: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "spoken_reply_fa": self.spoken_reply_fa,
            "summary": self.summary,
            "annotations": [ann.to_dict() for ann in self.annotations],
            "used_fallback": self.used_fallback,
        }


@dataclass
class GuiActionPlan:
    """Structured next GUI action grounded against the screen / UI tree."""

    action: GuiActionKind
    x: int | None = None
    y: int | None = None
    bounds: dict[str, int] | None = None
    text: str | None = None
    keys: list[str] | None = None
    delta_x: int = 0
    delta_y: int = 0
    label_fa: str = ""
    risk_level: RiskLevel = "low"
    confidence: float = 0.0
    annotations: list[VisualAnnotationSpec] = field(default_factory=list)
    source: str = "vlm"

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "x": self.x,
            "y": self.y,
            "bounds": self.bounds,
            "text": self.text,
            "keys": self.keys,
            "delta_x": self.delta_x,
            "delta_y": self.delta_y,
            "label_fa": self.label_fa,
            "risk_level": self.risk_level,
            "confidence": self.confidence,
            "annotations": [ann.to_dict() for ann in self.annotations],
            "source": self.source,
        }


def is_visual_guide_question(question: str) -> bool:
    """Return True if the user is asking Mana to point out / highlight something on screen."""
    norm = _normalize_text(question)
    return any(_normalize_text(phrase) in norm for phrase in _VISUAL_GUIDE_PHRASES)


def format_ui_tree(
    ui_tree: dict[str, Any] | None,
    *,
    max_elements: int = 80,
    max_chars: int = 4000,
) -> str:
    """Format an Accessibility UI tree into a compact, coordinate-annotated text block.

    Each element line includes its ID, role, name, optional value, center
    coordinates ``@(cx,cy)``, bounds ``[x,y,wx h]``, and state flags.
    """
    if not isinstance(ui_tree, dict) or not ui_tree:
        return "(no UI tree available)"

    app_name = str(ui_tree.get("app_name") or "").strip()
    window_title = str(ui_tree.get("window_title") or "").strip()
    sw = ui_tree.get("screen_width")
    sh = ui_tree.get("screen_height")

    header_parts: list[str] = []
    if app_name:
        header_parts.append(f'app="{app_name}"')
    if window_title:
        header_parts.append(f'title="{window_title[:80]}"')
    if sw and sh:
        header_parts.append(f"screen={sw}x{sh}")
    header = " ".join(header_parts) if header_parts else "window"

    raw_elements = ui_tree.get("elements")
    if not isinstance(raw_elements, list) or not raw_elements:
        return f"{header}\n(no accessible elements)"

    lines: list[str] = [header]
    total_len = len(header)
    emitted = 0

    for idx, el in enumerate(raw_elements):
        if emitted >= max_elements:
            break
        if not isinstance(el, dict):
            continue

        el_id = str(el.get("id") or f"e{idx}")
        role = str(el.get("role") or "unknown").strip()
        name = re.sub(r"\s+", " ", str(el.get("name") or "")).strip()
        if len(name) > 60:
            name = name[:57] + "..."
        val_raw = el.get("value")
        val_str = ""
        if val_raw is not None and str(val_raw).strip():
            v = re.sub(r"\s+", " ", str(val_raw)).strip()
            if len(v) > 40:
                v = v[:37] + "..."
            val_str = f' val="{v}"'

        coord_str = ""
        bounds = el.get("bounds")
        if isinstance(bounds, dict):
            try:
                bx = int(round(float(bounds["x"])))
                by = int(round(float(bounds["y"])))
                bw = int(round(float(bounds["width"])))
                bh = int(round(float(bounds["height"])))
                cx = bx + bw // 2
                cy = by + bh // 2
                coord_str = f" @({cx},{cy}) [{bx},{by},{bw}x{bh}]"
            except (KeyError, TypeError, ValueError):
                coord_str = ""

        flags: list[str] = []
        if el.get("enabled") is False:
            flags.append("[disabled]")
        if el.get("focused") is True:
            flags.append("*focused*")
        flag_str = f" {' '.join(flags)}" if flags else ""

        name_part = f' "{name}"' if name else ""
        line = f"[{el_id}] {role}{name_part}{val_str}{coord_str}{flag_str}"

        if total_len + len(line) + 1 > max_chars:
            break
        lines.append(line)
        total_len += len(line) + 1
        emitted += 1

    remaining = len(raw_elements) - emitted
    if remaining > 0:
        lines.append(f"... (+{remaining} more elements truncated)")
    return "\n".join(lines)


def compute_screen_fingerprint(
    ui_tree: dict[str, Any] | None,
    screenshot_b64: str | None = None,
) -> str:
    """Compute a fast deterministic hash of compact UI tree + screenshot sample.

    Used by the multi-step GUI workflow engine to detect stuck/repeating states.
    """
    hasher = hashlib.sha256()
    if isinstance(ui_tree, dict) and ui_tree:
        header = (
            f"app={ui_tree.get('app_name') or ''}|"
            f"title={ui_tree.get('window_title') or ''}|"
            f"size={ui_tree.get('screen_width') or 0}x{ui_tree.get('screen_height') or 0}"
        )
        hasher.update(header.encode("utf-8", errors="replace"))
        elements = ui_tree.get("elements")
        if isinstance(elements, list):
            for el in elements[:120]:
                if not isinstance(el, dict):
                    continue
                bounds = el.get("bounds") if isinstance(el.get("bounds"), dict) else {}
                line = (
                    f"\n{el.get('role') or ''}|{el.get('name') or ''}|"
                    f"{el.get('value') or ''}|"
                    f"{bounds.get('x', '')},{bounds.get('y', '')},"
                    f"{bounds.get('width', '')},{bounds.get('height', '')}|"
                    f"{el.get('enabled', True)}|{el.get('focused', False)}"
                )
                hasher.update(line.encode("utf-8", errors="replace"))
    else:
        hasher.update(b"no_ui_tree")

    if screenshot_b64:
        clean = _strip_data_url_prefix(screenshot_b64)
        n = len(clean)
        sample_parts = [
            f"|img_len={n}|",
            clean[:512],
            clean[max(0, n // 2 - 256) : min(n, n // 2 + 256)],
            clean[max(0, n - 512) :],
        ]
        hasher.update("".join(sample_parts).encode("ascii", errors="ignore"))
    else:
        hasher.update(b"|no_img")

    return hasher.hexdigest()[:16]


def format_workflow_history(
    history: list[dict[str, Any]] | None,
    *,
    max_entries: int = 8,
) -> str:
    """Format multi-step GUI workflow history cleanly for the VLM prompt."""
    if not history:
        return ""
    lines: list[str] = []
    for fallback_idx, entry in enumerate(history[-max_entries:], start=1):
        if not isinstance(entry, dict):
            continue
        step_idx = entry.get("step_index", fallback_idx)
        action = str(entry.get("action") or "unknown")
        label = str(entry.get("label_fa") or "").strip()
        coords = entry.get("coords")
        coord_str = ""
        if isinstance(coords, (list, tuple)) and len(coords) == 2 and coords[0] is not None and coords[1] is not None:
            coord_str = f" @({coords[0]},{coords[1]})"
        elif isinstance(coords, dict) and coords.get("x") is not None and coords.get("y") is not None:
            coord_str = f" @({coords['x']},{coords['y']})"
        elif isinstance(coords, str) and coords.strip():
            coord_str = f" @({coords.strip()})"
        result = str(entry.get("result") or "").strip()
        parts = [f"{step_idx}. [{action}]"]
        if label:
            parts.append(label)
        if coord_str:
            parts.append(coord_str.strip())
        line = " ".join(parts)
        if result:
            line = f"{line} -> {result}"
        lines.append(line)
    if not lines:
        return ""
    return "\nتاریخچهٔ مراحل قبلی:\n" + "\n".join(lines)


def extract_json_object(raw_text: str) -> dict[str, Any] | None:
    """Extract the first valid JSON object from raw model text.

    Handles raw JSON, markdown code fences, and prose wrapping a JSON object.
    """
    text = (raw_text or "").strip()
    if not text:
        return None

    # 1. Direct parse
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    # 2. Markdown code fences
    for match in _CODE_FENCE_RE.finditer(text):
        candidate = match.group(1).strip()
        if not candidate:
            continue
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            continue

    # 3. Balanced brace scan (string- and escape-aware)
    n = len(text)
    start = text.find("{")
    while start != -1:
        depth = 0
        in_string = False
        escaped = False
        for i in range(start, n):
            ch = text[i]
            if escaped:
                escaped = False
                continue
            if ch == "\\" and in_string:
                escaped = True
                continue
            if ch == '"':
                in_string = not in_string
                continue
            if in_string:
                continue
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    candidate = text[start : i + 1]
                    try:
                        parsed = json.loads(candidate)
                        if isinstance(parsed, dict):
                            return parsed
                    except json.JSONDecodeError:
                        break
        start = text.find("{", start + 1)

    return None


def classify_risk(
    *,
    action: str = "",
    label_fa: str = "",
    goal: str = "",
    element_name: str = "",
    text: str | None = None,
    keys: list[str] | None = None,
    suggested_risk: str | None = None,
) -> RiskLevel:
    """Classify whether a planned GUI action is ``'low'`` or ``'high'`` risk."""
    if action in ("done", "cannot_complete", "annotate_only", "scroll"):
        return "low"

    if suggested_risk and str(suggested_risk).strip().lower() == "high":
        return "high"

    if keys and _is_dangerous_key_combo(keys):
        return "high"

    combined = _normalize_text(
        " ".join(
            part
            for part in (label_fa, goal, element_name, text or "")
            if part
        )
    )
    if not combined:
        return "low"

    for phrase in _HIGH_RISK_PHRASES_EN:
        if re.search(rf"\b{re.escape(phrase)}\b", combined):
            return "high"

    words = set(combined.split())
    if words & _HIGH_RISK_SINGLE_WORDS_EN:
        return "high"

    for phrase_fa in _HIGH_RISK_PHRASES_FA:
        norm_fa = _normalize_text(phrase_fa)
        if norm_fa and norm_fa in combined:
            return "high"

    return "low"


def _extract_target_phrase(goal: str) -> str:
    norm = _normalize_text(goal)
    tokens = [tok for tok in norm.split() if tok not in _STOP_WORDS]
    return " ".join(tokens).strip()


def _detect_click_action(goal: str) -> GuiActionKind:
    norm = _normalize_text(goal)
    if any(p in norm for p in ("دوبار کلیک", "دابل کلیک", "double click", "double-click")):
        return "double_click"
    if any(p in norm for p in ("راست کلیک", "کلیک راست", "right click", "right-click")):
        return "right_click"
    return "click"


def _build_target_annotations(
    *,
    action: GuiActionKind,
    x: int | None,
    y: int | None,
    bounds: dict[str, int] | None,
    label_fa: str,
    screen_width: int | None,
    screen_height: int | None,
    dry_run: bool,
    risk_level: RiskLevel,
) -> list[VisualAnnotationSpec]:
    if action not in POINT_ACTIONS and action != "annotate_only":
        return []
    if x is None or y is None:
        return []
    kind: AnnotationKind = "dry_run_click" if (dry_run and action in POINT_ACTIONS) else "cursor_target"
    color = "#ef4444" if risk_level == "high" else "#38bdf8"
    if bounds:
        ax, ay, aw, ah = bounds["x"], bounds["y"], bounds["width"], bounds["height"]
    else:
        ax, ay, aw, ah = max(0, x - 16), max(0, y - 16), 32, 32
    return [
        VisualAnnotationSpec(
            id="target-1",
            kind=kind,
            x=ax,
            y=ay,
            width=aw,
            height=ah,
            screen_width=screen_width,
            screen_height=screen_height,
            label=label_fa,
            color=color,
        )
    ]


def _default_label_fa(
    action: GuiActionKind,
    *,
    element_name: str = "",
    element_role: str = "",
    text: str | None = None,
    keys: list[str] | None = None,
) -> str:
    role_fa = {
        "button": "دکمه",
        "push button": "دکمه",
        "link": "لینک",
        "tab": "زبانه",
        "menu item": "گزینه منو",
        "menuitem": "گزینه منو",
        "checkbox": "چک‌باکس",
        "radio": "گزینه",
        "textbox": "کادر متن",
        "text field": "کادر متن",
        "entry": "کادر متن",
    }.get(element_role.strip().lower(), "عنصر")
    target = f"{role_fa} {element_name}".strip() if element_name else role_fa
    if action == "click":
        return f"کلیک روی {target}"
    if action == "double_click":
        return f"دوبار کلیک روی {target}"
    if action == "right_click":
        return f"راست کلیک روی {target}"
    if action == "type":
        preview = (text or "")[:30]
        return f"تایپ «{preview}»" if preview else "تایپ متن"
    if action == "scroll":
        return "اسکرول صفحه"
    if action == "key_combo":
        combo = "+".join(keys or [])
        return f"فشردن کلیدهای {combo}" if combo else "فشردن ترکیب کلید"
    if action == "annotate_only":
        return f"نشان دادن {target}"
    if action == "done":
        return "کار انجام شد"
    return "انجام این کار روی صفحه ممکن نشد"


def match_ui_element(
    goal: str,
    ui_tree: dict[str, Any] | None,
    *,
    dry_run: bool = True,
) -> GuiActionPlan | None:
    """Fast deterministic UI-tree grounding for unambiguous single-click goals.

    Returns a :class:`GuiActionPlan` when a single enabled element with valid
    bounds clearly matches the goal; otherwise returns ``None`` so the caller
    can fall back to the VLM.
    """
    if not isinstance(ui_tree, dict):
        return None
    elements = ui_tree.get("elements")
    if not isinstance(elements, list) or not elements:
        return None

    norm_goal = _normalize_text(goal)
    if not norm_goal:
        return None
    if any(_normalize_text(marker) in norm_goal for marker in _NON_CLICK_INTENT_MARKERS):
        return None

    target_phrase = _extract_target_phrase(goal)
    if len(target_phrase) < 2:
        return None

    prefer_button = any(w in norm_goal for w in ("دکمه", "button", "btn"))
    prefer_link = any(w in norm_goal for w in ("لینک", "link"))
    prefer_tab = any(w in norm_goal for w in ("تب", "زبانه", "tab"))

    sw, sh = _parse_screen_dims(ui_tree)
    candidates: list[tuple[float, dict[str, Any], dict[str, int]]] = []

    for el in elements:
        if not isinstance(el, dict):
            continue
        if el.get("enabled") is False:
            continue
        raw_name = str(el.get("name") or "").strip()
        if not raw_name:
            continue
        bounds = _clamp_bounds(el.get("bounds"), sw, sh)
        if not bounds or bounds["width"] <= 0 or bounds["height"] <= 0:
            continue

        norm_name = _normalize_text(raw_name)
        if not norm_name:
            continue

        score = 0.0
        if norm_name == target_phrase:
            score = 1.0
        elif target_phrase in norm_name and len(target_phrase) >= 3:
            ratio = len(target_phrase) / max(1, len(norm_name))
            score = 0.78 + 0.17 * ratio
        elif norm_name in target_phrase and len(norm_name) >= 3:
            ratio = len(norm_name) / max(1, len(target_phrase))
            score = 0.72 + 0.16 * ratio
        else:
            continue

        role = str(el.get("role") or "").strip().lower()
        if prefer_button and "button" in role:
            score += 0.08
        elif prefer_link and "link" in role:
            score += 0.08
        elif prefer_tab and "tab" in role:
            score += 0.08
        elif role in ("button", "push button", "link", "menu item", "menuitem", "tab"):
            score += 0.03

        candidates.append((min(1.0, score), el, bounds))

    if not candidates:
        return None

    candidates.sort(key=lambda item: item[0], reverse=True)
    best_score, best_el, best_bounds = candidates[0]
    if best_score < 0.85:
        return None
    if len(candidates) > 1:
        second_score = candidates[1][0]
        if (best_score - second_score) < 0.12:
            # Ambiguous match: defer to the VLM.
            return None

    cx, cy = _clamp_point(
        best_bounds["x"] + best_bounds["width"] // 2,
        best_bounds["y"] + best_bounds["height"] // 2,
        sw,
        sh,
    )
    if cx is None or cy is None:
        return None

    action = _detect_click_action(goal)
    el_name = str(best_el.get("name") or "").strip()
    el_role = str(best_el.get("role") or "").strip()
    label_fa = _default_label_fa(action, element_name=el_name, element_role=el_role)
    risk = classify_risk(action=action, label_fa=label_fa, goal=goal, element_name=el_name)
    annotations = _build_target_annotations(
        action=action,
        x=cx,
        y=cy,
        bounds=best_bounds,
        label_fa=label_fa,
        screen_width=sw,
        screen_height=sh,
        dry_run=dry_run,
        risk_level=risk,
    )
    return GuiActionPlan(
        action=action,
        x=cx,
        y=cy,
        bounds=best_bounds,
        label_fa=label_fa,
        risk_level=risk,
        confidence=round(best_score, 3),
        annotations=annotations,
        source="ui_tree_fast",
    )


def run_tesseract_ocr(
    screenshot_b64: str,
    *,
    timeout_s: float = 10.0,
    cancel_event: threading.Event | None = None,
) -> str | None:
    """Run local ``tesseract`` CLI OCR on a base64 image if installed on PATH."""
    _check_cancelled(cancel_event)
    tesseract = shutil.which("tesseract")
    if not tesseract:
        return None
    clean_b64 = _strip_data_url_prefix(screenshot_b64)
    if not clean_b64:
        return None
    try:
        img_bytes = base64.b64decode(clean_b64)
    except Exception:
        return None

    tmp_path = ""
    try:
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            tmp.write(img_bytes)
            tmp_path = tmp.name

        for lang_args in (["-l", "fas+eng"], ["-l", "eng"], []):
            _check_cancelled(cancel_event)
            cmd = [tesseract, tmp_path, "stdout", *lang_args, "--psm", "6"]
            try:
                proc = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    timeout=max(1.0, min(timeout_s, 15.0)),
                    check=False,
                )
            except subprocess.TimeoutExpired:
                logger.warning("tesseract OCR timed out")
                return None
            _check_cancelled(cancel_event)
            if proc.returncode == 0 and proc.stdout.strip():
                return proc.stdout.strip()
        return None
    except VisionCancelledError:
        raise
    except Exception as exc:
        logger.debug("tesseract OCR failed: %s", exc)
        return None
    finally:
        if tmp_path:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def _post_json(
    url: str,
    payload: dict[str, Any],
    *,
    headers: dict[str, str] | None = None,
    timeout_s: float = 30.0,
    opener: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req_headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=body, headers=req_headers, method="POST")
    open_fn = opener or urllib.request.urlopen
    with open_fn(req, timeout=timeout_s) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip() else {}


def _openai_endpoint_url(base_url: str) -> str:
    clean = (base_url or "https://api.openai.com").rstrip("/")
    if clean.endswith("/chat/completions"):
        return clean
    if clean.endswith("/v1"):
        return f"{clean}/chat/completions"
    return f"{clean}/v1/chat/completions"


def _extract_openai_text(data: dict[str, Any]) -> str:
    choices = data.get("choices") or []
    if not choices or not isinstance(choices[0], dict):
        return ""
    message = choices[0].get("message") or {}
    content = message.get("content")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text") or ""))
            elif isinstance(item, str):
                parts.append(item)
        return "\n".join(parts).strip()
    return ""


class VisionEngine:
    """Hybrid screen perception and visual GUI action grounding engine."""

    def __init__(
        self,
        config: VisionConfig | None = None,
        *,
        opener: Callable[..., Any] | None = None,
    ) -> None:
        self.config: VisionConfig = config if config is not None else VisionConfig()
        self._opener = opener

    def update_config(self, config: VisionConfig) -> None:
        """Replace the active vision configuration."""
        self.config = config

    def _call_vlm(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        image_b64: str | None,
        max_tokens: int = 512,
        cancel_event: threading.Event | None = None,
    ) -> str:
        _check_cancelled(cancel_event)

        if self.config.provider == "openai_compat":
            user_content: Any
            if image_b64:
                user_content = [
                    {"type": "text", "text": user_prompt},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{image_b64}"},
                    },
                ]
            else:
                user_content = user_prompt

            payload: dict[str, Any] = {
                "model": self.config.model,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_content},
                ],
                "temperature": 0.0,
                "max_tokens": max_tokens,
                "stream": False,
            }
            headers: dict[str, str] = {}
            if self.config.api_key:
                headers["Authorization"] = f"Bearer {self.config.api_key}"

            data = _post_json(
                _openai_endpoint_url(self.config.base_url),
                payload,
                headers=headers,
                timeout_s=self.config.timeout_s,
                opener=self._opener,
            )
            _check_cancelled(cancel_event)
            return _extract_openai_text(data)

        # Default: Ollama /api/chat multimodal format
        user_msg: dict[str, Any] = {"role": "user", "content": user_prompt}
        if image_b64:
            user_msg["images"] = [image_b64]

        payload = {
            "model": self.config.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                user_msg,
            ],
            "stream": False,
            "format": "json",
            "options": {
                "temperature": 0.0,
                "num_predict": max_tokens,
            },
        }
        base = (self.config.base_url or "http://127.0.0.1:11434").rstrip("/")
        data = _post_json(
            f"{base}/api/chat",
            payload,
            timeout_s=self.config.timeout_s,
            opener=self._opener,
        )
        _check_cancelled(cancel_event)
        message = data.get("message") or {}
        return str(message.get("content") or "").strip()

    def _fallback_screen_analysis(
        self,
        *,
        question: str,
        screenshot_b64: str | None,
        ui_tree: dict[str, Any] | None,
        reason: str,
        cancel_event: threading.Event | None = None,
    ) -> ScreenAnalysis:
        _check_cancelled(cancel_event)
        if not self.config.ocr_fallback:
            return ScreenAnalysis(
                spoken_reply_fa="الان به مدل تصویری دسترسی ندارم و بررسی جایگزین هم غیرفعاله.",
                summary=f"Vision unavailable ({reason}); OCR fallback disabled.",
                annotations=[],
                used_fallback=reason,
            )

        tree_text = format_ui_tree(ui_tree) if ui_tree else ""
        has_tree = bool(ui_tree and ui_tree.get("elements"))
        ocr_text = (
            run_tesseract_ocr(
                screenshot_b64,
                timeout_s=min(self.config.timeout_s, 10.0),
                cancel_event=cancel_event,
            )
            if screenshot_b64
            else None
        )

        parts: list[str] = []
        used_parts: list[str] = []
        if has_tree:
            parts.append(f"UI Tree:\n{tree_text}")
            used_parts.append("ui_tree")
        if ocr_text:
            clipped_ocr = ocr_text[:1200]
            parts.append(f"OCR:\n{clipped_ocr}")
            used_parts.append("ocr")

        if not parts:
            return ScreenAnalysis(
                spoken_reply_fa="مدل تصویری در دسترس نیست و متن قابل خواندنی هم از صفحه پیدا نشد.",
                summary=f"No VLM ({reason}), no UI tree elements, and no OCR output for: {question}",
                annotations=[],
                used_fallback=reason,
            )

        used_fallback = "+".join(used_parts)
        window_title = str((ui_tree or {}).get("window_title") or "").strip()
        app_name = str((ui_tree or {}).get("app_name") or "").strip()
        if window_title or app_name:
            where = window_title or app_name
            reply = f"مدل تصویری در دسترس نبود، ولی الان پنجرهٔ «{where}» بازه."
        else:
            reply = "مدل تصویری در دسترس نبود، ولی متن روی صفحه رو با روش جایگزین خوندم."

        if ocr_text:
            first_line = re.sub(r"\s+", " ", ocr_text).strip()[:100]
            if first_line:
                reply = f"{reply} بخشی از متن: {first_line}"
        elif has_tree:
            names = [
                str(el.get("name") or "").strip()
                for el in (ui_tree or {}).get("elements", [])
                if isinstance(el, dict) and str(el.get("name") or "").strip()
            ][:4]
            if names:
                reply = f"{reply} چند گزینهٔ دیده شده: {'، '.join(names)}."

        return ScreenAnalysis(
            spoken_reply_fa=reply,
            summary="\n\n".join(parts),
            annotations=[],
            used_fallback=used_fallback,
        )

    def analyze_screen(
        self,
        question: str,
        screenshot_b64: str | None = None,
        ui_tree: dict[str, Any] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> ScreenAnalysis:
        """Answer a user question about the current screen, optionally with Visual Guide annotations."""
        _check_cancelled(cancel_event)

        if not self.config.enabled:
            return self._fallback_screen_analysis(
                question=question,
                screenshot_b64=screenshot_b64,
                ui_tree=ui_tree,
                reason="disabled",
                cancel_event=cancel_event,
            )

        prepared_img: str | None = None
        orig_size: tuple[int, int] | None = None
        if screenshot_b64:
            prepared_img, orig_size, _ = downscale_screenshot_b64(
                screenshot_b64,
                self.config.max_image_width,
            )
        _check_cancelled(cancel_event)

        sw, sh = _parse_screen_dims(ui_tree, orig_size)
        guide_mode = is_visual_guide_question(question)
        tree_block = format_ui_tree(ui_tree)
        dim_hint = f"{sw}x{sh}" if sw and sh else "unknown"
        user_prompt = (
            f"سوال کاربر: {question}\n"
            f"حالت راهنمای بصری (Visual Guide): {'بله' if guide_mode else 'اختیاری'}\n"
            f"ابعاد صفحه: {dim_hint}\n"
            f"عناصر رابط کاربری:\n{tree_block}"
        )

        try:
            raw_reply = self._call_vlm(
                system_prompt=_SCREEN_ANALYZE_SYSTEM_PROMPT,
                user_prompt=user_prompt,
                image_b64=prepared_img,
                max_tokens=512,
                cancel_event=cancel_event,
            )
        except VisionCancelledError:
            raise
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, RuntimeError) as exc:
            logger.warning("VLM analyze_screen failed (%s); falling back", exc)
            return self._fallback_screen_analysis(
                question=question,
                screenshot_b64=screenshot_b64,
                ui_tree=ui_tree,
                reason="vlm_unavailable",
                cancel_event=cancel_event,
            )

        _check_cancelled(cancel_event)
        parsed = extract_json_object(raw_reply)
        if not parsed:
            clean_text = raw_reply.strip()
            if not clean_text:
                return self._fallback_screen_analysis(
                    question=question,
                    screenshot_b64=screenshot_b64,
                    ui_tree=ui_tree,
                    reason="empty_vlm_response",
                    cancel_event=cancel_event,
                )
            return ScreenAnalysis(
                spoken_reply_fa=clean_text[:280],
                summary=clean_text,
                annotations=[],
                used_fallback=None,
            )

        spoken = str(parsed.get("spoken_reply_fa") or parsed.get("reply") or "").strip()
        summary = str(parsed.get("summary") or spoken).strip()
        if not spoken:
            spoken = summary[:280] if summary else "صفحه رو بررسی کردم."

        annotations: list[VisualAnnotationSpec] = []
        raw_anns = parsed.get("annotations")
        if isinstance(raw_anns, list):
            for idx, raw_ann in enumerate(raw_anns[:12], start=1):
                spec = VisualAnnotationSpec.from_dict(
                    raw_ann,
                    screen_width=sw,
                    screen_height=sh,
                    default_id=f"ann-{idx}",
                )
                if spec is not None:
                    annotations.append(spec)

        return ScreenAnalysis(
            spoken_reply_fa=spoken,
            summary=summary,
            annotations=annotations,
            used_fallback=None,
        )

    def plan_gui_action(
        self,
        goal: str,
        screenshot_b64: str | None = None,
        ui_tree: dict[str, Any] | None = None,
        history: list[dict[str, Any]] | None = None,
        cancel_event: threading.Event | None = None,
    ) -> GuiActionPlan:
        """Ground the next GUI action via fast UI-tree match or VLM planning."""
        _check_cancelled(cancel_event)

        # 1. Fast zero-latency deterministic UI-tree path when there is no prior history.
        if not history:
            fast_plan = match_ui_element(
                goal,
                ui_tree,
                dry_run=self.config.dry_run_gui_actions,
            )
            if fast_plan is not None:
                return fast_plan

        _check_cancelled(cancel_event)

        if not self.config.enabled:
            return GuiActionPlan(
                action="cannot_complete",
                label_fa="بخش بینایی غیرفعال است و عنصر مشخصی در صفحه پیدا نشد.",
                risk_level="low",
                confidence=0.0,
                source="fallback",
            )

        prepared_img: str | None = None
        orig_size: tuple[int, int] | None = None
        if screenshot_b64:
            prepared_img, orig_size, _ = downscale_screenshot_b64(
                screenshot_b64,
                self.config.max_image_width,
            )
        _check_cancelled(cancel_event)

        sw, sh = _parse_screen_dims(ui_tree, orig_size)
        tree_block = format_ui_tree(ui_tree)
        dim_hint = f"{sw}x{sh}" if sw and sh else "unknown"
        history_block = format_workflow_history(history)

        user_prompt = (
            f"هدف کاربر: {goal}\n"
            f"ابعاد صفحه: {dim_hint}\n"
            f"عناصر رابط کاربری:\n{tree_block}"
            f"{history_block}"
        )

        try:
            raw_reply = self._call_vlm(
                system_prompt=_GUI_PLAN_SYSTEM_PROMPT,
                user_prompt=user_prompt,
                image_b64=prepared_img,
                max_tokens=384,
                cancel_event=cancel_event,
            )
        except VisionCancelledError:
            raise
        except (urllib.error.URLError, TimeoutError, OSError, ValueError, RuntimeError) as exc:
            logger.warning("VLM plan_gui_action failed: %s", exc)
            return GuiActionPlan(
                action="cannot_complete",
                label_fa="مدل تصویری در دسترس نیست و هدف مشخصی در UI Tree پیدا نشد.",
                risk_level="low",
                confidence=0.0,
                source="fallback",
            )

        _check_cancelled(cancel_event)
        parsed = extract_json_object(raw_reply)
        if not parsed:
            return GuiActionPlan(
                action="cannot_complete",
                label_fa="پاسخ مدل تصویری قابل پردازش نبود.",
                risk_level="low",
                confidence=0.0,
                source="fallback",
            )

        action_raw = str(parsed.get("action") or "cannot_complete").strip().lower()
        action: GuiActionKind = (
            action_raw if action_raw in VALID_GUI_ACTIONS else "cannot_complete"  # type: ignore[assignment]
        )

        bounds = _clamp_bounds(parsed.get("bounds"), sw, sh)
        x, y = _clamp_point(parsed.get("x"), parsed.get("y"), sw, sh)
        if (x is None or y is None) and bounds is not None and action in POINT_ACTIONS:
            x, y = _clamp_point(
                bounds["x"] + bounds["width"] // 2,
                bounds["y"] + bounds["height"] // 2,
                sw,
                sh,
            )

        text_val = parsed.get("text")
        text = str(text_val) if text_val is not None else None

        keys_val = parsed.get("keys")
        keys: list[str] | None = None
        if isinstance(keys_val, list):
            keys = [str(k).strip() for k in keys_val if str(k).strip()]
        elif isinstance(keys_val, str) and keys_val.strip():
            keys = [part.strip() for part in keys_val.split("+") if part.strip()]

        delta_x = _clamp_int(parsed.get("delta_x", 0), -5000, 5000, 0)
        delta_y = _clamp_int(parsed.get("delta_y", 0), -5000, 5000, 0)
        confidence = round(_clamp_float(parsed.get("confidence", 0.0), 0.0, 1.0, 0.0), 3)

        label_fa = str(parsed.get("label_fa") or "").strip() or _default_label_fa(
            action, text=text, keys=keys
        )
        risk_level = classify_risk(
            action=action,
            label_fa=label_fa,
            goal=goal,
            text=text,
            keys=keys,
            suggested_risk=str(parsed.get("risk_level") or ""),
        )

        annotations: list[VisualAnnotationSpec] = []
        raw_anns = parsed.get("annotations")
        if isinstance(raw_anns, list):
            for idx, raw_ann in enumerate(raw_anns[:8], start=1):
                spec = VisualAnnotationSpec.from_dict(
                    raw_ann,
                    screen_width=sw,
                    screen_height=sh,
                    default_id=f"ann-{idx}",
                )
                if spec is not None:
                    annotations.append(spec)
        if not annotations:
            annotations = _build_target_annotations(
                action=action,
                x=x,
                y=y,
                bounds=bounds,
                label_fa=label_fa,
                screen_width=sw,
                screen_height=sh,
                dry_run=self.config.dry_run_gui_actions,
                risk_level=risk_level,
            )

        return GuiActionPlan(
            action=action,
            x=x,
            y=y,
            bounds=bounds,
            text=text,
            keys=keys,
            delta_x=delta_x,
            delta_y=delta_y,
            label_fa=label_fa,
            risk_level=risk_level,
            confidence=confidence,
            annotations=annotations,
            source="vlm",
        )
