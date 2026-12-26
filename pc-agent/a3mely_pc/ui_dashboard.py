"""Minimal Desktop Companion Window for A3MELY PC — exact A3MELY Web App Light identity.

Zero clutter: live connection status, 1-click launch of https://a3mely-ai.vercel.app/,
workspace/downloads folder access, account pairing/unpairing, and fast updates.
"""
from __future__ import annotations

import threading
import webbrowser
from typing import Callable

from a3mely_pc import PC_AGENT_VERSION_NAME
from a3mely_pc.config import AgentConfig
from a3mely_pc.ui_dialogs import apply_window_icon, asset_path
from a3mely_pc.ui_modals import open_pairing_modal, open_update_modal

_WEB_APP_URL = "https://a3mely-ai.vercel.app/"

# Exact A3MELY Web App tokens (web-app/css/tokens.css)
_BG = "#FFFFFF"
_SURFACE = "#F9F9FB"
_SUBTLE = "#F3F4F6"
_HOVER = "#ECEEF2"
_BORDER = "#E5E7EB"
_BORDER_STRONG = "#D1D5DB"
_PRIMARY = "#18181B"
_PRIMARY_HOVER = "#27272A"
_TEXT = "#111827"
_MUTED = "#6B7280"
_OK_BG = "#ECFDF5"
_OK_FG = "#059669"
_WARN_BG = "#FFFBEB"
_WARN_FG = "#B45309"
_DANGER_BG = "#FEF2F2"
_DANGER_FG = "#DC2626"
_DANGER_BORDER = "#FECACA"


