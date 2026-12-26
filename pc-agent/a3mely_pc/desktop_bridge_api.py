"""Origin-locked JS Bridge API (`window.pywebview.api`) for A3MELY Native Desktop App.

SECURITY INVARIANT:
- Every method verifies `is_trusted_webapp_url(current_url)` strictly before executing.
- Local command execution is restricted to an explicit safe allowlist (no remote-only power/update actions).
"""
from __future__ import annotations

import logging
import time
import urllib.parse
from typing import Any, Callable

from a3mely_pc import PC_AGENT_VERSION_NAME
from a3mely_pc.config import AgentConfig, save_config
from a3mely_pc.win_native_ux import is_startup_enabled, set_startup_enabled

logger = logging.getLogger("a3mely.desktop_bridge")

_TRUSTED_HOSTS = frozenset({"a3mely-ai.vercel.app"})
_LOCAL_BRIDGE_ALLOWED_ACTIONS = frozenset({
    "app_launch", "app_close", "apps_search", "apps_list", "web_open", "file_open",
    "media_control", "brightness_control", "window_control", "system_stats", "status",
    "windows_list", "alarm_set", "timer_set", "alarm_list", "alarm_cancel",
    "notes_action", "clipboard_get", "clipboard_set", "focus_mode", "study_session",
    "lock", "capture_window",
})


def is_trusted_webapp_url(url: str | None) -> bool:
    """Return True ONLY for HTTPS URLs hosted on the official A3MELY Web App origin."""
    raw = (url or "").strip()
    if not raw:
        return False
    try:
        parsed = urllib.parse.urlparse(raw)
        return parsed.scheme.lower() == "https" and (parsed.hostname or "").lower() in _TRUSTED_HOSTS
    except Exception:
        return False


