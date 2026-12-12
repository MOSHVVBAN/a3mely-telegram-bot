"""Branded native `tkinter` dialogs and asset helpers for A3MELY PC Companion."""
from __future__ import annotations

import sys
import threading
from pathlib import Path
from typing import Any, Callable

from PIL import Image

from a3mely_pc.clipboard_watcher import set_clipboard_text
from a3mely_pc.config import AgentConfig, save_config

_PAIRING_LOCK = threading.Lock()
_PAIRING_OPEN = False


def asset_path(filename: str) -> Path:
    """Resolve bundled brand assets cleanly in both PyInstaller `--onefile` and dev mode."""
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidate = Path(meipass) / "assets" / filename
        if candidate.is_file():
            return candidate
    return Path(__file__).resolve().parent.parent / "assets" / filename


def apply_window_icon(root: Any) -> None:
    """Replace the default Tk feather icon with the official A3MELY logo icon."""
    ico = asset_path("a3mely_icon.ico")
    png = asset_path("a3mely_icon.png")
    if sys.platform == "win32" and ico.is_file():
        try:
            root.iconbitmap(default=str(ico))
        except Exception:
            try:
                root.iconbitmap(str(ico))
            except Exception:
                pass
    if png.is_file():
        try:
            from PIL import ImageTk

            im = Image.open(png).convert("RGBA").resize((64, 64), Image.Resampling.LANCZOS)
            photo = ImageTk.PhotoImage(im, master=root)
            root.iconphoto(True, photo)
            root._a3mely_icon_ref = photo
        except Exception:
            try:
                import tkinter as tk

                photo = tk.PhotoImage(file=str(png), master=root)
                root.iconphoto(True, photo)
                root._a3mely_icon_ref = photo
            except Exception:
                pass


def show_copilot_popup(title: str, summary: str, copy_text: str = "") -> None:
    """Display a small unobtrusive bottom-right Co-Pilot pop-up with 1-click Copy & auto-dismiss."""
    def _run():
        try:
            import tkinter as tk

            root = tk.Tk()
            root.title("A3MELY | اعملي")
            apply_window_icon(root)
            root.attributes("-topmost", True)
            root.configure(bg="#0f172a")
            root.resizable(False, False)

            width, height = 400, 220
            sw = root.winfo_screenwidth()
            sh = root.winfo_screenheight()
            root.geometry(f"{width}x{height}+{sw - width - 20}+{sh - height - 60}")

            tk.Label(
                root,
                text=(title or "اعملي")[:48],
                fg="#38bdf8",
                bg="#0f172a",
                font=("Segoe UI", 10, "bold"),
                anchor="e",
                justify="right",
            ).pack(fill="x", padx=14, pady=(12, 4))

            body = tk.Text(
                root,
                height=6,
                wrap="word",
                bg="#1e293b",
                fg="#f8fafc",
                relief="flat",
                font=("Segoe UI", 9),
                padx=10,
                pady=8,
            )
            body.insert("1.0", (summary or copy_text or "")[:650])
            body.configure(state="disabled")
            body.pack(fill="both", expand=True, padx=14, pady=4)

            btn_bar = tk.Frame(root, bg="#0f172a")
            btn_bar.pack(fill="x", padx=14, pady=(6, 12))
            if copy_text:
                def _do_copy():
                    set_clipboard_text(copy_text)
                    copy_btn.configure(text="تم النسخ ✓")

                copy_btn = tk.Button(
                    btn_bar,
                    text="نسخ الحل",
                    command=_do_copy,
                    bg="#0284c7",
                    fg="white",
                    activebackground="#0369a1",
                    activeforeground="white",
                    relief="flat",
                    cursor="hand2",
                    padx=12,
                    pady=4,
                )
                copy_btn.pack(side="left")

            tk.Button(
                btn_bar,
                text="إغلاق",
                command=root.destroy,
                bg="#334155",
                fg="white",
                activebackground="#475569",
                activeforeground="white",
                relief="flat",
                cursor="hand2",
                padx=12,
                pady=4,
            ).pack(side="right")

            root.after(16000, root.destroy)
            root.mainloop()
        except Exception:
            pass

    threading.Thread(target=_run, daemon=True).start()


