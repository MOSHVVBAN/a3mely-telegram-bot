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


def close_windows_by_title(keywords: list[str]) -> int:
    """Gracefully send WM_CLOSE (<5ms) to any visible top-level window matching keywords."""
    if sys.platform != "win32":
        return 0
    import ctypes

    user32 = ctypes.windll.user32
    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    WM_CLOSE = 0x0010
    closed = 0
    clean_keys = [k for k in (normalize_app_text(x) for x in keywords) if len(k) >= 3]
    if not clean_keys:
        return 0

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


def open_project_or_file_on_pc(
    query: str,
    *,
    app_name: str = "",
    workspace_dir: str = "",
) -> tuple[bool, str, dict[str, Any]]:
    """Find and open any local file or project folder directly (optionally inside a specific app)."""
    if sys.platform != "win32":
        return False, "فتح الملفات والمشاريع المحلية متاح على Windows فقط.", {}
    target = find_project_or_file(query, workspace_dir=workspace_dir)
    if target is None:
        return False, f"ملقتش ملف أو مشروع باسم «{query}» في مساحة العمل أو المستندات.", {}

    if app_name.strip():
        matches = search_installed_apps(app_name, limit=2)
        if matches:
            exe = str(matches[0].get("target") or "")
            if exe and Path(exe).is_file():
                try:
                    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
                    cmd = [exe, "--open", str(target)] if "netbeans" in exe.lower() else [exe, str(target)]
                    subprocess.Popen(cmd, creationflags=flags, close_fds=True)
                    return True, f"تم فتح «{target.name}» داخل {matches[0]['name']}.", {"path": str(target), "app": matches[0]["name"]}
                except Exception:
                    pass

    try:
        os.startfile(str(target))  # type: ignore[attr-defined]
        return True, f"تم فتح «{target.name}» على الكمبيوتر.", {"path": str(target)}
    except Exception as exc:
        return False, f"تعذر فتح «{target.name}»: {exc}", {}
