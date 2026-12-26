"""Native Windows Desktop UX: Run-on-Startup, Window Geometry, Taskbar Icon, Offline Page & Offline Command Bar.

SECURITY INVARIANT:
- Strictly user-mode (`HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run`, `WM_SETICON`, local JSON).
- Zero UAC elevation, zero hooks, zero third-party dependencies.
"""
from __future__ import annotations

import json
import re
import socket
import sys
from pathlib import Path
from typing import Any

from a3mely_pc.config import get_config_dir

IS_WINDOWS = sys.platform == "win32"
_RUN_SUBKEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_VALUE = "A3MELY"


def is_startup_enabled() -> bool:
    """Return True if A3MELY is registered to launch automatically with Windows (HKCU Run)."""
    if not IS_WINDOWS:
        return False
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_SUBKEY, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, _RUN_VALUE)
            return bool(str(val or "").strip())
    except OSError:
        return False


def set_startup_enabled(enabled: bool) -> tuple[bool, str]:
    """Enable or disable automatic launch on Windows login (`--minimized`) under HKCU."""
    if not IS_WINDOWS:
        return False, "التشغيل التلقائي متاح على Windows فقط."
    try:
        import winreg

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_SUBKEY, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                if getattr(sys, "frozen", False):
                    cmd = f'"{Path(sys.executable).resolve()}" --minimized'
                else:
                    script = Path(__file__).resolve().parent.parent / "main.py"
                    cmd = f'"{Path(sys.executable).resolve()}" "{script}" --minimized'
                winreg.SetValueEx(key, _RUN_VALUE, 0, winreg.REG_SZ, cmd)
                return True, "تم تفعيل التشغيل التلقائي مع ويندوز ✅"
            try:
                winreg.DeleteValue(key, _RUN_VALUE)
            except FileNotFoundError:
                pass
            return True, "تم إيقاف التشغيل التلقائي مع ويندوز."
    except Exception as exc:
        return False, f"تعذر تعديل إعداد التشغيل التلقائي: {exc}"


def _geo_file() -> Path:
    return get_config_dir() / "window_geo.json"


