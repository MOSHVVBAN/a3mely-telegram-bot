"""Full Desktop Control Dashboard Window (Tkinter) for A3MELY PC Companion.

Gives the user a real, modern Monochrome Obsidian desktop window on launch,
tray click, or second-instance double-click — with live status, quick actions,
media controls, focus toggle, pairing, and updates (strictly < 400 lines).
"""
from __future__ import annotations

import threading
import webbrowser
from typing import Callable

from a3mely_pc import PC_AGENT_VERSION_NAME
from a3mely_pc.config import AgentConfig
from a3mely_pc.pc_web_and_media import control_pc_media
from a3mely_pc.ui_dialogs import apply_window_icon

_WEB_APP_URL = "https://a3mely-telegram-bot.vercel.app"

_BG = "#09090b"
_SURFACE = "#18181b"
_BORDER = "#27272a"
_HOVER = "#27272a"
_FG = "#fafafa"
_MUTED = "#a1a1aa"
_GREEN = "#22c55e"
_AMBER = "#f59e0b"
_RED = "#ef4444"


class PcDashboardWindow:
    """Thread-safe Tkinter control window that minimizes cleanly to the system tray."""

    def __init__(
        self,
        cfg: AgentConfig,
        *,
        on_pair: Callable[[], None],
        on_copilot: Callable[[], None],
        on_toggle_focus: Callable[[], None],
        on_toggle_clipboard: Callable[[], None],
        on_send_file: Callable[[], None],
        on_open_drops: Callable[[], None],
        on_pick_workspace: Callable[[], None],
        on_update: Callable[[], None],
        on_quit: Callable[[], None],
        is_focus_active: Callable[[], bool],
        get_update_label: Callable[[], str],
    ) -> None:
        self.cfg = cfg
        self._on_pair = on_pair
        self._on_copilot = on_copilot
        self._on_toggle_focus = on_toggle_focus
        self._on_toggle_clipboard = on_toggle_clipboard
        self._on_send_file = on_send_file
        self._on_open_drops = on_open_drops
        self._on_pick_workspace = on_pick_workspace
        self._on_update = on_update
        self._on_quit = on_quit
        self._is_focus_active = is_focus_active
        self._get_update_label = get_update_label

        self._lock = threading.Lock()
        self._root = None
        self._alive = False
        self._last_activity = "جاهز لاستقبال أوامرك من الويب أو المكالمة الصوتية"
        self._widgets: dict = {}

    def record_activity(self, text: str) -> None:
        self._last_activity = (text or "").strip()[:96] or self._last_activity
        self.refresh()

    def show(self) -> None:
        with self._lock:
            if self._alive and self._root is not None:
                try:
                    self._root.after(0, self._bring_to_front)
                    return
                except Exception:
                    pass
            self._alive = True
        threading.Thread(target=self._run_tk, name="A3MELY-DashboardUI", daemon=True).start()

    def refresh(self) -> None:
        with self._lock:
            root = self._root if self._alive else None
        if root is not None:
            try:
                root.after(0, self._sync_labels)
            except Exception:
                pass

    def close(self) -> None:
        with self._lock:
            root = self._root
            self._alive = False
            self._root = None
        if root is not None:
            try:
                root.after(0, root.destroy)
            except Exception:
                pass

    def _bring_to_front(self) -> None:
        if self._root is None:
            return
        try:
            self._root.deiconify()
            self._root.lift()
            self._root.attributes("-topmost", True)
            self._root.after(220, lambda: self._root and self._root.attributes("-topmost", False))
            self._root.focus_force()
            self._sync_labels()
        except Exception:
            pass

    def _make_btn(self, parent, text: str, command: Callable[[], None], *, primary: bool = False, danger: bool = False):
        import tkinter as tk

        bg = _FG if primary else (_RED if danger else _SURFACE)
        fg = _BG if primary else _FG
        act_bg = "#e4e4e7" if primary else ("#dc2626" if danger else _HOVER)
        btn = tk.Button(
            parent,
            text=text,
            command=lambda: threading.Thread(target=command, daemon=True).start(),
            bg=bg,
            fg=fg,
            activebackground=act_bg,
            activeforeground=fg,
            relief="flat",
            bd=0,
            highlightthickness=1,
            highlightbackground=_BORDER,
            font=("Segoe UI", 10, "bold" if primary else "normal"),
            cursor="hand2",
            padx=12,
            pady=8,
        )
        return btn

    def _sync_labels(self) -> None:
        if not self._widgets:
            return
        paired = self.cfg.is_paired()
        focus_on = self._is_focus_active()
        clip_on = bool(self.cfg.clipboard_watch)

        st_lbl = self._widgets.get("status")
        if st_lbl:
            st_lbl.config(
                text=f"● متصل بحساب A3MELY ({self.cfg.device_name})" if paired else "● غير مربوط — اضغط ربط الحساب",
                fg=_GREEN if paired else _AMBER,
            )
        act_lbl = self._widgets.get("activity")
        if act_lbl:
            act_lbl.config(text=self._last_activity)
        f_btn = self._widgets.get("focus_btn")
        if f_btn:
            f_btn.config(text="🎯 إيقاف وضع التركيز" if focus_on else "🎯 وضع التركيز (25 دقيقة)")
        c_btn = self._widgets.get("clip_btn")
        if c_btn:
            c_btn.config(text="📋 مراقب الحافظة: مفعّل ✓" if clip_on else "📋 مراقب الحافظة: متوقف")
        u_btn = self._widgets.get("update_btn")
        if u_btn:
            u_btn.config(text=self._get_update_label())

    def _run_tk(self) -> None:
        try:
            import tkinter as tk
        except Exception:
            with self._lock:
                self._alive = False
            return

        root = tk.Tk()
        with self._lock:
            self._root = root
        apply_window_icon(root)
        root.title(f"A3MELY | اعملي — لوحة تحكم الكمبيوتر (v{PC_AGENT_VERSION_NAME})")
        root.configure(bg=_BG)
        root.resizable(False, False)

        w, h = 470, 510
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        root.geometry(f"{w}x{h}+{max(40, (sw - w) // 2)}+{max(40, (sh - h) // 2)}")

        def _hide_to_tray() -> None:
            try:
                root.withdraw()
            except Exception:
                pass

        root.protocol("WM_DELETE_WINDOW", _hide_to_tray)

        # Header
        hdr = tk.Frame(root, bg=_SURFACE, padx=18, pady=14, highlightthickness=1, highlightbackground=_BORDER)
        hdr.pack(fill="x", padx=16, pady=(16, 10))

        top_row = tk.Frame(hdr, bg=_SURFACE)
        top_row.pack(fill="x")
        tk.Label(top_row, text="A3MELY | اعملي", bg=_SURFACE, fg=_FG, font=("Segoe UI", 14, "bold")).pack(side="right")
        tk.Label(top_row, text=f"v{PC_AGENT_VERSION_NAME}", bg=_BORDER, fg=_MUTED, font=("Segoe UI", 9, "bold"), padx=8, pady=2).pack(side="left")

        status_lbl = tk.Label(hdr, text="", bg=_SURFACE, fg=_GREEN, font=("Segoe UI", 10, "bold"), anchor="e")
        status_lbl.pack(fill="x", pady=(6, 2))
        act_lbl = tk.Label(hdr, text="", bg=_SURFACE, fg=_MUTED, font=("Segoe UI", 9), anchor="e", wraplength=410, justify="right")
        act_lbl.pack(fill="x")
        self._widgets["status"] = status_lbl
        self._widgets["activity"] = act_lbl

        # Primary CTA: Open A3MELY Web App / Voice Call
        cta_row = tk.Frame(root, bg=_BG)
        cta_row.pack(fill="x", padx=16, pady=(0, 10))
        self._make_btn(
            cta_row,
            "🌐 فتح تطبيق اعملي والمكالمة الصوتية",
            lambda: webbrowser.open(_WEB_APP_URL),
            primary=True,
        ).pack(fill="x")

        # Controls Grid (2 columns)
        grid = tk.Frame(root, bg=_BG)
        grid.pack(fill="x", padx=16, pady=(0, 10))
        grid.columnconfigure(0, weight=1, uniform="g")
        grid.columnconfigure(1, weight=1, uniform="g")

        btn_specs = [
            ("👁️ تحليل الشاشة الآن", self._on_copilot, None),
            ("🎯 وضع التركيز (25 دقيقة)", self._on_toggle_focus, "focus_btn"),
            ("📋 مراقب الحافظة", self._on_toggle_clipboard, "clip_btn"),
            ("📤 إرسال ملف فوري", self._on_send_file, None),
            ("📂 فولدر التنزيلات", self._on_open_drops, None),
            ("📁 فولدر مساحة العمل", self._on_pick_workspace, None),
        ]
        for idx, (lbl, fn, key) in enumerate(btn_specs):
            b = self._make_btn(grid, lbl, fn)
            b.grid(row=idx // 2, column=1 - (idx % 2), sticky="ew", padx=4, pady=4)
            if key:
                self._widgets[key] = b

        # Quick Media Controls Strip
        media_box = tk.Frame(root, bg=_SURFACE, padx=10, pady=10, highlightthickness=1, highlightbackground=_BORDER)
        media_box.pack(fill="x", padx=16, pady=(0, 10))
        tk.Label(media_box, text="تحكم سريع في الصوت والميديا", bg=_SURFACE, fg=_MUTED, font=("Segoe UI", 9, "bold"), anchor="e").pack(fill="x", pady=(0, 6))
        m_row = tk.Frame(media_box, bg=_SURFACE)
        m_row.pack(fill="x")
        for label, cmd in (("🔇 كتم", "mute"), ("🔉 خفض", "vol_down"), ("🔊 رفع", "vol_up"), ("⏭️ التالي", "next"), ("⏯️ تشغيل", "play_pause")):
            b = self._make_btn(m_row, label, lambda c=cmd: control_pc_media(c))
            b.pack(side="left", expand=True, fill="x", padx=2)

        # Footer: Pairing, Updates, Minimize, Exit
        foot = tk.Frame(root, bg=_BG)
        foot.pack(fill="x", padx=16, pady=(4, 14))
        foot.columnconfigure(0, weight=1)
        foot.columnconfigure(1, weight=1)

        self._make_btn(foot, "🔗 ربط / تغيير الحساب", self._on_pair).grid(row=0, column=1, sticky="ew", padx=4, pady=3)
        upd_btn = self._make_btn(foot, "⬆️ التحقق من التحديثات", self._on_update)
        upd_btn.grid(row=0, column=0, sticky="ew", padx=4, pady=3)
        self._widgets["update_btn"] = upd_btn

        self._make_btn(foot, "إخفاء في الخلفية", _hide_to_tray).grid(row=1, column=1, sticky="ew", padx=4, pady=3)
        self._make_btn(foot, "خروج نهائي", self._on_quit, danger=True).grid(row=1, column=0, sticky="ew", padx=4, pady=3)

        self._sync_labels()
        self._bring_to_front()
        try:
            root.mainloop()
        finally:
            with self._lock:
                self._alive = False
                self._root = None
                self._widgets = {}
