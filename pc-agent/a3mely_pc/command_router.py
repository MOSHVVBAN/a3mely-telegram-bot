"""Command dispatcher for incoming encrypted Firebase commands on the Windows PC Agent."""
from __future__ import annotations

from typing import Any, Callable

from a3mely_pc import PC_AGENT_VERSION
from a3mely_pc.app_discovery import (
    close_installed_app,
    discover_installed_apps,
    launch_installed_app,
    search_installed_apps,
)
from a3mely_pc.clipboard_watcher import (
    SmartClipboardWatcher,
    get_clipboard_text,
    set_clipboard_text,
)
from a3mely_pc.config import AgentConfig, save_config
from a3mely_pc.pc_alarms import PcAlarmManager
from a3mely_pc.pc_web_and_media import (
    control_pc_media,
    list_open_windows,
    manage_pc_notes,
    open_url_in_pc_browser,
    read_webpage_from_pc,
)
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
        on_popup: Callable[..., None] | None = None,
        on_state_changed: Callable[[], None] | None = None,
        on_self_update: Callable[[], tuple[bool, str]] | None = None,
        alarm_manager: PcAlarmManager | None = None,
        on_hitl_done: Callable[[str, str], None] | None = None,
    ) -> None:
        self.cfg = cfg
        self.focus_guard = focus_guard
        self.clipboard_watcher = clipboard_watcher
        self.on_popup = on_popup
        self.on_state_changed = on_state_changed
        self.on_self_update = on_self_update
        self.alarm_manager = alarm_manager
        self.on_hitl_done = on_hitl_done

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
                    "active_alarms": len(self.alarm_manager.list_alarms()) if self.alarm_manager else 0,
                }

            if act == "capture_screen":
                if self.cfg.privacy_mode:
                    return False, "وضع الخصوصية مفعّل حالياً على الكمبيوتر 🔒 — تم منع التقاط الشاشة.", {}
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

            if act == "study_session":
                mode = str(p.get("mode") or "start").strip().lower()
                if mode == "stop":
                    self.focus_guard.deactivate()
                    if self.alarm_manager:
                        self.alarm_manager.cancel_alarm("مذاكرة")
                    if self.on_state_changed:
                        self.on_state_changed()
                    return True, "تم إنهاء جلسة المذاكرة وإيقاف وضع التركيز على الكمبيوتر ✅", {}
                mins = max(1, min(int(p.get("minutes") or 25), 240))
                label = str(p.get("label") or f"جلسة مذاكرة ({mins} دقيقة)")[:100]
                until_ts = self.focus_guard.activate(mins)
                if self.alarm_manager:
                    self.alarm_manager.set_timer(mins * 60, label=label, kind="study")
                open_url = str(p.get("url") or "").strip()
                if open_url:
                    try:
                        open_url_in_pc_browser(open_url)
                    except Exception:
                        pass
                if self.on_state_changed:
                    self.on_state_changed()
                return (
                    True,
                    f"🎓 بدأت جلسة المذاكرة على الكمبيوتر لمدة {mins} دقيقة مع حظر المواقع المشتتة ومؤقت تلقائي!",
                    {"focus_until": until_ts, "minutes": mins},
                )

            if act in ("apps_list", "apps_search"):
                query = str(p.get("query") or "").strip()
                force = bool(p.get("force_refresh", False))
                limit = max(5, min(int(p.get("limit") or 30), 80))
                apps = (
                    search_installed_apps(query, limit=limit, force_refresh=force)
                    if query
                    else discover_installed_apps(force_refresh=force)[:limit]
                )
                return True, f"تم العثور على {len(apps)} تطبيق على الكمبيوتر 💻", {"apps": apps}

            if act == "app_launch":
                return launch_installed_app(
                    query=str(p.get("query") or p.get("app_name") or ""),
                    target_path=str(p.get("target") or ""),
                    app_id=str(p.get("app_id") or ""),
                )

            if act == "app_close":
                return close_installed_app(str(p.get("query") or p.get("app_name") or ""))

            if act == "file_open":
                from a3mely_pc.file_launcher import open_project_or_file_on_pc

                return open_project_or_file_on_pc(
                    str(p.get("query") or p.get("name") or ""),
                    app_name=str(p.get("app_name") or ""),
                    workspace_dir=self.cfg.workspace_dir,
                )

            if act == "web_open":
                return open_url_in_pc_browser(str(p.get("url") or ""), browser=str(p.get("browser") or ""))

            if act == "web_hitl_handoff":
                from a3mely_pc.pc_edge_session import launch_pc_hitl_handoff
                from a3mely_pc.pc_web_and_media import validate_http_url

                safe_u = validate_http_url(str(p.get("url") or ""))
                return launch_pc_hitl_handoff(
                    safe_u,
                    task_id=str(p.get("task_id") or ""),
                    reason=str(p.get("reason") or ""),
                    already_open=bool(p.get("already_open", False)),
                    on_popup=self.on_popup,
                    on_done=self.on_hitl_done,
                )

            if act == "web_read":
                return read_webpage_from_pc(
                    str(p.get("url") or ""),
                    max_chars=int(p.get("max_chars") or 7000),
                )

            if act == "alarm_set":
                if not self.alarm_manager:
                    return False, "خدمة المنبه غير مفعلة على الكمبيوتر.", {}
                item = self.alarm_manager.set_alarm(
                    int(p.get("hour", 7)),
                    int(p.get("minute", 0)),
                    label=str(p.get("label") or "منبه اعملي"),
                    repeat_daily=bool(p.get("repeat_daily", False)),
                )
                rep = " (يومياً)" if item["repeat_daily"] else ""
                return True, f"⏰ تم ضبط منبه على الكمبيوتر الساعة {item['time_str']}{rep} — {item['label']}", {"alarm": item}

            if act == "timer_set":
                if not self.alarm_manager:
                    return False, "خدمة المؤقت غير مفعلة على الكمبيوتر.", {}
                secs = int(p.get("seconds") or 0)
                item = self.alarm_manager.set_timer(secs, label=str(p.get("label") or "مؤقت اعملي"))
                mins_str = f"{secs // 60} دقيقة" if secs >= 60 and secs % 60 == 0 else f"{secs} ثانية"
                return True, f"⏱️ تم ضبط مؤقت على الكمبيوتر لمدة {mins_str} — {item['label']}", {"alarm": item}

            if act == "alarm_list":
                items = self.alarm_manager.list_alarms() if self.alarm_manager else []
                return True, f"⏰ عدد المنبهات والمؤقتات النشطة على الكمبيوتر: {len(items)}", {"alarms": items}

            if act == "alarm_cancel":
                if not self.alarm_manager:
                    return False, "خدمة المنبه غير مفعلة على الكمبيوتر.", {}
                removed = self.alarm_manager.cancel_alarm(
                    query_or_id=str(p.get("query") or p.get("id") or ""),
                    cancel_all=bool(p.get("cancel_all", False)),
                )
                if removed:
                    return True, f"🗑️ تم إلغاء {removed} منبه/مؤقت على الكمبيوتر ✅", {"removed": removed}
                return False, "ℹ️ ملقتش منبه أو مؤقت مطابق على الكمبيوتر لإلغائه.", {"removed": 0}

            if act == "media_control":
                raw_lvl = p.get("level")
                lvl = int(raw_lvl) if raw_lvl is not None and str(raw_lvl).strip() != "" else None
                return control_pc_media(
                    str(p.get("media_action") or p.get("command") or p.get("action") or ""),
                    steps=int(p.get("steps") or 5),
                    level=lvl,
                )

            if act == "notes_action":
                return manage_pc_notes(
                    self.cfg.workspace_dir,
                    action=str(p.get("notes_action") or p.get("mode") or "list"),
                    title=str(p.get("title") or ""),
                    content=str(p.get("content") or ""),
                )

            if act == "windows_list":
                wins = list_open_windows(limit=int(p.get("limit") or 25))
                return True, f"🪟 النوافذ المفتوحة حالياً ({len(wins)})", {"windows": wins}

            if act == "brightness_control":
                from a3mely_pc.win_deep_control import control_pc_brightness

                raw_lvl = p.get("level")
                lvl = int(raw_lvl) if raw_lvl is not None and str(raw_lvl).strip() != "" else None
                return control_pc_brightness(
                    action=str(p.get("brightness_action") or p.get("command") or p.get("mode") or "get"),
                    level=lvl,
                    step=int(p.get("step") or 15),
                )

            if act == "window_control":
                from a3mely_pc.win_deep_control import control_pc_window

                return control_pc_window(
                    action=str(p.get("window_action") or p.get("command") or p.get("mode") or ""),
                    query=str(p.get("query") or p.get("app_name") or p.get("window") or ""),
                )

            if act == "system_stats":
                from a3mely_pc.win_deep_control import get_pc_system_stats

                st = get_pc_system_stats()
                summary = (
                    f"💻 CPU: {st['cpu_pct']}% | RAM: {st['ram_used_gb']}/{st['ram_total_gb']} GB ({st['ram_pct']}%) | "
                    f"C: {st['disk_free_gb']} GB متاح | البطارية: {st['battery_pct']}%"
                )
                return True, summary, st

            if act == "capture_window":
                if self.cfg.privacy_mode:
                    return False, "وضع الخصوصية مفعّل حالياً على الكمبيوتر 🔒 — تم منع التقاط الشاشة.", {}
                from a3mely_pc.win_deep_control import capture_active_window_b64

                return capture_active_window_b64(
                    quality=int(p.get("quality") or 75),
                    max_width=int(p.get("max_width") or 1600),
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
