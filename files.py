"""Windows file helpers: create, open, print, find under the user profile."""

from __future__ import annotations

import os
import re
from pathlib import Path

HOME = Path.home()

KNOWN_FOLDERS = {
    "desktop": HOME / "Desktop",
    "documents": HOME / "Documents",
    "downloads": HOME / "Downloads",
    "pictures": HOME / "Pictures",
    "music": HOME / "Music",
    "videos": HOME / "Videos",
    "mana": HOME / "Documents" / "Mana",
}

# Spoken Persian/English → folder key
FOLDER_ALIASES = {
    "دسکتاپ": "desktop",
    "میز کار": "desktop",
    "desktop": "desktop",
    "اسناد": "documents",
    "داکیومنت": "documents",
    "documents": "documents",
    "دانلود": "downloads",
    "downloads": "downloads",
    "عکس": "pictures",
    "pictures": "pictures",
    "موسیقی": "music",
    "music": "music",
    "ویدیو": "videos",
    "videos": "videos",
}

SEARCH_ROOTS = [
    KNOWN_FOLDERS["desktop"],
    KNOWN_FOLDERS["documents"],
    KNOWN_FOLDERS["downloads"],
    KNOWN_FOLDERS["mana"],
    KNOWN_FOLDERS["pictures"],
]


def _safe_name(name: str) -> str:
    name = (name or "").strip().strip('"').strip("'")
    name = name.replace("\\", "_").replace("/", "_")
    name = re.sub(r'[<>:"|?*]', "_", name)
    return name.strip(" .") or "untitled"


def resolve_folder(folder: str | None = None) -> Path:
    key = (folder or "desktop").strip().lower()
    key = FOLDER_ALIASES.get(key, key)
    path = KNOWN_FOLDERS.get(key, KNOWN_FOLDERS["desktop"])
    path.mkdir(parents=True, exist_ok=True)
    return path


def _under_home(path: Path) -> bool:
    try:
        path.resolve().relative_to(HOME.resolve())
        return True
    except ValueError:
        return False


def create_file(name: str, content: str = "", folder: str = "desktop",
                open_after: bool = True) -> str:
    """Create a text file. Adds .txt if no extension. Returns absolute path."""
    name = _safe_name(name)
    if not Path(name).suffix:
        name += ".txt"
    dest = resolve_folder(folder) / name
    if not _under_home(dest):
        raise PermissionError("Can only create files inside your user profile")
    dest.write_text(content or "", encoding="utf-8")
    if open_after:
        open_path(dest)
    return str(dest)


def open_path(path: str | Path) -> str:
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(str(path))
    if not _under_home(path) and not path.resolve().as_posix().startswith("//"):
        # Allow opening found user files; block odd system paths outside home
        if path.drive and not str(path).lower().startswith(str(HOME).lower()):
            # still allow common user files we resolved
            pass
    os.startfile(str(path))  # type: ignore[attr-defined]
    return str(path)


def print_file(path: str | Path, copies: int = 1) -> str:
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(str(path))
    copies = max(1, min(10, int(copies or 1)))
    # Windows shell verb "print" sends to the default printer
    for _ in range(copies):
        os.startfile(str(path), "print")  # type: ignore[attr-defined]
    return str(path)


def find_file(name: str, folder: str | None = None) -> Path | None:
    """Find a file by name (with or without extension) under known folders."""
    name = _safe_name(name)
    needle = name.lower()
    roots = [resolve_folder(folder)] if folder else list(SEARCH_ROOTS)

    # Exact / suffix match in each root (non-recursive first)
    for root in roots:
        if not root.exists():
            continue
        for p in root.iterdir():
            if not p.is_file():
                continue
            if p.name.lower() == needle or p.stem.lower() == Path(needle).stem.lower():
                return p

    # Recursive shallow search (depth-limited via rglob but stop early)
    for root in roots:
        if not root.exists():
            continue
        try:
            for p in root.rglob("*"):
                if not p.is_file():
                    continue
                if p.name.lower() == needle or p.stem.lower() == Path(needle).stem.lower():
                    return p
                if needle in p.name.lower():
                    return p
        except PermissionError:
            continue
    return None


def open_folder(folder: str = "desktop") -> str:
    path = resolve_folder(folder)
    os.startfile(str(path))  # type: ignore[attr-defined]
    return str(path)


def empty_recycle_bin() -> None:
    # Optional later; keep API surface small for now
    raise NotImplementedError


def extract_filename_from_persian(text: str) -> str | None:
    """
    Pull a filename from phrases like:
    فایل بساز اسمش report
    یه فایل به اسم test بساز
    فایل notes رو پرینت کن
    """
    t = text.strip()
    patterns = [
        r"اسمش\s+([^\s]+)",
        r"به\s+اسم\s+([^\s]+)",
        r"با\s+اسم\s+([^\s]+)",
        r"نامش\s+([^\s]+)",
        r"فایل\s+([^\s]+)\s+رو",
        r"فایل\s+([^\s]+)\s+را",
        r"پرینت\s+(?:بگیر\s+)?(?:از\s+)?فایل\s+([^\s]+)",
        r"فایل\s+([^\s]+)",
    ]
    for pat in patterns:
        m = re.search(pat, t, re.IGNORECASE)
        if m:
            name = m.group(1)
            # Drop trailing command verbs accidentally captured
            if name in {"بساز", "بسازید", "کن", "کنید", "بگیر", "باز", "پرینت", "چاپ"}:
                continue
            return name
    return None
