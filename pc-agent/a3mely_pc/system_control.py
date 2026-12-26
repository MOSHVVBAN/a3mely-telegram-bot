"""Safe user-mode Windows session/power controls, Non-Admin Focus Mode guard, and Instant Drop saver.

SECURITY INVARIANT:
- Runs strictly with standard user privileges (zero UAC elevation, zero DLL injection).
- Focus Mode monitors foreground browser window titles via standard `GetForegroundWindow` +
  `GetWindowTextW` and minimizes distracting windows gently without modifying system files.
"""
from __future__ import annotations

import base64
import ctypes
import re
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable

from a3mely_pc.screen_capture import get_active_window_title

IS_WINDOWS = sys.platform == "win32"

DEFAULT_DISTRACTION_KEYWORDS = (
    "youtube", "facebook", "instagram", "tiktok", "twitter", "x.com",
    "reddit", "netflix", "twitch", "snapchat", "9gag", "shahid", "watch it",
)
_BROWSER_CUES = ("chrome", "edge", "firefox", "brave", "opera", "vivaldi", "arc")
_MAX_DROP_BYTES = 10_000_000
_DANGEROUS_DROP_EXTS = frozenset({
    ".exe", ".bat", ".cmd", ".ps1", ".vbs", ".vbe", ".js", ".jse",
    ".scr", ".pif", ".com", ".msi", ".msp", ".hta", ".lnk", ".reg", ".wsf",
})


def lock_screen() -> tuple[bool, str]:
    if not IS_WINDOWS:
        return False, "أمر قفل الشاشة مدعوم على ويندوز فقط."
    ok = bool(ctypes.windll.user32.LockWorkStation())
    return (True, "تم قفل شاشة الكمبيوتر فوراً 🔒") if ok else (False, "تعذر قفل الشاشة حالياً.")


def schedule_power_action(action: str, delay_minutes: int = 0) -> tuple[bool, str]:
    act = (action or "").strip().lower()
    delay_sec = max(0, min(int(delay_minutes or 0), 720)) * 60
    if not IS_WINDOWS:
        return False, f"أمر الطاقة ({act}) مدعوم على ويندوز فقط."

    if act == "cancel_power":
        subprocess.run(["shutdown", "/a"], check=False, creationflags=0x08000000)
        return True, "تم إلغاء أي إغلاق أو إعادة تشغيل مجدولة على الكمبيوتر ✅"

    if act == "shutdown":
        subprocess.run(["shutdown", "/s", "/t", str(delay_sec)], check=False, creationflags=0x08000000)
        if delay_sec == 0:
            return True, "جاري إغلاق الكمبيوتر (Shutdown) الآن ⏻"
        return True, f"تم جدولة إغلاق الكمبيوتر بعد {delay_sec // 60} دقيقة ⏳"

    if act == "restart":
        subprocess.run(["shutdown", "/r", "/t", str(delay_sec)], check=False, creationflags=0x08000000)
        if delay_sec == 0:
            return True, "جاري إعادة تشغيل الكمبيوتر الآن 🔄"
        return True, f"تم جدولة إعادة تشغيل الكمبيوتر بعد {delay_sec // 60} دقيقة ⏳"

    if act == "sleep":
        def _do_sleep():
            if delay_sec > 0:
                time.sleep(delay_sec)
            try:
                ctypes.windll.powrprof.SetSuspendState(0, 1, 0)
            except Exception:
                pass

        threading.Thread(target=_do_sleep, daemon=True).start()
        if delay_sec == 0:
            return True, "تم وضع الكمبيوتر في وضع السكون (Sleep) 🌙"
        return True, f"تم جدولة وضع السكون (Sleep) بعد {delay_sec // 60} دقيقة 🌙"

    return False, f"أمر طاقة غير معروف: {act}"


def get_battery_pct() -> int:
    if not IS_WINDOWS:
        return -1
    try:
        class _PowerStatus(ctypes.Structure):
            _fields_ = [
                ("ACLineStatus", ctypes.c_byte),
                ("BatteryFlag", ctypes.c_byte),
                ("BatteryLifePercent", ctypes.c_byte),
                ("SystemStatusFlag", ctypes.c_byte),
                ("BatteryLifeTime", ctypes.c_ulong),
                ("BatteryFullLifeTime", ctypes.c_ulong),
            ]

        st = _PowerStatus()
        if ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(st)):
            pct = int(st.BatteryLifePercent)
            return pct if 0 <= pct <= 100 else -1
    except Exception:
        pass
    return -1


def sanitize_filename(name: str, default: str = "a3mely_drop.bin") -> str:
    base = Path(name or "").name.strip()
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", base).strip(". ")
    return base[:110] or default


