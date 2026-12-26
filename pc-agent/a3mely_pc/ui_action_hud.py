"""Always-on-top Floating Dynamic-Island Pill HUD for A3MELY Windows PC Companion.

Stays smoothly visible at top-center of the Windows screen (draggable anywhere!),
shows live connection status (`A3MELY • جاهز`), and morphs dynamically whenever
an action executes (`NetBeans IDE 8.2 | تم الفتح`) before returning to idle pill.
Pure Tkinter + PIL, zero Defender risks, strictly < 220 lines.
"""
from __future__ import annotations

import queue
import threading
import time
import webbrowser

from a3mely_pc.ui_dialogs import asset_path

_WEB_APP_URL = "https://a3mely-ai.vercel.app/"
_PILL_BG = "#111215"
_PILL_BORDER = "#2e313a"
_TAG_BG = "#262830"
_FG = "#F4F4F5"
_TAG_FG = "#D4D4D8"
_DOT_GREEN = "#22C55E"
_TRANSPARENT_KEY = "#010203"


def _draw_rounded_pill(canvas, x1: int, y1: int, x2: int, y2: int, r: int, **kwargs) -> int:
    pts = [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]
    return canvas.create_polygon(pts, smooth=True, **kwargs)


class PcActionHud:
    """Persistent draggable top-center Dynamic-Island pill HUD."""

    def __init__(self) -> None:
        self._q: queue.Queue[tuple[str, str, bool]] = queue.Queue()
        self._started = False
        self._persistent = True
        self._lock = threading.Lock()

    def start_persistent(self) -> None:
        self._persistent = True
        self._ensure_started()
        self._q.put(("A3MELY • جاهز لأوامرك", "متصل", True))

    def show(self, title: str, tag: str = "تم التنفيذ") -> None:
        clean_title = (title or "").strip()[:44]
        clean_tag = (tag or "").strip()[:20]
        if not clean_title:
            return
        self._ensure_started()
        self._q.put((clean_title, clean_tag, False))

    def _ensure_started(self) -> None:
        with self._lock:
            if not self._started:
                self._started = True
                threading.Thread(target=self._run_loop, name="A3MELY-ActionHud", daemon=True).start()

    def _run_loop(self) -> None:
        try:
            import tkinter as tk
        except Exception:
            return

        root = tk.Tk()
        root.overrideredirect(True)
        root.configure(bg=_TRANSPARENT_KEY)
        try:
            root.attributes("-topmost", True)
            root.attributes("-transparentcolor", _TRANSPARENT_KEY)
            root.attributes("-alpha", 0.94)
        except Exception:
            pass

        w, h = 390, 50
        canvas = tk.Canvas(root, width=w, height=h, bg=_TRANSPARENT_KEY, highlightthickness=0, cursor="hand2")
        canvas.pack()

        _draw_rounded_pill(canvas, 2, 2, w - 2, h - 2, 24, fill=_PILL_BG, outline=_PILL_BORDER, width=1.5)

        logo_ref = None
        try:
            from PIL import Image, ImageTk

            png = asset_path("a3mely_icon.png")
            if png.is_file():
                im = Image.open(png).convert("RGBA").resize((24, 24), Image.Resampling.LANCZOS)
                logo_ref = ImageTk.PhotoImage(im, master=root)
                canvas.create_image(w - 26, h // 2, image=logo_ref)
        except Exception:
            pass

        # Status / Action badge pill on the left
        _draw_rounded_pill(canvas, 12, 12, 108, h - 12, 13, fill=_TAG_BG, outline="")
        dot_id = canvas.create_oval(20, h // 2 - 4, 28, h // 2 + 4, fill=_DOT_GREEN, outline="")
        tag_id = canvas.create_text(66, h // 2, text="متصل", fill=_TAG_FG, font=("Segoe UI", 9, "bold"))
        title_id = canvas.create_text(w - 48, h // 2, text="A3MELY • جاهز لأوامرك", fill=_FG, font=("Segoe UI", 9, "bold"), anchor="e")

        sw = root.winfo_screenwidth()
        root.geometry(f"{w}x{h}+{max(16, (sw - w) // 2)}+14")

        # Drag to reposition anywhere on screen + double-click to open A3MELY Web App
        drag = {"x": 0, "y": 0}

        def _on_press(ev) -> None:
            drag["x"] = ev.x
            drag["y"] = ev.y

        def _on_drag(ev) -> None:
            nx = root.winfo_x() + (ev.x - drag["x"])
            ny = root.winfo_y() + (ev.y - drag["y"])
            root.geometry(f"+{nx}+{ny}")

        canvas.bind("<ButtonPress-1>", _on_press)
        canvas.bind("<B1-Motion>", _on_drag)
        canvas.bind("<Double-Button-1>", lambda _e: webbrowser.open(_WEB_APP_URL))

        state = {"revert_at": 0.0, "logo": logo_ref}

        def _tick() -> None:
            latest = None
            while True:
                try:
                    latest = self._q.get_nowait()
                except queue.Empty:
                    break
            now = time.monotonic()
            if latest is not None:
                t_txt, g_txt, is_idle = latest
                canvas.itemconfig(title_id, text=t_txt)
                canvas.itemconfig(tag_id, text=g_txt)
                canvas.itemconfig(dot_id, fill=_DOT_GREEN if is_idle else "#38BDF8")
                state["revert_at"] = 0.0 if is_idle else (now + 3.0)
                root.deiconify()
            elif state["revert_at"] > 0.0 and now >= state["revert_at"]:
                state["revert_at"] = 0.0
                if self._persistent:
                    canvas.itemconfig(title_id, text="A3MELY • جاهز لأوامرك")
                    canvas.itemconfig(tag_id, text="متصل")
                    canvas.itemconfig(dot_id, fill=_DOT_GREEN)
                else:
                    root.withdraw()
            root.after(80, _tick)

        root.after(80, _tick)
        try:
            root.mainloop()
        except Exception:
            pass


_HUD = PcActionHud()


def start_persistent_hud() -> None:
    """Keep the sleek floating A3MELY pill visible at top-center of Windows."""
    _HUD.start_persistent()


def show_action_hud(title: str, tag: str = "تم التنفيذ") -> None:
    """Morph the floating A3MELY pill to display an executed action."""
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
