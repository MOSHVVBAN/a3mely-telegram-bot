"""Single-thread Toplevel Pairing & Updater modals for A3MELY PC Dashboard.

Running dialogs as `tk.Toplevel(parent)` inside the dashboard's single Tk thread
eliminates Windows multi-interpreter Tcl/Tk freezes & hanging update checks.
"""
from __future__ import annotations

import threading
import time
from typing import Any, Callable

from a3mely_pc import PC_AGENT_VERSION_NAME
from a3mely_pc.config import AgentConfig, save_config
from a3mely_pc.updater import check_for_update, download_and_apply_update

_BG = "#FFFFFF"
_SURFACE = "#F9F9FB"
_BORDER = "#E5E7EB"
_BORDER_STRONG = "#D1D5DB"
_PRIMARY = "#18181B"
_PRIMARY_HOVER = "#27272A"
_TEXT = "#111827"
_MUTED = "#6B7280"
_OK = "#059669"
_ERR = "#DC2626"


def _center_modal(win, parent, min_w: int = 400) -> None:
    win.update_idletasks()
    w = max(min_w, win.winfo_reqwidth())
    h = win.winfo_reqheight() + 8
    try:
        px = parent.winfo_rootx() + (parent.winfo_width() - w) // 2
        py = parent.winfo_rooty() + (parent.winfo_height() - h) // 2
    except Exception:
        px, py = 120, 120
    win.geometry(f"{w}x{h}+{max(24, px)}+{max(24, py)}")


def open_pairing_modal(
    parent,
    cfg: AgentConfig,
    *,
    on_submit: Callable[[str], tuple[bool, str]],
    on_changed: Callable[[], None],
) -> None:
    """Open a clean Toplevel modal to pair a new 6-digit code OR unpair the old account."""
    import tkinter as tk

    win = tk.Toplevel(parent)
    win.title("A3MELY")
    win.configure(bg=_BG)
    win.resizable(False, False)
    win.transient(parent)
    win.grab_set()

    body = tk.Frame(win, bg=_BG, padx=22, pady=18)
    body.pack(fill="both", expand=True)

    tk.Label(body, text="ربط الحساب بالكود", bg=_BG, fg=_TEXT, font=("Segoe UI", 11, "bold"), anchor="e").pack(fill="x")
    tk.Label(
        body,
        text="ادخل كود الربط المكون من 6 أرقام من الموقع أو تليجرام",
        bg=_BG,
        fg=_MUTED,
        font=("Segoe UI", 9),
        anchor="e",
    ).pack(fill="x", pady=(4, 12))

    code_var = tk.StringVar()
    entry = tk.Entry(
        body,
        textvariable=code_var,
        font=("Consolas", 16, "bold"),
        justify="center",
        bg=_SURFACE,
        fg=_TEXT,
        relief="flat",
        highlightthickness=1,
        highlightbackground=_BORDER_STRONG,
        highlightcolor=_PRIMARY,
    )
    entry.pack(fill="x", ipady=8, pady=(0, 10))
    entry.focus_set()

    status_var = tk.StringVar(value="")
    status_lbl = tk.Label(body, textvariable=status_var, bg=_BG, fg=_MUTED, font=("Segoe UI", 9), wraplength=340, justify="center")
    status_lbl.pack(fill="x", pady=(0, 10))

    btn_row = tk.Frame(body, bg=_BG)
    btn_row.pack(fill="x")

    submit_btn = tk.Button(
        btn_row,
        text="تأكيد الربط",
        bg=_PRIMARY,
        fg="#FFFFFF",
        activebackground=_PRIMARY_HOVER,
        activeforeground="#FFFFFF",
        relief="flat",
        font=("Segoe UI", 9, "bold"),
        cursor="hand2",
        padx=16,
        pady=7,
    )
    submit_btn.pack(side="right")

    def _paste() -> None:
        try:
            code_var.set(win.clipboard_get().strip())
        except Exception:
            pass

    tk.Button(
        btn_row,
        text="لصق الكود",
        command=_paste,
        bg=_SURFACE,
        fg=_TEXT,
        relief="flat",
        highlightthickness=1,
        highlightbackground=_BORDER_STRONG,
        font=("Segoe UI", 9),
        cursor="hand2",
        padx=12,
        pady=6,
    ).pack(side="right", padx=8)

    if cfg.is_paired():
        def _unpair() -> None:
            cfg.user_id = 0
            cfg.device_token = ""
            cfg.session_secret = ""
            save_config(cfg)
            on_changed()
            status_lbl.configure(fg=_OK)
            status_var.set("تم فصل الحساب القديم بنجاح — ادخل الكود الجديد الآن")

        tk.Button(
            btn_row,
            text="فصل الحساب الحالي",
            command=_unpair,
            bg="#FEF2F2",
            fg=_ERR,
            relief="flat",
            highlightthickness=1,
            highlightbackground="#FECACA",
            font=("Segoe UI", 9),
            cursor="hand2",
            padx=10,
            pady=6,
        ).pack(side="left")

    def _do_submit(_ev=None) -> None:
        raw = code_var.get().strip()
        if not raw:
            status_lbl.configure(fg=_ERR)
            status_var.set("اكتب كود الربط أولاً")
            return
        submit_btn.configure(state="disabled", text="جاري الربط...")
        status_lbl.configure(fg=_MUTED)
        status_var.set("جاري التحقق من الكود...")

        def _worker() -> None:
            ok, msg = on_submit(raw)

            def _finish() -> None:
                if not win.winfo_exists():
                    return
                submit_btn.configure(state="normal", text="تأكيد الربط")
                status_lbl.configure(fg=_OK if ok else _ERR)
                status_var.set(msg)
                if ok:
                    on_changed()
                    win.after(900, win.destroy)

            win.after(0, _finish)

        threading.Thread(target=_worker, daemon=True).start()

    submit_btn.configure(command=_do_submit)
    entry.bind("<Return>", _do_submit)
    _center_modal(win, parent, min_w=410)