def load_window_geometry(path: Path | None = None) -> dict[str, int]:
    """Load last saved window position & size clamped to safe on-screen bounds."""
    default = {"width": 1180, "height": 780}
    gp = path or _geo_file()
    if not gp.is_file():
        return default
    try:
        raw = json.loads(gp.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return default
        w = max(680, min(3840, int(raw.get("width") or 1180)))
        h = max(520, min(2160, int(raw.get("height") or 780)))
        out = {"width": w, "height": h}
        if "x" in raw and "y" in raw:
            x, y = int(raw["x"]), int(raw["y"])
            if 0 <= x <= 3200 and 0 <= y <= 1800:
                out["x"] = x
                out["y"] = y
        return out
    except Exception:
        return default


def save_window_geometry(x: int, y: int, width: int, height: int, path: Path | None = None) -> None:
    """Persist normal (non-call-mode) desktop window bounds cleanly."""
    if width < 640 or height < 480:
        return
    gp = path or _geo_file()
    try:
        gp.parent.mkdir(parents=True, exist_ok=True)
        gp.write_text(
            json.dumps({"x": max(0, int(x)), "y": max(0, int(y)), "width": int(width), "height": int(height)}),
            encoding="utf-8",
        )
    except Exception:
        pass


def apply_native_window_icon(hwnd: int) -> None:
    """Apply branded `a3mely_icon.ico` directly to a Win32 HWND (Taskbar & Alt+Tab)."""
    if not IS_WINDOWS or not hwnd:
        return
    try:
        import ctypes
        from a3mely_pc.ui_dialogs import asset_path

        ico = asset_path("a3mely_icon.ico")
        if not ico.is_file():
            return
        user32 = ctypes.windll.user32
        IMAGE_ICON, LR_LOADFROMFILE, WM_SETICON = 1, 0x0010, 0x0080
        h_small = user32.LoadImageW(None, str(ico), IMAGE_ICON, 16, 16, LR_LOADFROMFILE)
        h_big = user32.LoadImageW(None, str(ico), IMAGE_ICON, 48, 48, LR_LOADFROMFILE)
        if h_small:
            user32.SendMessageW(hwnd, WM_SETICON, 0, h_small)
        if h_big:
            user32.SendMessageW(hwnd, WM_SETICON, 1, h_big)
    except Exception:
        pass


def is_host_reachable(host: str = "a3mely-ai.vercel.app", port: int = 443, timeout: float = 2.0) -> bool:
    """Fast TCP reachability probe before loading the remote web app in WebView2."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def build_offline_html(target_url: str) -> str:
    """Clean branded Arabic RTL Offline screen shown in WebView2 when no internet is available."""
    safe_url = target_url.replace("'", "")
    return f"""<!DOCTYPE html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>A3MELY | وضع أوفلاين</title>
<style>
  body{{margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:#FAFAFA;color:#18181B;font-family:'Segoe UI',system-ui,sans-serif;}}
  .card{{max-width:420px;width:90%;background:#FFF;border:1px solid #E4E4E7;border-radius:18px;padding:32px 28px;text-align:center;box-shadow:0 8px 30px rgba(0,0,0,.04);}}
  .badge{{display:inline-block;padding:4px 12px;border-radius:999px;background:#F4F4F5;color:#52525B;font-size:12px;font-weight:600;margin-bottom:14px;}}
  h1{{margin:0 0 8px;font-size:22px;font-weight:700;}}
  p{{margin:0 0 22px;color:#52525B;font-size:14px;line-height:1.65;}}
  .btn{{display:inline-flex;align-items:center;justify-content:center;gap:8px;padding:11px 22px;border-radius:999px;border:none;background:#18181B;color:#FFF;font-size:14px;font-weight:600;cursor:pointer;margin:4px;}}
  .btn.sec{{background:#F4F4F5;color:#18181B;}}
  .hint{{margin-top:18px;font-size:12px;color:#71717A;}}
</style></head><body><div class="card">
  <span class="badge">لا يوجد اتصال بالإنترنت</span>
  <h1>A3MELY | اعملي</h1>
  <p>تعذر الاتصال بالإنترنت حالياً. يمكنك إعادة المحاولة فور عودة الشبكة، أو استخدام الشريط العائم للأوامر المحلية أوفلاين.</p>
  <button class="btn" onclick="window.location.href='{safe_url}'">إعادة المحاولة</button>
  <button class="btn sec" onclick="window.pywebview&&window.pywebview.api&&window.pywebview.api.toggle_floating_pill()">الشريط العائم</button>
  <div class="hint">اختصار سريع في أي وقت: Ctrl+Shift+A</div>
</div></body></html>"""


def parse_offline_local_command(text: str) -> tuple[str, dict[str, Any]] | None:
    """Parse common Arabic/English desktop commands completely offline (zero API / zero internet)."""
    raw = (text or "").strip()
    low = raw.lower()
    if not low:
        return None

    # 1. Volume
    if any(k in low for k in ("كتم الصوت", "اكتم الصوت", "mute")):
        return "media_control", {"media_action": "mute"}
    if any(k in low for k in ("ارفع الصوت", "علي الصوت", "volume up", "vol up")):
        return "media_control", {"media_action": "volume_up", "steps": 5}
    if any(k in low for k in ("وطي الصوت", "خفض الصوت", "قلل الصوت", "volume down", "vol down")):
        return "media_control", {"media_action": "volume_down", "steps": 5}
    m_vol = re.search(r"(?:الصوت|صوت|volume)\s*(?:على|علي|الي|إلى|to)?\s*(\d{1,3})", low)
    if m_vol:
        return "media_control", {"media_action": "set_volume", "level": max(0, min(100, int(m_vol.group(1))))}

    # 2. Brightness
    if any(k in low for k in ("ارفع السطوع", "زود السطوع", "علي السطوع", "brightness up")):
        return "brightness_control", {"brightness_action": "up"}
    if any(k in low for k in ("قلل السطوع", "وطي السطوع", "خفض السطوع", "brightness down")):
        return "brightness_control", {"brightness_action": "down"}
    m_br = re.search(r"(?:السطوع|سطوع|brightness)\s*(?:على|علي|الي|إلى|to)?\s*(\d{1,3})", low)
    if m_br:
        return "brightness_control", {"brightness_action": "set", "level": max(0, min(100, int(m_br.group(1))))}

    # 3. Window management & lock
    if any(k in low for k in ("صغر الكل", "سطح المكتب", "minimize all", "show desktop")):
        return "window_control", {"window_action": "minimize_all"}
    if any(k in low for k in ("اقفل الشاشة", "قفل الشاشة", "lock screen", "lock pc")):
        return "lock", {}
    if any(k in low for k in ("نص الشاشة يمين", "snap right")):
        return "window_control", {"window_action": "snap_right"}
    if any(k in low for k in ("نص الشاشة شمال", "نص الشاشة يسار", "snap left")):
        return "window_control", {"window_action": "snap_left"}
    if any(k in low for k in ("كبر النافذة", "كبر النافذه", "maximize")):
        return "window_control", {"window_action": "maximize"}
    if any(k in low for k in ("حالة الجهاز", "مواصفات", "system stats", "stats")):
        return "system_stats", {}

    # 4. Quick timer (e.g. "مؤقت 10 دقائق" / "timer 5m")
    m_tm = re.search(r"(?:مؤقت|تايمر|timer)\s+(\d{1,3})\s*(دقيق|دقائق|د|m|min|ثاني|ثواني|s|sec)?", low)
    if m_tm:
        val = int(m_tm.group(1))
        unit = m_tm.group(2) or "m"
        secs = val if unit.startswith(("ث", "s")) else val * 60
        return "timer_set", {"seconds": secs, "label": f"مؤقت أوفلاين ({val})"}

    # 5. Open / Close app
    m_open = re.match(r"^(?:افتح|شغل|فتح|open|launch)\s+(.+)$", raw, re.IGNORECASE)
    if m_open:
        return "app_launch", {"query": m_open.group(1).strip()}
    m_close = re.match(r"^(?:اقفل|قفل|أغلق|اغلق|close|quit)\s+(.+)$", raw, re.IGNORECASE)
    if m_close:
        return "app_close", {"query": m_close.group(1).strip()}

    return None
