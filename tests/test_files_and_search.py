"""Tests for files.py, everything_search.py, startup.py, and installed_apps.py."""

from __future__ import annotations

import datetime as dt
import json
import subprocess
import sys
import zipfile
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import everything_search
import files
import installed_apps
import startup


class TestFilesCreation:
    def _patch_folder(self, monkeypatch, target: Path):
        monkeypatch.setattr(files, "resolve_folder", lambda folder=None: target)
        monkeypatch.setattr(files, "_under_home", lambda p: True)

    def test_create_docx_valid_zip(self, monkeypatch, tmp_path):
        self._patch_folder(monkeypatch, tmp_path)
        out = files.create_file("report", content="Hello", folder="desktop", open_after=False, file_type="docx")
        p = Path(out)
        assert p.exists() and p.suffix == ".docx"
        assert zipfile.is_zipfile(p)
        with zipfile.ZipFile(p) as z:
            assert "word/document.xml" in z.namelist()
            assert "Hello" in z.read("word/document.xml").decode("utf-8")

    def test_create_xlsx_valid_zip(self, monkeypatch, tmp_path):
        self._patch_folder(monkeypatch, tmp_path)
        out = files.create_file("budget", folder="desktop", open_after=False, file_type="xlsx")
        p = Path(out)
        assert p.exists() and p.suffix == ".xlsx"
        assert zipfile.is_zipfile(p)
        with zipfile.ZipFile(p) as z:
            assert "xl/workbook.xml" in z.namelist()

    def test_create_pptx_valid_zip(self, monkeypatch, tmp_path):
        self._patch_folder(monkeypatch, tmp_path)
        out = files.create_file("slides", folder="desktop", open_after=False, file_type="pptx")
        p = Path(out)
        assert p.exists() and p.suffix == ".pptx" and p.stat().st_size > 0
        assert zipfile.is_zipfile(p)
        with zipfile.ZipFile(p) as z:
            names = set(z.namelist())
            assert "ppt/presentation.xml" in names
            assert "ppt/slides/slide1.xml" in names
            assert "[Content_Types].xml" in names

    def test_create_pdf_valid_minimal_structure(self, monkeypatch, tmp_path):
        self._patch_folder(monkeypatch, tmp_path)
        out = files.create_file("doc", content="Test PDF", folder="desktop", open_after=False, file_type="pdf")
        p = Path(out)
        assert p.exists() and p.suffix == ".pdf"
        data = p.read_bytes()
        assert len(data) > 100
        assert data.startswith(b"%PDF-")
        assert data.rstrip().endswith(b"%%EOF")
        assert b"xref" in data
        assert b"trailer" in data

    def test_create_pdf_handles_persian_or_empty_content(self, monkeypatch, tmp_path):
        self._patch_folder(monkeypatch, tmp_path)
        out = files.create_file("fa_doc", content="سلام دنیا", folder="desktop", open_after=False, file_type="pdf")
        data = Path(out).read_bytes()
        assert data.startswith(b"%PDF-")
        assert data.rstrip().endswith(b"%%EOF")

    def test_create_preserves_explicit_extension(self, monkeypatch, tmp_path):
        self._patch_folder(monkeypatch, tmp_path)
        out = files.create_file("notes.pdf", folder="desktop", open_after=False)
        p = Path(out)
        assert p.exists() and p.suffix == ".pdf"
        assert p.read_bytes().startswith(b"%PDF-")


class TestFilesHelpers:
    @pytest.mark.parametrize(
        "text,expected",
        [
            ("یه فایل ورد اسمش گزارش بساز", "گزارش"),
            ("فایل اکسل به اسم بودجه درست کن", "بودجه"),
            ("سند پی دی اف نامش رزومه", "رزومه"),
            ("یه فایل وورد بساز", None),
        ],
    )
    def test_extract_filename_from_persian(self, text, expected):
        assert files.extract_filename_from_persian(text) == expected

    @pytest.mark.parametrize(
        "text,expected",
        [
            ("فایل وورد", ".docx"),
            ("فایل ورد", ".docx"),
            ("اکسل", ".xlsx"),
            ("پی دی اف", ".pdf"),
            ("پی‌دی‌اف", ".pdf"),
            ("پاورپوینت", ".pptx"),
            ("فایل متن", ".txt"),
            ("نامشخص", ""),
        ],
    )
    def test_detect_file_type(self, text, expected):
        assert files.detect_file_type(text) == expected


