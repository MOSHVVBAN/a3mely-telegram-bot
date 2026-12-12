"""Ultra-lightweight System Tray Icon (`pystray`) and minimal native `tkinter` pop-ups for A3MELY PC."""
from __future__ import annotations

import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Callable

from PIL import Image, ImageDraw
import pystray

from a3mely_pc.clipboard_watcher import set_clipboard_text
from a3mely_pc.config import AgentConfig, save_config


def create_tray_icon_image(connected: bool = True, focus_active: bool = False) -> Image.Image:
    """Programmatically draw a crisp 64x64 A3MELY tray badge (zero external asset bloat)."""
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    bg = (14, 165, 233, 255) if connected else (100, 116, 139, 255)
    if focus_active:
        bg = (245, 158, 11, 255)
    draw.rounded_rectangle((4, 4, 60, 60), radius=16, fill=bg)
    # Stylized 'A' emblem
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


def show_copilot_popup(title: str, summary: str, copy_text: str = "") -> None:
    """Display a small unobtrusive bottom-right Co-Pilot pop-up with 1-click Copy & auto-dismiss."""
    def _run():
        try:
            import tkinter as tk

            root = tk.Tk()
            root.title(title)
            root.attributes("-topmost", True)
            root.configure(bg="#0f172a")
            root.resizable(False, False)

            width, height = 390, 210
            sw = root.winfo_screenwidth()
            sh = root.winfo_screenheight()
            root.geometry(f"{width}x{height}+{sw - width - 20}+{sh - height - 60}")

            tk.Label(
                root,
                text=title[:48],
                fg="#38bdf8",
                bg="#0f172a",
                font=("Segoe UI", 10, "bold"),
                anchor="w",
            ).pack(fill="x", padx=12, pady=(10, 4))

            body = tk.Text(
                root,
                height=6,
                wrap="word",
                bg="#1e293b",
                fg="#f8fafc",
                relief="flat",
                font=("Segoe UI", 9),
                padx=8,
                pady=6,
            )
            body.insert("1.0", (summary or copy_text or "")[:650])
            body.configure(state="disabled")
            body.pack(fill="both", expand=True, padx=12, pady=4)

            btn_bar = tk.Frame(root, bg="#0f172a")
            btn_bar.pack(fill="x", padx=12, pady=(4, 10))
            if copy_text:
                def _do_copy():
                    set_clipboard_text(copy_text)
                    copy_btn.configure(text="تم النسخ ✓")

                copy_btn = tk.Button(
                    btn_bar,
                    text="نسخ الحل / الرد",
                    command=_do_copy,
                    bg="#0284c7",
                    fg="white",
                    relief="flat",
                    padx=10,
                )
                copy_btn.pack(side="left")

            tk.Button(
                btn_bar,
                text="إغلاق",
                command=root.destroy,
                bg="#334155",
                fg="white",
                relief="flat",
                padx=10,
            ).pack(side="right")

            root.after(16000, root.destroy)
            root.mainloop()
        except Exception:
            pass

    threading.Thread(target=_run, daemon=True).start()


def show_pairing_dialog(on_submit: Callable[[str], tuple[bool, str]]) -> None:
    """Lightweight native pairing dialog accepting either 6-digit code or QR URI."""
    def _run():
        try:
            import tkinter as tk
            from tkinter import messagebox

            root = tk.Tk()
            root.title("ربط A3MELY PC Agent بتليجرام")
            root.configure(bg="#0f172a")
            root.geometry("400x200")
            root.resizable(False, False)

            tk.Label(
                root,
                text="ابعت /pc في بوت @A3mely_bot واكتب كود الربط (6 أرقام)\nأو الصق رابط الـ QR هنا:",
                fg="#f8fafc",
                bg="#0f172a",
                font=("Segoe UI", 10),
                justify="center",
            ).pack(pady=(18, 10), padx=14)

            entry = tk.Entry(root, font=("Consolas", 13), justify="center", width=28)
            entry.pack(pady=6)
            entry.focus_set()

            def _submit(_ev=None):
                ok, msg = on_submit(entry.get())
                if ok:
                    messagebox.showinfo("A3MELY PC", msg, parent=root)
                    root.destroy()
                else:
                    messagebox.showwarning("A3MELY PC", msg, parent=root)

            entry.bind("<Return>", _submit)
            tk.Button(
                root,
                text="ربط الآن",
                command=_submit,
                bg="#0284c7",
                fg="white",
                font=("Segoe UI", 10, "bold"),
                relief="flat",
                padx=18,
                pady=6,
            ).pack(pady=12)
            root.mainloop()
        except Exception:
            pass

    threading.Thread(target=_run, daemon=True).start()


