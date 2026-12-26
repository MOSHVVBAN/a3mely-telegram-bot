"""Fast universal local file & project opener for A3MELY PC Companion.

Finds any requested file or project folder across the user's Workspace, Documents,
Desktop, and Downloads in <150ms and opens it inside the requested app (e.g. an IDE
or editor) or with Windows default association.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from a3mely_pc.app_discovery import normalize_app_text, search_installed_apps

_MAX_NODES_SCAN = 1800
_SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv", "AppData", ".cache", "target", "build", "dist"}


def _candidate_roots(workspace_dir: str) -> list[Path]:
    home = Path.home()
    raw = [
        Path(workspace_dir) if workspace_dir else None,
        home / "Documents" / "NetBeansProjects",
        home / "Documents",
        home / "Desktop",
        home / "Downloads",
    ]
    seen: set[str] = set()
    out: list[Path] = []
    for p in raw:
        if p is None:
            continue
        try:
            rp = p.expanduser().resolve()
            key = str(rp).lower()
            if key not in seen and rp.is_dir():
                seen.add(key)
                out.append(rp)
        except Exception:
            continue
    return out


def find_project_or_file(query: str, workspace_dir: str = "") -> Path | None:
    """Fast bounded search (depth <= 3) for a matching project folder or file."""
    q = normalize_app_text(query)
    if not q:
        return None
    q_compact = q.replace(" ", "")
    best_path: Path | None = None
    best_score = 0
    scanned = 0

    for root in _candidate_roots(workspace_dir):
        queue: list[tuple[Path, int]] = [(root, 0)]
        while queue and scanned < _MAX_NODES_SCAN:
            cur, depth = queue.pop(0)
            try:
                entries = list(os.scandir(cur))
            except Exception:
                continue
            for ent in entries:
                scanned += 1
                if scanned > _MAX_NODES_SCAN:
                    break
                name_norm = normalize_app_text(ent.name)
                stem_norm = normalize_app_text(Path(ent.name).stem)
                name_cmp = name_norm.replace(" ", "")
                stem_cmp = stem_norm.replace(" ", "")

                score = 0
                if q == name_norm or q == stem_norm or q_compact == stem_cmp:
                    score = 100
                elif q_compact in stem_cmp or q_compact in name_cmp:
                    score = 80
                elif all(tok in name_norm for tok in q.split() if tok):
                    score = 70

                if score > best_score:
                    best_score = score
                    best_path = Path(ent.path)
                    if score == 100:
                        return best_path

                if ent.is_dir(follow_symlinks=False) and depth < 2 and ent.name not in _SKIP_DIRS:
                    queue.append((Path(ent.path), depth + 1))
    return best_path


_BROWSER_EXES = frozenset({"chrome.exe", "msedge.exe", "brave.exe", "firefox.exe", "opera.exe", "vivaldi.exe", "arc.exe"})
_PROTECTED_CLOSE_EXES = frozenset({"explorer.exe", "dwm.exe", "csrss.exe", "winlogon.exe", "lsass.exe", "svchost.exe"})


def _get_window_exe_name(hwnd: int) -> tuple[int, str]:
    """Return `(pid, lowercase_exe_name)` for a Win32 window handle using user-mode APIs."""
    import ctypes

    pid = ctypes.c_ulong(0)
    ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return 0, ""
    hproc = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid.value)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not hproc:
        return int(pid.value), ""
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = ctypes.c_ulong(512)
        if ctypes.windll.kernel32.QueryFullProcessImageNameW(hproc, 0, buf, ctypes.byref(size)):
            return int(pid.value), Path(buf.value).name.lower()
        return int(pid.value), ""
    finally:
        ctypes.windll.kernel32.CloseHandle(hproc)


def close_windows_by_title(keywords: list[str]) -> int:
    """Gracefully send WM_CLOSE (<5ms) to matching user windows, never closing A3MELY itself or unrelated browsers."""
    if sys.platform != "win32":
        return 0
    import ctypes

    user32 = ctypes.windll.user32
    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    WM_CLOSE = 0x0010
    my_pid = os.getpid()
    closed = 0
    clean_keys = [k for k in (normalize_app_text(x) for x in keywords) if len(k) >= 3]
    if not clean_keys:
        return 0
    wants_browser = any(
        any(b in k for b in ("chrome", "edge", "brave", "firefox", "opera", "كروم", "ايدج", "بريف", "فايرفوكس", "اوبرا"))
        for k in clean_keys
    )

    def _cb(hwnd, _lp):
        nonlocal closed
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            ln = user32.GetWindowTextLengthW(hwnd)
            if ln <= 0:
                return True
            buf = ctypes.create_unicode_buffer(ln + 1)
            user32.GetWindowTextW(hwnd, buf, ln + 1)
            title_norm = normalize_app_text(buf.value)
            if any(k in title_norm for k in clean_keys):
                pid, exe_name = _get_window_exe_name(int(hwnd))
                if pid == my_pid or exe_name in _PROTECTED_CLOSE_EXES:
                    return True
                if exe_name in _BROWSER_EXES and not wants_browser:
                    return True
                user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
                closed += 1
        except Exception:
            pass
        return True

    try:
        user32.EnumWindows(WNDENUMPROC(_cb), 0)
    except Exception:
        pass
    return closed


def _resolve_real_exe(target_path: str) -> str:
    """Resolve a Windows `.lnk` shortcut (or direct `.exe`) to the actual executable path."""
    p = Path(target_path)
    if p.suffix.lower() == ".exe" and p.is_file():
        return str(p)
    if p.suffix.lower() == ".lnk" and p.is_file() and sys.platform == "win32":
        try:
            escaped = str(p).replace("'", "''")
            cmd = f"(New-Object -ComObject WScript.Shell).CreateShortcut('{escaped}').TargetPath"
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            res = subprocess.run(
                ["powershell.exe", "-NoProfile", "-Command", cmd],
                capture_output=True,
                text=True,
                timeout=4,
                creationflags=flags,
            )
            resolved = (res.stdout or "").strip()
            if resolved and Path(resolved).is_file():
                return resolved
        except Exception:
            pass
    return ""


def _pick_main_source_file(project_dir: Path) -> Path | None:
    """Pick the most relevant source file inside a project folder (e.g. `src/.../*.java`)."""
    exts = (".java", ".py", ".cs", ".cpp", ".c", ".js", ".ts", ".html")
    stem_low = normalize_app_text(project_dir.name).replace(" ", "")
    candidates: list[Path] = []
    search_root = project_dir / "src" if (project_dir / "src").is_dir() else project_dir
    try:
        for f in search_root.rglob("*"):
            if f.is_file() and f.suffix.lower() in exts:
                if normalize_app_text(f.stem).replace(" ", "") == stem_low:
                    return f
                candidates.append(f)
                if len(candidates) >= 12:
                    break
    except Exception:
        pass
    return candidates[0] if candidates else None


def open_project_or_file_on_pc(
    query: str,
    *,
    app_name: str = "",
    workspace_dir: str = "",
) -> tuple[bool, str, dict[str, Any]]:
    """Find and open any local file or project folder directly (resolving `.lnk` -> real `.exe`)."""
    if sys.platform != "win32":
        return False, "فتح الملفات والمشاريع المحلية متاح على Windows فقط.", {}
    target = find_project_or_file(query, workspace_dir=workspace_dir)
    if target is None:
        return False, f"ملقتش ملف أو مشروع باسم «{query}» في مساحة العمل أو المستندات.", {}

    if app_name.strip():
        matches = search_installed_apps(app_name, limit=2)
        if matches:
            exe = _resolve_real_exe(str(matches[0].get("target") or ""))
            if exe:
                try:
                    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    open_arg = target
                    if target.is_dir() and "netbeans" in exe.lower():
                        src_file = _pick_main_source_file(target)
                        if src_file is not None:
                            open_arg = src_file
                    cmd = [exe, "--open", str(open_arg)] if "netbeans" in exe.lower() else [exe, str(open_arg)]
                    subprocess.Popen(cmd, creationflags=flags, close_fds=True)
                    return True, f"تم فتح «{open_arg.name}» داخل {matches[0]['name']}.", {"path": str(open_arg), "app": matches[0]["name"]}
                except Exception:
                    pass

    try:
        os.startfile(str(target))  # type: ignore[attr-defined]
        return True, f"تم فتح «{target.name}» على الكمبيوتر.", {"path": str(target)}
    except Exception as exc:
        return False, f"تعذر فتح «{target.name}»: {exc}", {}
