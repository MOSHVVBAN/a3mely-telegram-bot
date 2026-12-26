"""100% Transparent Native Windows Floating Pill HUD (4x anti-aliased, zero frame, zero white/black corners).

Floats cleanly over any Windows app during Voice Call or quick commands with a sleek
white pill (`اتكلم أو اكتب أمرك... | |||| | ■`) and a dark glossy action toast below it.
Strictly < 320 lines.
"""
from __future__ import annotations

import math
import queue
import threading
import time
from typing import Callable

_TRANSPARENT = "#010203"
_BG_PILL = "#FFFFFF"
_TEXT = "#111827"
_MUTED = "#6B7280"
_DARK_FG = "#F4F4F5"
_PLACEHOLDER = "اتكلم أو اكتب أمرك..."


def _make_aa_pill_photo(master, w: int, h: int, fill_rgba, outline_rgba=None, border_px: int = 2):
    """Render a Photoshop-smooth 4x supersampled anti-aliased rounded pill onto a transparent key."""
    from PIL import Image, ImageDraw, ImageTk

    s = 4
    img = Image.new("RGBA", (w * s, h * s), (1, 2, 3, 255))
    draw = ImageDraw.Draw(img)
    r = (h * s) // 2 - s
    pad = s
    draw.rounded_rectangle(
        (pad, pad, w * s - pad - 1, h * s - pad - 1),
        radius=r,
        fill=fill_rgba,
        outline=outline_rgba,
        width=border_px * s if outline_rgba else 0,
    )
    img = img.resize((w, h), Image.Resampling.LANCZOS)
    return ImageTk.PhotoImage(img, master=master)


