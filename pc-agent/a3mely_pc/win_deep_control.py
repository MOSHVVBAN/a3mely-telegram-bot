"""Deep User-Mode Windows Controls: Brightness, Window Management, Live System Stats & Active Window Capture.

SECURITY INVARIANT:
- 100% standard user-mode Win32 APIs + read/write WMI brightness (zero UAC, zero hooks, zero DLL injection).
- Strictly < 300 lines.
"""
from __future__ import annotations

import base64
import ctypes
import io
import os
import subprocess
import sys
import time
from typing import Any

from a3mely_pc.app_discovery import normalize_app_text
from a3mely_pc.screen_capture import get_active_window_title

IS_WINDOWS = sys.platform == "win32"


def control_pc_brightness(
    action: str = "get",
    level: int | None = None,
    step: int = 15,
) -> tuple[bool, str, dict[str, Any]]:
    """Get or set Windows display brightness (0–100%) using standard WMI monitor methods."""
    act = (action or "get").strip().lower()
    if not IS_WINDOWS:
        return False, "التحكم في سطوع الشاشة متاح على Windows فقط.", {}

    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    def _get_cur() -> int | None:
        res = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-WindowStyle",
                "Hidden",
                "-Command",
                "(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness | Select-Object -First 1).CurrentBrightness",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=flags,
        )
        txt = (res.stdout or "").strip()
        return int(txt) if txt.isdigit() else None

    try:
        cur = _get_cur()
        if act == "get":
            if cur is None:
                return False, "الشاشة الحالية لا تدعم قراءة السطوع برمجياً (شاشة خارجية).", {}
            return True, f"سطوع الشاشة الحالي هو {cur}%.", {"brightness": cur}

        if act in ("set", "set_brightness") and level is not None:
            target = max(0, min(100, int(level)))
        elif act in ("up", "brightness_up", "increase"):
            base = cur if cur is not None else 50
            target = max(0, min(100, base + max(5, min(50, int(step or 15)))))
        elif act in ("down", "brightness_down", "decrease"):
            base = cur if cur is not None else 50
            target = max(0, min(100, base - max(5, min(50, int(step or 15)))))
        else:
            return False, f"أمر سطوع غير معروف: {act}", {}

        ps = (
            f"(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods | Select-Object -First 1)"
            f" | Invoke-CimMethod -MethodName WmiSetBrightness -Arguments @{{Timeout=1; Brightness={target}}}"
        )
        res = subprocess.run(
            ["powershell.exe", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps],
            capture_output=True,
            text=True,
            timeout=6,
            creationflags=flags,
        )
        if res.returncode != 0:
            return False, "تعذر تعديل سطوع الشاشة (قد تكون شاشة خارجية لا تدعم WMI).", {}
        return True, f"تم ضبط سطوع الشاشة على {target}% ☀️", {"brightness": target}
    except Exception as exc:
        return False, f"تعذر التحكم في السطوع: {exc}", {}


def _find_window_by_query(query: str) -> tuple[int, str]:
    """Find the first visible top-level window matching `query` (excluding this process if possible)."""
    if not IS_WINDOWS:
        return 0, ""
    q = normalize_app_text(query)
    if not q:
        hwnd = int(ctypes.windll.user32.GetForegroundWindow() or 0)
        return hwnd, get_active_window_title()

    user32 = ctypes.windll.user32
    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    found: list[tuple[int, str]] = []

    def _cb(hwnd, _lp):
        if user32.IsWindowVisible(hwnd):
            ln = user32.GetWindowTextLengthW(hwnd)
            if ln > 0:
                buf = ctypes.create_unicode_buffer(ln + 1)
                user32.GetWindowTextW(hwnd, buf, ln + 1)
                title = buf.value.strip()
                if title and q in normalize_app_text(title):
                    found.append((int(hwnd), title))
                    return False
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    return found[0] if found else (0, "")


def _get_work_area() -> tuple[int, int, int, int]:
    from ctypes import wintypes

    rect = wintypes.RECT()
    SPI_GETWORKAREA = 0x0030
    if ctypes.windll.user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
        return rect.left, rect.top, rect.right, rect.bottom
    sw = int(ctypes.windll.user32.GetSystemMetrics(0) or 1366)
    sh = int(ctypes.windll.user32.GetSystemMetrics(1) or 768)
    return 0, 0, sw, sh - 40


