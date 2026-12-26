"""Clean Airy-Light one-click updater window matching the A3MELY Web App identity."""
from __future__ import annotations

import threading
import time
from typing import Any, Callable

from a3mely_pc import PC_AGENT_VERSION_NAME
from a3mely_pc.updater import check_for_update, download_and_apply_update

_UPDATE_LOCK = threading.Lock()
_UPDATE_OPEN = False

_BG = "#FFFFFF"
_SURFACE = "#F9F9FB"
_BORDER = "#E5E7EB"
_PRIMARY = "#18181B"
_PRIMARY_HOVER = "#27272A"
_TEXT = "#111827"
_MUTED = "#6B7280"
_OK = "#059669"
_ERR = "#DC2626"


def show_update_dialog(
    on_shutdown: Callable[[], None] | None = None,
    *,
    apply_icon: Callable[[Any], None] | None = None,
) -> None:
    """In-place one-click updater window with live progress bar & speed."""
    global _UPDATE_OPEN
    with _UPDATE_LOCK:
        if _UPDATE_OPEN:
            return
        _UPDATE_OPEN = True

    def _run():
        global _UPDATE_OPEN
        try:
            import tkinter as tk

            root = tk.Tk()
            root.title("A3MELY | تحديث التطبيق")
            if apply_icon:
                apply_icon(root)
            root.configure(bg=_BG)
            root.resizable(False, False)
            try:
                root.attributes("-topmost", True)
                root.lift()
                root.focus_force()
            except Exception:
                pass

            card = tk.Frame(root, bg=_SURFACE, padx=22, pady=18, highlightthickness=1, highlightbackground=_BORDER)
            card.pack(fill="both", expand=True, padx=16, pady=16)

            tk.Label(
                card,
                text=f"تحديث A3MELY  •  النسخة الحالية v{PC_AGENT_VERSION_NAME}",
                fg=_TEXT,
                bg=_SURFACE,
                font=("Segoe UI", 10, "bold"),
            ).pack(pady=(2, 8))

            status_var = tk.StringVar(value="جاري البحث عن أحدث نسخة...")
            status_lbl = tk.Label(
                card,
                textvariable=status_var,
                fg=_MUTED,
                bg=_SURFACE,
                font=("Segoe UI", 9),
                wraplength=350,
                justify="center",
            )
            status_lbl.pack(pady=(2, 12))

            bar_w = 340
            bar_canvas = tk.Canvas(card, width=bar_w, height=7, bg=_BORDER, highlightthickness=0)
            bar_fill = bar_canvas.create_rectangle(0, 0, 0, 7, fill=_PRIMARY, width=0)
            bar_canvas.pack(pady=(0, 14))

            def _set_bar(pct: int) -> None:
                clamped = max(0, min(100, int(pct)))
                bar_canvas.coords(bar_fill, 0, 0, int(bar_w * clamped / 100), 7)

            btn_frame = tk.Frame(card, bg=_SURFACE)
            btn_frame.pack(pady=(2, 0))
            action_btn = tk.Button(
                btn_frame,
                text="تحديث الآن",
                bg=_PRIMARY,
                fg="#FFFFFF",
                activebackground=_PRIMARY_HOVER,
                activeforeground="#FFFFFF",
                disabledforeground="#9CA3AF",
                font=("Segoe UI", 9, "bold"),
                relief="flat",
                cursor="hand2",
                padx=18,
                pady=7,
                state="disabled",
            )
            close_btn = tk.Button(
                btn_frame,
                text="إغلاق",
                command=root.destroy,
                bg=_BG,
                fg=_TEXT,
                activebackground="#ECEEF2",
                activeforeground=_TEXT,
                highlightthickness=1,
                highlightbackground="#D1D5DB",
                font=("Segoe UI", 9),
                relief="flat",
                cursor="hand2",
                padx=16,
                pady=6,
            )
            close_btn.pack(side="right", padx=6)

            state: dict[str, Any] = {"meta": None}

            def _start_download() -> None:
                action_btn.configure(state="disabled", text="جاري التحميل...", bg=_BORDER, fg=_MUTED)
                status_lbl.configure(fg=_TEXT)
                status_var.set("جاري تحميل التحديث...")
                t0 = time.monotonic()

                def _dl_worker() -> None:
                    def _prog(done: int, total: int) -> None:
                        pct = int((done / total) * 100) if total > 0 else 0
                        mb = done / (1024 * 1024)
                        elapsed = max(0.2, time.monotonic() - t0)
                        speed = mb / elapsed
                        txt = (
                            f"جاري التحميل: {pct}%  •  {mb:.1f} MB  ({speed:.1f} MB/s)"
                            if total
                            else f"جاري التحميل: {mb:.1f} MB  ({speed:.1f} MB/s)"
                        )
                        try:
                            root.after(0, lambda t=txt, p=pct: root.winfo_exists() and (status_var.set(t), _set_bar(p)))
                        except Exception:
                            pass

                    ok, msg = download_and_apply_update(
                        state["meta"], on_progress=_prog, on_shutdown=on_shutdown
                    )

                    def _done() -> None:
                        if not root.winfo_exists():
                            return
                        status_lbl.configure(fg=_OK if ok else _ERR)
                        status_var.set(msg)
                        if ok:
                            _set_bar(100)
                            bar_canvas.itemconfig(bar_fill, fill=_OK)
                            root.after(1000, root.destroy)
                        else:
                            action_btn.configure(state="normal", text="إعادة المحاولة", bg=_PRIMARY, fg="#FFFFFF")

                    try:
                        root.after(0, _done)
                    except Exception:
                        pass

                threading.Thread(target=_dl_worker, daemon=True).start()

            action_btn.configure(command=_start_download)

            def _check_worker() -> None:
                info = check_for_update()
                state["meta"] = info

                def _apply() -> None:
                    if not root.winfo_exists():
                        return
                    if info.get("error"):
                        status_lbl.configure(fg=_ERR)
                        status_var.set(str(info["error"]))
                        return
                    if info.get("available"):
                        ver = info.get("latest_name", "")
                        sz = float(info.get("size_mb") or 0.0)
                        sz_txt = f" ({sz:.1f} MB)" if sz > 0 else ""
                        status_lbl.configure(fg=_OK)
                        status_var.set(f"تحديث جديد متاح: v{ver}{sz_txt}")
                        action_btn.configure(state="normal", text=f"تحديث إلى v{ver}", bg=_PRIMARY, fg="#FFFFFF")
                        action_btn.pack(side="left", padx=6)
                    else:
                        status_lbl.configure(fg=_OK)
                        status_var.set(f"لديك أحدث نسخة بالفعل (v{PC_AGENT_VERSION_NAME})")
                        _set_bar(100)
                        bar_canvas.itemconfig(bar_fill, fill=_OK)

                try:
                    root.after(0, _apply)
                except Exception:
                    pass

            root.update_idletasks()
            w, h = max(416, root.winfo_reqwidth()), max(210, root.winfo_reqheight())
            sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
            root.geometry(f"{w}x{h}+{max(20, (sw - w) // 2)}+{max(20, (sh - h) // 2)}")

            threading.Thread(target=_check_worker, daemon=True).start()
            root.mainloop()
        except Exception:
            pass
        finally:
            with _UPDATE_LOCK:
                _UPDATE_OPEN = False

    threading.Thread(target=_run, daemon=True).start()
