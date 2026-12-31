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

from core import anti_bot as _ab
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


_GENERIC_LOGIN_ERR = "بيانات الدخول غير صحيحة."
_GENERIC_REGISTER_ERR = "تعذّر إنشاء الحساب بهذه البيانات، جرّب تسجيل الدخول أو استخدام بريد آخر."
_GENERIC_FORGOT_MSG = "إذا كان البريد مسجلاً لدينا فستصلك رسالة قريباً."
_DUMMY_SALT_HEX = "00" * 32

hash_password = _ab.hash_password
_hash_password_legacy_v1 = _ab._hash_password_legacy_v1
needs_password_rehash = _ab.needs_password_rehash
verify_password = _ab.verify_password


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
    hp_field: str = ""
    form_opened_at: float = 0
    turnstile_token: str = ""


class ProfileUpdateRequest(BaseModel):
    user_name: str = ""


class ChangePasswordRequest(BaseModel):
    current_password: str = ""
    new_password: str = ""


class GoogleAuthRequest(BaseModel):
    credential: str = ""
    id_token: str = ""
    code: str = ""
    redirect_uri: str = ""


class ForgotPasswordRequest(BaseModel):
    email: str = ""


class ResetPasswordRequest(BaseModel):
    email: str = ""
    code: str = ""
    new_password: str = ""


