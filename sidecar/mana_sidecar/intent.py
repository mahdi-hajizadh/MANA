"""Deterministic Persian intent router for Mana v1.0."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .asr_fix import fix_asr

# Match only exact or short quit phrases and avoid stemming unrelated words.
QUIT_EXACT: frozenset[str] = frozenset(
    {
        "بستش",
        "ببندش",
        "بستشو",
        "ببندشو",
        "بسته شو",
        "ببند",
        "خاموش",
        "خاموش شو",
        "خاموش شد",
        "خاموششو",
        "خاموششد",
        "خاموشش",
        "خاموش بشو",
        "خروج",
        "خداحافظ",
        "خدا حافظ",
        "خدانگهدار",
        "خدا نگهدار",
        "مانا رو ببند",
        "برنامه رو ببند",
        "خودت رو ببند",
        "خودتو ببند",
        "خودت را ببند",
        "از برنامه خارج",
        "خروج از مانا",
        "برو کنار",
    }
)
QUIT_PHRASES: tuple[str, ...] = (
    "خاموش شو",
    "خاموشش کن",
    "خاموش بشو",
    "خاموش شد",
    "بسته شو",
    "ببندش کن",
    "خودت رو ببند",
    "خودتو ببند",
    "خودت را ببند",
    "مانا رو ببند",
    "برنامه رو ببند",
    "از برنامه خارج",
    "خروج از مانا",
    "خداحافظ",
    "خدا حافظ",
    "خدانگهدار",
    "خدا نگهدار",
    "برو کنار",
)

STOP_PHRASES: tuple[str, ...] = ("بس کن", "ساکت شو", "قطع کن", "دیگه حرف نزن", "ساکت")

YES: frozenset[str] = frozenset(
    {"بله", "آره", "آری", "بلی", "yes", "y", "ok", "okay", "باشه", "حتما", "انجام بده", "مطمئنم"}
)
NO: frozenset[str] = frozenset(
    {"نه", "نخیر", "no", "n", "لغو", "بیخیال", "نکن", "صرف نظر"}
)

CHAT_MARKERS: tuple[str, ...] = (
    "سلام",
    "درود",
    "چطوری",
    "چطوره",
    "خوبی",
    "خوبید",
    "احوال",
    "حالت",
    "چه خبر",
    "صبح بخیر",
    "شب بخیر",
    "ممنون",
    "مرسی",
    "عاشقتم",
    "دوست دارم",
    "حرف بزن",
    "گپ بزن",
    "صحبت",
    "کی هستی",
    "اسمت چیه",
    "معارفه",
)

CAPABILITY_ASK: tuple[str, ...] = (
    "قابلیت",
    "چی بلدی",
    "چه کار",
    "کارهایی",
    "کارایی",
    "دستور",
    "چیکار",
    "چی کار",
    "میتونی",
    "می‌تونی",
    "بلدی",
    "چیکارا",
)
CAPABILITY_WANT: tuple[str, ...] = (
    "بگو",
    "توضیح",
    "ببین",
    "چیه",
    "کامل",
    "تمامی",
    "لیست",
    "چی هست",
)

ACTION_VERBS: tuple[str, ...] = (
    "باز کن",
    "بازش کن",
    "ببند",
    "ببندش",
    "بساز",
    "درست کن",
    "ایجاد",
    "پرینت",
    "چاپ",
    "حذف",
    "پاک کن",
    "جستجو",
    "سرچ",
    "پیدا کن",
    "صدا",
    "ولوم",
    "روشنایی",
    "نور",
    "اسکرین",
    "عکس از صفحه",
    "سایت",
    "گوگل",
    "تایمر",
    "یادآور",
    "آلارم",
    "کلیپبورد",
    "کلیپ بورد",
    "کلیپ‌بورد",
    "آهنگ",
    "موزیک",
    "پخش",
    "کوچک کن",
    "بزرگ کن",
    "مینیمایز",
    "ماکسیمایز",
    "پوشه",
    "فولدر",
    "فایل",
    "ساعت",
    "تاریخ",
    "امروز",
    "باتری",
    "شارژ",
    "قفل",
    "لاک",
    "تنظیمات",
    "ستینگ",
    "بخواب",
    "خواباند",
    "حالت خواب",
    "خاموش کن سیستم",
    "سیستم رو خاموش",
    "ری استارت",
    "ری‌استارت",
    "سطل زباله",
    "بنویس",
    "تایپ",
    "جستجو کن",
    "از اینترنت",
    "از وب",
    "بگو کیه",
    "بگو چیه",
    # v1.1 on-demand screen awareness, visual guide & GUI automation
    "روی صفحه",
    "رو صفحه",
    "تو صفحه",
    "متن صفحه",
    "متن روی صفحه",
    "صفحه رو ببین",
    "صفحه نمایش",
    "این ارور",
    "این خطا",
    "ارور چیه",
    "خطا چیه",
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
    "کلیک کن",
    "کلیک",
    "بزن روش",
    "اسکرول",
    "بکش پایین",
    "بکش بالا",
    "کلید ترکیبی",
    "ترکیب کلید",
    # v1.2 multi-step autonomous GUI workflows
    "برو تو",
    "برو توی",
    "مراحل",
    "مرحله به مرحله",
    "گام به گام",
    "و بعد",
    "بعدش",
    "سپس",
    "خودت انجام",
)

ACTION_APPS: tuple[str, ...] = (
    "کروم",
    "تلگرام",
    "فایرفاکس",
    "ورد",
    "اکسل",
    "نوت",
    "اسپاتیفای",
    "دیسکورد",
    "یوتیوب",
    "واتساپ",
    "ماشین حساب",
    "وی اس کد",
    "ویژوال استودیو",
    "edge",
    "اج",
)

OTHER_APP_CLOSE: tuple[str, ...] = (
    "کروم",
    "فایرفاکس",
    "تلگرام",
    "ورد",
    "اکسل",
    "نوت پد",
    "نوتپد",
    "پنجره",
    "فایل",
    "سایت",
    "سیستم",
    "کامپیوتر",
    "لپ تاپ",
    "لپ‌تاپ",
)

_YES_PHRASES: tuple[str, ...] = (
    "بله",
    "آره",
    "آری",
    "بلی",
    "باشه",
    "حتما",
    "انجام بده",
    "مطمئنم",
    "yes",
    "ok",
    "okay",
)
_NO_PHRASES: tuple[str, ...] = (
    "نه",
    "نخیر",
    "لغو",
    "بیخیال",
    "نکن",
    "صرف نظر",
    "no",
)

_ORDINAL: dict[str, int] = {
    "اولی": 1,
    "اول": 1,
    "یکمی": 1,
    "۱": 1,
    "1": 1,
    "دومی": 2,
    "دوم": 2,
    "۲": 2,
    "2": 2,
    "سومی": 3,
    "سوم": 3,
    "۳": 3,
    "3": 3,
    "چهارمی": 4,
    "چهارم": 4,
    "۴": 4,
    "4": 4,
    "پنجمی": 5,
    "پنجم": 5,
    "۵": 5,
    "5": 5,
}


@dataclass(frozen=True)
class Intent:
    kind: str  # quit|stop|confirm_yes|confirm_no|confirm_wait|capability|chat|focus|action|unknown
    text: str
    confidence: float = 0.8
    ordinal: int | None = None
    wants_print: bool = False


def normalize(text: str) -> str:
    t = fix_asr(text or "")
    t = t.strip().lower()
    return t.strip("۔.!?؟،, ").strip()


def _contains_phrase(t: str, phrase: str) -> bool:
    """Match a word or multi-word phrase on Unicode word boundaries."""
    pattern = re.escape(phrase).replace(r"\ ", r"[\s\u200c]+")
    return bool(re.search(rf"(?<!\w){pattern}(?!\w)", t))


def is_yes(text: str) -> bool:
    t = normalize(text)
    if t in YES:
        return True
    return any(_contains_phrase(t, p) for p in _YES_PHRASES)


def is_no(text: str) -> bool:
    t = normalize(text)
    if t in NO:
        return True
    return any(_contains_phrase(t, p) for p in _NO_PHRASES)


def wants_quit(text: str) -> bool:
    t = normalize(text)
    if not t:
        return False
    compact = t.replace(" ", "").replace("\u200c", "")
    if any(a in t for a in OTHER_APP_CLOSE):
        if "مانا" not in t and "برنامه" not in t and "خودت" not in t:
            return False
    if t in QUIT_EXACT or compact in {x.replace(" ", "").replace("\u200c", "") for x in QUIT_EXACT}:
        return True
    if len(t) <= 16 and any(p in t for p in QUIT_PHRASES):
        return True
    if compact in ("خداحافط", "خداحافظ"):
        return True
    return False


def wants_stop(text: str) -> bool:
    t = normalize(text)
    if "قطع کن" in t and any(w in t for w in ("موزیک", "آهنگ", "صدا", "ولوم", "پخش")):
        return False
    return any(w in t for w in STOP_PHRASES)


def is_capability(text: str) -> bool:
    t = normalize(text)
    ask = any(w in t for w in CAPABILITY_ASK)
    want = any(w in t for w in CAPABILITY_WANT)
    return ask and want


def looks_like_action(text: str) -> bool:
    t = normalize(text)
    if any(v in t for v in ACTION_VERBS):
        return True
    if any(a in t for a in ACTION_APPS) and any(
        w in t for w in ("باز", "ببند", "بیار", "بزن", "اجرا", "کن")
    ):
        return True
    if any(w in t for w in ("بازش کن", "ببندش", "همونو", "همینو", "اونو")):
        return True
    return False


def is_chat(text: str) -> bool:
    t = normalize(text)
    if is_capability(t):
        return True
    if any(m in t for m in CHAT_MARKERS):
        if looks_like_action(t):
            return False
        return True
    if any(w in t for w in ("کامل", "مفصل", "جزئیات", "توضیح بده")) and not looks_like_action(t):
        return True
    return False


def ordinal_index(text: str) -> int | None:
    t = normalize(text)
    for k, v in _ORDINAL.items():
        if re.search(rf"(^|[^\w]){re.escape(k)}([^\w]|$)", t):
            return v
    return None


def classify(text: str, *, has_pending: bool = False, has_hits: bool = False) -> Intent:
    """Return the best routing intent for this utterance."""
    raw = (text or "").strip()
    t = normalize(raw)
    if not t:
        return Intent("unknown", raw, 0.0)

    if wants_quit(t):
        return Intent("quit", raw, 1.0)

    if wants_stop(t):
        return Intent("stop", raw, 0.95)

    if has_pending:
        if is_yes(t):
            return Intent("confirm_yes", raw, 0.95)
        if is_no(t):
            return Intent("confirm_no", raw, 0.95)
        if not looks_like_action(t) and not is_chat(t):
            return Intent("confirm_wait", raw, 0.7)

    ord_i = ordinal_index(t) if has_hits else None
    if ord_i and has_hits:
        return Intent(
            "focus",
            raw,
            0.9,
            ordinal=ord_i,
            wants_print=any(w in t for w in ("پرینت", "چاپ")),
        )

    if is_capability(t):
        return Intent("capability", raw, 0.95)

    if looks_like_action(t):
        return Intent("action", raw, 0.85)

    if is_chat(t):
        return Intent("chat", raw, 0.8)

    if len(t) < 18:
        return Intent("chat", raw, 0.55)
    return Intent("action", raw, 0.5)