def save_instant_drop_item(item: dict[str, Any], drop_dir: str | Path) -> Path | None:
    """Save an incoming Telegram/Mobile Instant Drop file, photo, link, or note into `Downloads/A3mely`."""
    target_dir = Path(drop_dir).expanduser().resolve()
    target_dir.mkdir(parents=True, exist_ok=True)

    file_b64 = str(item.get("file_b64") or "")
    url_str = str(item.get("url") or "").strip()
    text_str = str(item.get("text") or "").strip()
    ts_tag = time.strftime("%Y%m%d_%H%M%S")

    if file_b64:
        if len(file_b64) > 14_000_000:
            raise ValueError("حجم الملف المستلم يتجاوز الحد الآمن (10 MB).")
        raw = base64.b64decode(file_b64)
        if len(raw) > _MAX_DROP_BYTES:
            raise ValueError("حجم الملف المستلم يتجاوز الحد الآمن (10 MB).")
        fname = sanitize_filename(str(item.get("filename") or ""), default=f"drop_{ts_tag}.bin")
        if Path(fname).suffix.lower() in _DANGEROUS_DROP_EXTS:
            fname = f"{fname}.download"
        dest = target_dir / fname
        if dest.exists():
            dest = target_dir / f"{dest.stem}_{ts_tag}{dest.suffix}"
        dest.write_bytes(raw)
        return dest

    if url_str:
        from a3mely_pc.pc_web_and_media import validate_http_url

        safe_url = validate_http_url(url_str)
        fname = sanitize_filename(str(item.get("filename") or f"link_{ts_tag}.url"), default=f"link_{ts_tag}.url")
        if not fname.lower().endswith(".url"):
            fname += ".url"
        dest = target_dir / fname
        dest.write_text(f"[InternetShortcut]\nURL={safe_url}\n", encoding="utf-8")
        return dest

    if text_str:
        fname = sanitize_filename(str(item.get("filename") or f"note_{ts_tag}.txt"), default=f"note_{ts_tag}.txt")
        if not fname.lower().endswith((".txt", ".md")):
            fname += ".txt"
        dest = target_dir / fname
        dest.write_text(text_str, encoding="utf-8")
        return dest

    return None


class FocusModeGuard:
    """Standard user-mode distraction guard during Unified Focus Mode (zero admin / zero hooks)."""

    def __init__(self, on_distraction: Callable[[str], None] | None = None) -> None:
        self._on_distraction = on_distraction
        self._until_ts: int = 0
        self._blocked: tuple[str, ...] = DEFAULT_DISTRACTION_KEYWORDS
        self._stop = threading.Event()
        self._last_nudge_ts: float = 0.0
        self._thread: threading.Thread | None = None

    @property
    def until_ts(self) -> int:
        return self._until_ts if self._until_ts > int(time.time()) else 0

    @property
    def is_active(self) -> bool:
        return self.until_ts > 0

    def activate(self, minutes: int, extra_sites: list[str] | None = None) -> int:
        mins = max(1, min(int(minutes or 30), 240))
        self._until_ts = int(time.time()) + mins * 60
        merged = list(DEFAULT_DISTRACTION_KEYWORDS)
        for s in extra_sites or []:
            clean = str(s).strip().lower().replace("https://", "").replace("http://", "").split("/")[0]
            if clean and clean not in merged:
                merged.append(clean)
        self._blocked = tuple(merged)
        self._ensure_thread()
        return self._until_ts

    def deactivate(self) -> None:
        self._until_ts = 0

    def stop(self) -> None:
        self._stop.set()

    def is_distracting_window(self, window_title: str) -> str | None:
        low = (window_title or "").lower()
        if not low:
            return None
        is_browser = any(b in low for b in _BROWSER_CUES)
        for site in self._blocked:
            if site in low and (is_browser or site in ("youtube", "tiktok", "netflix", "twitch", "facebook")):
                return site
        return None

    def _ensure_thread(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._loop, name="A3MELY-FocusGuard", daemon=True)
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            if self.is_active and IS_WINDOWS:
                title = get_active_window_title()
                hit = self.is_distracting_window(title)
                if hit:
                    try:
                        user32 = ctypes.windll.user32
                        hwnd = user32.GetForegroundWindow()
                        if hwnd:
                            user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE (gentle, non-destructive!)
                    except Exception:
                        pass
                    now = time.monotonic()
                    if self._on_distraction and (now - self._last_nudge_ts) > 8.0:
                        self._last_nudge_ts = now
                        try:
                            self._on_distraction(hit)
                        except Exception:
                            pass
            time.sleep(1.5)
