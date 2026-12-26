"""Premium Dynamic-Island style floating Action HUD pill at top-center of Windows screen.

Displays a sleek dark frosted pill (e.g. `A3MELY • Google Chrome — تم الفتح`) whenever
A3MELY executes a voice or remote action on the PC, auto-fading after ~2.6s without
stealing focus. Pure Tkinter + PIL, zero Defender risks, strictly < 200 lines.
"""
from __future__ import annotations

import queue
import threading
import time

from a3mely_pc.ui_dialogs import asset_path

_PILL_BG = "#111215"
_PILL_BORDER = "#2e313a"
_TAG_BG = "#262830"
_FG = "#F4F4F5"
_TAG_FG = "#D4D4D8"
_TRANSPARENT_KEY = "#010203"


def _draw_rounded_pill(canvas, x1: int, y1: int, x2: int, y2: int, r: int, **kwargs) -> int:
    pts = [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]
    return canvas.create_polygon(pts, smooth=True, **kwargs)


class PcActionHud:
    """Single background-thread floating HUD controller (safe across all worker threads)."""

    def __init__(self) -> None:
        self._q: queue.Queue[tuple[str, str]] = queue.Queue()
        self._started = False
        self._lock = threading.Lock()

    def show(self, title: str, tag: str = "تم التنفيذ") -> None:
        clean_title = (title or "").strip()[:48]
        clean_tag = (tag or "").strip()[:22]
        if not clean_title:
            return
        with self._lock:
            if not self._started:
                self._started = True
                threading.Thread(target=self._run_loop, name="A3MELY-ActionHud", daemon=True).start()
        self._q.put((clean_title, clean_tag))

    def _run_loop(self) -> None:
        try:
            import tkinter as tk
        except Exception:
            return

        root = tk.Tk()
        root.withdraw()
        root.overrideredirect(True)
        root.configure(bg=_TRANSPARENT_KEY)
        try:
            root.attributes("-topmost", True)
            root.attributes("-transparentcolor", _TRANSPARENT_KEY)
            root.attributes("-alpha", 0.0)
        except Exception:
            pass

        w, h = 420, 56
        canvas = tk.Canvas(root, width=w, height=h, bg=_TRANSPARENT_KEY, highlightthickness=0)
        canvas.pack()

        _draw_rounded_pill(canvas, 2, 2, w - 2, h - 2, 26, fill=_PILL_BG, outline=_PILL_BORDER, width=1.5)

        logo_ref = None
        try:
            from PIL import Image, ImageTk

            png = asset_path("a3mely_icon.png")
            if png.is_file():
                im = Image.open(png).convert("RGBA").resize((24, 24), Image.Resampling.LANCZOS)
                logo_ref = ImageTk.PhotoImage(im, master=root)
                canvas.create_image(w - 28, h // 2, image=logo_ref)
        except Exception:
            pass

        # Tag badge pill on the left
        _draw_rounded_pill(canvas, 14, 14, 114, h - 14, 14, fill=_TAG_BG, outline="")
        tag_id = canvas.create_text(64, h // 2, text="", fill=_TAG_FG, font=("Segoe UI", 9, "bold"))
        title_id = canvas.create_text(w - 50, h // 2, text="", fill=_FG, font=("Segoe UI", 10, "bold"), anchor="e")

        sw = root.winfo_screenwidth()
        x = max(16, (sw - w) // 2)
        y = 22
        root.geometry(f"{w}x{h}+{x}+{y}")

        state = {"hide_at": 0.0, "alpha": 0.0, "visible": False, "logo": logo_ref}

        def _tick() -> None:
            latest = None
            while True:
                try:
                    latest = self._q.get_nowait()
                except queue.Empty:
                    break
            now = time.monotonic()
            if latest is not None:
                t_txt, g_txt = latest
                canvas.itemconfig(title_id, text=t_txt)
                canvas.itemconfig(tag_id, text=g_txt)
                state["hide_at"] = now + 2.6
                if not state["visible"]:
                    root.deiconify()
                    state["visible"] = True
                state["alpha"] = 0.94
                try:
                    root.attributes("-alpha", state["alpha"])
                except Exception:
                    pass
            elif state["visible"] and now >= state["hide_at"]:
                state["alpha"] = max(0.0, state["alpha"] - 0.14)
                try:
                    root.attributes("-alpha", state["alpha"])
                except Exception:
                    pass
                if state["alpha"] <= 0.02:
                    root.withdraw()
                    state["visible"] = False
            root.after(60, _tick)

        root.after(60, _tick)
        try:
            root.mainloop()
        except Exception:
            pass


_HUD = PcActionHud()


def show_action_hud(title: str, tag: str = "تم التنفيذ") -> None:
    """Display the floating top-center A3MELY Action HUD pill."""
    _HUD.show(title, tag)


def notify_command_hud(action: str, params: dict, data: dict | None) -> None:
    """Format and display the floating Action HUD for a completed PC command."""
    if action not in ("app_launch", "app_close", "web_open", "file_open", "media_control", "alarm_set", "timer_set"):
        return
    d = data if isinstance(data, dict) else {}
    title = str(d.get("app") or d.get("browser") or params.get("app_name") or params.get("query") or action)
    tag_map = {
        "app_launch": "تم الفتح",
        "app_close": "تم الإغلاق",
        "web_open": "تم الفتح",
        "file_open": "تم الفتح",
        "media_control": f"{d.get('level')}%" if d.get("level") is not None else "تم التنفيذ",
    }
    show_action_hud(title, tag_map.get(action, "تم التنفيذ"))