class TestEverythingSearch:
    def test_filetime_to_dt_known_epoch_date(self):
        # 2026-01-01 00:00:00 UTC in Windows FILETIME (100ns intervals since 1601-01-01)
        res = everything_search._filetime_to_dt(134116992000000000)
        assert res is not None
        utc = res.astimezone(dt.timezone.utc)
        assert (utc.year, utc.month, utc.day, utc.hour, utc.minute, utc.second) == (
            2026, 1, 1, 0, 0, 0
        )

    def test_filetime_to_dt_zero_returns_none(self):
        assert everything_search._filetime_to_dt(0) is None
        assert everything_search._filetime_to_dt(-5) is None

    def test_normalize_extension(self):
        assert everything_search.normalize_extension("ورد") == [".doc", ".docx"]
        assert everything_search.normalize_extension("pdf") == [".pdf"]
        assert everything_search.normalize_extension(".csv") == [".csv"]
        assert everything_search.normalize_extension("پی‌دی‌اف") == [".pdf"]
        assert everything_search.normalize_extension(None) == []

    def test_build_query(self):
        assert everything_search.build_query("report", "pdf") == "report ext:pdf"
        assert everything_search.build_query("budget", "excel") == "(budget ext:xls)|(budget ext:xlsx)"
        assert everything_search.build_query("notes") == "notes"


class TestStartup:
    def test_is_installed_lnk_vbs_or_none(self, monkeypatch, tmp_path):
        monkeypatch.setattr(startup, "_startup_dir", lambda: str(tmp_path))

        assert startup.is_installed() is False

        lnk = tmp_path / "Mana.lnk"
        lnk.write_bytes(b"lnk")
        assert startup.is_installed() is True
        lnk.unlink()
        assert startup.is_installed() is False

        vbs = tmp_path / "Mana.vbs"
        vbs.write_text("WScript.Echo 1", encoding="ascii")
        assert startup.is_installed() is True


class TestInstalledAppsLazyLoading:
    def test_import_does_not_invoke_subprocess_run(self):
        # Verify in a completely fresh Python interpreter with subprocess.run poisoned
        code = (
            "import subprocess\n"
            "def boom(*a, **kw): raise AssertionError('subprocess.run called on import!')\n"
            "subprocess.run = boom\n"
            "import installed_apps\n"
            "print('OK')\n"
        )
        root = str(Path(installed_apps.__file__).resolve().parent)
        res = subprocess.run(
            [sys.executable, "-c", code],
            cwd=root,
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert res.returncode == 0, f"stderr: {res.stderr}"
        assert "OK" in res.stdout

    def test_lazy_load_caches_and_refresh_reloads(self, monkeypatch):
        call_count = {"n": 0}
        datasets = [
            [{"Name": "Notepad", "AppID": "app.notepad"}],
            [{"Name": "Chrome", "AppID": "app.chrome"}],
        ]

        def fake_run(*args, **kwargs):
            idx = min(call_count["n"], len(datasets) - 1)
            call_count["n"] += 1
            return MagicMock(stdout=json.dumps(datasets[idx]), returncode=0)

        monkeypatch.setattr(installed_apps.subprocess, "run", fake_run)

        # Trigger clean refresh to start from known state
        installed_apps.refresh_apps()
        assert call_count["n"] == 1
        assert installed_apps.find_app("notepad باز کن") == ("Notepad", "app.notepad")
        # Second lookup must use cache (no extra subprocess call)
        assert installed_apps.find_app("notepad") == ("Notepad", "app.notepad")
        assert call_count["n"] == 1

        # refresh_apps() must reload from subprocess
        installed_apps.refresh_apps()
        assert call_count["n"] == 2
        assert installed_apps.find_app("chrome") == ("Chrome", "app.chrome")
        assert installed_apps.find_app("notepad") is None
