"""Native Windows WebView2 Desktop App host (`pywebview`) for A3MELY | اعملي.

Renders the live https://a3mely-ai.vercel.app/ inside a native Windows window
with persistent storage (login & settings survive restarts), auto-updates with
every website deploy, exposes a safe JS bridge for zero-click auto-pairing, and
minimizes cleanly to the system tray on close. Strictly < 220 lines.
"""
from __future__ import annotations

import logging
import threading
from typing import Callable

from a3mely_pc import PC_AGENT_VERSION_NAME
from a3mely_pc.config import AgentConfig, get_config_dir

logger = logging.getLogger("a3mely.desktop_app")

WEB_APP_URL = "https://a3mely-ai.vercel.app/"


class DesktopBridgeApi:
    """Safe JS API exposed to https://a3mely-ai.vercel.app/ as `window.pywebview.api`."""

    def __init__(
        self,
        cfg: AgentConfig,
        *,
        on_pair_submit: Callable[[str], tuple[bool, str]],
        on_toggle_pill: Callable[[], None],
        on_check_update: Callable[[], None],
        on_set_call_mode: Callable[[bool], None] | None = None,
        on_resize_pill: Callable[[int], None] | None = None,
    ) -> None:
        self._cfg = cfg
        self._on_pair_submit = on_pair_submit
        self._on_toggle_pill = on_toggle_pill
        self._on_check_update = on_check_update
        self._on_set_call_mode = on_set_call_mode
        self._on_resize_pill = on_resize_pill

    def set_call_mode(self, active: bool) -> bool:
        """Morph the native desktop window into a frameless Always-On-Top floating pill or restore it."""
        if self._on_set_call_mode:
            try:
                self._on_set_call_mode(bool(active))
                return True
            except Exception:
                return False
        return False

    def resize_call_pill(self, height: int) -> bool:
        if self._on_resize_pill:
            try:
                self._on_resize_pill(int(height))
                return True
            except Exception:
                return False
        return False

    def get_version(self) -> str:
        return PC_AGENT_VERSION_NAME

    def get_paired_user_id(self) -> int:
        return int(self._cfg.user_id or 0) if self._cfg.is_paired() else 0

    def is_paired(self) -> bool:
        return bool(self._cfg.is_paired())

    def auto_pair_with_code(self, code: str) -> dict:
        ok, msg = self._on_pair_submit(str(code or "").strip())
        return {"ok": bool(ok), "message": str(msg or "")}

    def toggle_floating_pill(self) -> bool:
        try:
            self._on_toggle_pill()
            return True
        except Exception:
            return False

    def check_update(self) -> bool:
        try:
            self._on_check_update()
            return True
        except Exception:
            return False