def pick_workspace_folder(cfg: AgentConfig, on_updated: Callable[[], None]) -> None:
    def _run():
        try:
            import tkinter as tk
            from tkinter import filedialog

            root = tk.Tk()
            root.withdraw()
            chosen = filedialog.askdirectory(
                title="اختر فولدر واحد آمن لملفاتك (A3MELY Workspace)",
                initialdir=cfg.workspace_dir,
            )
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
            root.withdraw()
            chosen = filedialog.askopenfilename(title="اختر ملف لإرساله فوراً لتليجرام / موبايلك")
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
        on_copilot_now: Callable[[], None],
        on_pick_workspace: Callable[[], None],
        on_toggle_clipboard: Callable[[], None],
        on_send_file: Callable[[], None],
        on_quit: Callable[[], None],
        is_focus_active: Callable[[], bool],
    ) -> None:
        self.cfg = cfg
        self._on_pair = on_pair
        self._on_copilot_now = on_copilot_now
        self._on_pick_workspace = on_pick_workspace
        self._on_toggle_clipboard = on_toggle_clipboard
        self._on_send_file = on_send_file
        self._on_quit = on_quit
        self._is_focus_active = is_focus_active
        self.icon: pystray.Icon | None = None

    def _build_menu(self) -> pystray.Menu:
        status_txt = "متصل بتليجرام (مربوط)" if self.cfg.is_paired() else "غير مربوط — اضغط للربط"
        clip_txt = "مراقب الحافظة الذكي: مفعّل" if self.cfg.clipboard_watch else "مراقب الحافظة الذكي: متوقف"
        focus_txt = "وضع التركيز: نشط" if self._is_focus_active() else "وضع التركيز: متوقف"
        return pystray.Menu(
            pystray.MenuItem(status_txt, lambda _i, _m: self._on_pair()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("تحليل الشاشة الآن (Alt+Space)", lambda _i, _m: self._on_copilot_now()),
            pystray.MenuItem("إرسال ملف للموبايل / تليجرام", lambda _i, _m: self._on_send_file()),
            pystray.MenuItem("فتح فولدر التنزيلات (Downloads/A3mely)", lambda _i, _m: open_folder_in_explorer(self.cfg.drop_dir)),
            pystray.MenuItem("تغيير فولدر مساحة العمل الآمن", lambda _i, _m: self._on_pick_workspace()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(clip_txt, lambda _i, _m: self._on_toggle_clipboard()),
            pystray.MenuItem(focus_txt, lambda _i, _m: None, enabled=False),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("ربط بحساب تليجرام (كود / QR)", lambda _i, _m: self._on_pair()),
            pystray.MenuItem("خروج", lambda _i, _m: self._quit()),
        )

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
            self.icon.stop()

    def run(self) -> None:
        self.icon = pystray.Icon(
            "A3MELY_PC",
            icon=create_tray_icon_image(connected=self.cfg.is_paired(), focus_active=self._is_focus_active()),
            title="A3MELY | اعملي PC Companion",
            menu=self._build_menu(),
        )
        self.icon.run()
