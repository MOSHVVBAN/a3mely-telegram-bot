"""Native Windows WebView2 Desktop App host (`pywebview`) for A3MELY | اعملي.

Renders https://a3mely-ai.vercel.app/ inside a native Windows window with persistent
storage, saved window geometry, native taskbar icon, branded offline fallback screen,
DPI-aware frameless Always-On-Top Voice Call pill, and origin-locked JS bridge.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from typing import Any, Callable

from a3mely_pc.config import AgentConfig, get_config_dir
from a3mely_pc.desktop_bridge_api import DesktopBridgeApi, is_trusted_webapp_url
from a3mely_pc.ui_action_hud import configure_floating_hud, set_native_call_pill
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

    def _eval_js(self, script: str) -> None:
        with self._lock:
            win = self._window
        if win is not None:
            try:
                win.evaluate_js(script)
            except Exception:
                pass

    def resize_call_pill(self, height: int) -> None:
        return

    def set_call_mode(self, active: bool) -> None:
        """Hide WebView2 cleanly (keeping Mic/Audio/WS alive) and float the 100% transparent native Win32 pill."""
        with self._lock:
            win = self._window
        if win is None:
            return
        try:
            if active:
                self._in_call_mode = True
                configure_floating_hud(
                    on_call_text=lambda t: self._eval_js(f"window.__a3melyCallText && window.__a3melyCallText({json.dumps(t)})"),
                    on_call_stop=lambda: self._eval_js("window.__a3melyCallStop && window.__a3melyCallStop()"),
                    on_call_mute=lambda: self._eval_js("window.__a3melyCallToggleMute && window.__a3melyCallToggleMute()"),
                )
                win.hide()
                set_native_call_pill(True)
            else:
                self._in_call_mode = False
                set_native_call_pill(False)
                win.show()
                win.restore()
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

        # Official Microsoft WebView2 flags: auto-grant real hardware Mic/Camera + keep background audio alive!
        os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = (
            "--use-fake-ui-for-media-stream "
            "--autoplay-policy=no-user-gesture-required "
            "--disable-background-timer-throttling "
            "--disable-renderer-backgrounding"
        )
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
