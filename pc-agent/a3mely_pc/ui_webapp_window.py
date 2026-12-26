"""Native Windows WebView2 Desktop App host (`pywebview`) for A3MELY | اعملي.

Renders https://a3mely-ai.vercel.app/ inside a native Windows window with persistent
storage, saved window geometry, native taskbar icon, branded offline fallback screen,
DPI-aware frameless Always-On-Top Voice Call pill, and origin-locked JS bridge.
"""
from __future__ import annotations

import logging
import threading
from typing import Any, Callable

from a3mely_pc.config import AgentConfig, get_config_dir
from a3mely_pc.desktop_bridge_api import DesktopBridgeApi, is_trusted_webapp_url
from a3mely_pc.win_native_ux import (
    apply_native_window_icon,
    build_offline_html,
    is_host_reachable,
    load_window_geometry,
    save_window_geometry,
)

logger = logging.getLogger("a3mely.desktop_app")

WEB_APP_URL = "https://a3mely-ai.vercel.app/"


class A3melyDesktopAppWindow:
    """Controller for the native Edge WebView2 A3MELY Desktop App window."""

    def __init__(
        self,
        cfg: AgentConfig,
        *,
        on_pair_submit: Callable[[str], tuple[bool, str]],
        on_toggle_pill: Callable[[], None],
        on_check_update: Callable[[], None],
        on_local_command: Callable[[str, dict[str, Any]], tuple[bool, str, dict[str, Any]]] | None = None,
        on_pick_workspace: Callable[[], None] | None = None,
        on_state_changed: Callable[[], None] | None = None,
        start_minimized: bool = False,
    ) -> None:
        self.cfg = cfg
        self._start_minimized = start_minimized
        self._window = None
        self._force_exit = False
        self._saved_geo: tuple[int, int, int, int] | None = None
        self._lock = threading.Lock()
        self._in_call_mode = False
        self._saved_style: int | None = None
        self.api = DesktopBridgeApi(
            cfg,
            on_pair_submit=on_pair_submit,
            on_toggle_pill=on_toggle_pill,
            on_check_update=on_check_update,
            on_set_call_mode=self.set_call_mode,
            on_resize_pill=self.resize_call_pill,
            get_current_url=self._get_current_url,
            on_local_command=on_local_command,
            on_pick_workspace=on_pick_workspace,
            on_state_changed=on_state_changed,
        )

    @property
    def is_call_mode_active(self) -> bool:
        return bool(self._in_call_mode)

    def _get_current_url(self) -> str:
        with self._lock:
            win = self._window
        if win is None:
            return ""
        try:
            return str(win.get_current_url() or "")
        except Exception:
            return ""

    def _hwnd(self, win) -> int:
        try:
            return int(win.native.Handle.ToInt64()) if hasattr(win, "native") and win.native else 0
        except Exception:
            return 0

    def _enable_webview2_media_permissions(self, win) -> None:
        """Auto-grant Microphone & Camera inside WebView2 ONLY for the trusted A3MELY origin."""
        try:
            native = getattr(win, "native", None)
            wv = getattr(native, "web_view", None) if native is not None else None
            core = getattr(wv, "CoreWebView2", None) if wv is not None else None
            if core is None or getattr(self, "_perm_hooked", False):
                return
            self._perm_hooked = True

            def _on_perm(_sender, args) -> None:
                try:
                    uri = str(getattr(args, "Uri", "") or "")
                    kind = int(getattr(args, "PermissionKind", 0))
                    # CoreWebView2PermissionKind: 1=Microphone, 2=Camera; State: 1=Allow
                    if is_trusted_webapp_url(uri) and kind in (1, 2):
                        args.State = 1
                except Exception:
                    pass

            core.PermissionRequested += _on_perm
        except Exception as exc:
            logger.debug("WebView2 permission hook skipped: %s", exc)

    def _apply_pill_region(self, win, enable: bool) -> None:
        """Clip the entire HWND + DirectComposition WebView2 surface to an exact OS pill shape via SetWindowRgn."""
        try:
            import ctypes
            from ctypes import wintypes

            hwnd = self._hwnd(win)
            if not hwnd:
                return
            user32 = ctypes.windll.user32
            if not enable:
                user32.SetWindowRgn(hwnd, None, True)
                return
            rect = wintypes.RECT()
            if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                return
            w = max(60, rect.right - rect.left)
            h = max(36, rect.bottom - rect.top)
            rgn = ctypes.windll.gdi32.CreateRoundRectRgn(0, 0, w + 1, h + 1, h, h)
            if rgn:
                user32.SetWindowRgn(hwnd, rgn, True)
        except Exception as exc:
            logger.debug("SetWindowRgn skipped: %s", exc)

    def _toggle_win32_frameless(self, win, frameless: bool) -> None:
        """Strip or restore Windows titlebar (WS_CAPTION | WS_THICKFRAME) for zero-frame pill."""
        try:
            import ctypes

            hwnd = self._hwnd(win)
            if not hwnd:
                return
            user32 = ctypes.windll.user32
            GWL_STYLE, WS_CAPTION, WS_THICKFRAME = -16, 0x00C00000, 0x00040000
            SWP_FLAGS = 0x0002 | 0x0001 | 0x0004 | 0x0020
            cur = int(user32.GetWindowLongW(hwnd, GWL_STYLE))
            if frameless:
                if self._saved_style is None:
                    self._saved_style = cur
                new_style = cur & ~(WS_CAPTION | WS_THICKFRAME)
            else:
                new_style = self._saved_style if self._saved_style is not None else (cur | WS_CAPTION | WS_THICKFRAME)
                self._saved_style = None
            user32.SetWindowLongW(hwnd, GWL_STYLE, new_style)
            user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP_FLAGS)
        except Exception as exc:
            logger.debug("frameless toggle skipped: %s", exc)

    def resize_call_pill(self, height: int) -> None:
        """Keep the OS-clipped pill compact & flush (toasts float transparently below via native HUD)."""
        if not self._in_call_mode:
            return
        with self._lock:
            win = self._window
        if win is not None:
            try:
                self._apply_pill_region(win, True)
            except Exception:
                pass

    def set_call_mode(self, active: bool) -> None:
        """Morph native window into a DPI-aware frameless Always-On-Top floating pill, or restore."""
        with self._lock:
            win = self._window
        if win is None:
            return
        try:
            import ctypes

            user32 = ctypes.windll.user32
            phys_sw = int(user32.GetSystemMetrics(0)) if hasattr(ctypes, "windll") else 1366
            hwnd = self._hwnd(win)
            dpi = int(user32.GetDpiForWindow(hwnd)) if (hwnd and hasattr(user32, "GetDpiForWindow")) else 96
            sw = int(round(phys_sw * 96 / max(96, dpi)))
        except Exception:
            sw = 1366
        try:
            if active:
                self._in_call_mode = True
                if self._saved_geo is None:
                    self._saved_geo = (int(win.x or 100), int(win.y or 60), int(win.width or 1180), int(win.height or 780))
                self._toggle_win32_frameless(win, True)
                pw, ph = 384, 48
                win.on_top = True
                win.resize(pw, ph)
                win.move(max(16, (sw - pw) // 2), 14)
                self._apply_pill_region(win, True)
                threading.Timer(0.08, lambda w=win: self._apply_pill_region(w, True)).start()
            else:
                self._in_call_mode = False
                win.on_top = False
                self._apply_pill_region(win, False)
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
                if not self._in_call_mode:
                    save_window_geometry(int(win.x or 0), int(win.y or 0), int(win.width or 1180), int(win.height or 780))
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
        geo = load_window_geometry()
        online = is_host_reachable()

        kw: dict[str, Any] = {
            "title": "A3MELY | اعملي",
            "js_api": self.api,
            "width": geo["width"],
            "height": geo["height"],
            "min_size": (320, 44),
            "resizable": True,
            "hidden": self._start_minimized,
            "text_select": True,
            "background_color": "#FFFFFF",
        }
        if "x" in geo and "y" in geo:
            kw["x"] = geo["x"]
            kw["y"] = geo["y"]
        if online:
            kw["url"] = WEB_APP_URL
        else:
            kw["html"] = build_offline_html(WEB_APP_URL)

        win = webview.create_window(**kw)
        with self._lock:
            self._window = win

        def _on_closing() -> bool:
            if not self._in_call_mode:
                try:
                    save_window_geometry(int(win.x or 0), int(win.y or 0), int(win.width or 1180), int(win.height or 780))
                except Exception:
                    pass
            if self._force_exit:
                return True
            try:
                win.hide()
            except Exception:
                pass
            return False

        def _on_loaded() -> None:
            apply_native_window_icon(self._hwnd(win))
            self._enable_webview2_media_permissions(win)
            cur = self._get_current_url()
            if cur and not is_trusted_webapp_url(cur) and not cur.startswith(("about:", "data:")):
                if cur.lower().startswith(("http://", "https://")):
                    try:
                        from a3mely_pc.pc_web_and_media import open_url_in_pc_browser

                        open_url_in_pc_browser(cur)
                    except Exception:
                        pass
                try:
                    win.load_url(WEB_APP_URL)
                except Exception:
                    pass

        win.events.closing += _on_closing
        win.events.loaded += _on_loaded

        try:
            webview.start(gui="edgechromium", private_mode=False, storage_path=str(profile_dir), debug=False)
            return True
        except Exception as exc:
            logger.warning("WebView2 start failed: %s", exc)
            return False
        finally:
            with self._lock:
                self._window = None


__all__ = ["A3melyDesktopAppWindow", "DesktopBridgeApi", "WEB_APP_URL", "is_trusted_webapp_url"]
