"""Persistent Windows Browser Profile, Disk Cookie Jar & Interactive Human-in-the-Loop CAPTCHA Handoff."""
from __future__ import annotations

import http.cookiejar
import os
import re
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path
from typing import Any, Callable

from a3mely_pc.config import get_config_dir

_BLOCKING_CHALLENGE_PATTERNS: tuple[str, ...] = (
    "just a moment...",
    "checking your browser before accessing",
    "verify you are human",
    "please verify you are a human",
    "press & hold",
    "press and hold to confirm",
    "cf-challenge-running",
    "cf_chl_opt",
    "attention required! | cloudflare",
    "access to this page has been denied",
    "perimeterx",
    "px-captcha",
    "datadome",
    "تحقق أنك إنسان",
    "تأكيد أنك لست روبوت",
)


def get_browser_profile_dir() -> Path:
    """Return a persistent UserDataFolder (`%APPDATA%/A3MELY/BrowserProfile`) so sites trust this PC."""
    prof = get_config_dir() / "BrowserProfile"
    prof.mkdir(parents=True, exist_ok=True)
    return prof


def get_cookie_jar_path() -> Path:
    """Return persistent disk cookie jar path (`%APPDATA%/A3MELY/cookies.lwp`)."""
    return get_config_dir() / "cookies.lwp"


def load_persistent_cookie_jar(path: Path | None = None) -> http.cookiejar.LWPCookieJar:
    jar_path = path or get_cookie_jar_path()
    jar = http.cookiejar.LWPCookieJar(str(jar_path))
    if jar_path.is_file():
        try:
            jar.load(ignore_discard=True, ignore_expires=False)
        except Exception:
            pass
    return jar


def save_persistent_cookie_jar(jar: http.cookiejar.LWPCookieJar) -> None:
    try:
        jar.save(ignore_discard=True, ignore_expires=False)
    except Exception:
        pass


def detect_blocking_challenge_html(html_text: str) -> bool:
    """Return True ONLY when HTML is a genuine blocking Cloudflare/CAPTCHA interstitial (not passive scripts)."""
    raw = (html_text or "").strip()
    if not raw:
        return False
    low = raw.lower()
    has_pwd_form = bool(re.search(r"<input[^>]+type=[\"']?password[\"']?", low))
    if has_pwd_form and "just a moment" not in low and "cf-challenge-running" not in low:
        return False
    if any(pat in low for pat in _BLOCKING_CHALLENGE_PATTERNS):
        return True
    visible = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", low, flags=re.DOTALL)
    visible = re.sub(r"<[^>]+>", " ", visible)
    visible = re.sub(r"\s+", " ", visible).strip()
    if len(visible) < 550 and any(k in low for k in ("cf-turnstile", "h-captcha", "g-recaptcha")):
        return True
    return False


def find_chromium_browser_exe() -> str | None:
    """Locate an installed Chromium-based Windows browser (Edge, Brave, Chrome) supporting `--user-data-dir`."""
    if sys.platform != "win32":
        return None
    pf = os.getenv("ProgramFiles", r"C:\Program Files")
    pf86 = os.getenv("ProgramFiles(x86)", r"C:\Program Files (x86)")
    local_app = os.getenv("LOCALAPPDATA", "")
    candidates = [
        Path(pf86) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(pf) / "Microsoft" / "Edge" / "Application" / "msedge.exe",
        Path(pf) / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe",
        Path(local_app) / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe",
        Path(pf) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(pf86) / "Google" / "Chrome" / "Application" / "chrome.exe",
        Path(local_app) / "Google" / "Chrome" / "Application" / "chrome.exe",
    ]
    for p in candidates:
        if p.is_file():
            return str(p)
    for exe_name in ("msedge.exe", "brave.exe", "chrome.exe"):
        found = shutil.which(exe_name)
        if found:
            return found
    return None


