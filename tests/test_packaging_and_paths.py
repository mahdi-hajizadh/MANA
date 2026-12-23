"""Tests for PyInstaller packaging, paths.py, frozen-mode readiness, and CI/release metadata."""

from __future__ import annotations

import ast
import ctypes
import json
import subprocess
import sys
import types
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import yaml

import config
import everything_search
import installed_apps
import paths
import startup
import system_ops
import ui.overlay as overlay_mod

ROOT = Path(__file__).resolve().parents[1]


class TestPathsModule:
    def test_dev_mode_defaults(self, monkeypatch):
        monkeypatch.delattr(sys, "frozen", raising=False)
        monkeypatch.delattr(sys, "_MEIPASS", raising=False)
        monkeypatch.delenv("MANA_CONFIG", raising=False)

        assert paths.is_frozen() is False
        assert paths.app_dir() == ROOT.resolve()
        assert paths.bundle_dir() == ROOT.resolve()
        assert paths.user_data_dir() == ROOT.resolve()
        assert paths.config_path() == (ROOT / "config.json").resolve()
        assert paths.log_path() == (ROOT / "mana.log").resolve()

    def test_frozen_mode_dirs_and_config_autoseed(self, monkeypatch, tmp_path):
        exe_dir = tmp_path / "ProgramFiles" / "Mana"
        meipass = tmp_path / "_internal"
        local_app = tmp_path / "LocalAppData"
        exe_dir.mkdir(parents=True)
        meipass.mkdir(parents=True)
        local_app.mkdir(parents=True)

        bundled_cfg = meipass / "config.json"
        bundled_cfg.write_text(json.dumps({"whisper_model_path": "large-v3"}), encoding="utf-8")

        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "executable", str(exe_dir / "Mana.exe"))
        monkeypatch.setattr(sys, "_MEIPASS", str(meipass), raising=False)
        monkeypatch.setenv("LOCALAPPDATA", str(local_app))
        monkeypatch.delenv("MANA_CONFIG", raising=False)

        assert paths.is_frozen() is True
        assert paths.app_dir() == exe_dir.resolve()
        assert paths.bundle_dir() == meipass.resolve()
        assert paths.user_data_dir() == (local_app / "Mana")
        assert (local_app / "Mana").is_dir()

        cfg_p = paths.config_path()
        assert cfg_p == local_app / "Mana" / "config.json"
        assert cfg_p.is_file()
        assert json.loads(cfg_p.read_text(encoding="utf-8"))["whisper_model_path"] == "large-v3"

        lp = paths.log_path()
        assert lp == local_app / "Mana" / "mana.log"
        assert lp.parent.is_dir()

    def test_frozen_portable_config_takes_precedence_over_user_data(self, monkeypatch, tmp_path):
        exe_dir = tmp_path / "PortableMana"
        meipass = tmp_path / "_internal"
        local_app = tmp_path / "LocalAppData"
        exe_dir.mkdir(parents=True)
        meipass.mkdir(parents=True)
        local_app.mkdir(parents=True)

        portable_cfg = exe_dir / "config.json"
        portable_cfg.write_text("{}", encoding="utf-8")

        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "executable", str(exe_dir / "Mana.exe"))
        monkeypatch.setattr(sys, "_MEIPASS", str(meipass), raising=False)
        monkeypatch.setenv("LOCALAPPDATA", str(local_app))
        monkeypatch.delenv("MANA_CONFIG", raising=False)

        assert paths.config_path() == portable_cfg.resolve()

    def test_mana_config_env_override_wins(self, monkeypatch, tmp_path):
        custom = tmp_path / "custom_mana.json"
        custom.write_text(json.dumps({"tts_engine": "piper"}), encoding="utf-8")
        monkeypatch.setenv("MANA_CONFIG", str(custom))

        assert paths.config_path() == custom
        config.reload()
        try:
            assert config.get("tts_engine") == "piper"
        finally:
            monkeypatch.delenv("MANA_CONFIG", raising=False)
            config.reload()

    def test_config_reload_handles_missing_file_gracefully(self, monkeypatch, tmp_path):
        missing = tmp_path / "does_not_exist.json"
        monkeypatch.setenv("MANA_CONFIG", str(missing))
        config.reload()
        try:
            assert config.get("nonexistent_key", "fallback") == "fallback"
        finally:
            monkeypatch.delenv("MANA_CONFIG", raising=False)
            config.reload()

    def test_resource_path_prefers_app_dir_over_bundle_dir(self, monkeypatch, tmp_path):
        app_d = tmp_path / "app"
        bundle_d = tmp_path / "bundle"
        app_d.mkdir()
        bundle_d.mkdir()
        (bundle_d / "data.txt").write_text("bundle", encoding="utf-8")

        monkeypatch.setattr(paths, "app_dir", lambda: app_d)
        monkeypatch.setattr(paths, "bundle_dir", lambda: bundle_d)

        # Only in bundle -> returns bundle path
        assert paths.resource_path("data.txt") == bundle_d / "data.txt"
        # Present in both -> app_dir wins
        (app_d / "data.txt").write_text("app", encoding="utf-8")
        assert paths.resource_path("data.txt") == app_d / "data.txt"
        # Missing in both -> falls back to bundle_dir / rel
        assert paths.resource_path("missing.bin") == bundle_d / "missing.bin"


