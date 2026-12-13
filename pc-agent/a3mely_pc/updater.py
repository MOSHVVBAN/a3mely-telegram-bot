"""Seamless, SHA-256 verified in-place self-updater for A3MELY PC Companion.

Replaces the running Windows `.exe` cleanly without asking the user to delete and re-download
manually, preserving `%APPDATA%/A3MELY/config.json` and all pairing credentials.
"""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

from a3mely_pc import (
    PC_AGENT_VERSION,
    PC_AGENT_VERSION_NAME,
    UPDATE_DOWNLOAD_URLS,
    UPDATE_META_URL,
)
from a3mely_pc.http_client import classify_network_error, download_file_resilient, http_request_json


def check_for_update(timeout: float = 10.0) -> dict[str, Any]:
    """Check if a newer A3MELY PC build is published."""
    data, status, err = http_request_json("GET", UPDATE_META_URL, timeout=timeout)
    if status == 0 and err:
        return {
            "available": False,
            "current_version": PC_AGENT_VERSION,
            "current_name": PC_AGENT_VERSION_NAME,
            "error": f"تعذر الاتصال للتحقق من التحديث ({classify_network_error(err)}).",
        }
    if not isinstance(data, dict):
        return {
            "available": False,
            "current_version": PC_AGENT_VERSION,
            "current_name": PC_AGENT_VERSION_NAME,
            "error": "تعذر قراءة بيانات التحديث حالياً.",
        }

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
    """Spawn a tiny hidden `.cmd` helper that waits for current PID exit, replaces the exe, and relaunches."""
    script_path = Path(tempfile.gettempdir()) / f"a3mely_update_{pid}.cmd"
    cur_str = str(current_exe)
    new_str = str(new_exe)
    script_body = (
        "@echo off\r\n"
        "chcp 65001 >nul\r\n"
        f":waitloop\r\n"
        f"tasklist /FI \"PID eq {int(pid)}\" 2>nul | find /I \"{int(pid)}\" >nul\r\n"
        "if not errorlevel 1 (\r\n"
        "  timeout /t 1 /nobreak >nul\r\n"
        "  goto waitloop\r\n"
        ")\r\n"
        "timeout /t 1 /nobreak >nul\r\n"
        f"move /Y \"{new_str}\" \"{cur_str}\" >nul\r\n"
        f"start \"\" \"{cur_str}\" --replace\r\n"
        "del \"%~f0\" >nul 2>&1\r\n"
    )
    script_path.write_text(script_body, encoding="utf-8")
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "DETACHED_PROCESS", 0)
    subprocess.Popen(
        ["cmd.exe", "/c", str(script_path)],
        creationflags=creationflags,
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

    ok, dl_err = download_file_resilient(
        UPDATE_DOWNLOAD_URLS,
        staged_exe,
        timeout=180.0,
        on_progress=on_progress,
    )
    if not ok or not staged_exe.is_file():
        return False, f"تعذر تحميل التحديث ({classify_network_error(dl_err)})."

    try:
        size = staged_exe.stat().st_size
        head = staged_exe.read_bytes()[:2]
        if size < 2_000_000 or head != b"MZ":
            staged_exe.unlink(missing_ok=True)
            return False, "ملف التحديث غير مكتمل — جرب مرة أخرى."

        expected_sha = str(info.get("sha256") or "").strip().lower()
        if expected_sha and _sha256_file(staged_exe) != expected_sha:
            staged_exe.unlink(missing_ok=True)
            return False, "فشل التحقق من سلامة ملف التحديث (SHA-256) — جرب مرة أخرى."

        _launch_windows_swap_script(current_exe, staged_exe, os.getpid())
        if on_shutdown:
            on_shutdown()
        return True, f"جاري تثبيت التحديث (v{info['latest_name']}) وإعادة تشغيل التطبيق تلقائياً..."
    except Exception as exc:
        staged_exe.unlink(missing_ok=True)
        return False, f"تعذر تطبيق التحديث: {exc}"