class PcDashboardWindow:
    """Clean, minimal Tkinter companion window styled identically to https://a3mely-ai.vercel.app/."""

    def __init__(
        self,
        cfg: AgentConfig,
        *,
        on_pair: Callable[[], None],
        on_pair_submit: Callable[[str], tuple[bool, str]] | None = None,
        on_toggle_hud: Callable[[], None] | None = None,
        on_copilot: Callable[[], None] | None = None,
        on_toggle_focus: Callable[[], None] | None = None,
        on_toggle_clipboard: Callable[[], None] | None = None,
        on_send_file: Callable[[], None] | None = None,
        on_open_drops: Callable[[], None],
        on_pick_workspace: Callable[[], None],
        on_update: Callable[[], None],
        on_quit: Callable[[], None],
        is_focus_active: Callable[[], bool] | None = None,
        get_update_label: Callable[[], str],
    ) -> None:
        self.cfg = cfg
        self._on_pair = on_pair
        self._on_pair_submit = on_pair_submit
        self._on_toggle_hud = on_toggle_hud
        self._on_open_drops = on_open_drops
        self._on_pick_workspace = on_pick_workspace
        self._on_update = on_update
        self._on_quit = on_quit
        self._get_update_label = get_update_label

        self._lock = threading.Lock()
        self._root = None
        self._alive = False
        self._logo_img = None
        self._last_activity = "جاهز لتنفيذ أوامرك من التطبيق والمكالمة الصوتية"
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
            self._root.after(200, lambda: self._root and self._root.attributes("-topmost", False))
            self._root.focus_force()
            self._sync_labels()
        except Exception:
            pass

    def _make_btn(self, parent, text: str, command: Callable[[], None], *, variant: str = "secondary", pady: int = 8):
        import tkinter as tk

        if variant == "primary":
            bg, fg, hov, bdr = _PRIMARY, "#FFFFFF", _PRIMARY_HOVER, _PRIMARY
        elif variant == "danger":
            bg, fg, hov, bdr = _DANGER_BG, _DANGER_FG, "#FEE2E2", _DANGER_BORDER
        elif variant == "subtle":
            bg, fg, hov, bdr = _SUBTLE, _TEXT, _HOVER, _BORDER
        else:
            bg, fg, hov, bdr = _SURFACE, _TEXT, _HOVER, _BORDER_STRONG

        btn = tk.Button(
            parent,
            text=text,
            command=lambda: threading.Thread(target=command, daemon=True).start(),
            bg=bg,
            fg=fg,
            activebackground=hov,
            activeforeground=fg,
            relief="flat",
            bd=0,
            highlightthickness=1,
            highlightbackground=bdr,
            font=("Segoe UI", 9, "bold" if variant == "primary" else "normal"),
            cursor="hand2",
            padx=12,
            pady=pady,
        )
        btn.bind("<Enter>", lambda _e: btn.configure(bg=hov))
        btn.bind("<Leave>", lambda _e: btn.configure(bg=bg))
        return btn

    def _sync_labels(self) -> None:
        if not self._widgets:
            return
        paired = self.cfg.is_paired()
        badge = self._widgets.get("badge")
        if badge:
            badge.config(
                text="متصل" if paired else "غير مربوط",
                bg=_OK_BG if paired else _WARN_BG,
                fg=_OK_FG if paired else _WARN_FG,
            )
        dev_lbl = self._widgets.get("dev_name")
        if dev_lbl:
            dev_lbl.config(text=str(self.cfg.device_name or "") if paired else "")
        act_lbl = self._widgets.get("activity")
        if act_lbl:
            act_lbl.config(text=self._last_activity)
        u_btn = self._widgets.get("update_btn")
        if u_btn:
            u_btn.config(text=self._get_update_label())

    def _load_logo(self):
        try:
            from PIL import Image, ImageTk

            png = asset_path("a3mely_icon.png")
            if png.is_file():
                im = Image.open(png).convert("RGBA").resize((26, 26), Image.Resampling.LANCZOS)
                return ImageTk.PhotoImage(im)
        except Exception:
            pass
        return None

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
        root.title("A3MELY | اعملي")
        root.configure(bg=_BG)
        root.resizable(False, False)

        def _hide_to_tray() -> None:
            try:
                root.withdraw()
            except Exception:
                pass

        root.protocol("WM_DELETE_WINDOW", _hide_to_tray)

        # Clean Top Brand Header
        topbar = tk.Frame(root, bg=_BG, padx=20, pady=14)
        topbar.pack(fill="x")

        brand_right = tk.Frame(topbar, bg=_BG)
        brand_right.pack(side="right")
        self._logo_img = self._load_logo()
        if self._logo_img is not None:
            tk.Label(brand_right, image=self._logo_img, bg=_BG).pack(side="right", padx=(8, 0))
        tk.Label(brand_right, text="A3MELY", bg=_BG, fg=_TEXT, font=("Segoe UI", 12, "bold")).pack(side="right")

        tk.Label(
            topbar,
            text=f"v{PC_AGENT_VERSION_NAME}",
            bg=_SUBTLE,
            fg=_MUTED,
            font=("Segoe UI", 8, "bold"),
            padx=8,
            pady=3,
        ).pack(side="left")

        tk.Frame(root, bg=_BORDER, height=1).pack(fill="x")

        body = tk.Frame(root, bg=_BG, padx=20, pady=18)
        body.pack(fill="both", expand=True)

        # Status Card
        card = tk.Frame(body, bg=_SURFACE, padx=14, pady=12, highlightthickness=1, highlightbackground=_BORDER)
        card.pack(fill="x", pady=(0, 14))

        row_st = tk.Frame(card, bg=_SURFACE)
        row_st.pack(fill="x")
        badge = tk.Label(row_st, text="", bg=_OK_BG, fg=_OK_FG, font=("Segoe UI", 9, "bold"), padx=10, pady=3)
        badge.pack(side="right")
        dev_lbl = tk.Label(row_st, text="", bg=_SURFACE, fg=_MUTED, font=("Segoe UI", 9))
        dev_lbl.pack(side="left")

        act_lbl = tk.Label(
            card,
            text="",
            bg=_SURFACE,
            fg=_MUTED,
            font=("Segoe UI", 9),
            anchor="e",
            justify="right",
            wraplength=360,
        )
        act_lbl.pack(fill="x", pady=(8, 0))
        self._widgets["badge"] = badge
        self._widgets["dev_name"] = dev_lbl
        self._widgets["activity"] = act_lbl

        # Primary CTA -> Toggle Floating Desktop Pill OR Open Web App
        cta_row = tk.Frame(body, bg=_BG)
        cta_row.pack(fill="x", pady=(0, 12))
        cta_row.columnconfigure(0, weight=1, uniform="c")
        cta_row.columnconfigure(1, weight=1, uniform="c")
        self._make_btn(
            cta_row,
            "فتح تطبيق اعملي",
            lambda: webbrowser.open(_WEB_APP_URL),
            variant="primary",
            pady=9,
        ).grid(row=0, column=1, sticky="ew", padx=(4, 0))
        if self._on_toggle_hud:
            self._make_btn(
                cta_row,
                "الشريط العائم",
                self._on_toggle_hud,
                variant="secondary",
                pady=9,
            ).grid(row=0, column=0, sticky="ew", padx=(0, 4))

        # Essential Workspace & Downloads Row (only what actually matters on PC)
        folders = tk.Frame(body, bg=_BG)
        folders.pack(fill="x", pady=(0, 14))
        folders.columnconfigure(0, weight=1, uniform="d")
        folders.columnconfigure(1, weight=1, uniform="d")
        self._make_btn(folders, "فولدر التنزيلات", self._on_open_drops, variant="secondary", pady=7).grid(
            row=0, column=1, sticky="ew", padx=(4, 0)
        )
        self._make_btn(folders, "فولدر مساحة العمل", self._on_pick_workspace, variant="secondary", pady=7).grid(
            row=0, column=0, sticky="ew", padx=(0, 4)
        )

        tk.Frame(body, bg=_BORDER, height=1).pack(fill="x", pady=(0, 12))

        # Account, Updates & Window Controls
        foot = tk.Frame(body, bg=_BG)
        foot.pack(fill="x")
        foot.columnconfigure(0, weight=1, uniform="f")
        foot.columnconfigure(1, weight=1, uniform="f")

        def _open_pair_here() -> None:
            if self._on_pair_submit is not None:
                root.after(
                    0,
                    lambda: open_pairing_modal(
                        root,
                        self.cfg,
                        on_submit=self._on_pair_submit,
                        on_changed=self._sync_labels,
                    ),
                )
            else:
                self._on_pair()

        def _open_update_here() -> None:
            root.after(0, lambda: open_update_modal(root, on_shutdown=self._on_quit))

        self._make_btn(foot, "ربط / تغيير الحساب", _open_pair_here, variant="secondary", pady=7).grid(
            row=0, column=1, sticky="ew", padx=(4, 0), pady=(0, 6)
        )
        upd_btn = self._make_btn(foot, "التحقق من التحديثات", _open_update_here, variant="secondary", pady=7)
        upd_btn.grid(row=0, column=0, sticky="ew", padx=(0, 4), pady=(0, 6))
        self._widgets["update_btn"] = upd_btn

        self._make_btn(foot, "إخفاء في الخلفية", _hide_to_tray, variant="subtle", pady=7).grid(
            row=1, column=1, sticky="ew", padx=(4, 0)
        )
        self._make_btn(foot, "خروج نهائي", self._on_quit, variant="danger", pady=7).grid(
            row=1, column=0, sticky="ew", padx=(0, 4)
        )

        self._sync_labels()
        root.update_idletasks()
        w = max(416, root.winfo_reqwidth())
        h = root.winfo_reqheight() + 6
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        root.geometry(f"{w}x{h}+{max(40, (sw - w) // 2)}+{max(40, (sh - h) // 2)}")
        self._bring_to_front()
        try:
            root.mainloop()
        finally:
            with self._lock:
                self._alive = False
                self._root = None
                self._widgets = {}
                self._logo_img = None
