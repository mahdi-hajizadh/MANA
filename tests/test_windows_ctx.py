"""Tests for windows_ctx.py: 64-bit Win32 prototypes and clipboard helpers."""

from __future__ import annotations

import ctypes
import importlib
import sys

import pytest


def _load_windows_ctx_with_fake_windll(monkeypatch, fake_windll):
    """Reload windows_ctx with fake ctypes.windll and ensure bindings are applied."""
    import windows_ctx

    # Restore original user32/kernel32 (and sys.modules entry) after the test
    # so a dead fake_windll pointer can never leak into later tests.
    monkeypatch.setattr(windows_ctx, "user32", fake_windll.user32, raising=False)
    monkeypatch.setattr(windows_ctx, "kernel32", fake_windll.kernel32, raising=False)
    if callable(getattr(windows_ctx, "_configure_win32", None)):
        windows_ctx._configure_win32(fake_windll.user32, fake_windll.kernel32)
    else:
        importlib.reload(windows_ctx)
    return windows_ctx


class TestLinuxImport:
    def test_import_clean_without_windll(self, monkeypatch):
        """Importing windows_ctx must succeed on Linux where ctypes.windll is absent."""
        import windows_ctx as orig_mod

        monkeypatch.delattr(ctypes, "windll", raising=False)
        monkeypatch.setitem(sys.modules, "windows_ctx", orig_mod)
        try:
            sys.modules.pop("windows_ctx", None)
            mod = importlib.import_module("windows_ctx")
            assert hasattr(mod, "get_clipboard_text")
            assert hasattr(mod, "set_clipboard_text")
            assert mod.user32 is None
            assert mod.kernel32 is None
        finally:
            sys.modules["windows_ctx"] = orig_mod


class TestWin32Prototypes:
    def test_kernel32_64bit_argtypes_restype(self, monkeypatch, fake_windll):
        _load_windows_ctx_with_fake_windll(monkeypatch, fake_windll)
        k32 = fake_windll.kernel32

        expected = {
            "GlobalAlloc": ([ctypes.c_uint, ctypes.c_size_t], ctypes.c_void_p),
            "GlobalLock": ([ctypes.c_void_p], ctypes.c_void_p),
            "GlobalUnlock": ([ctypes.c_void_p], ctypes.c_bool),
            "GlobalFree": ([ctypes.c_void_p], ctypes.c_void_p),
        }
        for name, (argtypes, restype) in expected.items():
            fn = k32._funcs.get(name)
            assert fn is not None, f"kernel32.{name} was not configured"
            assert list(fn.argtypes) == argtypes, f"kernel32.{name}.argtypes mismatch: {fn.argtypes}"
            assert fn.restype == restype, f"kernel32.{name}.restype mismatch: {fn.restype}"

    def test_user32_64bit_argtypes_restype(self, monkeypatch, fake_windll):
        _load_windows_ctx_with_fake_windll(monkeypatch, fake_windll)
        u32 = fake_windll.user32

        expected = {
            "OpenClipboard": ([ctypes.c_void_p], ctypes.c_bool),
            "CloseClipboard": ([], ctypes.c_bool),
            "EmptyClipboard": ([], ctypes.c_bool),
            "GetClipboardData": ([ctypes.c_uint], ctypes.c_void_p),
            "SetClipboardData": ([ctypes.c_uint, ctypes.c_void_p], ctypes.c_void_p),
            "GetForegroundWindow": ([], ctypes.c_void_p),
            "GetWindowTextLengthW": ([ctypes.c_void_p], ctypes.c_int),
            "GetWindowTextW": ([ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int], ctypes.c_int),
            "ShowWindow": ([ctypes.c_void_p, ctypes.c_int], ctypes.c_bool),
            "keybd_event": (
                [ctypes.c_ubyte, ctypes.c_ubyte, ctypes.c_uint, ctypes.c_size_t],
                None,
            ),
        }
        for name, (argtypes, restype) in expected.items():
            fn = u32._funcs.get(name)
            assert fn is not None, f"user32.{name} was not configured"
            assert list(fn.argtypes) == argtypes, f"user32.{name}.argtypes mismatch: {fn.argtypes}"
            assert fn.restype == restype, f"user32.{name}.restype mismatch: {fn.restype}"
            # Ensure no pointer/handle was left as truncated c_int
            if restype is ctypes.c_void_p:
                assert fn.restype is not ctypes.c_int


