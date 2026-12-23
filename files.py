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
    "دکستاب": "desktop",  # Whisper often drops the Persian letter pe.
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
    "pptx": ".pptx",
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
    if not hasattr(ctypes, "windll"):
        return None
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


def _write_minimal_pdf(path: Path, content: str = "") -> None:
    """Write a valid minimal PDF 1.4 file (ASCII-safe text or blank page)."""
    stream_data = b""
    text = (content or "").replace("\r\n", "\n").replace("\r", "\n")
    if text and text.isascii():
        lines = []
        for raw_line in text.split("\n"):
            cleaned = "".join(
                "    " if ch == "\t" else ch
                for ch in raw_line
                if ch == "\t" or 0x20 <= ord(ch) <= 0x7E
            )
            escaped = (
                cleaned.replace("\\", "\\\\")
                .replace("(", "\\(")
                .replace(")", "\\)")
            )
            lines.append(escaped)
        if any(line.strip() for line in lines):
            ops = ["BT", "/F1 12 Tf", "72 720 Td", "16 TL"]
            for idx, line in enumerate(lines):
                if idx > 0:
                    ops.append("T*")
                ops.append(f"({line}) Tj")
            ops.append("ET")
            stream_data = "\n".join(ops).encode("ascii")

    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        f"<< /Length {len(stream_data)} >>\nstream\n".encode("ascii")
        + stream_data
        + b"\nendstream",
    ]

    buf = bytearray(b"%PDF-1.4\n")
    offsets: list[int] = []
    for idx, obj in enumerate(objects, start=1):
        offsets.append(len(buf))
        buf.extend(f"{idx} 0 obj\n".encode("ascii"))
        buf.extend(obj)
        buf.extend(b"\nendobj\n")

    xref_offset = len(buf)
    buf.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    buf.extend(b"0000000000 65535 f \n")
    for off in offsets:
        buf.extend(f"{off:010d} 00000 n \n".encode("ascii"))

    buf.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF\n"
        ).encode("ascii")
    )
    path.write_bytes(bytes(buf))


def _write_minimal_pptx(path: Path) -> None:
    """Write a valid minimal OpenXML presentation PowerPoint can open."""
    content_types = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/ppt/presentation.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>
  <Override PartName="/ppt/slideMasters/slideMaster1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideMaster+xml"/>
  <Override PartName="/ppt/slideLayouts/slideLayout1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slideLayout+xml"/>
  <Override PartName="/ppt/slides/slide1.xml" ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>
</Types>
"""
    rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="ppt/presentation.xml"/>
</Relationships>
"""
    presentation = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:presentation xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"
 xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
 xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">
  <p:sldMasterIdLst>
    <p:sldMasterId id="2147483648" r:id="rId1"/>
  </p:sldMasterIdLst>
  <p:sldIdLst>
    <p:sldId id="256" r:id="rId2"/>
  </p:sldIdLst>
  <p:sldSz cx="9144000" cy="6858000" type="screen4x3"/>
  <p:notesSz cx="6858000" cy="9144000"/>
</p:presentation>
"""
    pres_rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="slideMasters/slideMaster1.xml"/>
  <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide1.xml"/>
</Relationships>
"""
    slide1 = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:sld xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"
 xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
 xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">
  <p:cSld>
    <p:spTree>
      <p:nvGrpSpPr>
        <p:cNvPr id="1" name=""/>
        <p:cNvGrpSpPr/>
        <p:nvPr/>
      </p:nvGrpSpPr>
      <p:grpSpPr/>
    </p:spTree>
  </p:cSld>
  <p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>
</p:sld>
"""
    slide1_rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>
</Relationships>
"""
    slide_layout1 = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:sldLayout xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"
 xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
 xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"
 type="blank" preserve="1">
  <p:cSld name="Blank">
    <p:spTree>
      <p:nvGrpSpPr>
        <p:cNvPr id="1" name=""/>
        <p:cNvGrpSpPr/>
        <p:nvPr/>
      </p:nvGrpSpPr>
      <p:grpSpPr/>
    </p:spTree>
  </p:cSld>
  <p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr>
</p:sldLayout>
"""
    slide_layout1_rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideMaster" Target="../slideMasters/slideMaster1.xml"/>
</Relationships>
"""
    slide_master1 = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<p:sldMaster xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main"
 xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"
 xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main">
  <p:cSld>
    <p:spTree>
      <p:nvGrpSpPr>
        <p:cNvPr id="1" name=""/>
        <p:cNvGrpSpPr/>
        <p:nvPr/>
      </p:nvGrpSpPr>
      <p:grpSpPr/>
    </p:spTree>
  </p:cSld>
  <p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/>
  <p:sldLayoutIdLst>
    <p:sldLayoutId id="2147483649" r:id="rId1"/>
  </p:sldLayoutIdLst>
</p:sldMaster>
"""
    slide_master1_rels = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slideLayout" Target="../slideLayouts/slideLayout1.xml"/>
</Relationships>
"""
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", content_types)
        z.writestr("_rels/.rels", rels)
        z.writestr("ppt/presentation.xml", presentation)
        z.writestr("ppt/_rels/presentation.xml.rels", pres_rels)
        z.writestr("ppt/slides/slide1.xml", slide1)
        z.writestr("ppt/slides/_rels/slide1.xml.rels", slide1_rels)
        z.writestr("ppt/slideLayouts/slideLayout1.xml", slide_layout1)
        z.writestr("ppt/slideLayouts/_rels/slideLayout1.xml.rels", slide_layout1_rels)
        z.writestr("ppt/slideMasters/slideMaster1.xml", slide_master1)
        z.writestr("ppt/slideMasters/_rels/slideMaster1.xml.rels", slide_master1_rels)


def create_file(name: str, content: str = "", folder: str = "desktop",
                open_after: bool = True, file_type: str = "") -> str:
    """Create a file with the right Office type and folder."""
    raw_name = _safe_name(name)
    orig_ext = Path(raw_name).suffix.lower()
    name = clean_create_name(name)
    if not name:
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        name = f"Mana_{stamp}"

    wanted = (
        detect_file_type(file_type)
        or detect_file_type(raw_name)
        or (orig_ext if orig_ext else "")
    )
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
    elif ext == ".pptx":
        _write_minimal_pptx(dest)
    elif ext == ".pdf":
        _write_minimal_pdf(dest, content or "")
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
