"""Fast (<1ms) Windows browser resolver & launcher for opening URLs in a specific browser."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path
from typing import Any

_BROWSER_ALIASES: dict[str, tuple[str, tuple[str, ...]]] = {
    "chrome": (
        "Google Chrome",
        (
            r"Google\Chrome\Application\chrome.exe",
            "chrome.exe",
        ),
    ),
    "brave": (
        "Brave",
        (
            r"BraveSoftware\Brave-Browser\Application\brave.exe",
            "brave.exe",
        ),
    ),
    "edge": (
        "Microsoft Edge",
        (
            r"Microsoft\Edge\Application\msedge.exe",
            "msedge.exe",
        ),
    ),
    "firefox": (
        "Firefox",
        (
            r"Mozilla Firefox\firefox.exe",
            "firefox.exe",
        ),
    ),
    "opera": (
        "Opera",
        (
            r"Programs\Opera\opera.exe",
            r"Programs\Opera GX\opera.exe",
            "opera.exe",
        ),
    ),
}

_AR_MAP = {
    "كروم": "chrome",
    "جوجل كروم": "chrome",
    "google chrome": "chrome",
    "بريف": "brave",
    "brave browser": "brave",
    "ايدج": "edge",
    "إيدج": "edge",
    "مايكروسوفت ايدج": "edge",
    "microsoft edge": "edge",
    "فايرفوكس": "firefox",
    "اوبرا": "opera",
    "أوبرا": "opera",
}


def _normalize_browser_key(raw: str) -> str:
    s = (raw or "").strip().lower()
    if not s:
        return ""
    if s in _AR_MAP:
        return _AR_MAP[s]
    for key in _BROWSER_ALIASES:
        if key in s:
            return key
    for ar, key in _AR_MAP.items():
        if ar in s:
            return key
    return ""


def find_browser_executable(browser: str) -> tuple[str | None, str]:
    """Return `(exe_path, display_name)` for a requested Windows browser in <1ms."""
    key = _normalize_browser_key(browser)
    if not key or key not in _BROWSER_ALIASES:
        return None, ""
    label, rel_candidates = _BROWSER_ALIASES[key]
    roots = [
        os.environ.get("PROGRAMFILES", r"C:\Program Files"),
        os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)"),
        os.environ.get("LOCALAPPDATA", ""),
    ]
    for rel in rel_candidates:
        if "\\" in rel:
            for r in roots:
                if not r:
                    continue
                cand = Path(r) / rel
                if cand.is_file():
                    return str(cand), label
        else:
            found = shutil.which(rel)
            if found:
                return found, label
    return None, label


def open_url_in_specific_browser(safe_url: str, browser: str = "") -> tuple[bool, str, dict[str, Any]]:
    """Open `safe_url` in the exact requested browser (e.g. Chrome/Brave) or default browser."""
    if browser and sys.platform == "win32":
        exe, label = find_browser_executable(browser)
        if exe:
            try:
                flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                subprocess.Popen([exe, safe_url], creationflags=flags, close_fds=True)
                return True, f"تم فتح الرابط في {label}: {safe_url}", {"url": safe_url, "browser": label}
            except Exception:
                pass
    ok = webbrowser.open(safe_url, new=2)
    if ok:
        return True, f"تم فتح الرابط في المتصفح: {safe_url}", {"url": safe_url}
    return False, f"تعذر فتح المتصفح على الرابط: {safe_url}", {"url": safe_url}
