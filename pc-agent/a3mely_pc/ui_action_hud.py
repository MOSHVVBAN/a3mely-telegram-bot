"""Unified White Floating 'Talk or type' Pill HUD for Windows (draggable, toggleable, animated).

Matches the exact A3MELY white pill identity (`اتكلم أو اكتب أمرك... | |||| | ■`),
stays over every Windows app even outside the browser, can be opened/closed anytime,
and morphs smoothly to display executed actions. Strictly < 300 lines.
"""
from __future__ import annotations

import math
import queue
import threading
import time
from typing import Callable

from a3mely_pc.ui_dialogs import asset_path

_BG_PILL = "#FFFFFF"
_BORDER = "#D1D5DB"
_BORDER_ACTIVE = "#18181B"
_TEXT = "#111827"
_MUTED = "#6B7280"
_DARK_PILL = "#111215"
_DARK_TAG = "#262830"
_DARK_FG = "#F4F4F5"
_TRANSPARENT = "#010203"
_PLACEHOLDER = "اتكلم أو اكتب أمرك..."


def _rounded_pill(canvas, x1: int, y1: int, x2: int, y2: int, r: int, **kw) -> int:
    pts = [
        x1 + r, y1, x2 - r, y1, x2, y1, x2, y1 + r,
        x2, y2 - r, x2, y2, x2 - r, y2, x1 + r, y2,
        x1, y2, x1, y2 - r, x1, y1 + r, x1, y1,
    ]
    return canvas.create_polygon(pts, smooth=True, **kw)


