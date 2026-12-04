"""Windows notifications and the clipboard for the desktop app."""

from __future__ import annotations

import ctypes
import logging
import re
import sqlite3
import sys
import time
from collections.abc import Callable
from typing import Protocol

from goldsignals.db import get_setting

log = logging.getLogger(__name__)


class Toaster(Protocol):
    def show(self, title: str, lines: list[str], on_click: Callable[[], None]) -> None: ...


class DesktopNotifier:
    """Turns pipeline alerts into Windows notifications and tells the window about new signals."""

    def __init__(
        self,
        toaster: Toaster,
        conn: sqlite3.Connection,
        on_new_signal: Callable[[int], None] | None = None,
        bring_to_front: Callable[[], None] | None = None,
        on_click: Callable[[str], None] | None = None,
        quiet_signals: Callable[[], bool] | None = None,
    ):
        self.quiet_signals = quiet_signals  # the app plays its own sound for a signal: Windows' stays silent
        self.toaster = toaster
        self.conn = conn
        self.on_new_signal = on_new_signal
        self.bring_to_front = bring_to_front
        self.on_click = on_click

    async def send(self, text: str, buttons: list[tuple[str, str]] | None = None, key: str | None = None) -> None:
        lines = [_desktop_wording(line) for line in text.splitlines() if line.strip()]
        if key and key.startswith("chk:"):
            title = "❓ A group message needs a look"
            body = [lines[1][:120] if len(lines) > 1 else "", "Open Messages in Gold Signals to fix its reading"]
        elif key and key.startswith("aiwait:"):
            title = "⏳ A message is waiting for Gemini"
            body = [lines[1][:120] if len(lines) > 1 else "", "It's asked again every few minutes"]
        else:
            title = lines[0] if lines else "Gold Signals"
            rest = lines[1:]
            body = [" · ".join(rest[:3]), " · ".join(rest[3:5])]
        body = [b for b in body if b]

        if key and key.startswith("sig:") and self.on_new_signal:
            self.on_new_signal(int(key.split(":")[1]))

        def clicked() -> None:
            if self.on_click and key:
                self.on_click(key)

        quiet = getattr(self.toaster, "show_silent", None)
        if quiet is not None and key and key.startswith("sig:") and self.quiet_signals and self.quiet_signals():
            quiet(title, body, clicked)
        else:
            self.toaster.show(title, body, clicked)
        if key and key.startswith("sig:") and self.bring_to_front and get_setting(self.conn, "bring_to_front") == "1":
            self.bring_to_front()


def _desktop_wording(line: str) -> str:
    """Alerts are shared with the Telegram bot: swap bot wording for the app's, drop UTC stamps."""
    if "/balance" in line:
        return "Lot: set your balance in Settings to see it"
    return re.sub(r" \(posted [^)]*UTC\)", "", line)


class WindowsToaster:
    """Real Windows notifications (with the default sound), via windows-toasts."""

    def __init__(self, app_name: str = "Gold Signals"):
        from windows_toasts import Toast, WindowsToaster as _Toaster

        self._toaster = _Toaster(app_name)
        self._toast_class = Toast

    def show(self, title: str, lines: list[str], on_click: Callable[[], None], silent: bool = False) -> None:
        toast = self._toast_class(text_fields=[title, *lines[:2]], on_activated=lambda _args: on_click())
        if silent:
            try:
                from windows_toasts import ToastAudio

                toast.audio = ToastAudio(silent=True)
            except Exception:
                log.exception("could not silence a Windows notification")
        try:
            self._toaster.show_toast(toast)
        except Exception:  # a notification must never break the reader
            log.exception("could not show a Windows notification")


    def show_silent(self, title: str, lines: list[str], on_click: Callable[[], None]) -> None:
        """The same notification without Windows' sound (the app plays its own for a signal)."""
        self.show(title, lines, on_click, silent=True)


# --- clipboard (Windows) -------------------------------------------------------------------------

_CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002


def _win32():
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    return user32, kernel32


def _open_clipboard(user32) -> None:
    for _ in range(50):  # another program may hold it for a moment (up to ~1 s)
        if user32.OpenClipboard(None):
            return
        time.sleep(0.02)
    raise OSError("the clipboard is busy")


def set_clipboard(text: str) -> None:
    if sys.platform != "win32":
        raise OSError("clipboard copy is only implemented for Windows")
    user32, kernel32 = _win32()
    data = (text + "\0").encode("utf-16-le")
    _open_clipboard(user32)
    try:
        user32.EmptyClipboard()
        handle = kernel32.GlobalAlloc(_GMEM_MOVEABLE, len(data))
        pointer = kernel32.GlobalLock(handle)
        ctypes.memmove(pointer, data, len(data))
        kernel32.GlobalUnlock(handle)
        if not user32.SetClipboardData(_CF_UNICODETEXT, handle):
            raise OSError("could not set the clipboard")
    finally:
        user32.CloseClipboard()


def get_clipboard() -> str:
    user32, kernel32 = _win32()
    _open_clipboard(user32)
    try:
        handle = user32.GetClipboardData(_CF_UNICODETEXT)
        if not handle:
            return ""
        pointer = kernel32.GlobalLock(handle)
        try:
            return ctypes.wstring_at(pointer)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()
