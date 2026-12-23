"""Fast file search via Everything SDK (Everything64.dll + IPC)."""

from __future__ import annotations

import ctypes
import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import paths

# Error codes from Everything SDK
EVERYTHING_OK = 0
EVERYTHING_ERROR_IPC = 2  # Everything.exe not running

EVERYTHING_REQUEST_FILE_NAME = 0x00000001
EVERYTHING_REQUEST_PATH = 0x00000002
EVERYTHING_REQUEST_FULL_PATH_AND_FILE_NAME = 0x00000004
EVERYTHING_REQUEST_SIZE = 0x00000010
EVERYTHING_REQUEST_DATE_MODIFIED = 0x00000040

# Spoken Persian / English type words → extensions
EXTENSION_MAP = {
    "ورد": [".doc", ".docx"],
    "word": [".doc", ".docx"],
    "doc": [".doc", ".docx"],
    "docx": [".docx"],
    "اکسل": [".xls", ".xlsx"],
    "excel": [".xls", ".xlsx"],
    "xls": [".xls", ".xlsx"],
    "xlsx": [".xlsx"],
    "پی دی اف": [".pdf"],
    "پی‌دی‌اف": [".pdf"],
    "pdf": [".pdf"],
    "پاورپوینت": [".ppt", ".pptx"],
    "powerpoint": [".ppt", ".pptx"],
    "ppt": [".ppt", ".pptx"],
    "pptx": [".pptx"],
    "متن": [".txt"],
    "txt": [".txt"],
}

# Skip noisy system locations by default
EXCLUDE_PARTS = (
    "\\windows\\",
    "\\program files\\",
    "\\program files (x86)\\",
    "\\programdata\\",
    "\\appdata\\",
    "\\$recycle.bin\\",
)

DLL_PATH = paths.resource_path("Everything64.dll")

# Persian reply when Everything is not running (spoken aloud)
NOT_RUNNING_FA = (
    "برنامه Everything روشن نیست. لطفاً Everything را باز کن و دوباره بگو."
)


@dataclass
class Hit:
    full_path: str
    size_bytes: int
    modified: datetime | None

    @property
    def name(self) -> str:
        return Path(self.full_path).name


