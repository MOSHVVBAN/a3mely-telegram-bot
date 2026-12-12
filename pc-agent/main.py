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
from a3mely_pc.config import load_config, save_config
from a3mely_pc.relay_client import FirebasePcRelayClient
from a3mely_pc.screen_capture import (
    SafeAltSpaceHotkeyListener,
    capture_screen_b64,
    get_active_window_title,
)
from a3mely_pc.system_control import FocusModeGuard, save_instant_drop_item
from a3mely_pc.ui_tray import (
    PcTrayApp,
    pick_file_to_send_to_telegram,
    pick_workspace_folder,
    show_copilot_popup,
    show_pairing_dialog,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")


class A3melyPcAgent:
    def __init__(self) -> None:
        self.cfg = load_config()
        self.relay = FirebasePcRelayClient(self.cfg)
        self._stop = threading.Event()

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
        self.tray: PcTrayApp | None = None
        self.router = PcCommandRouter(
            self.cfg,
            self.focus_guard,
            self.clipboard_watcher,
            on_popup=show_copilot_popup,
            on_state_changed=self._refresh_ui,
        )
        self.hotkey = SafeAltSpaceHotkeyListener(on_trigger=self.trigger_screen_copilot)

    def _refresh_ui(self) -> None:
        if self.tray:
            self.tray.refresh()

    def _on_clipboard_clip(self, text: str, clip_kind: str) -> None:
        win = get_active_window_title()
        self.relay.push_inbox(
            "clipboard_clip",
            {"text": text[:6000], "clip_kind": clip_kind, "window_title": win},
        )

    def trigger_screen_copilot(self) -> None:
        if not self.cfg.is_paired():
            show_pairing_dialog(self._handle_pair_submit)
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
            show_pairing_dialog(self._handle_pair_submit)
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

    def _poll_loop(self) -> None:
        last_hb = 0.0
        while not self._stop.is_set():
            if self.cfg.is_paired():
                now = time.monotonic()
                if now - last_hb >= 18.0:
                    last_hb = now
                    self.relay.send_heartbeat(
                        active_window=get_active_window_title(),
                        focus_until=self.focus_guard.until_ts,
                    )
                for cmd_id, cmd in self.relay.poll_commands():
                    action = str(cmd.get("action") or "")
                    params = cmd.get("params") if isinstance(cmd.get("params"), dict) else {}
                    ok, msg, data = self.router.execute(action, params)
                    self.relay.send_result(cmd_id, ok, msg, data)

                for drop in self.relay.poll_drops():
                    try:
                        saved = save_instant_drop_item(drop, self.cfg.drop_dir)
                        if saved:
                            show_copilot_popup(
                                "A3MELY Instant Drop 📥",
                                f"وصل ملف جديد من تليجرام واتحفظ في:\n{saved}",
                            )
                    except Exception:
                        logging.debug("Failed saving drop", exc_info=True)
                time.sleep(1.2)
            else:
                time.sleep(2.5)

    def shutdown(self) -> None:
        self._stop.set()
        self.hotkey.stop()
        self.clipboard_watcher.stop()
        self.focus_guard.stop()

    def run(self) -> None:
        self.hotkey.start()
        self.clipboard_watcher.start()
        threading.Thread(target=self._poll_loop, name="A3MELY-RelayPoller", daemon=True).start()

        if not self.cfg.is_paired():
            show_pairing_dialog(self._handle_pair_submit)

        self.tray = PcTrayApp(
            self.cfg,
            on_pair=lambda: show_pairing_dialog(self._handle_pair_submit),
            on_copilot_now=self.trigger_screen_copilot,
            on_pick_workspace=lambda: pick_workspace_folder(
                self.cfg,
                lambda: self.relay.send_heartbeat(
                    active_window=get_active_window_title(), focus_until=self.focus_guard.until_ts
                ),
            ),
            on_toggle_clipboard=self._toggle_clipboard,
            on_send_file=lambda: pick_file_to_send_to_telegram(self._send_file_to_telegram),
            on_quit=self.shutdown,
            is_focus_active=lambda: self.focus_guard.is_active,
        )
        self.tray.run()


if __name__ == "__main__":
    A3melyPcAgent().run()
