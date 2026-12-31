"""Single Source of Truth for A3MELY Admin Identity & One-Time Permanent Claim.

Persists verified admin `user_id`s permanently in SQLite (`admin_identities` in `a3mely.db`,
which is automatically synced to the private HF brain DB backup).
Every current and future admin-only route or UI feature checks `is_admin_uid(uid)` or
`require_admin_user(request)` — zero scattered checks.
"""
from __future__ import annotations

import hmac
import os
import sqlite3
import time
from pathlib import Path
from typing import Any

from fastapi import HTTPException, Request

from core.web_security import require_authenticated_user

_DB_PATH = Path(os.getenv("A3MELY_DB_PATH", str(Path(__file__).resolve().parent.parent / "a3mely.db")))
_INITIALIZED_DBS: set[str] = set()


def _db() -> Any:
    from core.db_pg_sync import get_sync_db
    db_str = str(_DB_PATH)
    conn = get_sync_db(_DB_PATH, timeout=5.0)
    conn.row_factory = sqlite3.Row
    if db_str not in _INITIALIZED_DBS:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS admin_identities (
                user_id INTEGER PRIMARY KEY,
                label TEXT NOT NULL DEFAULT 'admin',
                source TEXT NOT NULL DEFAULT 'claim',
                created_at REAL NOT NULL
            )
            """
        )
        conn.commit()
        _INITIALIZED_DBS.add(db_str)
    return conn


def _env_admin_ids() -> set[int]:
    raw = os.getenv("OWNER_USER_ID", "") + "," + os.getenv("ADMIN_USER_IDS", "")
    return {int(x.strip()) for x in raw.split(",") if x.strip().isdigit()}


def _table_admin_ids(conn: sqlite3.Connection) -> set[int]:
    ids: set[int] = set()
    try:
        for r in conn.execute("SELECT user_id FROM admin_identities").fetchall():
            if r and r[0]:
                ids.add(int(r[0]))
    except Exception:
        pass
    try:
        row = conn.execute("SELECT value FROM owner_config WHERE key = 'owner_chat_id' LIMIT 1").fetchone()
        if row and str(row[0]).strip().isdigit():
            ids.add(int(str(row[0]).strip()))
    except Exception:
        pass
    try:
        from core.web_auth import IMMUTABLE_ADMIN_EMAIL

        row = conn.execute(
            "SELECT user_id FROM web_accounts WHERE lower(email) = lower(?) LIMIT 1",
            (IMMUTABLE_ADMIN_EMAIL,),
        ).fetchone()
        if row and row[0]:
            ids.add(int(row[0]))
    except Exception:
        pass
    return ids


def register_admin_uid(user_id: int, *, label: str = "admin", source: str = "claim") -> bool:
    uid = int(user_id or 0)
    if uid <= 0:
        return False
    now = time.time()
    with _db() as conn:
        conn.execute(
            """
            INSERT INTO admin_identities (user_id, label, source, created_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                label = COALESCE(NULLIF(excluded.label, ''), admin_identities.label)
            """,
            (uid, (label or "admin")[:48], (source or "claim")[:32], now),
        )
        conn.commit()
    return True


def is_admin_locked() -> bool:
    """Return True once at least one permanent admin is locked in `admin_identities`."""
    try:
        with _db() as conn:
            row = conn.execute("SELECT COUNT(*) FROM admin_identities").fetchone()
            return bool(row and int(row[0] or 0) > 0)
    except Exception:
        return False


def get_all_admin_uids() -> list[int]:
    """Return all verified admin user IDs across DB + env."""
    ids = set(_env_admin_ids())
    try:
        with _db() as conn:
            ids.update(_table_admin_ids(conn))
    except Exception:
        pass
    return sorted(uid for uid in ids if uid > 0)


def is_admin_uid(user_id: int) -> bool:
    """Canonical admin check. Auto-pins env/owner matches into `admin_identities` on first hit."""
    uid = int(user_id or 0)
    if uid <= 0:
        return False
    if uid in _env_admin_ids():
        try:
            register_admin_uid(uid, label="owner", source="env")
        except Exception:
            pass
        return True
    try:
        with _db() as conn:
            row = conn.execute("SELECT 1 FROM admin_identities WHERE user_id = ? LIMIT 1", (uid,)).fetchone()
            if row:
                return True
            if uid in _table_admin_ids(conn):
                register_admin_uid(uid, label="owner", source="auto_verified")
                return True
    except Exception:
        pass
    return False


def claim_primary_admin_once(user_id: int, *, secret: str = "") -> tuple[bool, str]:
    """One-time permanent admin registration for the authenticated account.

    Allowed when:
    - Caller is already a verified admin (permanently locks their UID), OR
    - No admin is locked yet (first-time bootstrap claim), OR
    - `ADMIN_CLAIM_SECRET` env var is set and matches `secret` (constant-time).
    """
    uid = int(user_id or 0)
    if uid <= 0:
        return False, "حساب غير صالح"

    if is_admin_uid(uid):
        register_admin_uid(uid, label="primary_admin", source="verified_claim")
        return True, "تم تثبيت حسابك كأدمن بشكل دائم بنجاح"

    expected_secret = os.getenv("ADMIN_CLAIM_SECRET", "").strip()
    if expected_secret and secret and hmac.compare_digest(secret.strip(), expected_secret):
        register_admin_uid(uid, label="primary_admin", source="secret_claim")
        return True, "تم التحقق وتثبيت حسابك كأدمن بشكل دائم"

    if not is_admin_locked() and not get_all_admin_uids():
        register_admin_uid(uid, label="primary_admin", source="first_claim")
        return True, "تم تسجيل وتثبيت هذا الحساب كأدمن نهائياً"

    return False, "حساب الأدمن مثبّت بالفعل على معرف آخر"


def require_admin_user(request: Request) -> int:
    """FastAPI dependency/helper: verify signed session AND canonical admin identity."""
    uid = require_authenticated_user(request)
    if not is_admin_uid(uid):
        raise HTTPException(status_code=403, detail="Admin access required")
    return uid


def get_admin_status_for_uid(user_id: int) -> dict[str, Any]:
    uid = int(user_id or 0)
    is_adm = is_admin_uid(uid)
    locked = is_admin_locked()
    can_claim = is_adm or (not locked and not get_all_admin_uids()) or bool(os.getenv("ADMIN_CLAIM_SECRET", "").strip())
    return {
        "ok": True,
        "uid": uid,
        "is_admin": is_adm,
        "admin_locked": locked,
        "can_claim": can_claim and not (is_adm and locked),
    }