class TestClipboard:
    def test_get_clipboard_text_success(self, monkeypatch, fake_windll):
        mod = _load_windows_ctx_with_fake_windll(monkeypatch, fake_windll)
        u32, k32 = fake_windll.user32, fake_windll.kernel32
        buf = ctypes.create_unicode_buffer("سلام مانا")
        ptr = ctypes.addressof(buf)

        u32.OpenClipboard.return_value = True
        u32.GetClipboardData.return_value = 0x100000001  # >32-bit handle
        k32.GlobalLock.return_value = ptr
        k32.GlobalUnlock.return_value = True
        u32.CloseClipboard.return_value = True

        assert mod.get_clipboard_text() == "سلام مانا"
        assert k32.GlobalLock.calls == [(0x100000001,)]
        assert k32.GlobalUnlock.calls == [(0x100000001,)]
        assert len(u32.CloseClipboard.calls) == 1

    def test_get_clipboard_text_open_fails(self, monkeypatch, fake_windll):
        mod = _load_windows_ctx_with_fake_windll(monkeypatch, fake_windll)
        fake_windll.user32.OpenClipboard.return_value = False
        assert mod.get_clipboard_text() == ""

    def test_get_clipboard_text_null_lock_returns_empty(self, monkeypatch, fake_windll):
        mod = _load_windows_ctx_with_fake_windll(monkeypatch, fake_windll)
        u32, k32 = fake_windll.user32, fake_windll.kernel32
        u32.OpenClipboard.return_value = True
        u32.GetClipboardData.return_value = 12345
        k32.GlobalLock.return_value = None
        assert mod.get_clipboard_text() == ""
        assert len(u32.CloseClipboard.calls) == 1

    def test_set_clipboard_text_success(self, monkeypatch, fake_windll):
        mod = _load_windows_ctx_with_fake_windll(monkeypatch, fake_windll)
        u32, k32 = fake_windll.user32, fake_windll.kernel32
        backing = ctypes.create_string_buffer(256)
        ptr = ctypes.addressof(backing)

        u32.OpenClipboard.return_value = True
        u32.EmptyClipboard.return_value = True
        k32.GlobalAlloc.return_value = 0x200000002
        k32.GlobalLock.return_value = ptr
        k32.GlobalUnlock.return_value = True
        u32.SetClipboardData.return_value = 0x200000002
        u32.CloseClipboard.return_value = True

        mod.set_clipboard_text("تست")

        expected_bytes = "تست".encode("utf-16-le") + b"\x00\x00"
        assert backing.raw[: len(expected_bytes)] == expected_bytes
        assert k32.GlobalFree.calls == []
        assert len(u32.CloseClipboard.calls) == 1

    def test_set_clipboard_text_global_lock_null_frees_and_raises(self, monkeypatch, fake_windll):
        mod = _load_windows_ctx_with_fake_windll(monkeypatch, fake_windll)
        u32, k32 = fake_windll.user32, fake_windll.kernel32
        handle = 0x300000003

        u32.OpenClipboard.return_value = True
        u32.EmptyClipboard.return_value = True
        k32.GlobalAlloc.return_value = handle
        k32.GlobalLock.return_value = None

        with pytest.raises(OSError):
            mod.set_clipboard_text("hello")

        assert k32.GlobalFree.calls == [(handle,)]
        assert len(u32.CloseClipboard.calls) == 1

    def test_set_clipboard_text_set_data_null_frees_and_raises(self, monkeypatch, fake_windll):
        mod = _load_windows_ctx_with_fake_windll(monkeypatch, fake_windll)
        u32, k32 = fake_windll.user32, fake_windll.kernel32
        handle = 0x400000004
        backing = ctypes.create_string_buffer(128)

        u32.OpenClipboard.return_value = True
        u32.EmptyClipboard.return_value = True
        k32.GlobalAlloc.return_value = handle
        k32.GlobalLock.return_value = ctypes.addressof(backing)
        u32.SetClipboardData.return_value = None

        with pytest.raises(OSError):
            mod.set_clipboard_text("world")

        assert k32.GlobalFree.calls == [(handle,)]
        assert len(u32.CloseClipboard.calls) == 1