class A3melyDesktopAppWindow:
    """Controller for the native Edge WebView2 A3MELY Desktop App window."""

    def __init__(
        self,
        cfg: AgentConfig,
        *,
        on_pair_submit: Callable[[str], tuple[bool, str]],
        on_toggle_pill: Callable[[], None],
        on_check_update: Callable[[], None],
        start_minimized: bool = False,
    ) -> None:
        self.cfg = cfg
        self._start_minimized = start_minimized
        self._window = None
        self._force_exit = False
        self._saved_geo: tuple[int, int, int, int] | None = None
        self._lock = threading.Lock()
        self.api = DesktopBridgeApi(
            cfg,
            on_pair_submit=on_pair_submit,
            on_toggle_pill=on_toggle_pill,
            on_check_update=on_check_update,
            on_set_call_mode=self.set_call_mode,
            on_resize_pill=self.resize_call_pill,
        )
        self._in_call_mode = False
        self._saved_style: int | None = None

    def _toggle_win32_frameless(self, win, frameless: bool) -> None:
        """Strip or restore Windows titlebar (WS_CAPTION | WS_THICKFRAME) for true ChatGPT-style pill."""
        try:
            import ctypes

            hwnd = int(win.native.Handle.ToInt64()) if hasattr(win, "native") and win.native else 0
            if not hwnd:
                return
            user32 = ctypes.windll.user32
            GWL_STYLE = -16
            WS_CAPTION = 0x00C00000
            WS_THICKFRAME = 0x00040000
            SWP_NOMOVE = 0x0002
            SWP_NOSIZE = 0x0001
            SWP_NOZORDER = 0x0004
            SWP_FRAMECHANGED = 0x0020
            cur = int(user32.GetWindowLongW(hwnd, GWL_STYLE))
            if frameless:
                if self._saved_style is None:
                    self._saved_style = cur
                new_style = cur & ~(WS_CAPTION | WS_THICKFRAME)
            else:
                new_style = self._saved_style if self._saved_style is not None else (cur | WS_CAPTION | WS_THICKFRAME)
                self._saved_style = None
            user32.SetWindowLongW(hwnd, GWL_STYLE, new_style)
            user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED)
            # Apply native Windows 11 rounded corners (DWMWA_WINDOW_CORNER_PREFERENCE = 33, DWMWCP_ROUND = 2)
            try:
                pref = ctypes.c_int(2)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
            except Exception:
                pass
        except Exception as exc:
            logger.debug("frameless toggle skipped: %s", exc)

    def resize_call_pill(self, height: int) -> None:
        if not self._in_call_mode:
            return
        with self._lock:
            win = self._window
        if win is None:
            return
        try:
            clamped = max(72, min(420, int(height)))
            win.resize(490, clamped)
        except Exception:
            pass

    def set_call_mode(self, active: bool) -> None:
        """Morph native window into a frameless Always-On-Top floating pill over all apps, or restore."""
        with self._lock:
            win = self._window
        if win is None:
            return
        try:
            import ctypes

            sw = int(ctypes.windll.user32.GetSystemMetrics(0)) if hasattr(ctypes, "windll") else 1366
        except Exception:
            sw = 1366
        try:
            if active:
                self._in_call_mode = True
                if self._saved_geo is None:
                    self._saved_geo = (int(win.x or 100), int(win.y or 60), int(win.width or 1180), int(win.height or 780))
                self._toggle_win32_frameless(win, True)
                pw, ph = 480, 78
                win.on_top = True
                win.resize(pw, ph)
                win.move(max(16, (sw - pw) // 2), 14)
            else:
                self._in_call_mode = False
                win.on_top = False
                self._toggle_win32_frameless(win, False)
                if self._saved_geo is not None:
                    x, y, w, h = self._saved_geo
                    self._saved_geo = None
                    win.resize(max(900, w), max(640, h))
                    win.move(max(20, x), max(20, y))
                else:
                    win.resize(1180, 780)
        except Exception as exc:
            logger.debug("set_call_mode error: %s", exc)

    def show(self) -> None:
        with self._lock:
            win = self._window
        if win is not None:
            try:
                win.show()
                win.restore()
            except Exception:
                pass

    def hide(self) -> None:
        with self._lock:
            win = self._window
        if win is not None:
            try:
                win.hide()
            except Exception:
                pass

    def destroy(self) -> None:
        self._force_exit = True
        with self._lock:
            win = self._window
        if win is not None:
            try:
                win.destroy()
            except Exception:
                pass

    def run_blocking(self) -> bool:
        """Start the native WebView2 window on the main thread. Returns False if unavailable."""
        try:
            import webview
        except Exception as exc:
            logger.warning("pywebview unavailable, falling back to dashboard: %s", exc)
            return False

        profile_dir = get_config_dir() / "WebView2Profile"
        profile_dir.mkdir(parents=True, exist_ok=True)

        win = webview.create_window(
            title="A3MELY | اعملي",
            url=WEB_APP_URL,
            js_api=self.api,
            width=1180,
            height=780,
            min_size=(420, 68),
            resizable=True,
            hidden=self._start_minimized,
            text_select=True,
            background_color="#FFFFFF",
        )
        with self._lock:
            self._window = win

        def _on_closing() -> bool:
            if self._force_exit:
                return True
            # Hide cleanly to the system tray instead of killing background PC control
            try:
                win.hide()
            except Exception:
                pass
            return False

        win.events.closing += _on_closing

        try:
            webview.start(
                gui="edgechromium",
                private_mode=False,
                storage_path=str(profile_dir),
                debug=False,
            )
            return True
        except Exception as exc:
            logger.warning("WebView2 start failed: %s", exc)
            return False
        finally:
            with self._lock:
                self._window = None
