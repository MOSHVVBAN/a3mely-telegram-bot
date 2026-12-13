"""Defender-safe active window title reader, screen capture, and official Win32 Alt+Space hotkey.

SECURITY INVARIANT:
- Uses ONLY official Windows OS `user32.RegisterHotKey(None, id, MOD_ALT, VK_SPACE)`.
- NEVER uses low-level keyboard hooks, keyloggers, or DLL injection.
"""
from __future__ import annotations

import base64
import ctypes
import io
import logging
import sys
import threading
from typing import Callable

IS_WINDOWS = sys.platform == "win32"

_MOD_ALT = 0x0001
_MOD_NOREPEAT = 0x4000
_VK_SPACE = 0x20
_WM_HOTKEY = 0x0312
_HOTKEY_ID = 0xA301


def get_active_window_title() -> str:
    """Return the title of the currently focused desktop window (standard user-mode Win32 API)."""
    if not IS_WINDOWS:
        return ""
    try:
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return ""
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return ""
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return (buf.value or "").strip()[:160]
    except Exception:
        return ""


def capture_active_screen_jpeg(quality: int = 72, max_width: int = 1600) -> tuple[bytes, str]:
    """Capture the primary/active display as a compact JPEG suitable for instant Vision AI upload."""
    window_title = get_active_window_title()
    img = None

    # Primary fast path: `mss` (ultra-lightweight, multi-monitor safe)
    try:
        import mss
        from PIL import Image

        with mss.mss() as sct:
            mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
            raw = sct.grab(mon)
            img = Image.frombytes("RGB", raw.size, raw.rgb)
    except Exception:
        img = None

    # Fallback: Pillow ImageGrab
    if img is None:
        try:
            from PIL import ImageGrab

            img = ImageGrab.grab().convert("RGB")
        except Exception as exc:
            raise RuntimeError(f"تعذر التقاط الشاشة: {exc}") from exc

    if max_width > 0 and img.width > max_width:
        ratio = max_width / float(img.width)
        new_h = max(1, int(round(img.height * ratio)))
        img = img.resize((max_width, new_h))

    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=max(40, min(int(quality), 90)), optimize=True)
    return buf.getvalue(), window_title


def capture_screen_b64(quality: int = 72, max_width: int = 1600) -> tuple[str, str]:
    raw, title = capture_active_screen_jpeg(quality=quality, max_width=max_width)
    return base64.b64encode(raw).decode("ascii"), title


class SafeAltSpaceHotkeyListener:
    """Listens for Alt+Space via official Windows `RegisterHotKey` (zero keyboard hooks)."""

    def __init__(self, on_trigger: Callable[[], None]) -> None:
        self._on_trigger = on_trigger
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._thread_id: int = 0
        self.active_shortcut_label: str = "Alt+Space"

    def start(self) -> None:
        if not IS_WINDOWS or self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, name="A3MELY-Hotkey", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if IS_WINDOWS and self._thread_id:
            try:
                ctypes.windll.user32.PostThreadMessageW(self._thread_id, 0x0012, 0, 0)  # WM_QUIT
            except Exception:
                pass

    def _run(self) -> None:
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._thread_id = int(kernel32.GetCurrentThreadId())

        # Try Alt+Space first; if reserved by Windows/PowerToys, fall back to Ctrl+Alt+Space then Ctrl+Shift+Space
        _MOD_CONTROL = 0x0002
        _MOD_SHIFT = 0x0004
        candidates = [
            (_MOD_ALT | _MOD_NOREPEAT, "Alt+Space"),
            (_MOD_CONTROL | _MOD_ALT | _MOD_NOREPEAT, "Ctrl+Alt+Space"),
            (_MOD_CONTROL | _MOD_SHIFT | _MOD_NOREPEAT, "Ctrl+Shift+Space"),
        ]
        registered = False
        for mods, label in candidates:
            if user32.RegisterHotKey(None, _HOTKEY_ID, mods, _VK_SPACE):
                self.active_shortcut_label = label
                registered = True
                logging.info("Registered Screen Co-Pilot hotkey: %s", label)
                break
        if not registered:
            logging.warning("All Screen Co-Pilot hotkeys in use; tray menu trigger still available.")
            return
        try:
            msg = wintypes.MSG()
            while not self._stop.is_set():
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:
                    break
                if msg.message == _WM_HOTKEY and msg.wParam == _HOTKEY_ID:
                    threading.Thread(target=self._safe_invoke, daemon=True).start()
        finally:
            try:
                user32.UnregisterHotKey(None, _HOTKEY_ID)
            except Exception:
                pass

    def _safe_invoke(self) -> None:
        try:
            self._on_trigger()
        except Exception:
            logging.debug("Hotkey callback failed", exc_info=True)