class PcFloatingPillHud:
    """Single-thread 100% transparent native Windows floating pill + dark glossy action toast."""

    def __init__(self) -> None:
        self._q: queue.Queue[tuple[str, str, str]] = queue.Queue()
        self._started = False
        self._on_submit: Callable[[str], None] | None = None
        self._on_call_text: Callable[[str], None] | None = None
        self._on_call_stop: Callable[[], None] | None = None
        self._on_call_mute: Callable[[], None] | None = None
        self._in_call_mode = False
        self._lock = threading.Lock()

    def configure(
        self,
        *,
        on_submit: Callable[[str], None] | None = None,
        on_call_text: Callable[[str], None] | None = None,
        on_call_stop: Callable[[], None] | None = None,
        on_call_mute: Callable[[], None] | None = None,
    ) -> None:
        if on_submit is not None:
            self._on_submit = on_submit
        if on_call_text is not None:
            self._on_call_text = on_call_text
        if on_call_stop is not None:
            self._on_call_stop = on_call_stop
        if on_call_mute is not None:
            self._on_call_mute = on_call_mute

    def set_call_mode(self, active: bool) -> None:
        self._in_call_mode = bool(active)
        self._ensure_started()
        self._q.put(("call_open" if active else "call_close", "", ""))

    def toggle(self) -> None:
        self._ensure_started()
        self._q.put(("toggle", "", ""))

    def open_pill(self) -> None:
        self._ensure_started()
        self._q.put(("open", "", ""))

    def show_action(self, title: str, tag: str = "تم التنفيذ") -> None:
        clean = (title or "").strip()[:46]
        if clean:
            self._ensure_started()
            self._q.put(("action", clean, (tag or "تم التنفيذ")[:18]))

    def show_toast_only(self, title: str, tag: str = "تم التنفيذ") -> None:
        clean = (title or "").strip()[:46]
        if clean:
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
        except Exception:
            pass

        w, h = 400, 108
        canvas = tk.Canvas(root, width=w, height=h, bg=_TRANSPARENT, highlightthickness=0, bd=0)
        canvas.pack()

        refs: list = []
        # 1. Smooth 4x anti-aliased white floating pill (384 x 48)
        try:
            pill_img = _make_aa_pill_photo(root, 384, 48, (255, 255, 255, 255), (118, 104, 138, 255), border_px=2)
            refs.append(pill_img)
            pill_bg = canvas.create_image(w // 2, 26, image=pill_img)
        except Exception:
            pill_bg = canvas.create_rectangle(8, 2, w - 8, 50, fill=_BG_PILL, outline="#76688A", width=2)

        # Smooth Stop circle (left side) + white rounded square
        stop_oval = canvas.create_oval(16, 10, 48, 42, fill="#18181B", outline="", tags=("stop",))
        stop_sq = canvas.create_rectangle(27, 21, 37, 31, fill="#FFFFFF", outline="", tags=("stop",))

        # 4 Animated wave bars (click to toggle mute in call mode)
        bar_ids = [
            canvas.create_rectangle(58 + i * 6, 21, 61 + i * 6, 31, fill="#18181B", outline="", tags=("mic",))
            for i in range(4)
        ]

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
        entry_win_id = canvas.create_window(234, 26, window=entry, width=278, height=28)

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

        top_pill_items = [pill_bg, stop_oval, stop_sq, entry_win_id, *bar_ids]

        # 2. Smooth 4x anti-aliased dark glossy action toast directly below (360 x 40)
        try:
            toast_img = _make_aa_pill_photo(root, 360, 40, (20, 21, 26, 255), (56, 58, 68, 255), border_px=1)
            refs.append(toast_img)
            toast_bg = canvas.create_image(w // 2, 80, image=toast_img)
        except Exception:
            toast_bg = canvas.create_rectangle(20, 60, w - 20, 100, fill="#14151A", outline="#383A44")

        toast_tag = canvas.create_text(68, 80, text="", fill="#D4D4D8", font=("Segoe UI", 8, "bold"))
        toast_title = canvas.create_text(w - 36, 80, text="", fill=_DARK_FG, font=("Segoe UI", 9, "bold"), anchor="e")
        toast_items = (toast_bg, toast_tag, toast_title)
        for it in toast_items:
            canvas.itemconfigure(it, state="hidden")

        sw = root.winfo_screenwidth()
        root.geometry(f"{w}x{h}+{max(16, (sw - w) // 2)}+14")

        state = {"visible": False, "call_active": False, "busy_until": 0.0, "toast_until": 0.0, "phase": 0.0, "refs": refs}

        def _hide() -> None:
            was_call = state["call_active"]
            state["visible"] = False
            state["call_active"] = False
            root.withdraw()
            if was_call and self._on_call_stop:
                threading.Thread(target=self._on_call_stop, daemon=True).start()

        def _submit(_e=None) -> None:
            txt = entry_var.get().strip()
            if not txt or txt == _PLACEHOLDER:
                return
            entry_var.set("")
            state["busy_until"] = time.monotonic() + 3.5
            cb = self._on_call_text if (state["call_active"] and self._on_call_text) else self._on_submit
            if cb:
                threading.Thread(target=cb, args=(txt,), daemon=True).start()

        entry.bind("<Return>", _submit)
        canvas.tag_bind("stop", "<Button-1>", lambda _e: _hide())
        canvas.tag_bind("mic", "<Button-1>", lambda _e: (
            threading.Thread(target=self._on_call_mute, daemon=True).start()
            if (state["call_active"] and self._on_call_mute) else None
        ))

        drag = {"x": 0, "y": 0}
        canvas.bind("<ButtonPress-1>", lambda e: drag.update({"x": e.x, "y": e.y}))
        canvas.bind("<B1-Motion>", lambda e: root.geometry(f"+{root.winfo_x() + e.x - drag['x']}+{root.winfo_y() + e.y - drag['y']}"))

        def _show_top() -> None:
            for it in top_pill_items:
                canvas.itemconfigure(it, state="normal")
            state["visible"] = True
            root.deiconify()
            root.lift()

        def _tick() -> None:
            now = time.monotonic()
            while True:
                try:
                    kind, a, b = self._q.get_nowait()
                except queue.Empty:
                    break
                if kind == "call_open":
                    state["call_active"] = True
                    _show_top()
                elif kind == "call_close":
                    state["call_active"] = False
                    state["visible"] = False
                    root.withdraw()
                elif kind == "toggle":
                    if state["visible"]:
                        _hide()
                    else:
                        _show_top()
                elif kind == "open":
                    _show_top()
                elif kind in ("action", "toast_only"):
                    if kind == "toast_only" and not state["visible"]:
                        for it in top_pill_items:
                            canvas.itemconfigure(it, state="hidden")
                    canvas.itemconfigure(toast_title, text=a)
                    canvas.itemconfigure(toast_tag, text=b)
                    for it in toast_items:
                        canvas.itemconfigure(it, state="normal")
                    state["toast_until"] = now + 3.2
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
                busy = now < state["busy_until"] or state["call_active"]
                state["phase"] += 0.36 if busy else 0.14
                for idx, bid in enumerate(bar_ids):
                    amp = 7.5 if busy else 2.5
                    half = 3.0 + abs(math.sin(state["phase"] + idx * 0.9)) * amp
                    x1 = 58 + idx * 6
                    canvas.coords(bid, x1, 26 - half, x1 + 3, 26 + half)
            root.after(50, _tick)

        root.after(50, _tick)
        try:
            root.mainloop()
        except Exception:
            pass


_HUD = PcFloatingPillHud()


def configure_floating_hud(
    *,
    on_submit: Callable[[str], None] | None = None,
    on_call_text: Callable[[str], None] | None = None,
    on_call_stop: Callable[[], None] | None = None,
    on_call_mute: Callable[[], None] | None = None,
) -> None:
    _HUD.configure(
        on_submit=on_submit,
        on_call_text=on_call_text,
        on_call_stop=on_call_stop,
        on_call_mute=on_call_mute,
    )


def set_native_call_pill(active: bool) -> None:
    _HUD.set_call_mode(active)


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
