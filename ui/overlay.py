"""Siri-like always-on-top overlay that appears when Mana is woken."""

from __future__ import annotations

import tkinter as tk
import threading
from typing import Callable


class ManaOverlay:
    """Frameless top-center panel. Safe to call show/set/hide from any thread."""

    def __init__(self):
        self._ready = threading.Event()
        self._root: tk.Tk | None = None
        self._title: tk.Label | None = None
        self._status: tk.Label | None = None
        self._body: tk.Label | None = None
        self._thread = threading.Thread(target=self._run, daemon=True, name="mana-ui")
        self._thread.start()
        self._ready.wait(timeout=5)

    def _run(self):
        root = tk.Tk()
        self._root = root
        root.withdraw()
        root.title("Mana")
        root.overrideredirect(True)          # no title bar
        root.attributes("-topmost", True)
        try:
            root.attributes("-alpha", 0.94)
        except tk.TclError:
            pass
        root.configure(bg="#0b1220")

        # Size + place near top center (like Siri / Copilot wake UI)
        w, h = 520, 160
        sw = root.winfo_screenwidth()
        x = max(0, (sw - w) // 2)
        y = 48
        root.geometry(f"{w}x{h}+{x}+{y}")

        frame = tk.Frame(root, bg="#0b1220", padx=28, pady=22)
        frame.pack(fill="both", expand=True)

        self._title = tk.Label(
            frame, text="Mana", fg="#7dd3fc", bg="#0b1220",
            font=("Segoe UI Semibold", 14),
        )
        self._title.pack(anchor="w")

        self._status = tk.Label(
            frame, text="Listening…", fg="#e2e8f0", bg="#0b1220",
            font=("Segoe UI", 18),
        )
        self._status.pack(anchor="w", pady=(10, 4))

        self._body = tk.Label(
            frame, text="", fg="#94a3b8", bg="#0b1220",
            font=("Segoe UI", 12), wraplength=460, justify="left",
        )
        self._body.pack(anchor="w")

        self._ready.set()
        root.mainloop()

    def _call(self, fn: Callable):
        root = self._root
        if root is None:
            return
        try:
            root.after(0, fn)
        except Exception:
            pass

    def show(self, status: str = "Listening…", body: str = ""):
        def go():
            if self._status:
                self._status.config(text=status)
            if self._body:
                self._body.config(text=body)
            if self._root:
                self._root.deiconify()
                self._root.lift()
        self._call(go)

    def set_status(self, status: str, body: str | None = None):
        def go():
            if self._status:
                self._status.config(text=status)
            if body is not None and self._body:
                self._body.config(text=body)
        self._call(go)

    def hide(self, delay_ms: int = 0):
        def go():
            if self._root:
                self._root.withdraw()

        if delay_ms <= 0:
            self._call(go)
        else:
            def later():
                if self._root:
                    self._root.after(delay_ms, go)
            self._call(later)

    def close(self):
        def go():
            if self._root:
                self._root.quit()
                self._root.destroy()
        self._call(go)


_overlay: ManaOverlay | None = None


def get_overlay() -> ManaOverlay:
    global _overlay
    if _overlay is None:
        _overlay = ManaOverlay()
    return _overlay
