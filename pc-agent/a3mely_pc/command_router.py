"""Command dispatcher for incoming encrypted Firebase commands on the Windows PC Agent."""
from __future__ import annotations

from typing import Any, Callable

from a3mely_pc import PC_AGENT_VERSION
from a3mely_pc.clipboard_watcher import (
    SmartClipboardWatcher,
    get_clipboard_text,
    set_clipboard_text,
)
from a3mely_pc.config import AgentConfig, save_config
from a3mely_pc.screen_capture import capture_screen_b64, get_active_window_title
from a3mely_pc.system_control import (
    FocusModeGuard,
    get_battery_pct,
    lock_screen,
    schedule_power_action,
)
from a3mely_pc.workspace_rag import (
    fetch_workspace_file_b64,
    list_workspace_files,
    read_workspace_file_text,
    search_workspace_files,
)


class PcCommandRouter:
    def __init__(
        self,
        cfg: AgentConfig,
        focus_guard: FocusModeGuard,
        clipboard_watcher: SmartClipboardWatcher,
        on_popup: Callable[[str, str, str], None] | None = None,
        on_state_changed: Callable[[], None] | None = None,
        on_self_update: Callable[[], tuple[bool, str]] | None = None,
    ) -> None:
        self.cfg = cfg
        self.focus_guard = focus_guard
        self.clipboard_watcher = clipboard_watcher
        self.on_popup = on_popup
        self.on_state_changed = on_state_changed
        self.on_self_update = on_self_update

    def execute(self, action: str, params: dict[str, Any]) -> tuple[bool, str, dict[str, Any]]:
        act = (action or "").strip().lower()
        p = params or {}

        try:
            if act == "status":
                return True, "الكمبيوتر متصل ويعمل بنجاح 🟢", {
                    "device_name": self.cfg.device_name,
                    "ver": PC_AGENT_VERSION,
                    "active_window": get_active_window_title(),
                    "battery_pct": get_battery_pct(),
                    "workspace_dir": self.cfg.workspace_dir,
                    "drop_dir": self.cfg.drop_dir,
                    "focus_active": self.focus_guard.is_active,
                    "focus_until": self.focus_guard.until_ts,
                    "clipboard_watch": bool(self.cfg.clipboard_watch),
                }

            if act == "capture_screen":
                img_b64, win = capture_screen_b64(
                    quality=int(p.get("quality") or 72),
                    max_width=int(p.get("max_width") or 1600),
                )
                return True, "تم التقاط الشاشة بنجاح 📸", {"image_b64": img_b64, "window_title": win}

            if act == "copilot_popup":
                title = str(p.get("title") or "A3MELY Co-Pilot")[:100]
                summary = str(p.get("summary") or "")[:900]
                copy_text = str(p.get("copy_text") or "")[:3000]
                if bool(p.get("auto_copy", True)) and copy_text:
                    self.clipboard_watcher.mark_self_copy(copy_text)
                    set_clipboard_text(copy_text)
                if self.on_popup:
                    self.on_popup(title, summary, copy_text)
                return True, "تم عرض النتيجة ونسخها للحافظة ✅", {}

            if act == "clipboard_set":
                txt = str(p.get("text") or "")
                self.clipboard_watcher.mark_self_copy(txt)
                ok = set_clipboard_text(txt)
                return (
                    (True, "تم النسخ لحافظة الكمبيوتر فوراً 📋", {})
                    if ok
                    else (False, "تعذر الكتابة لحافظة الكمبيوتر.", {})
                )

            if act == "clipboard_get":
                return True, "تمت قراءة الحافظة 📋", {"text": get_clipboard_text()[:4000]}

            if act == "clipboard_watch":
                enabled = bool(p.get("enabled", False))
                self.cfg.clipboard_watch = enabled
                save_config(self.cfg)
                if self.on_state_changed:
                    self.on_state_changed()
                return (
                    True,
                    "تم تفعيل مراقب الحافظة الذكي على الكمبيوتر 📋🟢"
                    if enabled
                    else "تم إيقاف مراقب الحافظة الذكي على الكمبيوتر ⚪",
                    {"clipboard_watch": enabled},
                )

            if act == "lock":
                ok, msg = lock_screen()
                return ok, msg, {}

            if act in ("sleep", "shutdown", "restart", "cancel_power"):
                ok, msg = schedule_power_action(act, delay_minutes=int(p.get("delay_minutes") or 0))
                return ok, msg, {}

            if act == "focus_mode":
                mode = str(p.get("mode") or "on").strip().lower()
                if mode == "off":
                    self.focus_guard.deactivate()
                    if self.on_state_changed:
                        self.on_state_changed()
                    return True, "تم إيقاف وضع التركيز على الكمبيوتر 🔓", {"focus_active": False}
                mins = int(p.get("minutes") or 30)
                sites = p.get("sites") if isinstance(p.get("sites"), list) else []
                until_ts = self.focus_guard.activate(mins, extra_sites=sites)
                if self.on_state_changed:
                    self.on_state_changed()
                return (
                    True,
                    f"تم تفعيل وضع التركيز على الكمبيوتر لمدة {mins} دقيقة 🎯",
                    {"focus_active": True, "focus_until": until_ts},
                )

            if act == "files_list":
                data = list_workspace_files(self.cfg.workspace_dir, subpath=str(p.get("subpath") or ""))
                return True, "تم عرض ملفات مساحة العمل 📂", data

            if act == "files_search":
                data = search_workspace_files(
                    self.cfg.workspace_dir,
                    query=str(p.get("query") or ""),
                    include_top_file=bool(p.get("include_top_file", False)),
                    extract_text=bool(p.get("extract_text", False)),
                )
                return True, "تم البحث في مساحة العمل 🔍", data

            if act == "files_read":
                data = read_workspace_file_text(self.cfg.workspace_dir, rel_path=str(p.get("rel_path") or ""))
                return True, "تمت قراءة محتوى الملف 📄", data

            if act == "files_fetch":
                rel = str(p.get("rel_path") or "").strip()
                if rel:
                    data = fetch_workspace_file_b64(self.cfg.workspace_dir, rel_path=rel)
                else:
                    data = search_workspace_files(
                        self.cfg.workspace_dir,
                        query=str(p.get("query") or ""),
                        include_top_file=True,
                    )
                return True, "تم تجهيز الملف للإرسال 📤", data

            if act == "self_update":
                if self.on_self_update:
                    ok, msg = self.on_self_update()
                    return ok, msg, {}
                return False, "التحديث التلقائي غير متاح حالياً.", {}

            return False, f"أمر غير مدعوم على الكمبيوتر: {act}", {}
        except ValueError as exc:
            return False, str(exc), {}
        except FileNotFoundError as exc:
            return False, str(exc), {}
        except Exception as exc:
            return False, f"تعذر تنفيذ الأمر ({act}): {exc}", {}
