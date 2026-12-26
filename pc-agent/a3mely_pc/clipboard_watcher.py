"""Opt-in Smart Clipboard Watcher & safe clipboard read/write helpers for A3MELY PC Companion.

Uses standard Win32 user-mode clipboard APIs (no global keyboard hooks, no keylogging).
Only runs when explicitly enabled by the user!
"""
from __future__ import annotations

import ctypes
import hashlib
import re
import sys
import threading
import time
from typing import Callable

IS_WINDOWS = sys.platform == "win32"
_CF_UNICODETEXT = 13
_GMEM_MOVEABLE = 0x0002
_URL_RE = re.compile(r"^https?://\S+$", re.IGNORECASE)
_CODE_CUES = ("def ", "class ", "import ", "function ", "const ", "SELECT ", "Traceback", "Exception", "{", "};")
_SECRET_PATTERNS = (
    re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----"),
    re.compile(r"\b(?:AIza[0-9A-Za-z_-]{20,}|sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16})\b"),
    re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b"),
    re.compile(r"(?i)(?:^|[\s;])(?:password|passwd|secret|api_?key|access_?token|auth_?token|private_?key|session_?secret|database_?url|bearer)\s*[:=]\s*\S+"),
)
_SENSITIVE_URL_PARAM_RE = re.compile(
    r"(?i)(?:[?&#])(?:token|access_token|id_token|api_?key|key|secret|password|passwd|auth|sig|signature|session|code)="
)


def looks_like_secret(text: str) -> bool:
    """Return True if clipboard text appears to contain credentials, API keys, JWTs, or auth tokens."""
    s = (text or "").strip()
    if not s:
        return False
    if _URL_RE.match(s) and _SENSITIVE_URL_PARAM_RE.search(s):
        return True
    return any(pat.search(s) for pat in _SECRET_PATTERNS)


def _win32_clipboard_apis():
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.OpenClipboard.argtypes = [ctypes.c_void_p]
    user32.OpenClipboard.restype = ctypes.c_bool
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = ctypes.c_bool
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = ctypes.c_bool
    user32.GetClipboardData.argtypes = [ctypes.c_uint]
    user32.GetClipboardData.restype = ctypes.c_void_p
    user32.SetClipboardData.argtypes = [ctypes.c_uint, ctypes.c_void_p]
    user32.SetClipboardData.restype = ctypes.c_void_p
    kernel32.GlobalAlloc.argtypes = [ctypes.c_uint, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.restype = ctypes.c_bool
    kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
    kernel32.GlobalFree.restype = ctypes.c_void_p
    return user32, kernel32


def get_clipboard_text() -> str:
    if IS_WINDOWS:
        user32, kernel32 = _win32_clipboard_apis()
        if not user32.OpenClipboard(None):
            return ""
        try:
            handle = user32.GetClipboardData(_CF_UNICODETEXT)
            if not handle:
                return ""
            ptr = kernel32.GlobalLock(handle)
            if not ptr:
                return ""
            try:
                return ctypes.wstring_at(ptr) or ""
            finally:
                kernel32.GlobalUnlock(handle)
        except Exception:
            return ""
        finally:
            try:
                user32.CloseClipboard()
            except Exception:
                pass
    return ""


def set_clipboard_text(text: str) -> bool:
    if not IS_WINDOWS:
        return False
    data = (text or "").replace("\r\n", "\n").replace("\n", "\r\n")
    encoded = data.encode("utf-16-le") + b"\x00\x00"
    user32, kernel32 = _win32_clipboard_apis()
    if not user32.OpenClipboard(None):
        return False
    try:
        user32.EmptyClipboard()
        hmem = kernel32.GlobalAlloc(_GMEM_MOVEABLE, len(encoded))
        if not hmem:
            return False
        ptr = kernel32.GlobalLock(hmem)
        if not ptr:
            kernel32.GlobalFree(hmem)
            return False
        try:
            ctypes.memmove(ptr, encoded, len(encoded))
        finally:
            kernel32.GlobalUnlock(hmem)
        user32.SetClipboardData(_CF_UNICODETEXT, hmem)
        return True
    except Exception:
        return False
    finally:
        try:
            user32.CloseClipboard()
        except Exception:
            pass


def classify_clipboard_snippet(text: str) -> str | None:
    """Return 'url' | 'code' | 'text' if interesting enough for Smart Watcher, else None (skip secrets/tiny clips)."""
    s = (text or "").strip()
    if not s or len(s) > 12000 or looks_like_secret(s):
        return None
    if _URL_RE.match(s):
        return "url"
    # Skip single-line short strings (likely passwords, emails, OTPs)
    if len(s) < 80 and "\n" not in s:
        return None
    if any(cue in s for cue in _CODE_CUES):
        return "code"
    if len(s) >= 120:
        return "text"
    return None


class SmartClipboardWatcher:
    def __init__(
        self,
        is_enabled: Callable[[], bool],
        on_interesting_clip: Callable[[str, str], None],
    ) -> None:
        self._is_enabled = is_enabled
        self._on_clip = on_interesting_clip
        self._stop = threading.Event()
        self._last_hash = ""
        self._ignore_hash = ""
        self._thread: threading.Thread | None = None

    def mark_self_copy(self, text: str) -> None:
        """Prevent echo loops when A3MELY itself copies a Co-Pilot answer to the clipboard."""
        self._ignore_hash = hashlib.sha256((text or "").encode("utf-8", errors="ignore")).hexdigest()

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, name="A3MELY-Clipboard", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            if self._is_enabled():
                txt = get_clipboard_text()
                if txt:
                    digest = hashlib.sha256(txt.encode("utf-8", errors="ignore")).hexdigest()
                    if digest != self._last_hash and digest != self._ignore_hash:
                        self._last_hash = digest
                        kind = classify_clipboard_snippet(txt)
                        if kind:
                            try:
                                self._on_clip(txt, kind)
                            except Exception:
                                pass
            time.sleep(1.6)
