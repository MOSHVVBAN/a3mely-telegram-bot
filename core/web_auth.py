"""Email + Password authentication router (`/api/web/auth/*`) for non-Telegram Web App sync.

Uses stdlib `hashlib.scrypt` with per-user random salt and constant-time comparison
(`hmac.compare_digest`). Users can either:
1. Create a standalone account without Telegram (syncing Laptop <-> Mobile cleanly).
2. Link an Email + Password onto their existing Telegram-linked `user_id` so they can
   sign in on any device via either Telegram or Email.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from core.web_security import (
    client_ip,
    enforce_rate_limit,
    issue_web_session_token,
    require_authenticated_user,
    verify_web_session_token,
)

IMMUTABLE_ADMIN_EMAIL = "moshaaban82@gmail.com"
_DB_PATH = Path(__file__).resolve().parent.parent / "a3mely.db"
_EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,120}\.[^@\s]{2,24}$")


def _auth_db() -> Any:
    from core.db_pg_sync import get_sync_db
    conn = get_sync_db(_DB_PATH, timeout=5.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS web_accounts (
            email TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            user_name TEXT NOT NULL DEFAULT '',
            pwd_salt TEXT NOT NULL,
            pwd_hash TEXT NOT NULL,
            created_at REAL NOT NULL
        )
        """
    )
    return conn


def hash_password(password: str, salt_hex: str | None = None) -> tuple[str, str]:
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return salt.hex(), dk.hex()


def verify_password(password: str, salt_hex: str, expected_hex: str) -> bool:
    try:
        _, dk_hex = hash_password(password, salt_hex=salt_hex)
        return hmac.compare_digest(dk_hex, expected_hex)
    except Exception:
        return False


def is_telegram_uid(user_id: int) -> bool:
    """True iff `user_id` is a real Telegram ID (1..799_999_999_999), excluding email-only (800B+) & guests (900B+)."""
    try:
        uid = int(user_id)
        return 0 < uid < 800_000_000_000
    except Exception:
        return False


def get_account_identity(user_id: int, fallback_name: str = "") -> dict[str, Any]:
    """Return authoritative unified account identity (email, telegram_linked, user_name) for `user_id`."""
    uid = int(user_id or 0)
    email = ""
    saved_name = ""
    try:
        with _auth_db() as conn:
            row = conn.execute(
                "SELECT email, user_name FROM web_accounts WHERE user_id = ? LIMIT 1",
                (uid,),
            ).fetchone()
            if row:
                email = str(row[0] or "").strip().lower()
                saved_name = str(row[1] or "").strip()
    except Exception:
        pass
    tg_linked = is_telegram_uid(uid)
    uname = saved_name or (fallback_name or "").strip()[:40] or (email.split("@")[0] if email else "")
    return {
        "user_id": uid,
        "email": email,
        "email_linked": bool(email),
        "telegram_linked": tg_linked,
        "user_name": uname,
    }


def is_immutable_admin_uid(user_id: int) -> bool:
    """Return True strictly if `user_id` is the account registered under `IMMUTABLE_ADMIN_EMAIL`."""
    try:
        with _auth_db() as conn:
            row = conn.execute(
                "SELECT user_id FROM web_accounts WHERE lower(email) = ?",
                (IMMUTABLE_ADMIN_EMAIL,),
            ).fetchone()
            return bool(row and int(row[0]) == int(user_id))
    except Exception:
        return False


class EmailAuthRequest(BaseModel):
    email: str = ""
    password: str = ""
    user_name: str = ""


class ProfileUpdateRequest(BaseModel):
    user_name: str = ""


class ChangePasswordRequest(BaseModel):
    current_password: str = ""
    new_password: str = ""


