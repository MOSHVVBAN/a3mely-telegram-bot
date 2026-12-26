"""A3MELY | اعملي Lightweight Windows System Tray Agent Entrypoint."""
from __future__ import annotations

import base64
import logging
import sys
import threading
import time
from pathlib import Path

# Ensure local `a3mely_pc` package resolves cleanly both from source and PyInstaller bundle
_ROOT = Path(__file__).resolve().parent
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from a3mely_pc.clipboard_watcher import SmartClipboardWatcher
from a3mely_pc.command_router import PcCommandRouter
from a3mely_pc.config import get_config_dir, load_config, save_config
from a3mely_pc.pc_alarms import PcAlarmManager
from a3mely_pc.relay_client import FirebasePcRelayClient
from a3mely_pc.screen_capture import (
    SafeAltSpaceHotkeyListener,
    capture_screen_b64,
    get_active_window_title,
)
from a3mely_pc.single_instance import (
    consume_show_ui_signal,
    ensure_single_instance,
    release_single_instance,
)
from a3mely_pc.system_control import FocusModeGuard, save_instant_drop_item
from a3mely_pc.ui_action_hud import configure_floating_hud, notify_command_hud, toggle_floating_hud
from a3mely_pc.ui_dashboard import PcDashboardWindow
from a3mely_pc.ui_webapp_window import A3melyDesktopAppWindow
from a3mely_pc.ui_tray import (
    PcTrayApp,
    open_folder_in_explorer,
    pick_file_to_send_to_telegram,
    pick_workspace_folder,
    show_copilot_popup,
    show_pairing_dialog,
    show_update_dialog,
)
from a3mely_pc.updater import check_for_update, download_and_apply_update


def _configure_logging() -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    try:
        log_file = get_config_dir() / "agent.log"
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))
    except Exception:
        pass
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=handlers,
    )


_configure_logging()