class TestPortableConfigJson:
    def test_whisper_model_path_is_portable_large_v3(self):
        data = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
        assert data["whisper_model_path"] == "large-v3"
        assert "D:\\" not in data["whisper_model_path"]
        assert "d:/" not in data["whisper_model_path"].lower()


class TestFrozenStartup:
    def test_frozen_vbs_launches_exe_directly_without_main_py(self, monkeypatch, tmp_path):
        exe_path = tmp_path / "Mana" / "Mana.exe"
        startup_dir = tmp_path / "Startup"
        monkeypatch.setattr(paths, "is_frozen", lambda: True)
        monkeypatch.setattr(paths, "app_dir", lambda: exe_path.parent)
        monkeypatch.setattr(sys, "executable", str(exe_path))
        monkeypatch.setattr(startup, "_startup_dir", lambda: str(startup_dir))

        vbs = Path(startup._install_vbs())
        assert vbs.is_file()
        content = vbs.read_text(encoding="ascii")
        assert str(exe_path) in content
        assert "main.py" not in content
        assert str(exe_path.parent) in content

    def test_frozen_lnk_launches_exe_directly_without_main_py(self, monkeypatch, tmp_path):
        exe_path = tmp_path / "Mana" / "Mana.exe"
        startup_dir = tmp_path / "Startup"
        monkeypatch.setattr(paths, "is_frozen", lambda: True)
        monkeypatch.setattr(paths, "app_dir", lambda: exe_path.parent)
        monkeypatch.setattr(sys, "executable", str(exe_path))
        monkeypatch.setattr(startup, "_startup_dir", lambda: str(startup_dir))

        shortcut = MagicMock(name="WScriptShortcut")
        shell = MagicMock(name="WScriptShell")
        shell.CreateShortCut.return_value = shortcut
        client_mod = types.ModuleType("win32com.client")
        client_mod.Dispatch = MagicMock(return_value=shell)
        win32com_mod = types.ModuleType("win32com")
        win32com_mod.client = client_mod
        monkeypatch.setitem(sys.modules, "win32com", win32com_mod)
        monkeypatch.setitem(sys.modules, "win32com.client", client_mod)

        out = startup.install()
        assert out == str(startup_dir / "Mana.lnk")
        assert shortcut.Targetpath == str(exe_path)
        assert shortcut.Arguments == ""
        assert "main.py" not in shortcut.Arguments
        assert shortcut.WorkingDirectory == str(exe_path.parent)
        shortcut.save.assert_called_once()


class TestFrozenLockWorkstation:
    def test_frozen_skips_sys_executable_dash_c_and_uses_rundll32(self, monkeypatch):
        fake_user32 = MagicMock()
        fake_user32.LockWorkStation.return_value = False
        monkeypatch.setattr(ctypes, "WinDLL", MagicMock(return_value=fake_user32), raising=False)
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "executable", r"C:\Mana\Mana.exe")
        monkeypatch.setattr(system_ops.time, "sleep", lambda _s: None)

        popen_mock = MagicMock(name="subprocess.Popen")
        monkeypatch.setattr(subprocess, "Popen", popen_mock)

        system_ops.lock_workstation()
        popen_mock.assert_called_once_with(["rundll32.exe", "user32.dll,LockWorkStation"])


