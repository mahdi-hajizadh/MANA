"""Cross-platform web lookup and Office/PDF document generation helpers.

No OS-specific APIs are called here; opening, printing, and searching files
must go through JSON-RPC tool_call requests handled by the Rust host.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Callable
from xml.sax.saxutils import escape

USER_AGENT = "ManaAssistant/1.0"

FOLDER_ALIASES: dict[str, str] = {
    "دسکتاپ": "desktop",
    "دکستاپ": "desktop",
    "دکستاب": "desktop",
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
    "mana": "mana",
    "مانا": "mana",
}

FILE_TYPE_EXT: dict[str, str] = {
    "وورد": ".docx",
    "ورد": ".docx",
    "word": ".docx",
    "docx": ".docx",
    "doc": ".doc",
    "اکسل": ".xlsx",
    "excel": ".xlsx",
    "xlsx": ".xlsx",
    "xls": ".xls",
    "پی دی اف": ".pdf",
    "پی\u200cدی\u200cاف": ".pdf",
    "pdf": ".pdf",
    "پاورپوینت": ".pptx",
    "powerpoint": ".pptx",
    "pptx": ".pptx",
    "متن": ".txt",
    "txt": ".txt",
    "text": ".txt",
}

NAME_NOISE: frozenset[str] = frozenset(
    {
        "فایل",
        "سند",
        "یه",
        "یک",
        "رو",
        "را",
        "روی",
        "تو",
        "توی",
        "به",
        "با",
        "صفحه",
        "دسکتاپ",
        "دکستاپ",
        "دکستاب",
        "اسناد",
        "دانلود",
        "بساز",
        "بسازید",
        "بسازش",
        "بزار",
        "بذار",
        "بگذار",
        "کن",
        "کنید",
        "اسمش",
        "نامش",
        "اسم",
        "نام",
        "لطفا",
        "برای",
        "من",
        "جدید",
        "ورد",
        "وورد",
        "word",
        "اکسل",
        "excel",
        "پی",
        "دی",
        "اف",
        "pdf",
        "پاورپوینت",
        "متن",
        "txt",
        "docx",
        "xlsx",
        "pptx",
    }
)


def _folder_map(base_home: Path | None = None) -> dict[str, Path]:
    home = base_home if base_home is not None else Path.home()
    if base_home is None:
        desktop = Path(os.environ.get("XDG_DESKTOP_DIR") or (home / "Desktop"))
        documents = Path(os.environ.get("XDG_DOCUMENTS_DIR") or (home / "Documents"))
        downloads = Path(os.environ.get("XDG_DOWNLOAD_DIR") or (home / "Downloads"))
        pictures = Path(os.environ.get("XDG_PICTURES_DIR") or (home / "Pictures"))
        music = Path(os.environ.get("XDG_MUSIC_DIR") or (home / "Music"))
        videos = Path(os.environ.get("XDG_VIDEOS_DIR") or (home / "Videos"))
    else:
        desktop = home / "Desktop"
        documents = home / "Documents"
        downloads = home / "Downloads"
        pictures = home / "Pictures"
        music = home / "Music"
        videos = home / "Videos"
    return {
        "desktop": desktop,
        "documents": documents,
        "downloads": downloads,
        "pictures": pictures,
        "music": music,
        "videos": videos,
        "mana": documents / "Mana",
    }


def _safe_name(name: str) -> str:
    cleaned = (name or "").strip().strip('"').strip("'")
    cleaned = cleaned.replace("\\", "_").replace("/", "_")
    cleaned = re.sub(r'[<>:"|?*]', "_", cleaned)
    return cleaned.strip(" .")


def _under_home(path: Path, base_home: Path | None = None) -> bool:
    home = (base_home if base_home is not None else Path.home()).resolve()
    try:
        path.resolve().relative_to(home)
        return True
    except ValueError:
        return False


def resolve_folder(folder: str | None = None, base_home: Path | None = None) -> Path:
    key = (folder or "desktop").strip().lower()
    key = FOLDER_ALIASES.get(key, key)
    mapping = _folder_map(base_home)
    path = mapping.get(key, mapping["desktop"])
    path.mkdir(parents=True, exist_ok=True)
    return path


def detect_file_type(text: str) -> str:
    """Return extension like '.docx' from Persian/English type words, else ''."""
    lower = (text or "").lower()
    for key in sorted(FILE_TYPE_EXT, key=len, reverse=True):
        if key in lower:
            return FILE_TYPE_EXT[key]
    return ""


def clean_create_name(name: str) -> str:
    """Keep only the document title; drop filler and file-type words."""
    safe = _safe_name(name)
    if not safe:
        return ""
    stem = Path(safe).stem if Path(safe).suffix else safe
    parts = [p for p in re.split(r"[\s_]+", stem) if p and p.lower() not in NAME_NOISE]
    return " ".join(parts).strip()


def extract_filename_from_persian(text: str) -> str | None:
    """Extract an explicit spoken file name such as «اسمش گزارش» or «فایل گزارش رو»."""
    t = (text or "").strip()
    patterns = (
        r"اسمش\s*(?:بزار|بذار|بگذار)?\s*([^\s.]+)",
        r"نامش\s*(?:بزار|بذار|بگذار)?\s*([^\s.]+)",
        r"به\s+اسم\s+([^\s.]+)",
        r"با\s+اسم\s+([^\s.]+)",
        r"اسم\s+([^\s.]+)",
        r"فایل\s+([^\s.]+)(?:\s+(?:رو|را))?",
    )
    for pat in patterns:
        match = re.search(pat, t, re.IGNORECASE)
        if match:
            candidate = clean_create_name(match.group(1))
            if candidate:
                return candidate
    return None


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
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("word/document.xml", document_xml)


def _write_minimal_xlsx(path: Path) -> None:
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
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("xl/workbook.xml", workbook)
        zf.writestr("xl/_rels/workbook.xml.rels", wb_rels)
        zf.writestr("xl/worksheets/sheet1.xml", sheet)


def _write_minimal_pptx(path: Path) -> None:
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
      <p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>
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
      <p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>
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
      <p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr>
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
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("_rels/.rels", rels)
        zf.writestr("ppt/presentation.xml", presentation)
        zf.writestr("ppt/_rels/presentation.xml.rels", pres_rels)
        zf.writestr("ppt/slides/slide1.xml", slide1)
        zf.writestr("ppt/slides/_rels/slide1.xml.rels", slide1_rels)
        zf.writestr("ppt/slideLayouts/slideLayout1.xml", slide_layout1)
        zf.writestr("ppt/slideLayouts/_rels/slideLayout1.xml.rels", slide_layout1_rels)
        zf.writestr("ppt/slideMasters/slideMaster1.xml", slide_master1)
        zf.writestr("ppt/slideMasters/_rels/slideMaster1.xml.rels", slide_master1_rels)


def _write_minimal_pdf(path: Path, content: str = "") -> None:
    stream_data = b""
    text = (content or "").replace("\r\n", "\n").replace("\r", "\n")
    if text and text.isascii():
        lines: list[str] = []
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


def create_file(
    name: str,
    content: str = "",
    folder: str = "desktop",
    file_type: str = "",
    *,
    base_home: Path | None = None,
) -> str:
    """Create a valid document file inside the user home directory."""
    raw_name = _safe_name(name)
    orig_ext = Path(raw_name).suffix.lower()
    clean_name = clean_create_name(name)
    if not clean_name:
        stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        clean_name = f"Mana_{stamp}"

    wanted = (
        detect_file_type(file_type)
        or detect_file_type(raw_name)
        or (orig_ext if orig_ext else "")
    )
    ext = Path(clean_name).suffix.lower()
    if wanted:
        clean_name = str(Path(clean_name).with_suffix(wanted)) if ext else clean_name + wanted
        ext = Path(clean_name).suffix.lower()
    elif not ext:
        clean_name += ".txt"
        ext = ".txt"

    dest = resolve_folder(folder, base_home=base_home) / clean_name
    if not _under_home(dest, base_home=base_home):
        raise PermissionError("Can only create files inside the user home directory")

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

    return str(dest)


def google_search_url(query: str, *, lucky: bool = False) -> str:
    """Build a Google search URL (opened via Rust open_url tool_call)."""
    url = "https://www.google.com/search?q=" + urllib.parse.quote(query or "")
    if lucky:
        url += "&btnI=1"
    return url


def _fetch_json(url: str, timeout_s: float = 6.0, opener: Callable[..., Any] | None = None) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    open_fn = opener or urllib.request.urlopen
    with open_fn(req, timeout=timeout_s) as resp:
        return json.loads(resp.read().decode("utf-8", errors="ignore"))


def web_lookup(
    query: str,
    max_chars: int = 700,
    *,
    timeout_s: float = 6.0,
    opener: Callable[..., Any] | None = None,
) -> tuple[str, str | None]:
    """Query DuckDuckGo Instant Answer and Wikipedia FA.

    Returns (answer_text, fallback_url). When no instant answer is found,
    fallback_url contains a Google search URL the caller may open via open_url.
    """
    q = (query or "").strip()
    if not q:
        return "چی را جستجو کنم؟", None

    # 1. DuckDuckGo Instant Answer
    try:
        url = "https://api.duckduckgo.com/?" + urllib.parse.urlencode(
            {
                "q": q,
                "format": "json",
                "no_html": 1,
                "skip_disambig": 1,
            }
        )
        data = _fetch_json(url, timeout_s=timeout_s, opener=opener)
        answer = (data.get("Answer") or "").strip()
        if answer:
            return answer[:max_chars], None
        abstract = (data.get("AbstractText") or "").strip()
        if abstract:
            src = data.get("AbstractSource") or "وب"
            return f"{abstract[:max_chars]} (منبع: {src})", None
        related = data.get("RelatedTopics") or []
        if related and isinstance(related[0], dict) and related[0].get("Text"):
            return str(related[0]["Text"])[:max_chars], None
    except Exception:
        pass

    # 2. Wikipedia FA opensearch + summary
    try:
        search_url = "https://fa.wikipedia.org/w/api.php?" + urllib.parse.urlencode(
            {
                "action": "opensearch",
                "search": q,
                "limit": 1,
                "namespace": 0,
                "format": "json",
            }
        )
        payload = _fetch_json(search_url, timeout_s=timeout_s, opener=opener)
        titles = payload[1] if isinstance(payload, list) and len(payload) > 1 else []
        if titles:
            title = str(titles[0])
            sum_url = "https://fa.wikipedia.org/api/rest_v1/page/summary/" + urllib.parse.quote(
                title
            )
            summary = _fetch_json(sum_url, timeout_s=timeout_s, opener=opener)
            extract = (summary.get("extract") or "").strip()
            if extract:
                return extract[:max_chars], None
    except Exception:
        pass

    return "چیزی خلاصه پیدا نکردم؛ می‌تونم جستجوی گوگل رو برات باز کنم.", google_search_url(q)
