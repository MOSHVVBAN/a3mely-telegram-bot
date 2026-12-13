"""In-place one-click update dialog with live progress for A3MELY PC Companion."""
from __future__ import annotations

import threading
from typing import Any, Callable

from a3mely_pc import PC_AGENT_VERSION_NAME
from a3mely_pc.updater import check_for_update, download_and_apply_update

_UPDATE_LOCK = threading.Lock()
_UPDATE_OPEN = False


def show_update_dialog(
    on_shutdown: Callable[[], None] | None = None,
    *,
    apply_icon: Callable[[Any], None] | None = None,
) -> None:
    """In-place one-click updater window with live progress (no manual uninstall/re-download)."""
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
            root.configure(bg="#0f172a")
            root.resizable(False, False)
            try:
                root.attributes("-topmost", True)
                root.lift()
                root.focus_force()
            except Exception:
                pass

            width, height = 400, 220
            sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
            root.geometry(f"{width}x{height}+{max(20, (sw - width) // 2)}+{max(20, (sh - height) // 2)}")

            tk.Label(
                root,
                text=f"تحديث تطبيق اعملي (النسخة الحالية v{PC_AGENT_VERSION_NAME})",
                fg="#38bdf8",
                bg="#0f172a",
                font=("Segoe UI", 11, "bold"),
            ).pack(pady=(20, 8))

            status_var = tk.StringVar(value="⏳ جاري البحث عن أحدث نسخة...")
            status_lbl = tk.Label(
                root,
                textvariable=status_var,
                fg="#e2e8f0",
                bg="#0f172a",
                font=("Segoe UI", 9, "bold"),
                wraplength=350,
                justify="center",
            )
            status_lbl.pack(pady=(6, 14), padx=18)

            btn_frame = tk.Frame(root, bg="#0f172a")
            btn_frame.pack(pady=(0, 12))
            action_btn = tk.Button(
                btn_frame,
                text="تحديث الآن",
                bg="#0284c7",
                fg="white",
                font=("Segoe UI", 10, "bold"),
                relief="flat",
                cursor="hand2",
                padx=18,
                pady=6,
                state="disabled",
            )
            close_btn = tk.Button(
                btn_frame,
                text="إغلاق",
                command=root.destroy,
                bg="#334155",
                fg="white",
                font=("Segoe UI", 10),
                relief="flat",
                cursor="hand2",
                padx=16,
                pady=6,
            )
            close_btn.pack(side="right", padx=6)

            state: dict[str, Any] = {"meta": None}

            def _start_download() -> None:
                action_btn.configure(state="disabled", text="جاري التحميل...")
                status_lbl.configure(fg="#38bdf8")
                status_var.set("⬇️ جاري تحميل التحديث...")

                def _dl_worker() -> None:
                    def _prog(done: int, total: int) -> None:
                        pct = int((done / total) * 100) if total > 0 else 0
                        mb = done / (1024 * 1024)
                        txt = (
                            f"⬇️ جاري التحميل... {pct}% ({mb:.1f} MB)"
                            if total
                            else f"⬇️ جاري التحميل... ({mb:.1f} MB)"
                        )
                        try:
                            root.after(0, lambda t=txt: root.winfo_exists() and status_var.set(t))
                        except Exception:
                            pass

                    ok, msg = download_and_apply_update(
                        state["meta"], on_progress=_prog, on_shutdown=on_shutdown
                    )

                    def _done() -> None:
                        if not root.winfo_exists():
                            return
                        status_lbl.configure(fg="#4ade80" if ok else "#f87171")
                        status_var.set(f"✅ {msg}" if ok else f"❌ {msg}")
                        if ok:
                            root.after(1500, root.destroy)
                        else:
                            action_btn.configure(state="normal", text="إعادة المحاولة")

                    try:
                        root.after(0, _done)
                    except Exception:
                        pass

                threading.Thread(target=_dl_worker, daemon=True).start()

            action_btn.configure(command=_start_download)

            def _check_worker() -> None:
                info = check_for_update()

                def _show_check() -> None:
                    if not root.winfo_exists():
                        return
                    if info.get("error"):
                        status_lbl.configure(fg="#f87171")
                        status_var.set(f"❌ {info['error']}")
                    elif info.get("available"):
                        state["meta"] = info
                        status_lbl.configure(fg="#4ade80")
                        sz = f" ({info['size_mb']:.1f} MB)" if info.get("size_mb") else ""
                        status_var.set(
                            f"🎉 يتوفر تحديث جديد v{info['latest_name']}{sz}\n"
                            "سيتم التحديث وإعادة التشغيل تلقائياً."
                        )
                        action_btn.configure(state="normal")
                        action_btn.pack(side="left", padx=6)
                    else:
                        status_lbl.configure(fg="#4ade80")
                        status_var.set(f"✅ لديك أحدث نسخة بالفعل (v{PC_AGENT_VERSION_NAME}).")

                try:
                    root.after(0, _show_check)
                except Exception:
                    pass

            threading.Thread(target=_check_worker, daemon=True).start()
            root.lift()
            root.mainloop()
        except Exception:
            pass
        finally:
            with _UPDATE_LOCK:
                _UPDATE_OPEN = False

    threading.Thread(target=_run, daemon=True).start()