def control_pc_window(action: str, query: str = "") -> tuple[bool, str, dict[str, Any]]:
    """Manage Windows desktop windows: minimize_all, minimize, maximize, restore, focus, snap_left/right, pin/unpin."""
    act = (action or "").strip().lower()
    if not IS_WINDOWS:
        return False, "إدارة النوافذ متاحة على Windows فقط.", {}

    user32 = ctypes.windll.user32
    SW_MINIMIZE, SW_MAXIMIZE, SW_RESTORE = 6, 3, 9

    if act in ("minimize_all", "show_desktop"):
        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        my_pid = os.getpid()
        count = 0

        def _min_cb(hwnd, _lp):
            nonlocal count
            if user32.IsWindowVisible(hwnd):
                ln = user32.GetWindowTextLengthW(hwnd)
                if ln > 0:
                    pid = ctypes.c_ulong(0)
                    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                    if pid.value != my_pid:
                        buf = ctypes.create_unicode_buffer(ln + 1)
                        user32.GetWindowTextW(hwnd, buf, ln + 1)
                        t = buf.value.strip()
                        if t and t not in ("Program Manager", "Windows Input Experience"):
                            user32.ShowWindow(hwnd, SW_MINIMIZE)
                            count += 1
            return True

        user32.EnumWindows(WNDENUMPROC(_min_cb), 0)
        return True, f"تم تصغير {count} نافذة وعرض سطح المكتب 🖥️", {"minimized": count}

    hwnd, title = _find_window_by_query(query)
    if not hwnd:
        return False, f"ملقتش نافذة مفتوحة باسم «{query}»." if query else "مفيش نافذة نشطة حالياً.", {}

    lbl = title[:60] or "النافذة الحالية"
    if act == "minimize":
        user32.ShowWindow(hwnd, SW_MINIMIZE)
        return True, f"تم تصغير «{lbl}».", {"window": lbl, "action": act}
    if act == "maximize":
        user32.ShowWindow(hwnd, SW_MAXIMIZE)
        return True, f"تم تكبير «{lbl}».", {"window": lbl, "action": act}
    if act == "restore":
        user32.ShowWindow(hwnd, SW_RESTORE)
        return True, f"تم استعادة حجم «{lbl}».", {"window": lbl, "action": act}
    if act in ("focus", "switch"):
        user32.ShowWindow(hwnd, SW_RESTORE)
        user32.SetForegroundWindow(hwnd)
        return True, f"تم الانتقال إلى نافذة «{lbl}».", {"window": lbl, "action": "focus"}
    if act in ("snap_left", "snap_right"):
        left, top, right, bottom = _get_work_area()
        half_w = max(320, (right - left) // 2)
        h = max(240, bottom - top)
        x = left if act == "snap_left" else left + half_w
        user32.ShowWindow(hwnd, SW_RESTORE)
        user32.MoveWindow(hwnd, x, top, half_w, h, True)
        side = "اليسار" if act == "snap_left" else "اليمين"
        return True, f"تم تثبيت «{lbl}» في نصف الشاشة ({side}).", {"window": lbl, "action": act}
    if act in ("pin", "always_on_top", "unpin"):
        HWND_TOPMOST = ctypes.c_void_p(-1)
        HWND_NOTOPMOST = ctypes.c_void_p(-2)
        SWP_NOMOVE, SWP_NOSIZE = 0x0002, 0x0001
        pin = act != "unpin"
        user32.SetWindowPos(hwnd, HWND_TOPMOST if pin else HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE)
        return True, (f"تم تثبيت «{lbl}» فوق كل النوافذ 📌" if pin else f"تم إلغاء تثبيت «{lbl}»."), {"window": lbl, "pinned": pin}

    return False, f"أمر نوافذ غير معروف: {act}", {}


def get_pc_system_stats() -> dict[str, Any]:
    """Read live CPU %, RAM, Disk (C:), Battery, and Uptime via pure Win32 ctypes (zero psutil)."""
    stats: dict[str, Any] = {
        "cpu_pct": -1.0,
        "ram_used_gb": 0.0,
        "ram_total_gb": 0.0,
        "ram_pct": 0,
        "disk_free_gb": 0.0,
        "disk_total_gb": 0.0,
        "disk_pct": 0,
        "battery_pct": -1,
        "ac_plugged": None,
        "uptime_hours": 0.0,
    }
    if not IS_WINDOWS:
        return stats
    try:
        kernel32 = ctypes.windll.kernel32

        class _MemStatusEx(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        mem = _MemStatusEx()
        mem.dwLength = ctypes.sizeof(_MemStatusEx)
        if kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
            tot_gb = mem.ullTotalPhys / (1024**3)
            used_gb = (mem.ullTotalPhys - mem.ullAvailPhys) / (1024**3)
            stats["ram_total_gb"] = round(tot_gb, 1)
            stats["ram_used_gb"] = round(used_gb, 1)
            stats["ram_pct"] = int(mem.dwMemoryLoad)

        free_b, total_b = ctypes.c_ulonglong(0), ctypes.c_ulonglong(0)
        if kernel32.GetDiskFreeSpaceExW("C:\\", None, ctypes.byref(total_b), ctypes.byref(free_b)):
            if total_b.value > 0:
                stats["disk_total_gb"] = round(total_b.value / (1024**3), 1)
                stats["disk_free_gb"] = round(free_b.value / (1024**3), 1)
                stats["disk_pct"] = int(round((1.0 - free_b.value / total_b.value) * 100))

        class _FileTime(ctypes.Structure):
            _fields_ = [("dwLowDateTime", ctypes.c_ulong), ("dwHighDateTime", ctypes.c_ulong)]

        def _ft_int(ft: _FileTime) -> int:
            return (ft.dwHighDateTime << 32) | ft.dwLowDateTime

        i1, k1, u1 = _FileTime(), _FileTime(), _FileTime()
        i2, k2, u2 = _FileTime(), _FileTime(), _FileTime()
        if kernel32.GetSystemTimes(ctypes.byref(i1), ctypes.byref(k1), ctypes.byref(u1)):
            time.sleep(0.12)
            if kernel32.GetSystemTimes(ctypes.byref(i2), ctypes.byref(k2), ctypes.byref(u2)):
                di = _ft_int(i2) - _ft_int(i1)
                dt = (_ft_int(k2) - _ft_int(k1)) + (_ft_int(u2) - _ft_int(u1))
                if dt > 0:
                    stats["cpu_pct"] = round(max(0.0, min(100.0, (1.0 - di / dt) * 100.0)), 1)

        class _PowerStatus(ctypes.Structure):
            _fields_ = [
                ("ACLineStatus", ctypes.c_byte),
                ("BatteryFlag", ctypes.c_byte),
                ("BatteryLifePercent", ctypes.c_byte),
                ("SystemStatusFlag", ctypes.c_byte),
                ("BatteryLifeTime", ctypes.c_ulong),
                ("BatteryFullLifeTime", ctypes.c_ulong),
            ]

        ps = _PowerStatus()
        if kernel32.GetSystemPowerStatus(ctypes.byref(ps)):
            if 0 <= int(ps.BatteryLifePercent) <= 100:
                stats["battery_pct"] = int(ps.BatteryLifePercent)
            if ps.ACLineStatus in (0, 1):
                stats["ac_plugged"] = bool(ps.ACLineStatus == 1)

        stats["uptime_hours"] = round(int(kernel32.GetTickCount64()) / 3_600_000.0, 1)
    except Exception:
        pass
    return stats


def capture_active_window_b64(quality: int = 75, max_width: int = 1600) -> tuple[bool, str, dict[str, Any]]:
    """Capture ONLY the currently focused window (or fallback to full screen) as compact JPEG base64."""
    if not IS_WINDOWS:
        return False, "التقاط النافذة النشطة متاح على Windows فقط.", {}
    try:
        from ctypes import wintypes
        from PIL import Image, ImageGrab

        hwnd = int(ctypes.windll.user32.GetForegroundWindow() or 0)
        title = get_active_window_title()
        rect = wintypes.RECT()
        if hwnd and ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            w = rect.right - rect.left
            h = rect.bottom - rect.top
            if w >= 80 and h >= 80:
                img = ImageGrab.grab(bbox=(rect.left, rect.top, rect.right, rect.bottom), all_screens=True).convert("RGB")
            else:
                img = ImageGrab.grab().convert("RGB")
        else:
            img = ImageGrab.grab().convert("RGB")

        if max_width > 0 and img.width > max_width:
            ratio = max_width / float(img.width)
            img = img.resize((max_width, max(1, int(round(img.height * ratio)))), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=max(40, min(int(quality), 90)), optimize=True)
        b64 = base64.b64encode(buf.getvalue()).decode("ascii")
        return True, f"تم التقاط نافذة «{title or 'الشاشة'}» 📸", {"image_b64": b64, "window_title": title}
    except Exception as exc:
        return False, f"تعذر التقاط النافذة النشطة: {exc}", {}
