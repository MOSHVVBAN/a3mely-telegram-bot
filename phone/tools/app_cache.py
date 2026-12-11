"""Instant SQLite Cache for Installed Android Phone Apps.

Caches discovered installed apps per `(user_id, cache_key)` with a 6-hour TTL and automatic
invalidation when the phone APK version changes or when the user installs/refreshes apps —
eliminating repeated 3-5s Firebase round-trips on everyday app lookups.
"""
from __future__ import annotations

import json
import time

from core.db import get_db

APP_CACHE_TTL_SEC = 6 * 3600  # 6 hours


async def init_app_cache_table() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS phone_installed_apps_cache (
            user_id INTEGER NOT NULL,
            cache_key TEXT NOT NULL,
            apps_json TEXT NOT NULL,
            device_ver INTEGER DEFAULT 0,
            updated_at INTEGER NOT NULL,
            PRIMARY KEY (user_id, cache_key)
        )
        """
    )
    await db.commit()


async def get_cached_apps(
    user_id: int,
    cache_key: str,
    *,
    device_ver: int = 0,
    ttl_sec: int = APP_CACHE_TTL_SEC,
) -> list[dict[str, str]] | None:
    """Return cached `[{"label": ..., "package": ...}]` if fresh & same APK version, else None."""
    await init_app_cache_table()
    db = await get_db()
    row = await (
        await db.execute(
            "SELECT apps_json, device_ver, updated_at FROM phone_installed_apps_cache WHERE user_id = ? AND cache_key = ?",
            (user_id, cache_key),
        )
    ).fetchone()
    if not row:
        return None
    now = int(time.time())
    if (now - int(row["updated_at"] or 0)) > ttl_sec:
        return None
    if device_ver and int(row["device_ver"] or 0) and int(row["device_ver"]) != int(device_ver):
        return None
    try:
        data = json.loads(row["apps_json"] or "[]")
        if isinstance(data, list):
            return [
                {"label": str(a.get("label") or ""), "package": str(a.get("package") or "")}
                for a in data
                if isinstance(a, dict) and a.get("package")
            ]
    except Exception:
        return None
    return None


async def set_cached_apps(
    user_id: int,
    cache_key: str,
    apps: list[dict[str, str]],
    *,
    device_ver: int = 0,
) -> None:
    await init_app_cache_table()
    db = await get_db()
    await db.execute(
        """
        INSERT INTO phone_installed_apps_cache (user_id, cache_key, apps_json, device_ver, updated_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(user_id, cache_key) DO UPDATE SET
            apps_json = excluded.apps_json,
            device_ver = excluded.device_ver,
            updated_at = excluded.updated_at
        """,
        (
            user_id,
            cache_key,
            json.dumps(apps, ensure_ascii=False),
            int(device_ver or 0),
            int(time.time()),
        ),
    )
    await db.commit()


async def invalidate_app_cache(user_id: int) -> None:
    await init_app_cache_table()
    db = await get_db()
    await db.execute("DELETE FROM phone_installed_apps_cache WHERE user_id = ?", (user_id,))
    await db.commit()
