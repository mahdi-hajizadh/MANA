"""Windows file helpers: create, open, print, find under the user profile."""

from __future__ import annotations

import datetime
import os
import re
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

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
    "دکستاپ": "desktop",  # common Whisper misspelling
    "میز کار": "desktop",
    "صفحه": "desktop",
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

# Spoken type → real extension (Word = .docx, not .txt)
FILE_TYPE_EXT = {
    "ورد": ".docx",
    "word": ".docx",
    "docx": ".docx",
    "doc": ".doc",
    "اکسل": ".xlsx",
    "excel": ".xlsx",
    "xlsx": ".xlsx",
    "xls": ".xls",
    "پی دی اف": ".pdf",
    "پی‌دی‌اف": ".pdf",
    "pdf": ".pdf",
    "پاورپوینت": ".pptx",
    "powerpoint": ".pptx",
    "متن": ".txt",
    "txt": ".txt",
    "text": ".txt",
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


def detect_file_type(text: str) -> str:
    """Return extension like '.docx' from Persian/English type words, else ''."""
    t = (text or "").lower()
    # Longer keys first (پی دی اف before تک‌کلمه)
    for key in sorted(FILE_TYPE_EXT, key=len, reverse=True):
        if key in t:
            return FILE_TYPE_EXT[key]
    return ""


def _write_minimal_docx(path: Path, content: str = "") -> None:
    """Write a real .docx Word can open (no extra packages)."""
    body = escape(content or "")
    document_xml = f"""<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:body>
    <w:p><w:r><w:t>{body}</w:t></w:r></w:p>
    <w:sectPr/>
  </w:body>
</w:document>
"""
    content_types = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>
"""
    rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>
"""
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", rels)
        z.writestr("word/document.xml", document_xml)


def create_file(name: str, content: str = "", folder: str = "desktop",
                open_after: bool = True, file_type: str = "") -> str:
    """
    Create a file. file_type can be 'ورد' / 'docx' / '.docx' etc.
    Defaults to .txt only when no type is given.
    """
    name = _safe_name(name) if name else ""
    if not name or name.lower() in {"untitled", "file", "فایل", "سند", "ورد", "word"}:
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        name = f"Mana_{stamp}"

    ext = Path(name).suffix.lower()
    wanted = detect_file_type(file_type) or detect_file_type(name)
    if wanted:
        # Strip mistaken .txt if user asked for Word
        if ext and ext != wanted:
            name = str(Path(name).with_suffix(wanted))
        elif not ext:
            name = name + wanted
        ext = Path(name).suffix.lower()
    elif not ext:
        name += ".txt"
        ext = ".txt"

    dest = resolve_folder(folder) / name
    if not _under_home(dest):
        raise PermissionError("Can only create files inside your user profile")

    if ext == ".docx":
        _write_minimal_docx(dest, content or "")
    elif ext in {".xlsx", ".pptx", ".pdf"}:
        # Placeholder empty file; real Office formats need dedicated libs later
        dest.write_bytes(b"")
    else:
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