class PcFloatingPillHud:
    """Single-thread interactive white pill HUD + dark action toast below it."""

    def __init__(self) -> None:
        self._q: queue.Queue[tuple[str, str, str]] = queue.Queue()
        self._started = False
        self._visible = False
        self._on_submit: Callable[[str], None] | None = None
        self._lock = threading.Lock()

    def configure(self, *, on_submit: Callable[[str], None] | None = None) -> None:
        self._on_submit = on_submit

    def toggle(self) -> None:
        self._ensure_started()
        self._q.put(("toggle", "", ""))

    def open_pill(self) -> None:
        self._ensure_started()
        self._q.put(("open", "", ""))

    def show_action(self, title: str, tag: str = "تم التنفيذ") -> None:
        clean = (title or "").strip()[:42]
        if not clean:
            return
        self._ensure_started()
        self._q.put(("action", clean, (tag or "تم التنفيذ")[:20]))

    def show_toast_only(self, title: str, tag: str = "تم التنفيذ") -> None:
        """Show ONLY the 100% transparent dark glossy toast right below the WebView2 Call Pill."""
        clean = (title or "").strip()[:46]
        if not clean:
            return
        self._ensure_started()
        self._q.put(("toast_only", clean, (tag or "تم التنفيذ")[:18]))

    def _ensure_started(self) -> None:
        with self._lock:
            if not self._started:
                self._started = True
                threading.Thread(target=self._run_tk, name="A3MELY-FloatingPill", daemon=True).start()

    def _run_tk(self) -> None:
        try:
            import tkinter as tk
        except Exception:
            return

        root = tk.Tk()
        root.withdraw()
        root.overrideredirect(True)
        root.configure(bg=_TRANSPARENT)
        try:
            root.attributes("-topmost", True)
            root.attributes("-transparentcolor", _TRANSPARENT)
            root.attributes("-alpha", 0.97)
        except Exception:
            pass

        w, h = 420, 108
        canvas = tk.Canvas(root, width=w, height=h, bg=_TRANSPARENT, highlightthickness=0)
        canvas.pack()

        # Top White Pill (0..52)
        pill_id = _rounded_pill(canvas, 2, 2, w - 2, 52, 25, fill=_BG_PILL, outline=_BORDER, width=1.6)

        logo_ref = None
        try:
            from PIL import Image, ImageTk

            png = asset_path("a3mely_icon.png")
            if png.is_file():
                im = Image.open(png).convert("RGBA").resize((26, 26), Image.Resampling.LANCZOS)
                logo_ref = ImageTk.PhotoImage(im, master=root)
                canvas.create_image(w - 26, 27, image=logo_ref)
        except Exception:
            pass

        # Stop / Close black circle with white square on left
        stop_oval = canvas.create_oval(10, 10, 44, 44, fill="#18181B", outline="", tags=("stop",))
        canvas.create_rectangle(22, 22, 32, 32, fill="#FFFFFF", outline="", tags=("stop",))

        # 4 Animated wave bars next to stop circle
        bar_ids = [
            canvas.create_rectangle(54 + i * 6, 22, 57 + i * 6, 32, fill="#18181B", outline="")
            for i in range(4)
        ]

        # Inline "Talk or type" Entry inside the white pill
        entry_var = tk.StringVar(value=_PLACEHOLDER)
        entry = tk.Entry(
            root,
            textvariable=entry_var,
            bg=_BG_PILL,
            fg=_MUTED,
            insertbackground=_TEXT,
            relief="flat",
            bd=0,
            justify="right",
            font=("Segoe UI", 10),
        )
        entry_win_id = canvas.create_window(228, 27, window=entry, width=265, height=30)
        top_pill_items = [pill_id, stop_oval, entry_win_id, *bar_ids]
        for cid in canvas.find_withtag("stop"):
            if cid not in top_pill_items:
                top_pill_items.append(cid)

        def _focus_in(_e) -> None:
            if entry_var.get() == _PLACEHOLDER:
                entry_var.set("")
                entry.configure(fg=_TEXT)

        def _focus_out(_e) -> None:
            if not entry_var.get().strip():
                entry_var.set(_PLACEHOLDER)
                entry.configure(fg=_MUTED)

        entry.bind("<FocusIn>", _focus_in)
        entry.bind("<FocusOut>", _focus_out)

        # Secondary dark action toast below the white pill (hidden when idle)
        toast_bg = _rounded_pill(canvas, 34, 60, w - 34, 102, 20, fill=_DARK_PILL, outline="#2E313A", width=1.2)
        toast_tag_bg = _rounded_pill(canvas, 44, 68, 128, 94, 12, fill=_DARK_TAG, outline="")
        toast_tag = canvas.create_text(86, 81, text="", fill=_DARK_FG, font=("Segoe UI", 8, "bold"))
        toast_title = canvas.create_text(w - 50, 81, text="", fill=_DARK_FG, font=("Segoe UI", 9, "bold"), anchor="e")
        toast_items = (toast_bg, toast_tag_bg, toast_tag, toast_title)
        for it in toast_items:
            canvas.itemconfigure(it, state="hidden")

        sw = root.winfo_screenwidth()
        root.geometry(f"{w}x{h}+{max(16, (sw - w) // 2)}+18")

        state = {"visible": False, "busy_until": 0.0, "toast_until": 0.0, "phase": 0.0, "logo": logo_ref}

        def _hide() -> None:
            state["visible"] = False
            root.withdraw()

        def _submit(_e=None) -> None:
            txt = entry_var.get().strip()
            if not txt or txt == _PLACEHOLDER:
                return
            entry_var.set("")
            state["busy_until"] = time.monotonic() + 4.0
            canvas.itemconfigure(pill_id, outline=_BORDER_ACTIVE)
            if self._on_submit:
                threading.Thread(target=self._on_submit, args=(txt,), daemon=True).start()

        entry.bind("<Return>", _submit)
        canvas.tag_bind("stop", "<Button-1>", lambda _e: _hide())
        canvas.tag_bind(stop_oval, "<Button-1>", lambda _e: _hide())

        drag = {"x": 0, "y": 0}
        canvas.bind("<ButtonPress-1>", lambda e: drag.update({"x": e.x, "y": e.y}))
        canvas.bind("<B1-Motion>", lambda e: root.geometry(f"+{root.winfo_x() + e.x - drag['x']}+{root.winfo_y() + e.y - drag['y']}"))

        def _tick() -> None:
            now = time.monotonic()
            while True:
                try:
                    kind, a, b = self._q.get_nowait()
                except queue.Empty:
                    break
                if kind == "toggle":
                    if state["visible"]:
                        _hide()
                    else:
                        for it in top_pill_items:
                            canvas.itemconfigure(it, state="normal")
                        state["visible"] = True
                        root.deiconify()
                        root.lift()
                elif kind == "open":
                    for it in top_pill_items:
                        canvas.itemconfigure(it, state="normal")
                    state["visible"] = True
                    root.deiconify()
                    root.lift()
                elif kind in ("action", "toast_only"):
                    if kind == "toast_only" and not state["visible"]:
                        for it in top_pill_items:
                            canvas.itemconfigure(it, state="hidden")
                    canvas.itemconfigure(toast_title, text=a)
                    canvas.itemconfigure(toast_tag, text=b)
                    for it in toast_items:
                        canvas.itemconfigure(it, state="normal")
                    state["toast_until"] = now + 3.0
                    state["busy_until"] = now + 0.6
                    if not state["visible"]:
                        root.deiconify()
                        root.lift()

            if state["toast_until"] > 0 and now >= state["toast_until"]:
                state["toast_until"] = 0.0
                for it in toast_items:
                    canvas.itemconfigure(it, state="hidden")
                if not state["visible"]:
                    root.withdraw()

            if state["visible"] or state["toast_until"] > 0:
                busy = now < state["busy_until"]
                state["phase"] += 0.42 if busy else 0.14
                canvas.itemconfigure(pill_id, outline=_BORDER_ACTIVE if busy else _BORDER)
                for idx, bid in enumerate(bar_ids):
                    amp = 8.0 if busy else 3.0
                    half = 3.5 + abs(math.sin(state["phase"] + idx * 0.9)) * amp
                    x1 = 54 + idx * 6
                    canvas.coords(bid, x1, 27 - half, x1 + 3, 27 + half)
            root.after(55, _tick)

        root.after(55, _tick)
        try:
            root.mainloop()
        except Exception:
            pass


_HUD = PcFloatingPillHud()


def configure_floating_hud(*, on_submit: Callable[[str], None] | None = None) -> None:
    _HUD.configure(on_submit=on_submit)


def toggle_floating_hud() -> None:
    _HUD.toggle()


def show_action_hud(title: str, tag: str = "تم التنفيذ") -> None:
    _HUD.show_action(title, tag)


def show_native_action_toast(title: str, tag: str = "تم التنفيذ") -> None:
    _HUD.show_toast_only(title, tag)


def notify_command_hud(action: str, params: dict, data: dict | None) -> None:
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
