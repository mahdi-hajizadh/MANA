"""Clipboard and foreground window helpers."""

from __future__ import annotations

import ctypes


def _configure_win32(u32, k32) -> None:
    """Configure explicit 64-bit safe argtypes/restype for Win32 API calls."""
    k32.GlobalAlloc.argtypes = (ctypes.c_uint, ctypes.c_size_t)
    k32.GlobalAlloc.restype = ctypes.c_void_p

    k32.GlobalLock.argtypes = (ctypes.c_void_p,)
    k32.GlobalLock.restype = ctypes.c_void_p

    k32.GlobalUnlock.argtypes = (ctypes.c_void_p,)
    k32.GlobalUnlock.restype = ctypes.c_bool

    k32.GlobalFree.argtypes = (ctypes.c_void_p,)
    k32.GlobalFree.restype = ctypes.c_void_p

    u32.OpenClipboard.argtypes = (ctypes.c_void_p,)
    u32.OpenClipboard.restype = ctypes.c_bool

    u32.CloseClipboard.argtypes = ()
    u32.CloseClipboard.restype = ctypes.c_bool

    u32.EmptyClipboard.argtypes = ()
    u32.EmptyClipboard.restype = ctypes.c_bool

    u32.GetClipboardData.argtypes = (ctypes.c_uint,)
    u32.GetClipboardData.restype = ctypes.c_void_p

    u32.SetClipboardData.argtypes = (ctypes.c_uint, ctypes.c_void_p)
    u32.SetClipboardData.restype = ctypes.c_void_p

    u32.GetForegroundWindow.argtypes = ()
    u32.GetForegroundWindow.restype = ctypes.c_void_p

    u32.GetWindowTextLengthW.argtypes = (ctypes.c_void_p,)
    u32.GetWindowTextLengthW.restype = ctypes.c_int

    u32.GetWindowTextW.argtypes = (ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int)
    u32.GetWindowTextW.restype = ctypes.c_int

    u32.ShowWindow.argtypes = (ctypes.c_void_p, ctypes.c_int)
    u32.ShowWindow.restype = ctypes.c_bool

    u32.keybd_event.argtypes = (
        ctypes.c_ubyte,
        ctypes.c_ubyte,
        ctypes.c_uint,
        ctypes.c_size_t,
    )
    u32.keybd_event.restype = None


if hasattr(ctypes, "windll"):
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    _configure_win32(user32, kernel32)
else:
    user32 = None
    kernel32 = None

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002


def get_clipboard_text() -> str:
    if user32 is None or kernel32 is None:
        return ""
    if not user32.OpenClipboard(None):
        return ""
    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


def set_clipboard_text(text: str) -> None:
    if user32 is None or kernel32 is None:
        raise OSError("Win32 clipboard API is only available on Windows")
    text = text or ""
    if not user32.OpenClipboard(None):
        raise OSError("OpenClipboard failed")
    try:
        if not user32.EmptyClipboard():
            raise OSError("EmptyClipboard failed")
        data = text.encode("utf-16-le") + b"\x00\x00"
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not handle:
            raise OSError("GlobalAlloc failed")
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            kernel32.GlobalFree(handle)
            raise OSError("GlobalLock failed")
        try:
            ctypes.memmove(ptr, data, len(data))
        except Exception:
            kernel32.GlobalUnlock(handle)
            kernel32.GlobalFree(handle)
            raise
        kernel32.GlobalUnlock(handle)
        if not user32.SetClipboardData(CF_UNICODETEXT, handle):
            kernel32.GlobalFree(handle)
            raise OSError("SetClipboardData failed")
    finally:
        user32.CloseClipboard()


def get_active_window_title() -> str:
    if user32 is None:
        return ""
    hwnd = user32.GetForegroundWindow()
    if not hwnd:
        return ""
    length = user32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buf, length + 1)
    return buf.value.strip()


# Media / window keys
VK_MEDIA_PLAY_PAUSE = 0xB3
VK_MEDIA_NEXT_TRACK = 0xB0
VK_MEDIA_PREV_TRACK = 0xB1
VK_VOLUME_MUTE = 0xAD
KEYEVENTF_KEYUP = 0x0002
SW_MINIMIZE = 6
SW_MAXIMIZE = 3
SW_RESTORE = 9


def press_key(vk: int):
    if user32 is None:
        return
    user32.keybd_event(vk, 0, 0, 0)
    user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)


def media_play_pause():
    press_key(VK_MEDIA_PLAY_PAUSE)


def media_next():
    press_key(VK_MEDIA_NEXT_TRACK)


def media_prev():
    press_key(VK_MEDIA_PREV_TRACK)


def minimize_active():
    if user32 is None:
        return
    hwnd = user32.GetForegroundWindow()
    if hwnd:
        user32.ShowWindow(hwnd, SW_MINIMIZE)


def maximize_active():
    if user32 is None:
        return
    hwnd = user32.GetForegroundWindow()
    if hwnd:
        user32.ShowWindow(hwnd, SW_MAXIMIZE)


def restore_active():
    if user32 is None:
        return
    hwnd = user32.GetForegroundWindow()
    if hwnd:
        user32.ShowWindow(hwnd, SW_RESTORE)