def open_url_with_persistent_profile(
    url: str,
    *,
    app_window: bool = False,
    profile_dir: Path | None = None,
) -> tuple[bool, str, dict[str, Any]]:
    """Open `url` in a persistent-profile browser window (`--user-data-dir`) so cookies & device trust persist."""
    prof = profile_dir or get_browser_profile_dir()
    prof.mkdir(parents=True, exist_ok=True)
    browser_exe = find_chromium_browser_exe()
    if browser_exe:
        args = [
            browser_exe,
            f"--user-data-dir={prof}",
            "--no-first-run",
            "--no-default-browser-check",
        ]
        if app_window:
            args.extend([f"--app={url}", "--window-size=980,760"])
        else:
            args.append(url)
        try:
            subprocess.Popen(args, close_fds=True)
            return (
                True,
                f"🌐 تم فتح الصفحة في متصفح اعملي المحفوظ (كوكيز ثابتة):\n{url}",
                {"url": url, "profile_dir": str(prof), "browser": Path(browser_exe).name},
            )
        except Exception:
            pass

    ok = webbrowser.open(url, new=2)
    if ok:
        return True, f"🌐 تم فتح الموقع في متصفح الكمبيوتر:\n{url}", {"url": url, "profile_dir": str(prof)}
    return False, f"⚠️ تعذر فتح المتصفح على الرابط: {url}", {"url": url}


def open_url_for_hitl_on_pc(url: str) -> tuple[bool, str, dict[str, Any]]:
    """Open `url` in the user's REAL default desktop browser first (preserves their real cookies,
    browsing history, and logged-in sessions — eliminating most CAPTCHAs across ALL websites!),
    falling back to our persistent Chromium UserDataFolder profile if needed."""
    try:
        if webbrowser.open(url, new=2):
            return (
                True,
                f"🌐 تم فتح الصفحة في متصفحك الأساسي على الكمبيوتر:\n{url}",
                {"url": url, "browser": "default"},
            )
    except Exception:
        pass
    return open_url_with_persistent_profile(url, app_window=False)


def launch_pc_hitl_handoff(
    url: str,
    task_id: str = "",
    reason: str = "",
    *,
    already_open: bool = False,
    on_popup: Callable[..., None] | None = None,
    on_done: Callable[[str, str], None] | None = None,
) -> tuple[bool, str, dict[str, Any]]:
    """Human-in-the-Loop CAPTCHA handoff on Windows:
    Opens the challenged URL in the user's real desktop browser (unless already open on screen)
    and shows a persistent 3-minute 1-click resume popup."""
    if already_open:
        ok, msg, data = True, f"🛡️ الصفحة مفتوحة بالفعل أمامك على الكمبيوتر:\n{url}", {"url": url, "already_open": True}
    else:
        ok, msg, data = open_url_for_hitl_on_pc(url)
    if not ok:
        return False, msg, data

    title = "A3MELY — تحقق أمني سريع 🛡️"
    summary = (
        f"{reason or 'الموقع طلب تحقق بشري سريع (CAPTCHA)'}\n"
        "عدّي التحقق في المتصفح اللي اتفتح قدامك، وبعدها اضغط «تم التحقق — كمّل ✅» وهكمل تلقائياً."
    )
    if on_popup:
        try:
            on_popup(
                title,
                summary,
                action_label="تم التحقق — كمّل ✅",
                on_action=(lambda: on_done(task_id, url)) if on_done else None,
                timeout_ms=180_000,
            )
        except TypeError:
            try:
                on_popup(
                    title,
                    summary,
                    action_label="تم التحقق — كمّل ✅",
                    on_action=(lambda: on_done(task_id, url)) if on_done else None,
                )
            except TypeError:
                on_popup(title, summary)

    data["task_id"] = task_id
    data["hitl_opened"] = True
    return True, f"🛡️ فتحتلك صفحة التحقق جاهزة في متصفحك على الكمبيوتر:\n{url}", data