def build_web_auth_router() -> APIRouter:
    router = APIRouter(prefix="/api/web/auth", tags=["web-auth"])

    @router.post("/register")
    async def web_auth_register(req: EmailAuthRequest, request: Request) -> dict[str, Any]:
        ip = client_ip(request)
        enforce_rate_limit(f"auth_reg:{ip}", max_hits=6, window_sec=300, ip=ip, endpoint="/api/web/auth/register")
        _ab.validate_human_submission(req.hp_field, req.form_opened_at)
        _ab.verify_turnstile_token(req.turnstile_token, ip)
        email = (req.email or "").strip().lower()
        password = req.password or ""
        if not _EMAIL_RE.match(email) or _ab.is_disposable_email(email):
            raise HTTPException(status_code=400, detail=_GENERIC_REGISTER_ERR)
        if pwd_err := _ab.validate_password_strength(password):
            raise HTTPException(status_code=400, detail=pwd_err)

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
                raise HTTPException(status_code=400, detail=_GENERIC_REGISTER_ERR)

        uid = 800_000_000_000 + secrets.randbelow(89_999_999_999)
        uname = (req.user_name or "").strip()[:40] or email.split("@")[0][:30]
        salt_hex, hash_hex = hash_password(password)

        with _auth_db() as conn:
            taken = conn.execute("SELECT user_id FROM web_accounts WHERE email = ?", (email,)).fetchone()
            if taken:
                raise HTTPException(status_code=400, detail=_GENERIC_REGISTER_ERR)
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
        try:
            from core.email_service import send_email_bg
            send_email_bg(
                email,
                to_name=uname,
                subject="أهلاً بك في A3MELY",
                title="تم إنشاء حسابك في A3MELY بنجاح",
                message=f"أهلاً {uname}! تم تفعيل حسابك بنجاح ويمكنك الآن المزامنة عبر كل أجهزتك.",
            )
        except Exception:
            pass
        return {
            "ok": True,
            "user_id": int(uid),
            "user_name": uname,
            "email": email,
            "telegram_linked": is_telegram_uid(uid),
            "is_new_account": True,
            "session_token": token,
        }

    @router.post("/login")
    async def web_auth_login(req: EmailAuthRequest, request: Request) -> dict[str, Any]:
        ip = client_ip(request)
        email = (req.email or "").strip().lower()
        _ab.check_auth_lockout(ip, email)
        enforce_rate_limit(f"auth_login:{ip}", max_hits=15, window_sec=60, ip=ip, endpoint="/api/web/auth/login")
        password = req.password or ""
        if not email or not password:
            raise HTTPException(status_code=401, detail=_GENERIC_LOGIN_ERR)

        with _auth_db() as conn:
            row = conn.execute(
                "SELECT user_id, user_name, pwd_salt, pwd_hash FROM web_accounts WHERE email = ?",
                (email,),
            ).fetchone()
            if not row:
                hash_password(password, salt_hex=_DUMMY_SALT_HEX)
                _ab.record_auth_failure(ip, email)
                raise HTTPException(status_code=401, detail=_GENERIC_LOGIN_ERR)
            stored_salt, stored_hash = str(row[2]), str(row[3])
            if not verify_password(password, stored_salt, stored_hash):
                _ab.record_auth_failure(ip, email)
                raise HTTPException(status_code=401, detail=_GENERIC_LOGIN_ERR)
            _ab.clear_auth_failures(ip, email)
            if needs_password_rehash(stored_hash):
                new_salt, new_hash = hash_password(password)
                conn.execute(
                    "UPDATE web_accounts SET pwd_salt = ?, pwd_hash = ? WHERE email = ?",
                    (new_salt, new_hash, email),
                )
                conn.commit()

        uid, uname = int(row[0]), str(row[1] or email.split("@")[0])
        token = issue_web_session_token(uid, ttl_seconds=30 * 86400)
        try:
            from core.email_service import send_email_bg
            send_email_bg(
                email,
                to_name=uname,
                subject="أهلاً بك في A3MELY",
                title="تم إنشاء حسابك في A3MELY بنجاح",
                message=f"أهلاً {uname}! تم تفعيل حسابك بنجاح ويمكنك الآن المزامنة عبر كل أجهزتك.",
            )
        except Exception:
            pass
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
        if pwd_err := _ab.validate_password_strength(new_pwd):
            raise HTTPException(status_code=400, detail=pwd_err)
        with _auth_db() as conn:
            row = conn.execute(
                "SELECT email, pwd_salt, pwd_hash FROM web_accounts WHERE user_id = ? LIMIT 1",
                (int(auth_uid),),
            ).fetchone()
            if not row or not verify_password(cur_pwd, str(row[1]), str(row[2])):
                raise HTTPException(status_code=401, detail=_GENERIC_LOGIN_ERR)
            salt_hex, hash_hex = hash_password(new_pwd)
            conn.execute(
                "UPDATE web_accounts SET pwd_salt = ?, pwd_hash = ? WHERE email = ?",
                (salt_hex, hash_hex, str(row[0])),
            )
            conn.commit()
        return {"ok": True}

    @router.get("/google/config")
    async def web_auth_google_config() -> dict[str, Any]:
        cid = os.getenv("GOOGLE_CLIENT_ID", "").strip()
        return {
            "ok": True,
            "enabled": bool(cid),
            "client_id": cid,
            "turnstile_enabled": _ab.is_turnstile_enabled(),
            "turnstile_site_key": _ab.get_turnstile_site_key(),
        }

    @router.post("/google")
    async def web_auth_google(req: GoogleAuthRequest, request: Request) -> dict[str, Any]:
        import asyncio
        import requests as _req

        ip = client_ip(request)
        enforce_rate_limit(f"auth_google:{ip}", max_hits=10, window_sec=300, ip=ip, endpoint="/api/web/auth/google")
        client_id = os.getenv("GOOGLE_CLIENT_ID", "").strip()
        client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
        if not client_id:
            raise HTTPException(status_code=503, detail="تسجيل الدخول عبر Google غير مفعّل حالياً")

        id_token = (req.credential or req.id_token or "").strip()
        if not id_token and (req.code or "").strip():
            if not client_secret:
                raise HTTPException(status_code=503, detail="إعدادات Google OAuth غير مكتملة")
            def _exchange() -> str:
                r = _req.post(
                    "https://oauth2.googleapis.com/token",
                    data={
                        "code": req.code.strip(),
                        "client_id": client_id,
                        "client_secret": client_secret,
                        "redirect_uri": (req.redirect_uri or "").strip(),
                        "grant_type": "authorization_code",
                    },
                    timeout=12,
                )
                return str(r.json().get("id_token") or "") if r.ok else ""
            id_token = await asyncio.to_thread(_exchange)

        if not id_token:
            raise HTTPException(status_code=400, detail="رمز التحقق من Google مفقود")

        def _verify_token() -> dict[str, Any]:
            r = _req.get("https://oauth2.googleapis.com/tokeninfo", params={"id_token": id_token}, timeout=12)
            return r.json() if r.ok else {}

        info = await asyncio.to_thread(_verify_token)
        if not info or str(info.get("aud") or "") != client_id:
            raise HTTPException(status_code=401, detail="رمز Google غير صالح أو منتهي الصلاحية")
        if str(info.get("email_verified") or "").lower() not in ("true", "1"):
            raise HTTPException(status_code=401, detail="بريد Google غير موثّق")

        email = str(info.get("email") or "").strip().lower()
        g_name = str(info.get("name") or "").strip()[:40] or email.split("@")[0][:30]
        if not _EMAIL_RE.match(email):
            raise HTTPException(status_code=400, detail="البريد الإلكتروني من Google غير صالح")

        existing_uid = verify_web_session_token(request.headers.get("authorization", ""))
        is_new_account = False
        with _auth_db() as conn:
            row = conn.execute(
                "SELECT user_id, user_name FROM web_accounts WHERE email = ?", (email,)
            ).fetchone()
            if row:
                uid = int(row[0])
                uname = str(row[1] or g_name)
                if not row[1] and g_name:
                    conn.execute("UPDATE web_accounts SET user_name = ? WHERE email = ?", (g_name, email))
                    conn.commit()
            else:
                is_new_account = True
                uid = 800_000_000_000 + secrets.randbelow(89_999_999_999)
                if existing_uid and existing_uid > 0:
                    has_em = conn.execute(
                        "SELECT 1 FROM web_accounts WHERE user_id = ? LIMIT 1", (int(existing_uid),)
                    ).fetchone()
                    if not has_em:
                        uid = int(existing_uid)
                uname = g_name
                salt_hex, hash_hex = hash_password(secrets.token_urlsafe(24))
                conn.execute(
                    "INSERT INTO web_accounts (email, user_id, user_name, pwd_salt, pwd_hash, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (email, int(uid), uname, salt_hex, hash_hex, time.time()),
                )
                conn.commit()

        if is_new_account:
            try:
                from core.email_service import send_email_bg
                send_email_bg(
                    email,
                    to_name=uname,
                    subject="أهلاً بك في A3MELY",
                    title="تم تسجيل دخولك بحساب Google بنجاح",
                    message=f"أهلاً {uname}! تم إنشاء حسابك في A3MELY بنجاح وربطه بحساب Google.",
                )
            except Exception:
                pass

        token = issue_web_session_token(uid, ttl_seconds=30 * 86400)
        return {
            "ok": True,
            "user_id": int(uid),
            "user_name": uname,
            "email": email,
            "telegram_linked": is_telegram_uid(uid),
            "is_new_account": is_new_account,
            "session_token": token,
        }

    @router.post("/forgot-password")
    async def web_auth_forgot_password(req: ForgotPasswordRequest, request: Request) -> dict[str, Any]:
        ip = client_ip(request)
        email = (req.email or "").strip().lower()
        enforce_rate_limit(f"auth_forgot_ip:{ip}", max_hits=3, window_sec=3600, ip=ip, endpoint="/api/web/auth/forgot-password")
        if email:
            enforce_rate_limit(f"auth_forgot_em:{email}", max_hits=3, window_sec=3600, ip=ip, endpoint="/api/web/auth/forgot-password")
        if not _EMAIL_RE.match(email):
            return {"ok": True, "message": _GENERIC_FORGOT_MSG}

        with _auth_db() as conn:
            row = conn.execute("SELECT user_name FROM web_accounts WHERE email = ?", (email,)).fetchone()
        if row:
            code = _ab.issue_reset_code(email)
            try:
                from core.email_service import send_email_bg
                send_email_bg(
                    email,
                    to_name=str(row[0] or ""),
                    subject="رمز استعادة كلمة المرور — A3MELY",
                    title="رمز إعادة تعيين كلمة المرور",
                    message=f"رمز التحقق الخاص بك هو: {code} (صالح لمدة 10 دقائق). لو لم تطلب ذلك تجاهل هذه الرسالة.",
                )
            except Exception:
                pass
        return {"ok": True, "message": _GENERIC_FORGOT_MSG}

    @router.post("/reset-password")
    async def web_auth_reset_password(req: ResetPasswordRequest, request: Request) -> dict[str, Any]:
        ip = client_ip(request)
        enforce_rate_limit(f"auth_reset:{ip}", max_hits=10, window_sec=3600, ip=ip, endpoint="/api/web/auth/reset-password")
        email = (req.email or "").strip().lower()
        code = (req.code or "").strip()
        new_pwd = req.new_password or ""
        if pwd_err := _ab.validate_password_strength(new_pwd):
            raise HTTPException(status_code=400, detail=pwd_err)
        if not _ab.verify_and_burn_reset_code(email, code):
            raise HTTPException(status_code=400, detail="رمز التحقق غير صحيح أو منتهي الصلاحية")
        salt_hex, hash_hex = hash_password(new_pwd)
        with _auth_db() as conn:
            conn.execute("UPDATE web_accounts SET pwd_salt = ?, pwd_hash = ? WHERE email = ?", (salt_hex, hash_hex, email))
            conn.commit()
        _ab.clear_auth_failures(ip, email)
        return {"ok": True, "message": "تم تحديث كلمة المرور بنجاح — يمكنك تسجيل الدخول الآن."}

    return router