class TestFrozenOverlayDiscovery:
    def test_find_exe_discovers_app_and_bundle_overlay_dirs(self, monkeypatch, tmp_path):
        app_d = tmp_path / "app"
        bundle_d = tmp_path / "bundle"
        app_overlay = app_d / "overlay" / "Mana.Overlay.exe"
        bundle_overlay = bundle_d / "overlay" / "Mana.Overlay.exe"
        bundle_overlay.parent.mkdir(parents=True)
        bundle_overlay.write_bytes(b"MZ")

        monkeypatch.setattr(paths, "app_dir", lambda: app_d)
        monkeypatch.setattr(paths, "bundle_dir", lambda: bundle_d)
        assert overlay_mod._find_exe() == bundle_overlay

        app_overlay.parent.mkdir(parents=True)
        app_overlay.write_bytes(b"MZ")
        assert overlay_mod._find_exe() == app_overlay


class TestResourcePathResolution:
    def test_everything_search_uses_paths_resource_path(self, monkeypatch, tmp_path):
        requested: list[str] = []
        fake_dll = tmp_path / "Everything64.dll"
        # Do NOT create the file so _load_dll raises EverythingError cleanly without ctypes.WinDLL

        def fake_resource(rel: str) -> Path:
            requested.append(rel)
            return fake_dll

        monkeypatch.setattr(everything_search, "_dll", None)
        monkeypatch.setattr(everything_search.paths, "resource_path", fake_resource)

        with pytest.raises(everything_search.EverythingError):
            everything_search._load_dll()
        assert requested == ["Everything64.dll"]

    def test_installed_apps_uses_paths_resource_path(self, monkeypatch, tmp_path):
        requested: list[str] = []
        alias_file = tmp_path / "app_aliases.json"
        alias_file.write_text(json.dumps({"نوتپد": "Notepad"}), encoding="utf-8")

        def fake_resource(rel: str) -> Path:
            requested.append(rel)
            return alias_file

        monkeypatch.setattr(installed_apps.paths, "resource_path", fake_resource)
        monkeypatch.setattr(installed_apps, "load_installed_apps", lambda: {"Notepad": "app.np"})

        apps, aliases = installed_apps._load()
        assert requested == ["app_aliases.json"]
        assert "Notepad" in apps
        assert aliases["نوتپد"] == "Notepad"


class TestPackagingStaticChecks:
    def test_mana_spec_parses_cleanly(self):
        spec_path = ROOT / "mana.spec"
        assert spec_path.is_file()
        src = spec_path.read_text(encoding="utf-8")
        ast.parse(src, filename="mana.spec")
        assert "main.py" in src
        assert "mana.ico" in src
        assert "packaging" in src

    def test_mana_ico_has_valid_header(self):
        ico_path = ROOT / "packaging" / "mana.ico"
        assert ico_path.is_file()
        data = ico_path.read_bytes()
        assert len(data) > 100
        assert data[:4] == b"\x00\x00\x01\x00"

    def test_inno_setup_script_settings(self):
        iss_path = ROOT / "packaging" / "mana_installer.iss"
        assert iss_path.is_file()
        text = iss_path.read_text(encoding="utf-8")
        assert "Mana.exe" in text
        assert "PrivilegesRequired=lowest" in text

    @pytest.mark.parametrize("rel", [".github/workflows/ci.yml", ".github/workflows/release.yml"])
    def test_github_workflows_parse_as_valid_yaml(self, rel):
        wf_path = ROOT / rel
        assert wf_path.is_file()
        parsed = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
        assert isinstance(parsed, dict)
        assert "jobs" in parsed and isinstance(parsed["jobs"], dict)

    def test_version_and_license_files(self):
        assert (ROOT / "VERSION").read_text(encoding="utf-8").strip() == "1.0.0"
        license_path = ROOT / "LICENSE"
        assert license_path.is_file()
        assert "MIT" in license_path.read_text(encoding="utf-8")