class A3melyPcAgent:
    def __init__(self) -> None:
        self.cfg = load_config()
        self.relay = FirebasePcRelayClient(self.cfg)
        self._stop = threading.Event()
        self._available_update: dict | None = None

        self.focus_guard = FocusModeGuard(
            on_distraction=lambda site: show_copilot_popup(
                "A3MELY وضع التركيز 🎯",
                f"أنت حالياً في وضع المذاكرة والتركيز! تم تصغير نافذة ({site}) للحفاظ على تركيزك.",
            )
        )
        self.clipboard_watcher = SmartClipboardWatcher(
            is_enabled=lambda: bool(self.cfg.clipboard_watch and self.cfg.is_paired()),
            on_interesting_clip=self._on_clipboard_clip,
        )
        self.alarm_manager = PcAlarmManager(
            on_alarm_fired=self._on_pc_alarm_fired,
            on_popup=show_copilot_popup,
        )
        self.tray: PcTrayApp | None = None
        self.dashboard: PcDashboardWindow | None = None
        self.desktop_app: A3melyDesktopAppWindow | None = None
        self.router = PcCommandRouter(
            self.cfg,
            self.focus_guard,
            self.clipboard_watcher,
            on_popup=show_copilot_popup,
            on_state_changed=self._refresh_ui,
            on_self_update=self._handle_remote_self_update,
            alarm_manager=self.alarm_manager,
            on_hitl_done=self._on_pc_hitl_done,
        )
        self.hotkey = SafeAltSpaceHotkeyListener(on_trigger=self.trigger_screen_copilot)

    def _on_pc_hitl_done(self, task_id: str, url: str) -> None:
        if self.cfg.is_paired():
            self.relay.push_inbox(
                "pc_hitl_done",
                {"task_id": task_id, "url": url, "device_name": self.cfg.device_name},
            )

    def _on_pc_alarm_fired(self, item: dict) -> None:
        if self.cfg.is_paired():
            self.relay.push_inbox(
                "pc_alarm_fired",
                {
                    "kind": str(item.get("kind") or "alarm"),
                    "label": str(item.get("label") or "منبه اعملي"),
                    "time_str": str(item.get("time_str") or ""),
                    "device_name": self.cfg.device_name,
                },
            )

    def _refresh_ui(self) -> None:
        if self.tray:
            self.tray.refresh()
        if self.dashboard:
            self.dashboard.refresh()

    def _open_dashboard(self) -> None:
        if self.desktop_app:
            self.desktop_app.show()
            return
        if self.dashboard:
            self.dashboard.show()

    def _update_menu_label(self) -> str:
        if self._available_update and self._available_update.get("available"):
            ver = self._available_update.get("latest_name", "")
            return f"تحديث متاح (v{ver}) — اضغط للتحديث"
        return "التحقق من التحديثات"

    def _open_update_dialog(self) -> None:
        show_update_dialog(on_shutdown=self._shutdown_and_exit)

    def _open_pairing_dialog(self) -> None:
        show_pairing_dialog(self._handle_pair_submit, on_check_update=self._open_update_dialog)

    def _shutdown_and_exit(self) -> None:
        self.shutdown()
        if self.desktop_app:
            self.desktop_app.destroy()
        if self.tray and self.tray.icon is not None:
            try:
                self.tray.icon.stop()
            except Exception:
                pass

    def _handle_remote_self_update(self) -> tuple[bool, str]:
        info = check_for_update()
        if info.get("error"):
            return False, str(info["error"])
        if not info.get("available"):
            return True, f"تطبيق الكمبيوتر محدّث بالفعل على آخر نسخة (v{info['current_name']}) ✅"
        threading.Thread(
            target=lambda: download_and_apply_update(info, on_shutdown=self._shutdown_and_exit),
            daemon=True,
        ).start()
        return True, f"⬆️ جاري تحميل وتثبيت النسخة الجديدة (v{info['latest_name']}) وإعادة تشغيل التطبيق تلقائياً..."

    def _background_update_loop(self) -> None:
        if self._stop.wait(8.0):
            return
        while not self._stop.is_set():
            try:
                info = check_for_update()
                if info.get("available"):
                    first_seen = not self._available_update or (
                        self._available_update.get("latest_version") != info.get("latest_version")
                    )
                    self._available_update = info
                    self._refresh_ui()
                    if first_seen:
                        ver_lbl = f"v{info['latest_name']}"
                        if self.dashboard:
                            self.dashboard.record_activity(f"تحديث جديد متاح ({ver_lbl}) — اضغط للتحديث")
                        if self.tray and self.tray.icon is not None:
                            try:
                                self.tray.icon.notify(
                                    f"تتوفر نسخة جديدة ({ver_lbl}) — اضغط للتحديث السريع.",
                                    "تحديث جديد لبرنامج A3MELY",
                                )
                            except Exception:
                                pass
                        show_copilot_popup(
                            "تحديث جديد لبرنامج A3MELY",
                            f"تتوفر نسخة جديدة ({ver_lbl}) — اضغط «تحديث الآن» للتثبيت السريع في ثواني.",
                            action_label="تحديث الآن",
                            on_action=self._open_update_dialog,
                        )
            except Exception:
                pass
            if self._stop.wait(30 * 60):
                break

    def _on_clipboard_clip(self, text: str, clip_kind: str) -> None:
        win = get_active_window_title()
        self.relay.push_inbox(
            "clipboard_clip",
            {"text": text[:6000], "clip_kind": clip_kind, "window_title": win},
        )

    def trigger_screen_copilot(self) -> None:
        if not self.cfg.is_paired():
            self._open_pairing_dialog()
            return
        try:
            img_b64, win = capture_screen_b64(quality=72, max_width=1600)
            ok = self.relay.push_inbox(
                "screen_copilot",
                {
                    "image_b64": img_b64,
                    "window_title": win,
                    "auto_copy": bool(self.cfg.auto_copy_copilot),
                },
            )
            if ok:
                show_copilot_popup(
                    "A3MELY Co-Pilot 👁️",
                    f"تم التقاط الشاشة ({win or 'Desktop'}) — جاري التحليل وهيرد عليك فوراً وينسخ الحل تلقائياً...",
                )
        except Exception as exc:
            logging.debug("Screen Co-Pilot capture error: %s", exc)

    def _handle_pair_submit(self, raw_code: str) -> tuple[bool, str]:
        ok, msg = self.relay.pair_with_code(raw_code)
        if ok:
            self._refresh_ui()
        return ok, msg

    def _toggle_clipboard(self) -> None:
        self.cfg.clipboard_watch = not bool(self.cfg.clipboard_watch)
        save_config(self.cfg)
        self.relay.send_heartbeat(active_window=get_active_window_title(), focus_until=self.focus_guard.until_ts)
        self._refresh_ui()

    def _send_file_to_telegram(self, path: Path) -> None:
        if not self.cfg.is_paired():
            self._open_pairing_dialog()
            return
        if not path.is_file() or path.stat().st_size > 3_800_000:
            show_copilot_popup("A3MELY Instant Drop", "حجم الملف أكبر من 3.8 ميجا للنقل المباشر الفوري.")
            return
        b64 = base64.b64encode(path.read_bytes()).decode("ascii")
        ok = self.relay.push_inbox(
            "instant_drop_file",
            {"filename": path.name, "file_b64": b64, "caption": f"📤 ملف فوري من الكمبيوتر: {path.name}"},
        )
        if ok:
            show_copilot_popup("A3MELY Instant Drop ✅", f"تم إرسال «{path.name}» لتليجرام فوراً!")

    def _execute_command_async(self, cmd_id: str, cmd: dict) -> None:
        action = str(cmd.get("action") or "")
        params = cmd.get("params") if isinstance(cmd.get("params"), dict) else {}
        ok, msg, data = self.router.execute(action, params)
        self.relay.send_result(cmd_id, ok, msg, data)
        if ok:
            notify_command_hud(action, params, data)
        if self.dashboard:
            self.dashboard.record_activity(f"{'✓' if ok else '!'} {action}: {(msg or '')[:60]}")

    def _poll_loop(self) -> None:
        last_hb = 0.0
        last_cmd_ts = 0.0
        while not self._stop.is_set():
            if self.cfg.is_paired():
                now = time.monotonic()
                if now - last_hb >= 18.0:
                    last_hb = now
                    self.relay.send_heartbeat(
                        active_window=get_active_window_title(),
                        focus_until=self.focus_guard.until_ts,
                    )
                cmds = self.relay.poll_commands()
                if cmds:
                    last_cmd_ts = now
                    for cmd_id, cmd in cmds:
                        threading.Thread(
                            target=self._execute_command_async,
                            args=(cmd_id, cmd),
                            daemon=True,
                        ).start()

                for drop in self.relay.poll_drops():
                    try:
                        saved = save_instant_drop_item(drop, self.cfg.drop_dir)
                        if saved:
                            show_copilot_popup(
                                "A3MELY Instant Drop",
                                f"وصل ملف جديد واتحفظ في:\n{saved}",
                            )
                    except Exception:
                        logging.debug("Failed saving drop", exc_info=True)
                # Adaptive sub-second polling: 0.45s while active, 1.5s when idle
                time.sleep(0.45 if (now - last_cmd_ts) < 45.0 else 1.5)
            else:
                time.sleep(2.5)

    def _signal_watcher_loop(self) -> None:
        while not self._stop.is_set():
            if consume_show_ui_signal():
                self._open_dashboard()
            time.sleep(0.5)

    def shutdown(self) -> None:
        self._stop.set()
        if self.dashboard:
            self.dashboard.close()
        self.hotkey.stop()
        self.clipboard_watcher.stop()
        self.alarm_manager.stop()
        self.focus_guard.stop()
        release_single_instance()

    def run(self) -> None:
        ensure_single_instance()

        self.hotkey.start()
        self.clipboard_watcher.start()
        self.alarm_manager.start()
        threading.Thread(target=self._poll_loop, name="A3MELY-RelayPoller", daemon=True).start()
        threading.Thread(target=self._background_update_loop, name="A3MELY-Updater", daemon=True).start()
        threading.Thread(target=self._signal_watcher_loop, name="A3MELY-WakeWatcher", daemon=True).start()
        threading.Thread(
            target=lambda: __import__("a3mely_pc.app_discovery", fromlist=["discover_installed_apps"]).discover_installed_apps(),
            name="A3MELY-AppWarmup",
            daemon=True,
        ).start()

        on_pick_ws = lambda: pick_workspace_folder(
            self.cfg,
            lambda: self.relay.send_heartbeat(
                active_window=get_active_window_title(), focus_until=self.focus_guard.until_ts
            ),
        )
        on_send = lambda: pick_file_to_send_to_telegram(self._send_file_to_telegram)
        configure_floating_hud(
            on_submit=lambda txt: self.relay.push_inbox("pc_quick_cmd", {"text": txt}) if self.cfg.is_paired() else None
        )

        self.tray = PcTrayApp(
            self.cfg,
            on_pair=self._open_pairing_dialog,
            on_open_dashboard=self._open_dashboard,
            on_toggle_hud=toggle_floating_hud,
            on_copilot_now=self.trigger_screen_copilot,
            on_pick_workspace=on_pick_ws,
            on_toggle_clipboard=self._toggle_clipboard,
            on_send_file=on_send,
            on_update=self._open_update_dialog,
            on_quit=self._shutdown_and_exit,
            is_focus_active=lambda: self.focus_guard.is_active,
            get_update_label=self._update_menu_label,
        )

        self.desktop_app = A3melyDesktopAppWindow(
            self.cfg,
            on_pair_submit=self._handle_pair_submit,
            on_toggle_pill=toggle_floating_hud,
            on_check_update=self._open_update_dialog,
            start_minimized=("--minimized" in sys.argv),
        )

        try:
            threading.Thread(target=self.tray.run, name="A3MELY-Tray", daemon=True).start()
            ok_webview = self.desktop_app.run_blocking()
            if not ok_webview:
                self.desktop_app = None
                self.dashboard = PcDashboardWindow(
                    self.cfg,
                    on_pair=self._open_pairing_dialog,
                    on_pair_submit=self._handle_pair_submit,
                    on_toggle_hud=toggle_floating_hud,
                    on_open_drops=lambda: open_folder_in_explorer(self.cfg.drop_dir),
                    on_pick_workspace=on_pick_ws,
                    on_update=self._open_update_dialog,
                    on_quit=self._shutdown_and_exit,
                    get_update_label=self._update_menu_label,
                )
                if "--minimized" not in sys.argv:
                    self.dashboard.show()
                while not self._stop.is_set():
                    time.sleep(0.5)
        finally:
            self.shutdown()


if __name__ == "__main__":
    A3melyPcAgent().run()
