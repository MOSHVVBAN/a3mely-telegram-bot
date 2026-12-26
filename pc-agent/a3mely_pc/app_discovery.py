"""Windows Installed Apps Discovery, Arabic/English Fuzzy Search & Safe User-Mode App Launcher."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

_CACHE_TTL_SEC = 600.0
_APP_CACHE: list[dict[str, str]] = []
_APP_CACHE_TS: float = 0.0

_PROTECTED_PROCESSES = frozenset({
    "explorer.exe", "csrss.exe", "wininit.exe", "winlogon.exe", "services.exe",
    "lsass.exe", "svchost.exe", "smss.exe", "dwm.exe", "system", "registry",
})

# Common Arabic & English aliases -> canonical search hints + built-in Windows shell fallbacks
_APP_ALIASES: dict[str, tuple[str, ...]] = {
    "visual studio code": ("vs code", "vscode", "code", "في اس كود", "فجوال ستوديو كود", "كود"),
    "google chrome": ("chrome", "كروم", "جوجل كروم", "قوقل كروم"),
    "microsoft edge": ("edge", "ايدج", "ادج", "إيدج"),
    "mozilla firefox": ("firefox", "فايرفوكس"),
    "brave": ("بريف", "brave browser"),
    "whatsapp": ("واتس", "واتساب", "واتس اب"),
    "telegram": ("تليجرام", "تيليجرام", "تليغرام"),
    "discord": ("ديسكورد",),
    "spotify": ("سبوتيفاي",),
    "microsoft word": ("word", "وورد", "ورد", "winword"),
    "microsoft excel": ("excel", "اكسيل", "اكسل", "إكسل"),
    "microsoft powerpoint": ("powerpoint", "باوربوينت", "بوربوينت"),
    "adobe photoshop": ("photoshop", "فوتوشوب"),
    "adobe premiere": ("premiere", "بريمير"),
    "adobe illustrator": ("illustrator", "اليستريتور"),
    "steam": ("ستيم",),
    "notion": ("نوشن",),
    "obsidian": ("اوبسيديان",),
    "calculator": ("calc", "اله حاسبه", "الة حاسبة", "حاسبة", "كالكوليتر"),
    "notepad": ("نوتباد", "المفكرة", "مفكرة"),
    "paint": ("الرسام", "رسام", "mspaint"),
    "clock": ("الساعة", "المنبه", "ساعة ويندوز"),
    "settings": ("الاعدادات", "إعدادات", "settings"),
    "vlc": ("في ال سي", "vlc media player"),
    "zoom": ("زوم",),
    "microsoft teams": ("teams", "تيمز"),
    "pycharm": ("باي تشارم", "بايتشارم"),
    "android studio": ("اندرويد ستوديو",),
    "postman": ("بوستمان",),
    "figma": ("فيجما",),
    "obs studio": ("obs", "او بي اس"),
    "windows terminal": ("terminal", "تيرمينال", "cmd", "powershell", "باور شيل"),
    "file explorer": ("explorer", "الملفات", "ماي كمبيوتر"),
}

_BUILTIN_SHELL_APPS: dict[str, str] = {
    "calculator": "calc.exe",
    "notepad": "notepad.exe",
    "paint": "mspaint.exe",
    "settings": "ms-settings:",
    "clock": "ms-clock:",
    "file explorer": "explorer.exe",
    "windows terminal": "cmd.exe",
}


def normalize_app_text(text: str) -> str:
    s = (text or "").lower().strip()
    s = (
        s.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
        .replace("ة", "ه").replace("ى", "ي").replace("ؤ", "و").replace("ئ", "ي")
    )
    s = re.sub(r"[\u064b-\u065f\u0670]", "", s)
    s = re.sub(r"[^a-z0-9\u0600-\u06ff\s]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _expand_query_aliases(query: str) -> list[str]:
    norm = normalize_app_text(query)
    if not norm:
        return []
    variants = [norm]
    for canon, aliases in _APP_ALIASES.items():
        all_forms = [normalize_app_text(canon)] + [normalize_app_text(a) for a in aliases]
        if any(norm == f or norm in f or f in norm for f in all_forms if len(f) >= 2):
            for f in all_forms:
                if f and f not in variants:
                    variants.append(f)
    return variants


def _scan_start_menu_shortcuts() -> list[dict[str, str]]:
    items: list[dict[str, str]] = []
    roots: list[Path] = []
    appdata = os.environ.get("APPDATA")
    progdata = os.environ.get("PROGRAMDATA")
    if appdata:
        roots.append(Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    if progdata:
        roots.append(Path(progdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    desktop = Path.home() / "Desktop"
    if desktop.is_dir():
        roots.append(desktop)

    seen: set[str] = set()
    for root in roots:
        if not root.is_dir():
            continue
        try:
            for p in root.rglob("*.lnk"):
                name = p.stem.strip()
                low = name.lower()
                if not name or any(skip in low for skip in ("uninstall", "readme", "help", "manual", "website", "license")):
                    continue
                if low in seen:
                    continue
                seen.add(low)
                items.append({
                    "name": name,
                    "source": "shortcut",
                    "target": str(p),
                    "app_id": "",
                    "exe_hint": "",
                })
        except Exception:
            continue
    return items


def _scan_registry_apps() -> list[dict[str, str]]:
    if sys.platform != "win32":
        return []
    try:
        import winreg
    except Exception:
        return []

    items: list[dict[str, str]] = []
    reg_paths = [
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
    ]
    for hive, subkey in reg_paths:
        try:
            with winreg.OpenKey(hive, subkey) as root_key:
                count = winreg.QueryInfoKey(root_key)[0]
                for i in range(count):
                    try:
                        sk_name = winreg.EnumKey(root_key, i)
                        with winreg.OpenKey(root_key, sk_name) as app_key:
                            name, _ = winreg.QueryValueEx(app_key, "DisplayName")
                            name_s = str(name or "").strip()
                            if not name_s:
                                continue
                            icon_val = ""
                            try:
                                iv, _ = winreg.QueryValueEx(app_key, "DisplayIcon")
                                icon_val = str(iv or "").split(",")[0].strip().strip('"')
                            except OSError:
                                pass
                            exe_path = icon_val if icon_val.lower().endswith(".exe") and Path(icon_val).is_file() else ""
                            items.append({
                                "name": name_s,
                                "source": "registry",
                                "target": exe_path,
                                "app_id": "",
                                "exe_hint": Path(exe_path).name if exe_path else "",
                            })
                    except OSError:
                        continue
        except OSError:
            continue
    return items


def _scan_uwp_start_apps() -> list[dict[str, str]]:
    if sys.platform != "win32":
        return []
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        res = subprocess.run(
            ["powershell.exe", "-NoProfile", "-WindowStyle", "Hidden", "-Command", "Get-StartApps | ConvertTo-Json -Compress"],
            capture_output=True,
            text=True,
            timeout=8,
            creationflags=flags,
            encoding="utf-8",
            errors="replace",
        )
        if res.returncode != 0 or not res.stdout.strip():
            return []
        raw = json.loads(res.stdout.strip())
        entries = raw if isinstance(raw, list) else ([raw] if isinstance(raw, dict) else [])
        out: list[dict[str, str]] = []
        for row in entries:
            name = str(row.get("Name") or "").strip()
            app_id = str(row.get("AppID") or "").strip()
            if name and app_id:
                out.append({
                    "name": name,
                    "source": "startapps",
                    "target": "",
                    "app_id": app_id,
                    "exe_hint": Path(app_id).name if app_id.lower().endswith(".exe") else "",
                })
        return out
    except Exception:
        return []


def discover_installed_apps(force_refresh: bool = False) -> list[dict[str, str]]:
    """Return deduplicated list of installed Windows apps (cached 10 mins)."""
    global _APP_CACHE, _APP_CACHE_TS
    now = time.monotonic()
    if not force_refresh and _APP_CACHE and (now - _APP_CACHE_TS) < _CACHE_TTL_SEC:
        return list(_APP_CACHE)

    merged: dict[str, dict[str, str]] = {}
    for item in (_scan_start_menu_shortcuts() + _scan_uwp_start_apps() + _scan_registry_apps()):
        key = normalize_app_text(item["name"])
        if not key:
            continue
        existing = merged.get(key)
        if existing is None:
            merged[key] = item
        else:
            if not existing.get("target") and item.get("target"):
                existing["target"] = item["target"]
            if not existing.get("app_id") and item.get("app_id"):
                existing["app_id"] = item["app_id"]
            if not existing.get("exe_hint") and item.get("exe_hint"):
                existing["exe_hint"] = item["exe_hint"]

    # Always ensure built-in Windows apps are discoverable
    for canon, cmd in _BUILTIN_SHELL_APPS.items():
        key = normalize_app_text(canon)
        if key not in merged:
            merged[key] = {
                "name": canon.title(),
                "source": "builtin",
                "target": cmd,
                "app_id": "",
                "exe_hint": cmd if cmd.endswith(".exe") else "",
            }

    result = sorted(merged.values(), key=lambda x: x["name"].lower())
    _APP_CACHE = result
    _APP_CACHE_TS = now
    return list(result)


def search_installed_apps(
    query: str = "",
    *,
    limit: int = 25,
    force_refresh: bool = False,
    catalog: list[dict[str, str]] | None = None,
) -> list[dict[str, str]]:
    """Fuzzy-search installed Windows apps with Arabic/English alias expansion."""
    apps = list(catalog) if catalog is not None else discover_installed_apps(force_refresh=force_refresh)
    q = (query or "").strip()
    if not q:
        return apps[:limit]

    variants = _expand_query_aliases(q)
    tokens = [t for t in normalize_app_text(q).split() if len(t) >= 2]
    scored: list[tuple[int, dict[str, str]]] = []
    for app in apps:
        name_norm = normalize_app_text(app.get("name", ""))
        exe_norm = normalize_app_text(app.get("exe_hint", ""))
        hay = f"{name_norm} {exe_norm}".strip()
        score = 0
        for v in variants:
            if v == name_norm:
                score = max(score, 100)
            elif name_norm.startswith(v):
                score = max(score, 85)
            elif v in hay:
                score = max(score, 70)
        if score == 0 and tokens:
            hits = sum(1 for t in tokens if t in hay)
            if hits > 0:
                score = int(50 * hits / len(tokens))
        if score > 0:
            if app.get("target") or app.get("app_id"):
                score += 5
            scored.append((score, app))

    scored.sort(key=lambda pair: (-pair[0], len(pair[1]["name"])))
    return [app for _, app in scored[:limit]]


def launch_installed_app(
    query: str = "",
    *,
    target_path: str = "",
    app_id: str = "",
    catalog: list[dict[str, str]] | None = None,
) -> tuple[bool, str, dict[str, Any]]:
    """Launch an installed Windows app safely in standard user mode."""
    chosen: dict[str, str] | None = None
    if not target_path and not app_id and query:
        matches = search_installed_apps(query, limit=5, catalog=catalog)
        if not matches:
            return False, f"🔍 ملقتش تطبيق باسم «{query}» مثبت على الكمبيوتر.", {"matches": []}
        chosen = matches[0]
        target_path = chosen.get("target", "")
        app_id = chosen.get("app_id", "")

    app_label = (chosen.get("name") if chosen else "") or query or target_path or app_id
    if sys.platform != "win32":
        return False, "فتح تطبيقات ويندوز متاح على نظام Windows فقط.", {"app": app_label}

    try:
        if target_path:
            os.startfile(target_path)  # type: ignore[attr-defined]
            return True, f"🚀 تم فتح «{app_label}» على الكمبيوتر بنجاح!", {"app": app_label, "target": target_path}
        if app_id:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app_id}"], creationflags=flags)
            return True, f"🚀 تم فتح «{app_label}» على الكمبيوتر بنجاح!", {"app": app_label, "app_id": app_id}
        return False, f"⚠️ تم العثور على «{app_label}» لكن لا يوجد مسار تشغيل مباشر له.", {"app": app_label}
    except Exception as exc:
        return False, f"⚠️ تعذر فتح «{app_label}»: {exc}", {"app": app_label}


def close_installed_app(query: str, *, catalog: list[dict[str, str]] | None = None) -> tuple[bool, str, dict[str, Any]]:
    """Gracefully close ANY user app by window title (<5ms, works for Java/Electron/UWP) or exe."""
    if sys.platform != "win32":
        return False, "إغلاق التطبيقات متاح على نظام Windows فقط.", {}
    from a3mely_pc.file_launcher import close_windows_by_title

    matches = search_installed_apps(query, limit=3, catalog=catalog)
    exe_name = ""
    label = query.strip()
    if matches:
        label = matches[0]["name"]
        exe_name = matches[0].get("exe_hint") or ""
        if not exe_name and matches[0].get("target", "").lower().endswith(".exe"):
            exe_name = Path(matches[0]["target"]).name

    if close_windows_by_title([query, label, Path(exe_name).stem if exe_name else ""]) > 0:
        return True, f"تم إغلاق «{label}» على الكمبيوتر.", {"app": label}

    if not exe_name:
        clean = re.sub(r"[^a-zA-Z0-9._-]+", "", normalize_app_text(query).replace(" ", ""))
        if clean:
            exe_name = clean if clean.lower().endswith(".exe") else f"{clean}.exe"

    if not exe_name or exe_name.lower() in _PROTECTED_PROCESSES:
        return False, f"مش مسموح أو تعذر تحديد عملية آمنة لإغلاق «{label}».", {}

    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        res = subprocess.run(
            ["taskkill", "/IM", exe_name, "/T"],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=flags,
            encoding="utf-8",
            errors="replace",
        )
        if res.returncode == 0:
            return True, f"تم إغلاق «{label}» على الكمبيوتر.", {"app": label, "exe": exe_name}
        return False, f"«{label}» مش مفتوح حالياً على الكمبيوتر.", {"app": label, "exe": exe_name}
    except Exception as exc:
        return False, f"تعذر إغلاق «{label}»: {exc}", {}