class DesktopBridgeApi:
    """Safe JS API exposed ONLY to https://a3mely-ai.vercel.app/ as `window.pywebview.api`."""

    def __init__(
        self,
        cfg: AgentConfig,
        *,
        on_pair_submit: Callable[[str], tuple[bool, str]],
        on_toggle_pill: Callable[[], None],
        on_check_update: Callable[[], None],
        on_set_call_mode: Callable[[bool], None] | None = None,
        on_resize_pill: Callable[[int], None] | None = None,
        get_current_url: Callable[[], str] | None = None,
        on_local_command: Callable[[str, dict[str, Any]], tuple[bool, str, dict[str, Any]]] | None = None,
        on_pick_workspace: Callable[[], None] | None = None,
        on_state_changed: Callable[[], None] | None = None,
    ) -> None:
        self._cfg = cfg
        self._on_pair_submit = on_pair_submit
        self._on_toggle_pill = on_toggle_pill
        self._on_check_update = on_check_update
        self._on_set_call_mode = on_set_call_mode
        self._on_resize_pill = on_resize_pill
        self._get_current_url = get_current_url
        self._on_local_command = on_local_command
        self._on_pick_workspace = on_pick_workspace
        self._on_state_changed = on_state_changed

    def _is_caller_trusted(self) -> bool:
        if self._get_current_url is None:
            return False
        try:
            cur = str(self._get_current_url() or "")
        except Exception:
            return False
        if not is_trusted_webapp_url(cur):
            logger.warning("Blocked DesktopBridgeApi call from untrusted origin: %s", cur[:120])
            return False
        return True

    def set_call_mode(self, active: bool) -> bool:
        if not self._is_caller_trusted() or not self._on_set_call_mode:
            return False
        try:
            self._on_set_call_mode(bool(active))
            return True
        except Exception:
            return False

    def resize_call_pill(self, height: int) -> bool:
        if not self._is_caller_trusted() or not self._on_resize_pill:
            return False
        try:
            self._on_resize_pill(int(height))
            return True
        except Exception:
            return False

    def get_version(self) -> str:
        return PC_AGENT_VERSION_NAME if self._is_caller_trusted() else ""

    def get_paired_user_id(self) -> int:
        if not self._is_caller_trusted():
            return 0
        return int(self._cfg.user_id or 0) if self._cfg.is_paired() else 0

    def is_paired(self) -> bool:
        return bool(self._cfg.is_paired()) if self._is_caller_trusted() else False

    def auto_pair_with_code(self, code: str) -> dict[str, Any]:
        if not self._is_caller_trusted():
            return {"ok": False, "message": "Untrusted origin"}
        ok, msg = self._on_pair_submit(str(code or "").strip())
        return {"ok": bool(ok), "message": str(msg or "")}

    def toggle_floating_pill(self) -> bool:
        # Allowed from trusted origin OR local offline splash (`about:blank` / data URL without external host)
        cur = ""
        try:
            cur = str(self._get_current_url() or "") if self._get_current_url else ""
        except Exception:
            cur = ""
        is_local_offline = (not cur) or cur.startswith(("about:", "data:"))
        if not (is_trusted_webapp_url(cur) or is_local_offline):
            return False
        try:
            self._on_toggle_pill()
            return True
        except Exception:
            return False

    def check_update(self) -> bool:
        if not self._is_caller_trusted():
            return False
        try:
            self._on_check_update()
            return True
        except Exception:
            return False

    def show_native_toast(self, title: str, tag: str = "تم التنفيذ") -> bool:
        """Display a 100% transparent native Windows dark glossy toast right below the Call Pill."""
        if not self._is_caller_trusted():
            return False
        try:
            from a3mely_pc.ui_action_hud import show_native_action_toast

            show_native_action_toast(str(title or ""), str(tag or "تم التنفيذ"))
            return True
        except Exception:
            return False

    def get_capabilities(self) -> dict[str, Any]:
        if not self._is_caller_trusted():
            return {"trusted": False}
        return {
            "trusted": True,
            "version": PC_AGENT_VERSION_NAME,
            "local_exec": self._on_local_command is not None,
            "allowed_actions": sorted(_LOCAL_BRIDGE_ALLOWED_ACTIONS),
            "hotkeys": {"quick_open": "Ctrl+Shift+A", "screen_copilot": "Alt+Space"},
        }

    def get_desktop_settings(self) -> dict[str, Any]:
        if not self._is_caller_trusted():
            return {"trusted": False}
        return {
            "trusted": True,
            "version": PC_AGENT_VERSION_NAME,
            "startup_enabled": is_startup_enabled(),
            "privacy_mode": bool(self._cfg.privacy_mode),
            "clipboard_watch": bool(self._cfg.clipboard_watch),
            "workspace_dir": str(self._cfg.workspace_dir or ""),
            "device_name": str(self._cfg.device_name or ""),
        }

    def set_startup_enabled(self, enabled: bool) -> dict[str, Any]:
        if not self._is_caller_trusted():
            return {"ok": False, "message": "Untrusted origin"}
        ok, msg = set_startup_enabled(bool(enabled))
        if ok and self._on_state_changed:
            self._on_state_changed()
        return {"ok": ok, "message": msg, "startup_enabled": is_startup_enabled()}

    def set_privacy_mode(self, enabled: bool) -> dict[str, Any]:
        if not self._is_caller_trusted():
            return {"ok": False, "message": "Untrusted origin"}
        self._cfg.privacy_mode = bool(enabled)
        save_config(self._cfg)
        if self._on_state_changed:
            self._on_state_changed()
        return {"ok": True, "privacy_mode": bool(self._cfg.privacy_mode)}

    def set_clipboard_watch(self, enabled: bool) -> dict[str, Any]:
        if not self._is_caller_trusted():
            return {"ok": False, "message": "Untrusted origin"}
        self._cfg.clipboard_watch = bool(enabled)
        save_config(self._cfg)
        if self._on_state_changed:
            self._on_state_changed()
        return {"ok": True, "clipboard_watch": bool(self._cfg.clipboard_watch)}

    def pick_workspace_folder(self) -> bool:
        if not self._is_caller_trusted() or not self._on_pick_workspace:
            return False
        try:
            self._on_pick_workspace()
            return True
        except Exception:
            return False

    def execute_local_command(self, action: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """Instant (<10ms) origin-locked local PC command execution directly from WebView2."""
        if not self._is_caller_trusted():
            return {"ok": False, "message": "Untrusted origin", "data": {}, "ms": 0}
        act = str(action or "").strip().lower()
        if act not in _LOCAL_BRIDGE_ALLOWED_ACTIONS:
            return {"ok": False, "message": f"Action not allowed via local bridge: {act}", "data": {}, "ms": 0}
        if self._on_local_command is None:
            return {"ok": False, "message": "Local executor unavailable", "data": {}, "ms": 0}
        t0 = time.perf_counter()
        ok, msg, data = self._on_local_command(act, params if isinstance(params, dict) else {})
        elapsed_ms = int(round((time.perf_counter() - t0) * 1000))
        return {"ok": bool(ok), "message": str(msg or ""), "data": data or {}, "ms": elapsed_ms}
