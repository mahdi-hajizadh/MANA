"""Windows file helpers: create, open, print, find under the user profile."""

from __future__ import annotations

import ctypes
import datetime
import os
import re
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

HOME = Path.home()

# Spoken Persian/English → folder key
FOLDER_ALIASES = {
    "دسکتاپ": "desktop",
    "دکستاپ": "desktop",
    "دکستاب": "desktop",  # Whisper often drops the initial consonant in the Persian word for PDF.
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

# Spoken type → real extension
FILE_TYPE_EXT = {
    "وورد": ".docx",  # Whisper sometimes repeats the Persian letter vav.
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

# Words that must never become the file name
NAME_NOISE = {
    "فایل", "سند", "یه", "یک", "رو", "را", "روی", "تو", "توی", "به", "با",
    "صفحه", "دسکتاپ", "دکستاپ", "دکستاب", "اسناد", "دانلود",
    "بساز", "بسازید", "بسازش", "بزار", "بذار", "بگذار", "کن", "کنید",
    "اسمش", "نامش", "اسم", "نام", "لطفا", "برای", "من", "جدید",
    "ورد", "وورد", "word", "اکسل", "excel", "پی", "دی", "اف", "pdf",
    "پاورپوینت", "متن", "txt", "docx", "xlsx",
}


def _known_folder(csidl: int) -> Path | None:
    """Resolve real Desktop/Documents (OneDrive-aware) via Windows shell."""
    buf = ctypes.create_unicode_buffer(260)
    # SHGetFolderPathW
    if ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf) == 0:
        p = Path(buf.value)
        if p.exists():
            return p
    return None


def _folder_map() -> dict[str, Path]:
    # CSIDL_DESKTOP=0, PERSONAL(Documents)=5, MYPICTURES=39; Downloads via env
    desktop = _known_folder(0) or (HOME / "Desktop")
    documents = _known_folder(5) or (HOME / "Documents")
    pictures = _known_folder(39) or (HOME / "Pictures")
    downloads = Path(os.environ.get("USERPROFILE", str(HOME))) / "Downloads"
    if not downloads.exists():
        downloads = HOME / "Downloads"
    return {
        "desktop": desktop,
        "documents": documents,
        "downloads": downloads,
        "pictures": pictures,
        "music": HOME / "Music",
        "videos": HOME / "Videos",
        "mana": documents / "Mana",
    }


def _safe_name(name: str) -> str:
    name = (name or "").strip().strip('"').strip("'")
    name = name.replace("\\", "_").replace("/", "_")
    name = re.sub(r'[<>:"|?*]', "_", name)
    return name.strip(" .")


def resolve_folder(folder: str | None = None) -> Path:
    key = (folder or "desktop").strip().lower()
    key = FOLDER_ALIASES.get(key, key)
    path = _folder_map().get(key, _folder_map()["desktop"])
    path.mkdir(parents=True, exist_ok=True)
    return path


def _under_home(path: Path) -> bool:
    try:
        path.resolve().relative_to(HOME.resolve())
        return True
    except ValueError:
        # OneDrive Desktop can sit outside HOME string-wise on some setups
        try:
            desk = resolve_folder("desktop").resolve()
            path.resolve().relative_to(desk.parent)
            return True
        except Exception:
            return False


def detect_file_type(text: str) -> str:
    """Return extension like '.docx' from Persian/English type words, else ''."""
    t = (text or "").lower()
    for key in sorted(FILE_TYPE_EXT, key=len, reverse=True):
        if key in t:
            return FILE_TYPE_EXT[key]
    return ""


def clean_create_name(name: str) -> str:
    """Keep only the real title; drop «فایل وورد» / type words."""
    name = _safe_name(name)
    if not name:
        return ""
    # If extension present, keep stem for cleaning then re-add later
    stem = Path(name).stem if Path(name).suffix else name
    parts = [p for p in re.split(r"[\s_]+", stem) if p and p.lower() not in NAME_NOISE]
    return " ".join(parts).strip()


def _write_minimal_docx(path: Path, content: str = "") -> None:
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


def _write_minimal_xlsx(path: Path) -> None:
    """Minimal spreadsheet Excel can open."""
    content_types = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
  <Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>
</Types>
"""
    rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/>
</Relationships>
"""
    workbook = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
 xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
  <sheets><sheet name="Sheet1" sheetId="1" r:id="rId1"/></sheets>
</workbook>
"""
    wb_rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
</Relationships>
"""
    sheet = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
  <sheetData/>
</worksheet>
"""
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", rels)
        z.writestr("xl/workbook.xml", workbook)
        z.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        z.writestr("xl/worksheets/sheet1.xml", sheet)


def create_file(name: str, content: str = "", folder: str = "desktop",
                open_after: bool = True, file_type: str = "") -> str:
    """Create a file with the right Office type and folder."""
    name = clean_create_name(name)
    if not name:
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        name = f"Mana_{stamp}"

    wanted = detect_file_type(file_type) or detect_file_type(name)
    ext = Path(name).suffix.lower()
    if wanted:
        name = str(Path(name).with_suffix(wanted)) if ext else name + wanted
        ext = Path(name).suffix.lower()
    elif not ext:
        name += ".txt"
        ext = ".txt"

    dest = resolve_folder(folder) / name
    if not _under_home(dest):
        raise PermissionError("Can only create files inside your user profile")

    if ext == ".docx":
        _write_minimal_docx(dest, content or "")
    elif ext == ".xlsx":
        _write_minimal_xlsx(dest)
    elif ext in {".pptx", ".pdf"}:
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
    os.startfile(str(path))  # type: ignore[attr-defined]
    return str(path)


def print_file(path: str | Path, copies: int = 1) -> str:
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(str(path))
    copies = max(1, min(10, int(copies or 1)))
    for _ in range(copies):
        os.startfile(str(path), "print")  # type: ignore[attr-defined]
    return str(path)


def find_file(name: str, folder: str | None = None) -> Path | None:
    name = _safe_name(name)
    needle = name.lower()
    roots = [resolve_folder(folder)] if folder else list(_folder_map().values())

    for root in roots:
        if not root.exists():
            continue
        try:
            for p in root.iterdir():
                if p.is_file() and (
                    p.name.lower() == needle or p.stem.lower() == Path(needle).stem.lower()
                ):
                    return p
        except PermissionError:
            continue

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


def extract_filename_from_persian(text: str) -> str | None:
    """Prefer «اسمش X»; never return type words like وورد/اکسل."""
    t = text.strip()
    patterns = [
        r"اسمش\s*(?:بزار|بذار|بگذار)?\s*([^\s\.]+)",
        r"نامش\s*(?:بزار|بذار|بگذار)?\s*([^\s\.]+)",
        r"به\s+اسم\s+([^\s\.]+)",
        r"با\s+اسم\s+([^\s\.]+)",
        r"اسم\s+([^\s\.]+)",
    ]
    for pat in patterns:
        m = re.search(pat, t, re.IGNORECASE)
        if m:
            name = clean_create_name(m.group(1))
            if name:
                return name

    # Return None without an explicit name so the caller can supply one. Ignore generic Word-file phrases.
    return None