def build_web_auth_router() -> APIRouter:
    router = APIRouter(prefix="/api/web/auth", tags=["web-auth"])

    @router.post("/register")
    async def web_auth_register(req: EmailAuthRequest, request: Request) -> dict[str, Any]:
        enforce_rate_limit(f"auth_reg:{client_ip(request)}", max_hits=10, window_sec=60)
        email = (req.email or "").strip().lower()
        password = req.password or ""
        if not _EMAIL_RE.match(email):
            raise HTTPException(status_code=400, detail="البريد الإلكتروني غير صالح")
        if len(password) < 6:
            raise HTTPException(status_code=400, detail="كلمة المرور يجب أن تكون 6 أحرف على الأقل")

        # If caller already has a valid signed session (e.g. Telegram-linked), preserve their user_id
        existing_uid = verify_web_session_token(request.headers.get("authorization", ""))

        # Prevent Admin Email Squatting: only the verified Telegram owner may register IMMUTABLE_ADMIN_EMAIL
        if email == IMMUTABLE_ADMIN_EMAIL:
            is_owner = False
            if existing_uid and existing_uid > 0:
                raw_ids = os.getenv("OWNER_USER_ID", "") + "," + os.getenv("ADMIN_USER_IDS", "")
                env_ids = {int(x.strip()) for x in raw_ids.split(",") if x.strip().isdigit()}
                if int(existing_uid) in env_ids:
                    is_owner = True
                else:
                    try:
                        from features.owner_bridge import is_verified_owner_async

                        is_owner = bool(await is_verified_owner_async(int(existing_uid), None))
                    except Exception:
                        is_owner = False
            if not is_owner:
                raise HTTPException(
                    status_code=403,
                    detail="هذا البريد محجوز لإدارة النظام — اربط حسابك بتيليجرام أولاً أو استخدم تسجيل الدخول",
                )

        uid = 800_000_000_000 + secrets.randbelow(89_999_999_999)
        uname = (req.user_name or "").strip()[:40] or email.split("@")[0][:30]
        salt_hex, hash_hex = hash_password(password)

        with _auth_db() as conn:
            taken = conn.execute("SELECT user_id FROM web_accounts WHERE email = ?", (email,)).fetchone()
            if taken:
                raise HTTPException(status_code=409, detail="هذا البريد مسجّل بالفعل — جرّب تسجيل الدخول")
            if existing_uid and existing_uid > 0:
                uid_already_has_email = conn.execute(
                    "SELECT 1 FROM web_accounts WHERE user_id = ? LIMIT 1",
                    (int(existing_uid),),
                ).fetchone()
                if not uid_already_has_email:
                    uid = int(existing_uid)
            conn.execute(
                "INSERT INTO web_accounts (email, user_id, user_name, pwd_salt, pwd_hash, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (email, int(uid), uname, salt_hex, hash_hex, time.time()),
            )
            conn.commit()

        token = issue_web_session_token(uid, ttl_seconds=30 * 86400)
        return {
            "ok": True,
            "user_id": int(uid),
            "user_name": uname,
            "email": email,
            "telegram_linked": is_telegram_uid(uid),
            "session_token": token,
        }

    @router.post("/login")
    async def web_auth_login(req: EmailAuthRequest, request: Request) -> dict[str, Any]:
        enforce_rate_limit(f"auth_login:{client_ip(request)}", max_hits=15, window_sec=60)
        email = (req.email or "").strip().lower()
        password = req.password or ""
        if not email or not password:
            raise HTTPException(status_code=400, detail="أدخل البريد الإلكتروني وكلمة المرور")

        with _auth_db() as conn:
            row = conn.execute(
                "SELECT user_id, user_name, pwd_salt, pwd_hash FROM web_accounts WHERE email = ?",
                (email,),
            ).fetchone()
        if not row or not verify_password(password, str(row[2]), str(row[3])):
            raise HTTPException(status_code=401, detail="البريد الإلكتروني أو كلمة المرور غير صحيحة")

        uid, uname = int(row[0]), str(row[1] or email.split("@")[0])
        token = issue_web_session_token(uid, ttl_seconds=30 * 86400)
        return {
            "ok": True,
            "user_id": uid,
            "user_name": uname,
            "email": email,
            "telegram_linked": is_telegram_uid(uid),
            "session_token": token,
        }

    @router.post("/profile")
    async def web_auth_update_profile(req: ProfileUpdateRequest, request: Request) -> dict[str, Any]:
        auth_uid = require_authenticated_user(request)
        enforce_rate_limit(f"auth_prof:{auth_uid}", max_hits=15, window_sec=60)
        uname = re.sub(r"\s+", " ", (req.user_name or "")).strip()[:40]
        if not uname:
            raise HTTPException(status_code=400, detail="الاسم غير صالح")
        with _auth_db() as conn:
            conn.execute(
                "UPDATE web_accounts SET user_name = ? WHERE user_id = ?",
                (uname, int(auth_uid)),
            )
            conn.commit()
        return {"ok": True, "user_name": uname}

    @router.post("/change-password")
    async def web_auth_change_password(req: ChangePasswordRequest, request: Request) -> dict[str, Any]:
        auth_uid = require_authenticated_user(request)
        enforce_rate_limit(f"auth_chpwd:{auth_uid}", max_hits=10, window_sec=300)
        cur_pwd = req.current_password or ""
        new_pwd = req.new_password or ""
        if len(new_pwd) < 6:
            raise HTTPException(status_code=400, detail="كلمة المرور الجديدة يجب أن تكون 6 أحرف على الأقل")
        with _auth_db() as conn:
            row = conn.execute(
                "SELECT email, pwd_salt, pwd_hash FROM web_accounts WHERE user_id = ? LIMIT 1",
                (int(auth_uid),),
            ).fetchone()
            if not row:
                raise HTTPException(status_code=404, detail="لا يوجد حساب بريد إلكتروني مرتبط بهذه الجلسة")
            if not verify_password(cur_pwd, str(row[1]), str(row[2])):
                raise HTTPException(status_code=401, detail="كلمة المرور الحالية غير صحيحة")
            salt_hex, hash_hex = hash_password(new_pwd)
            conn.execute(
                "UPDATE web_accounts SET pwd_salt = ?, pwd_hash = ? WHERE email = ?",
                (salt_hex, hash_hex, str(row[0])),
            )
            conn.commit()
        return {"ok": True}

    return router
