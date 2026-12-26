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
    ) -> None:
        self._cfg = cfg
        self._on_pair_submit = on_pair_submit
        self._on_toggle_pill = on_toggle_pill
        self._on_check_update = on_check_update
        self._on_set_call_mode = on_set_call_mode

    def set_call_mode(self, active: bool) -> bool:
        """Morph the native desktop window into a compact Always-On-Top floating pill or restore it."""
        if self._on_set_call_mode:
            try:
                self._on_set_call_mode(bool(active))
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
        )

    def set_call_mode(self, active: bool) -> None:
        """Shrink & pin the native window as an Always-On-Top floating Voice Call pill, or restore."""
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
                if self._saved_geo is None:
                    self._saved_geo = (int(win.x or 100), int(win.y or 60), int(win.width or 1180), int(win.height or 780))
                pw, ph = 500, 230
                win.on_top = True
                win.resize(pw, ph)
                win.move(max(16, (sw - pw) // 2), 14)
            else:
                win.on_top = False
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
            min_size=(440, 140),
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
