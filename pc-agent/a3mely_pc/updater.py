"""Seamless, SHA-256 verified in-place self-updater for A3MELY PC Companion.

Replaces the running Windows `.exe` cleanly without asking the user to delete and re-download
manually, preserving `%APPDATA%/A3MELY/config.json` and all pairing credentials.
"""
from __future__ import annotations

import hashlib
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Callable

from a3mely_pc import (
    PC_AGENT_VERSION,
    PC_AGENT_VERSION_NAME,
    UPDATE_DOWNLOAD_URLS,
    UPDATE_META_URL,
)
from a3mely_pc.http_client import classify_network_error, download_file_resilient, http_request_json

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def check_for_update(timeout: float = 6.0) -> dict[str, Any]:
    """Check if a newer A3MELY PC build is published (bypasses CDN stale cache)."""
    import time as _time

    ts = int(_time.time())
    best_data: dict[str, Any] | None = None
    last_err = ""
    for base_url in (UPDATE_META_URL,):
        sep = "&" if "?" in base_url else "?"
        data, status, err = http_request_json("GET", f"{base_url}{sep}t={ts}", timeout=timeout)
        if isinstance(data, dict) and int(data.get("version_code") or 0) > 0:
            if best_data is None or int(data.get("version_code") or 0) > int(best_data.get("version_code") or 0):
                best_data = data
            if int(data.get("version_code") or 0) > PC_AGENT_VERSION:
                break
        elif status == 0 and err:
            last_err = err

    if best_data is None:
        return {
            "available": False,
            "current_version": PC_AGENT_VERSION,
            "current_name": PC_AGENT_VERSION_NAME,
            "error": (
                f"تعذر الاتصال للتحقق من التحديث ({classify_network_error(last_err)})."
                if last_err
                else "تعذر قراءة بيانات التحديث حالياً."
            ),
        }
    data = best_data

    latest_ver = int(data.get("version_code") or 0)
    latest_name = str(data.get("version_name") or f"1.{latest_ver}")
    sha256 = str(data.get("sha256") or "").strip().lower()
    size_mb = float(data.get("size_mb") or 0.0)
    return {
        "available": latest_ver > PC_AGENT_VERSION,
        "current_version": PC_AGENT_VERSION,
        "current_name": PC_AGENT_VERSION_NAME,
        "latest_version": latest_ver,
        "latest_name": latest_name,
        "sha256": sha256,
        "size_mb": size_mb,
        "error": "",
    }


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(131072), b""):
            h.update(chunk)
    return h.hexdigest().lower()


def _launch_windows_swap_script(current_exe: Path, new_exe: Path, pid: int) -> None:
    """Spawn a 100% invisible helper that waits for PID exit, swaps the exe, and relaunches."""
    cur_str = str(current_exe).replace("'", "''")
    new_str = str(new_exe).replace("'", "''")
    ps_cmd = (
        f"try {{ Wait-Process -Id {int(pid)} -Timeout 25 -ErrorAction SilentlyContinue }} catch {{}}; "
        f"$moved = $false; "
        f"for ($i = 0; $i -lt 10; $i++) {{ "
        f"Start-Sleep -Milliseconds 400; "
        f"try {{ Move-Item -LiteralPath '{new_str}' -Destination '{cur_str}' -Force -ErrorAction Stop; $moved = $true; break }} catch {{}} "
        f"}}; "
        f"if (Test-Path -LiteralPath '{cur_str}') {{ Start-Process -FilePath '{cur_str}' -ArgumentList '--replace' }}"
    )
    si = subprocess.STARTUPINFO()
    si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    si.wShowWindow = 0  # SW_HIDE
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-WindowStyle", "Hidden", "-Command", ps_cmd],
        startupinfo=si,
        creationflags=creationflags,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        close_fds=True,
    )


def download_and_apply_update(
    meta: dict[str, Any] | None = None,
    *,
    on_progress: Callable[[int, int], None] | None = None,
    on_shutdown: Callable[[], None] | None = None,
) -> tuple[bool, str]:
    """Download, SHA-256 verify, and hot-swap the running Windows `.exe` in place."""
    info = meta or check_for_update()
    if info.get("error"):
        return False, str(info["error"])
    if not info.get("available"):
        return False, f"لديك أحدث نسخة بالفعل (v{PC_AGENT_VERSION_NAME}) ✅"

    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return (
            False,
            f"يتوفر تحديث جديد (v{info['latest_name']}) — التحديث التلقائي يعمل من ملف التطبيق التنفيذي.",
        )

    current_exe = Path(sys.executable).resolve()
    staged_exe = current_exe.with_name(f"{current_exe.stem}.update.exe")

    dl_ok = False
    dl_err = ""
    for mirror in UPDATE_DOWNLOAD_URLS:
        ok, err = download_file_resilient((mirror,), staged_exe, timeout=45.0, on_progress=on_progress)
        if ok and staged_exe.is_file():
            try:
                if staged_exe.stat().st_size >= 2_000_000 and staged_exe.read_bytes()[:2] == b"MZ":
                    dl_ok = True
                    break
            except Exception:
                pass
            staged_exe.unlink(missing_ok=True)
            dl_err = "LFS pointer or incomplete binary"
        else:
            dl_err = err or dl_err

    if not dl_ok or not staged_exe.is_file():
        return False, f"تعذر تحميل التحديث ({classify_network_error(dl_err)})."

    try:
        expected_sha = str(info.get("sha256") or "").strip().lower()
        if not _SHA256_RE.match(expected_sha):
            staged_exe.unlink(missing_ok=True)
            return False, "فشل التحقق من توقيع التحديث (SHA-256 مفقود أو غير صالح) — تم إلغاء التثبيت حمايةً لجهازك."
        if staged_exe.is_symlink() or _sha256_file(staged_exe) != expected_sha:
            staged_exe.unlink(missing_ok=True)
            return False, "فشل التحقق من سلامة ملف التحديث (SHA-256) — جرب مرة أخرى."

        _launch_windows_swap_script(current_exe, staged_exe, os.getpid())
        if on_shutdown:
            on_shutdown()
        return True, f"جاري تثبيت التحديث (v{info['latest_name']}) وإعادة تشغيل التطبيق تلقائياً..."
    except Exception as exc:
        staged_exe.unlink(missing_ok=True)
        return False, f"تعذر تطبيق التحديث: {exc}"