class EverythingError(Exception):
    """Search failed; .message is safe to speak."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


_dll = None


def _load_dll():
    global _dll
    if _dll is not None:
        return _dll
    dll_path = paths.resource_path("Everything64.dll")
    if not dll_path.is_file():
        raise EverythingError(
            f"فایل Everything64.dll کنار پروژه پیدا نشد ({dll_path.name})."
        )
    dll = ctypes.WinDLL(str(dll_path))
    # Prototypes (Unicode entry points)
    dll.Everything_SetSearchW.argtypes = [ctypes.c_wchar_p]
    dll.Everything_SetSearchW.restype = None
    dll.Everything_SetMax.argtypes = [ctypes.c_uint32]
    dll.Everything_SetMax.restype = None
    dll.Everything_SetRequestFlags.argtypes = [ctypes.c_uint32]
    dll.Everything_SetRequestFlags.restype = None
    dll.Everything_QueryW.argtypes = [ctypes.c_bool]
    dll.Everything_QueryW.restype = ctypes.c_bool
    dll.Everything_GetLastError.argtypes = []
    dll.Everything_GetLastError.restype = ctypes.c_uint32
    dll.Everything_GetNumResults.argtypes = []
    dll.Everything_GetNumResults.restype = ctypes.c_uint32
    dll.Everything_GetResultFullPathNameW.argtypes = [
        ctypes.c_uint32, ctypes.c_wchar_p, ctypes.c_uint32
    ]
    dll.Everything_GetResultFullPathNameW.restype = ctypes.c_uint32
    dll.Everything_GetResultSize.argtypes = [
        ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint64)
    ]
    dll.Everything_GetResultSize.restype = ctypes.c_bool
    dll.Everything_GetResultDateModified.argtypes = [
        ctypes.c_uint32, ctypes.POINTER(ctypes.c_uint64)
    ]
    dll.Everything_GetResultDateModified.restype = ctypes.c_bool
    _dll = dll
    return dll


def _filetime_to_dt(ft: int) -> datetime | None:
    # Windows FILETIME: 100ns since 1601-01-01 UTC
    if not ft or ft <= 0:
        return None
    try:
        epoch = datetime(1601, 1, 1, tzinfo=timezone.utc)
        return (epoch + timedelta(microseconds=ft // 10)).astimezone()
    except Exception:
        return None


def _is_excluded(path: str) -> bool:
    low = path.lower().replace("/", "\\")
    return any(p in low for p in EXCLUDE_PARTS)


def normalize_extension(extension: str | None) -> list[str]:
    """Map 'ورد' / '.docx' / 'docx' → list of dotted extensions."""
    if not extension:
        return []
    raw = extension.strip().lower().replace("٫", ".")
    if raw in EXTENSION_MAP:
        return EXTENSION_MAP[raw]
    # Multiword extensions such as PDF may arrive as one normalized word.
    compact = raw.replace(" ", "").replace("\u200c", "")
    for key, exts in EXTENSION_MAP.items():
        if key.replace(" ", "").replace("\u200c", "") == compact:
            return exts
    if not raw.startswith("."):
        raw = "." + raw
    return [raw]


def build_query(query: str, extension: str | None = None) -> str:
    """Build an Everything query string with optional ext: filter."""
    q = (query or "").strip()
    exts = normalize_extension(extension)
    # If user already put an extension in the query, keep it
    if exts:
        # Everything: ext:docx OR use multiple searches merged by caller
        if len(exts) == 1:
            return f"{q} ext:{exts[0].lstrip('.')}"
        parts = [f"({q} ext:{e.lstrip('.')})" for e in exts]
        return "|".join(parts)
    return q


def search(query: str, max_results: int = 8,
           extension: str | None = None) -> list[Hit]:
    """
    Search with Everything. Raises EverythingError with a Persian message
    if the service/DLL is unavailable — never crashes the assistant.
    """
    q = build_query(query, extension)
    if not q.strip():
        return []

    try:
        dll = _load_dll()
    except EverythingError:
        raise
    except OSError as e:
        raise EverythingError(f"نتوانستم کتابخانه Everything را بارگذاری کنم: {e}") from e

    max_results = max(1, min(50, int(max_results or 8)))
    flags = (
        EVERYTHING_REQUEST_FILE_NAME
        | EVERYTHING_REQUEST_PATH
        | EVERYTHING_REQUEST_FULL_PATH_AND_FILE_NAME
        | EVERYTHING_REQUEST_SIZE
        | EVERYTHING_REQUEST_DATE_MODIFIED
    )

    # Ask for extras then filter — system folders are common noise
    dll.Everything_SetMax(ctypes.c_uint32(max_results * 5))
    dll.Everything_SetRequestFlags(ctypes.c_uint32(flags))
    dll.Everything_SetSearchW(q)
    ok = dll.Everything_QueryW(True)
    if not ok:
        err = dll.Everything_GetLastError()
        if err == EVERYTHING_ERROR_IPC:
            raise EverythingError(NOT_RUNNING_FA)
        raise EverythingError(f"جستجوی Everything خطا داد (کد {err}).")

    n = int(dll.Everything_GetNumResults())
    buf = ctypes.create_unicode_buffer(32768)
    hits: list[Hit] = []
    for i in range(n):
        dll.Everything_GetResultFullPathNameW(i, buf, len(buf))
        path = buf.value
        if not path or _is_excluded(path):
            continue
        if os.path.isdir(path):
            continue
        size = ctypes.c_uint64(0)
        dll.Everything_GetResultSize(i, ctypes.byref(size))
        ft = ctypes.c_uint64(0)
        dll.Everything_GetResultDateModified(i, ctypes.byref(ft))
        hits.append(Hit(path, int(size.value), _filetime_to_dt(int(ft.value))))
        if len(hits) >= max_results:
            break
    return hits


def format_hits_fa(hits: list[Hit]) -> str:
    """Short Persian list for voice: ۱) name …"""
    if not hits:
        return "چیزی پیدا نشد."
    lines = []
    for i, h in enumerate(hits, 1):
        lines.append(f"{i}) {h.name}")
    return "پیدا کردم: " + "، ".join(lines)
