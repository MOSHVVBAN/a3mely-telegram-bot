"""Ultra-lightweight System Tray Icon (`pystray`) and file pickers for A3MELY PC Companion."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable

from PIL import Image, ImageDraw
import pystray

from a3mely_pc.config import AgentConfig, save_config
from a3mely_pc.ui_dialogs import (
    apply_window_icon,
    asset_path,
    show_copilot_popup,
    show_pairing_dialog,
    show_update_dialog,
)


def create_tray_icon_image(connected: bool = True, focus_active: bool = False) -> Image.Image:
    """Load the official A3MELY icon for the tray with a subtle live status dot."""
    png = asset_path("a3mely_icon.png")
    if png.is_file():
        try:
            img = Image.open(png).convert("RGBA").resize((64, 64), Image.Resampling.LANCZOS)
            draw = ImageDraw.Draw(img)
            dot_color = (245, 158, 11, 255) if focus_active else (
                (34, 197, 94, 255) if connected else (148, 163, 184, 255)
            )
            draw.ellipse((42, 42, 62, 62), fill=(15, 23, 42, 255))
            draw.ellipse((45, 45, 59, 59), fill=dot_color)
            return img
        except Exception:
            pass

    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    bg = (245, 158, 11, 255) if focus_active else ((14, 165, 233, 255) if connected else (100, 116, 139, 255))
    draw.rounded_rectangle((4, 4, 60, 60), radius=16, fill=bg)
    draw.polygon([(32, 14), (16, 50), (24, 50), (32, 30), (40, 50), (48, 50)], fill=(255, 255, 255, 255))
    draw.rectangle((24, 37, 40, 43), fill=(255, 255, 255, 255))
    return img


def open_folder_in_explorer(path: str | Path) -> None:
    p = Path(path).expanduser().resolve()
    p.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        os.startfile(str(p))  # type: ignore[attr-defined]
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(p)])
    else:
        subprocess.Popen(["xdg-open", str(p)])


def pick_workspace_folder(cfg: AgentConfig, on_updated: Callable[[], None]) -> None:
    def _run():
        try:
            import tkinter as tk
            from tkinter import filedialog

            root = tk.Tk()
            apply_window_icon(root)
            root.withdraw()
            chosen = filedialog.askdirectory(title="اختر فولدر مساحة العمل الآمن", initialdir=cfg.workspace_dir)
            root.destroy()
            if chosen:
                cfg.workspace_dir = str(Path(chosen).resolve())
                save_config(cfg)
                on_updated()
        except Exception:
            pass

    threading.Thread(target=_run, daemon=True).start()


def pick_file_to_send_to_telegram(on_file_selected: Callable[[Path], None]) -> None:
    def _run():
        try:
            import tkinter as tk
            from tkinter import filedialog

            root = tk.Tk()
            apply_window_icon(root)
            root.withdraw()
            chosen = filedialog.askopenfilename(title="اختر ملف لإرساله فوراً لتليجرام")
            root.destroy()
            if chosen:
                on_file_selected(Path(chosen))
        except Exception:
            pass

    threading.Thread(target=_run, daemon=True).start()


class PcTrayApp:
    def __init__(
        self,
        cfg: AgentConfig,
        *,
        on_pair: Callable[[], None],
        on_open_dashboard: Callable[[], None] | None = None,
        on_toggle_hud: Callable[[], None] | None = None,
        on_copilot_now: Callable[[], None],
        on_pick_workspace: Callable[[], None],
        on_toggle_clipboard: Callable[[], None],
        on_send_file: Callable[[], None],
        on_update: Callable[[], None],
        on_quit: Callable[[], None],
        is_focus_active: Callable[[], bool],
        get_update_label: Callable[[], str] | None = None,
        on_unpair: Callable[[], None] | None = None,
        on_toggle_startup: Callable[[], None] | None = None,
        is_startup_on: Callable[[], bool] | None = None,
        on_toggle_privacy: Callable[[], None] | None = None,
    ) -> None:
        self.cfg = cfg
        self._on_pair = on_pair
        self._on_open_dashboard = on_open_dashboard
        self._on_toggle_hud = on_toggle_hud
        self._on_copilot_now = on_copilot_now
        self._on_pick_workspace = on_pick_workspace
        self._on_toggle_clipboard = on_toggle_clipboard
        self._on_send_file = on_send_file
        self._on_update = on_update
        self._on_quit = on_quit
        self._is_focus_active = is_focus_active
        self._get_update_label = get_update_label
        self._on_unpair = on_unpair
        self._on_toggle_startup = on_toggle_startup
        self._is_startup_on = is_startup_on
        self._on_toggle_privacy = on_toggle_privacy
        self.icon: pystray.Icon | None = None

    def _build_menu(self) -> pystray.Menu:
        paired = self.cfg.is_paired()
        status_txt = "متصل بحساب A3MELY ✓" if paired else "غير مربوط — اضغط للربط"
        clip_txt = "مراقب الحافظة الذكي: مفعّل" if self.cfg.clipboard_watch else "مراقب الحافظة الذكي: متوقف"
        focus_txt = "وضع التركيز: نشط" if self._is_focus_active() else "وضع التركيز: متوقف"
        upd_txt = self._get_update_label() if self._get_update_label else "التحقق من التحديثات"
        items: list = []
        if self._on_open_dashboard:
            items.append(pystray.MenuItem("فتح A3MELY (Ctrl+Shift+A)", lambda _i, _m: self._on_open_dashboard(), default=True))
        if self._on_toggle_hud:
            items.append(pystray.MenuItem("الشريط العائم", lambda _i, _m: self._on_toggle_hud()))
        items.extend([
            pystray.MenuItem(status_txt, lambda _i, _m: self._on_pair(), enabled=not paired),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("تحليل الشاشة الآن", lambda _i, _m: self._on_copilot_now()),
            pystray.MenuItem("إرسال ملف فوري", lambda _i, _m: self._on_send_file()),
            pystray.MenuItem("اختيار فولدر مساحة العمل", lambda _i, _m: self._on_pick_workspace()),
            pystray.MenuItem("فتح فولدر التنزيلات", lambda _i, _m: open_folder_in_explorer(self.cfg.drop_dir)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(clip_txt, lambda _i, _m: self._on_toggle_clipboard()),
            pystray.MenuItem(
                "وضع الخصوصية: مفعّل 🔒" if self.cfg.privacy_mode else "وضع الخصوصية: متوقف",
                lambda _i, _m: self._on_toggle_privacy() if self._on_toggle_privacy else None,
                enabled=self._on_toggle_privacy is not None,
            ),
            pystray.MenuItem(
                "التشغيل مع ويندوز: مفعّل ✓" if (self._is_startup_on and self._is_startup_on()) else "التشغيل مع ويندوز: متوقف",
                lambda _i, _m: self._on_toggle_startup() if self._on_toggle_startup else None,
                enabled=self._on_toggle_startup is not None,
            ),
            pystray.MenuItem(focus_txt, lambda _i, _m: None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(upd_txt, lambda _i, _m: self._on_update()),
        ])
        if paired and self._on_unpair:
            items.append(pystray.MenuItem("إلغاء الربط / تغيير الحساب", lambda _i, _m: self._on_unpair()))
        elif not paired:
            items.append(pystray.MenuItem("ربط حساب A3MELY", lambda _i, _m: self._on_pair()))
        items.append(pystray.MenuItem("خروج", lambda _i, _m: self._quit()))
        return pystray.Menu(*items)

    def refresh(self) -> None:
        if self.icon is None:
            return
        self.icon.icon = create_tray_icon_image(
            connected=self.cfg.is_paired(), focus_active=self._is_focus_active()
        )
        self.icon.menu = self._build_menu()
        try:
            self.icon.update_menu()
        except Exception:
            pass

    def _quit(self) -> None:
        self._on_quit()
        if self.icon is not None:
            try:
                self.icon.visible = False
            except Exception:
                pass
            self.icon.stop()

    def run(self) -> None:
        self.icon = pystray.Icon(
            "A3MELY_PC",
            icon=create_tray_icon_image(connected=self.cfg.is_paired(), focus_active=self._is_focus_active()),
            title="A3MELY | اعملي",
            menu=self._build_menu(),
        )
        self.icon.run()


__all__ = [
    "PcTrayApp",
    "asset_path",
    "create_tray_icon_image",
    "open_folder_in_explorer",
    "pick_file_to_send_to_telegram",
    "pick_workspace_folder",
    "show_copilot_popup",
    "show_pairing_dialog",
    "show_update_dialog",
]