def open_update_modal(parent, *, on_shutdown: Callable[[], None] | None = None) -> None:
    """Open a fast, single-thread Toplevel updater modal with live progress bar."""
    import tkinter as tk

    win = tk.Toplevel(parent)
    win.title("A3MELY")
    win.configure(bg=_BG)
    win.resizable(False, False)
    win.transient(parent)
    win.grab_set()

    body = tk.Frame(win, bg=_BG, padx=22, pady=18)
    body.pack(fill="both", expand=True)

    head = tk.Frame(body, bg=_BG)
    head.pack(fill="x", pady=(0, 8))
    tk.Label(head, text="تحديث التطبيق", bg=_BG, fg=_TEXT, font=("Segoe UI", 11, "bold")).pack(side="right")
    tk.Label(head, text=f"v{PC_AGENT_VERSION_NAME}", bg=_SURFACE, fg=_MUTED, font=("Segoe UI", 8, "bold"), padx=8, pady=2).pack(side="left")

    status_var = tk.StringVar(value="جاري التحقق من التحديثات...")
    status_lbl = tk.Label(body, textvariable=status_var, bg=_BG, fg=_MUTED, font=("Segoe UI", 9), wraplength=340, justify="center")
    status_lbl.pack(fill="x", pady=(2, 12))

    bar_w = 340
    bar = tk.Canvas(body, width=bar_w, height=7, bg=_BORDER, highlightthickness=0)
    fill = bar.create_rectangle(0, 0, 0, 7, fill=_PRIMARY, width=0)
    bar.pack(pady=(0, 14))

    def _set_bar(pct: int) -> None:
        bar.coords(fill, 0, 0, int(bar_w * max(0, min(100, pct)) / 100), 7)

    row = tk.Frame(body, bg=_BG)
    row.pack(fill="x")
    tk.Button(
        row,
        text="إغلاق",
        command=win.destroy,
        bg=_SURFACE,
        fg=_TEXT,
        relief="flat",
        highlightthickness=1,
        highlightbackground=_BORDER_STRONG,
        font=("Segoe UI", 9),
        cursor="hand2",
        padx=14,
        pady=6,
    ).pack(side="left")

    act_btn = tk.Button(
        row,
        text="تحديث الآن",
        bg=_PRIMARY,
        fg="#FFFFFF",
        activebackground=_PRIMARY_HOVER,
        activeforeground="#FFFFFF",
        relief="flat",
        font=("Segoe UI", 9, "bold"),
        cursor="hand2",
        padx=16,
        pady=6,
        state="disabled",
    )

    state: dict[str, Any] = {"meta": None}

    def _start_dl() -> None:
        act_btn.configure(state="disabled", text="جاري التحميل...")
        status_lbl.configure(fg=_TEXT)
        status_var.set("جاري تحميل النسخة الجديدة...")
        t0 = time.monotonic()

        def _worker() -> None:
            def _prog(done: int, total: int) -> None:
                pct = int((done / total) * 100) if total > 0 else 0
                mb = done / (1024 * 1024)
                spd = mb / max(0.2, time.monotonic() - t0)
                txt = f"{pct}%  •  {mb:.1f} MB  ({spd:.1f} MB/s)" if total else f"{mb:.1f} MB"
                try:
                    win.after(0, lambda t=txt, p=pct: win.winfo_exists() and (status_var.set(t), _set_bar(p)))
                except Exception:
                    pass

            ok, msg = download_and_apply_update(state["meta"], on_progress=_prog, on_shutdown=on_shutdown)

            def _done() -> None:
                if not win.winfo_exists():
                    return
                status_lbl.configure(fg=_OK if ok else _ERR)
                status_var.set(msg)
                if ok:
                    _set_bar(100)
                    bar.itemconfig(fill, fill=_OK)
                    win.after(900, win.destroy)
                else:
                    act_btn.configure(state="normal", text="إعادة المحاولة")

            try:
                win.after(0, _done)
            except Exception:
                pass

        threading.Thread(target=_worker, daemon=True).start()

    act_btn.configure(command=_start_dl)

    def _check() -> None:
        info = check_for_update(timeout=6.0)
        state["meta"] = info

        def _apply() -> None:
            if not win.winfo_exists():
                return
            if info.get("error"):
                status_lbl.configure(fg=_ERR)
                status_var.set(str(info["error"]))
                return
            if info.get("available"):
                ver = info.get("latest_name", "")
                status_lbl.configure(fg=_OK)
                status_var.set(f"تحديث جديد متاح  •  v{ver}")
                act_btn.configure(state="normal", text="تحديث الآن")
                act_btn.pack(side="right")
            else:
                status_lbl.configure(fg=_OK)
                status_var.set("لديك أحدث نسخة بالفعل")
                _set_bar(100)
                bar.itemconfig(fill, fill=_OK)

        try:
            win.after(0, _apply)
        except Exception:
            pass

    threading.Thread(target=_check, daemon=True).start()
    _center_modal(win, parent, min_w=400)
