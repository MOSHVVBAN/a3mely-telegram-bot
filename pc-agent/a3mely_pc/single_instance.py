"""Single-instance Windows process guard for A3MELY PC Companion.

Guarantees strictly ONE A3MELY PC process & tray icon ever runs at a time by cleanly
terminating any stale older `A3MELY-PC*.exe` instance before acquiring a named mutex.
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import time
from pathlib import Path

from a3mely_pc.config import get_config_dir

_MUTEX_NAME = "Local\\A3MELY_PC_SINGLE_INSTANCE_V1"
_MUTEX_HANDLE: int | None = None


def _pid_file() -> Path:
    return get_config_dir() / "agent.pid"


def _kill_stale_instances_windows(my_pid: int) -> None:
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    # 1. Kill previously recorded PID if still running
    pf = _pid_file()
    if pf.is_file():
        try:
            old_pid = int(pf.read_text(encoding="utf-8").strip())
            if old_pid > 0 and old_pid != my_pid:
                subprocess.run(
                    ["taskkill", "/F", "/PID", str(old_pid)],
                    capture_output=True,
                    timeout=4.0,
                    creationflags=creationflags,
                )
        except Exception:
            pass

    # 2. If running as frozen .exe, also clean up any other older A3MELY-PC*.exe processes
    if getattr(sys, "frozen", False):
        for pattern in ("A3MELY-PC*.exe", "A3MELY-PC-Agent.exe"):
            try:
                subprocess.run(
                    ["taskkill", "/F", "/IM", pattern, "/FI", f"PID ne {int(my_pid)}"],
                    capture_output=True,
                    timeout=5.0,
                    creationflags=creationflags,
                )
            except Exception:
                pass
        time.sleep(0.25)


def ensure_single_instance() -> None:
    """Terminate any older A3MELY PC instances and lock the named single-instance mutex."""
    global _MUTEX_HANDLE
    my_pid = os.getpid()

    if sys.platform == "win32":
        _kill_stale_instances_windows(my_pid)
        try:
            kernel32 = ctypes.windll.kernel32
            kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
            kernel32.CreateMutexW.restype = ctypes.c_void_p
            _MUTEX_HANDLE = kernel32.CreateMutexW(None, True, _MUTEX_NAME)
        except Exception:
            _MUTEX_HANDLE = None

    try:
        _pid_file().write_text(str(my_pid), encoding="utf-8")
    except Exception:
        pass


def release_single_instance() -> None:
    """Release mutex and PID file cleanly on exit."""
    global _MUTEX_HANDLE
    try:
        pf = _pid_file()
        if pf.is_file() and pf.read_text(encoding="utf-8").strip() == str(os.getpid()):
            pf.unlink(missing_ok=True)
    except Exception:
        pass

    if sys.platform == "win32" and _MUTEX_HANDLE:
        try:
            kernel32 = ctypes.windll.kernel32
            kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
            kernel32.CloseHandle.restype = ctypes.c_bool
            kernel32.CloseHandle(_MUTEX_HANDLE)
        except Exception:
            pass
        _MUTEX_HANDLE = None
