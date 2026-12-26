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
_MOD_CONTROL = 0x0002
_MOD_SHIFT = 0x0004
_MOD_NOREPEAT = 0x4000
_VK_SPACE = 0x20
_VK_A = 0x41
_WM_HOTKEY = 0x0312
_HOTKEY_ID = 0xA301
_HOTKEY_OPEN_ID = 0xA302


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


def _pick_active_monitor(sct) -> dict:
    """Pick the monitor containing the foreground window (multi-monitor aware)."""
    mons = sct.monitors
    if len(mons) <= 2 or not IS_WINDOWS:
        return mons[1] if len(mons) > 1 else mons[0]
    try:
        from ctypes import wintypes

        hwnd = int(ctypes.windll.user32.GetForegroundWindow() or 0)
        rect = wintypes.RECT()
        if hwnd and ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            cx = (rect.left + rect.right) // 2
            cy = (rect.top + rect.bottom) // 2
            for m in mons[1:]:
                if m["left"] <= cx < (m["left"] + m["width"]) and m["top"] <= cy < (m["top"] + m["height"]):
                    return m
    except Exception:
        pass
    return mons[1]


def capture_active_screen_jpeg(quality: int = 72, max_width: int = 1600) -> tuple[bytes, str]:
    """Capture the monitor containing the active window as a compact JPEG suitable for instant Vision AI upload."""
    window_title = get_active_window_title()
    img = None

    # Primary fast path: `mss` (ultra-lightweight, multi-monitor safe)
    try:
        import mss
        from PIL import Image

        with mss.mss() as sct:
            mon = _pick_active_monitor(sct)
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
    """Listens for official Windows `RegisterHotKey` shortcuts (zero keyboard hooks):
    - Screen Co-Pilot: Alt+Space (fallback Ctrl+Alt+Space)
    - Quick Open App / Floating Pill: Ctrl+Shift+A (fallback Ctrl+Alt+A)
    """

    def __init__(
        self,
        on_trigger: Callable[[], None],
        on_quick_open: Callable[[], None] | None = None,
    ) -> None:
        self._on_trigger = on_trigger
        self._on_quick_open = on_quick_open
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._thread_id: int = 0
        self.active_shortcut_label: str = "Alt+Space"
        self.quick_open_shortcut_label: str = "Ctrl+Shift+A"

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

        # 1. Screen Co-Pilot hotkey (Alt+Space -> Ctrl+Alt+Space -> Ctrl+Shift+Space)
        copilot_candidates = [
            (_MOD_ALT | _MOD_NOREPEAT, _VK_SPACE, "Alt+Space"),
            (_MOD_CONTROL | _MOD_ALT | _MOD_NOREPEAT, _VK_SPACE, "Ctrl+Alt+Space"),
            (_MOD_CONTROL | _MOD_SHIFT | _MOD_NOREPEAT, _VK_SPACE, "Ctrl+Shift+Space"),
        ]
        reg_copilot = False
        for mods, vk, label in copilot_candidates:
            if user32.RegisterHotKey(None, _HOTKEY_ID, mods, vk):
                self.active_shortcut_label = label
                reg_copilot = True
                logging.info("Registered Screen Co-Pilot hotkey: %s", label)
                break

        # 2. Global Quick-Open / Toggle A3MELY App & Floating Pill hotkey (Ctrl+Shift+A -> Ctrl+Alt+A)
        reg_open = False
        if self._on_quick_open is not None:
            for mods, vk, label in (
                (_MOD_CONTROL | _MOD_SHIFT | _MOD_NOREPEAT, _VK_A, "Ctrl+Shift+A"),
                (_MOD_CONTROL | _MOD_ALT | _MOD_NOREPEAT, _VK_A, "Ctrl+Alt+A"),
            ):
                if user32.RegisterHotKey(None, _HOTKEY_OPEN_ID, mods, vk):
                    self.quick_open_shortcut_label = label
                    reg_open = True
                    logging.info("Registered Quick-Open hotkey: %s", label)
                    break

        if not reg_copilot and not reg_open:
            logging.warning("All global hotkeys in use; tray menu triggers still available.")
            return
        try:
            msg = wintypes.MSG()
            while not self._stop.is_set():
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:
                    break
                if msg.message == _WM_HOTKEY:
                    if msg.wParam == _HOTKEY_ID:
                        threading.Thread(target=self._safe_invoke, args=(self._on_trigger,), daemon=True).start()
                    elif msg.wParam == _HOTKEY_OPEN_ID and self._on_quick_open is not None:
                        threading.Thread(target=self._safe_invoke, args=(self._on_quick_open,), daemon=True).start()
        finally:
            for hid, ok in ((_HOTKEY_ID, reg_copilot), (_HOTKEY_OPEN_ID, reg_open)):
                if ok:
                    try:
                        user32.UnregisterHotKey(None, hid)
                    except Exception:
                        pass

    def _safe_invoke(self, fn: Callable[[], None]) -> None:
        try:
            fn()
        except Exception:
            logging.debug("Hotkey callback failed", exc_info=True)
