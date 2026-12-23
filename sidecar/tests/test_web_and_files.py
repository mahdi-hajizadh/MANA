"""Tests for cross-platform document creation and web lookup helpers."""

from __future__ import annotations

import io
import json
import sys
import zipfile
from pathlib import Path

import pytest

SIDECAR_DIR = Path(__file__).resolve().parents[1]
if str(SIDECAR_DIR) not in sys.path:
    sys.path.insert(0, str(SIDECAR_DIR))

from mana_sidecar.web_and_files import (  # noqa: E402
    clean_create_name,
    create_file,
    detect_file_type,
    extract_filename_from_persian,
    web_lookup,
)


class _FakeHttpResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.close()


def test_file_type_and_name_extraction() -> None:
    assert detect_file_type("یه فایل وورد بساز") == ".docx"
    assert detect_file_type("گزارش اکسل") == ".xlsx"
    assert detect_file_type("ارائه پاورپوینت") == ".pptx"
    assert detect_file_type("پی دی اف") == ".pdf"
    assert clean_create_name("فایل وورد گزارش جدید") == "گزارش"
    assert extract_filename_from_persian("یه فایل وورد بساز اسمش بودجه") == "بودجه"


def test_create_office_and_pdf_documents(tmp_path: Path) -> None:
    docx_path = Path(create_file("report", content="Hello <Mana>", folder="desktop", file_type="docx", base_home=tmp_path))
    assert docx_path.is_file() and docx_path.suffix == ".docx"
    with zipfile.ZipFile(docx_path) as zf:
        assert "word/document.xml" in zf.namelist()
        xml = zf.read("word/document.xml").decode("utf-8")
        assert "&lt;Mana&gt;" in xml

    xlsx_path = Path(create_file("sheet", folder="documents", file_type="xlsx", base_home=tmp_path))
    assert xlsx_path.is_file() and xlsx_path.suffix == ".xlsx"
    with zipfile.ZipFile(xlsx_path) as zf:
        assert "xl/worksheets/sheet1.xml" in zf.namelist()

    pptx_path = Path(create_file("deck", folder="downloads", file_type="pptx", base_home=tmp_path))
    assert pptx_path.is_file() and pptx_path.suffix == ".pptx"
    with zipfile.ZipFile(pptx_path) as zf:
        assert "ppt/slides/slide1.xml" in zf.namelist()

    pdf_path = Path(create_file("doc", content="Hello PDF (Mana)", folder="desktop", file_type="pdf", base_home=tmp_path))
    assert pdf_path.is_file() and pdf_path.suffix == ".pdf"
    raw_pdf = pdf_path.read_bytes()
    assert raw_pdf.startswith(b"%PDF-1.4")
    assert b"%%EOF" in raw_pdf


def test_web_lookup_duckduckgo_and_wikipedia_fa_fallback() -> None:
    def _ddg_opener(req, timeout=0):
        return _FakeHttpResp(
            json.dumps({"AbstractText": "تهران پایتخت ایران است.", "AbstractSource": "Wikipedia"}).encode("utf-8")
        )

    ans, url = web_lookup("تهران کجاست", opener=_ddg_opener)
    assert "تهران پایتخت ایران است." in ans
    assert url is None

    calls = 0

    def _wiki_opener(req, timeout=0):
        nonlocal calls
        calls += 1
        if calls == 1:
            return _FakeHttpResp(b"{}")  # Empty DDG response
        if calls == 2:
            return _FakeHttpResp(json.dumps(["تهران", ["تهران"]]).encode("utf-8"))
        return _FakeHttpResp(json.dumps({"extract": "خلاصه ویکی‌پدیا فارسی"}).encode("utf-8"))

    ans2, url2 = web_lookup("تهران", opener=_wiki_opener)
    assert ans2 == "خلاصه ویکی‌پدیا فارسی"
    assert url2 is None

    def _empty_opener(req, timeout=0):
        return _FakeHttpResp(b"{}")

    ans3, fallback = web_lookup("موضوع نامشخص", opener=_empty_opener)
    assert "گوگل" in ans3
    assert fallback is not None and fallback.startswith("https://www.google.com/search?q=")


def test_create_file_rejects_traversal_outside_home(tmp_path: Path) -> None:
    # _safe_name strips path separators, keeping files inside target folder.
    path = Path(create_file("../../escape", folder="desktop", base_home=tmp_path))
    path.resolve().relative_to(tmp_path.resolve())