def show_pairing_dialog(on_submit: Callable[[str], tuple[bool, str]]) -> None:
    """Branded, clean Arabic pairing dialog with live inline status feedback and zero Tk feather icon."""
    global _PAIRING_OPEN
    with _PAIRING_LOCK:
        if _PAIRING_OPEN:
            return
        _PAIRING_OPEN = True

    def _run():
        global _PAIRING_OPEN
        try:
            import tkinter as tk

            root = tk.Tk()
            root.title("A3MELY | اعملي")
            apply_window_icon(root)
            root.configure(bg="#0f172a")
            root.resizable(False, False)

            width, height = 430, 340
            sw = root.winfo_screenwidth()
            sh = root.winfo_screenheight()
            root.geometry(f"{width}x{height}+{max(20, (sw - width) // 2)}+{max(20, (sh - height) // 2)}")

            logo_file = asset_path("a3mely_logo.png")
            logo_loaded = False
            if logo_file.is_file():
                try:
                    from PIL import ImageTk

                    raw_logo = Image.open(logo_file).convert("RGBA")
                    target_w = 215
                    target_h = max(36, int(raw_logo.height * (target_w / max(1, raw_logo.width))))
                    if target_h > 78:
                        target_h = 78
                        target_w = max(80, int(raw_logo.width * (target_h / max(1, raw_logo.height))))
                    resized = raw_logo.resize((target_w, target_h), Image.Resampling.LANCZOS)
                    logo_photo = ImageTk.PhotoImage(resized, master=root)
                    root._a3mely_logo_ref = logo_photo
                    tk.Label(root, image=logo_photo, bg="#0f172a", bd=0).pack(pady=(18, 6))
                    logo_loaded = True
                except Exception:
                    pass
            if not logo_loaded:
                tk.Label(
                    root, text="A3MELY", fg="#38bdf8", bg="#0f172a", font=("Segoe UI", 18, "bold")
                ).pack(pady=(20, 4))

            tk.Label(
                root,
                text="ربط الكمبيوتر بحسابك",
                fg="#f8fafc",
                bg="#0f172a",
                font=("Segoe UI", 13, "bold"),
                justify="center",
            ).pack(pady=(2, 4))

            tk.Label(
                root,
                text="افتح بوت اعملي على تليجرام واضغط على قسم الكمبيوتر\nاكتب كود الربط المكوّن من 6 أرقام:",
                fg="#cbd5e1",
                bg="#0f172a",
                font=("Segoe UI", 10),
                justify="center",
            ).pack(pady=(0, 14), padx=20)

            input_wrap = tk.Frame(root, bg="#334155", padx=1, pady=1)
            input_wrap.pack(pady=(0, 14))
            entry = tk.Entry(
                input_wrap,
                font=("Consolas", 18, "bold"),
                justify="center",
                width=12,
                bg="#1e293b",
                fg="#f8fafc",
                insertbackground="#38bdf8",
                relief="flat",
                bd=6,
            )
            entry.pack()
            entry.focus_set()

            status_var = tk.StringVar(value="")
            status_lbl = tk.Label(
                root,
                textvariable=status_var,
                fg="#94a3b8",
                bg="#0f172a",
                font=("Segoe UI", 9, "bold"),
                wraplength=380,
                justify="center",
            )
            busy = {"active": False}

            def _finish(ok: bool, msg: str) -> None:
                busy["active"] = False
                if not root.winfo_exists():
                    return
                if ok:
                    status_lbl.configure(fg="#4ade80")
                    status_var.set(f"✅ {msg}")
                    submit_btn.configure(text="تم الربط ✓", bg="#16a34a", state="disabled")
                    root.after(1800, root.destroy)
                else:
                    status_lbl.configure(fg="#f87171")
                    status_var.set(f"❌ {msg}")
                    submit_btn.configure(text="ربط الآن", bg="#0284c7", state="normal")
                    entry.focus_set()

            def _submit(_ev=None) -> None:
                if busy["active"]:
                    return
                raw_val = entry.get().strip()
                if not raw_val:
                    status_lbl.configure(fg="#fbbf24")
                    status_var.set("اكتب كود الربط المكوّن من 6 أرقام الأول.")
                    entry.focus_set()
                    return
                busy["active"] = True
                submit_btn.configure(text="جاري الربط...", state="disabled")
                status_lbl.configure(fg="#38bdf8")
                status_var.set("⏳ جاري التحقق من الكود والربط...")

                def _worker() -> None:
                    try:
                        ok, msg = on_submit(raw_val)
                    except Exception as exc:
                        ok, msg = False, f"حدث خطأ غير متوقع أثناء الربط: {exc}"
                    try:
                        root.after(0, _finish, ok, msg)
                    except Exception:
                        pass

                threading.Thread(target=_worker, daemon=True).start()

            entry.bind("<Return>", _submit)
            submit_btn = tk.Button(
                root,
                text="ربط الآن",
                command=_submit,
                bg="#0284c7",
                fg="white",
                activebackground="#0369a1",
                activeforeground="white",
                disabledforeground="#e2e8f0",
                font=("Segoe UI", 11, "bold"),
                relief="flat",
                cursor="hand2",
                padx=28,
                pady=7,
            )
            submit_btn.pack(pady=(0, 10))
            status_lbl.pack(padx=20, pady=(0, 10))

            root.lift()
            root.attributes("-topmost", True)
            root.after(350, lambda: root.attributes("-topmost", False) if root.winfo_exists() else None)
            root.mainloop()
        except Exception:
            pass
        finally:
            with _PAIRING_LOCK:
                _PAIRING_OPEN = False

    threading.Thread(target=_run, daemon=True).start()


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
