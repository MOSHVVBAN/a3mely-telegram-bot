"""Single Source of Truth loader for A3MELY release versions (`versions.json`).

All backend modules (`phone/android_bridge.py`, `pc/pc_bridge.py`, `pc/pc_ui.py`, etc.)
read release numbers from here instead of duplicating hard-coded version constants.
"""
from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

VERSIONS_FILE = Path(__file__).resolve().parent.parent / "versions.json"


@lru_cache(maxsize=1)
def load_versions() -> dict[str, Any]:
    """Read and cache `versions.json` from the repository root."""
    data = json.loads(VERSIONS_FILE.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("versions.json must contain a JSON object")
    return data


def get_android_version() -> tuple[str, int]:
    """Return `(version_name, version_code)` for the Android companion APK."""
    info = load_versions().get("android") or {}
    return str(info["version_name"]).strip(), int(info["version_code"])


def get_desktop_version() -> tuple[str, int]:
    """Return `(version, version_code)` for the Windows Tauri Desktop app."""
    info = load_versions().get("desktop") or {}
    return str(info["version"]).strip(), int(info["version_code"])


def get_web_version() -> str:
    """Return the current Web PWA version string."""
    info = load_versions().get("web") or {}
    return str(info["version"]).strip()


ANDROID_VERSION_NAME: str = get_android_version()[0]
ANDROID_VERSION_CODE: int = get_android_version()[1]
DESKTOP_VERSION_NAME: str = get_desktop_version()[0]
DESKTOP_VERSION_CODE: int = get_desktop_version()[1]
WEB_VERSION: str = get_web_version()

__all__ = [
    "ANDROID_VERSION_CODE",
    "ANDROID_VERSION_NAME",
    "DESKTOP_VERSION_CODE",
    "DESKTOP_VERSION_NAME",
    "VERSIONS_FILE",
    "WEB_VERSION",
    "get_android_version",
    "get_desktop_version",
    "get_web_version",
    "load_versions",
]
