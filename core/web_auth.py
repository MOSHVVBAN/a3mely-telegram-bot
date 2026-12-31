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


_GENERIC_LOGIN_ERR = "بيانات الدخول غير صحيحة."
_GENERIC_REGISTER_ERR = "تعذّر إنشاء الحساب بهذه البيانات، جرّب تسجيل الدخول أو استخدام بريد آخر."
_GENERIC_FORGOT_MSG = "إذا كان البريد مسجلاً لدينا فستصلك رسالة قريباً."
_SCRYPT_V2_PREFIX = "v2$"
_DUMMY_SALT_HEX = "00" * 32


def _password_material(password: str) -> bytes:
    pepper = os.getenv("PASSWORD_PEPPER", "")
    return f"{password}{pepper}".encode("utf-8")


def hash_password(password: str, salt_hex: str | None = None) -> tuple[str, str]:
    """Hash password with scrypt (n=2**15, r=8, p=1, dklen=64), 32-byte salt, and optional PASSWORD_PEPPER."""
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(32)
    dk = hashlib.scrypt(
        _password_material(password),
        salt=salt,
        n=2**15,
        r=8,
        p=1,
        maxmem=64 * 1024 * 1024,
        dklen=64,
    )
    return salt.hex(), f"{_SCRYPT_V2_PREFIX}{dk.hex()}"


def _hash_password_legacy_v1(password: str, salt_hex: str) -> str:
    salt = bytes.fromhex(salt_hex)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
    return dk.hex()


def needs_password_rehash(stored_hash: str) -> bool:
    return not str(stored_hash or "").startswith(_SCRYPT_V2_PREFIX)


def verify_password(password: str, salt_hex: str, expected_hex: str) -> bool:
    """Constant-time password verification supporting both v2$ (32B salt + pepper) and legacy v1 hashes."""
    try:
        if str(expected_hex or "").startswith(_SCRYPT_V2_PREFIX):
            _, dk_v2 = hash_password(password, salt_hex=salt_hex)
            return hmac.compare_digest(dk_v2, expected_hex)
        dk_v1 = _hash_password_legacy_v1(password, salt_hex=salt_hex)
        return hmac.compare_digest(dk_v1, expected_hex)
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
            if not row:
                # Constant-time dummy scrypt derivation prevents timing-based email enumeration
                hash_password(password, salt_hex=_DUMMY_SALT_HEX)
                raise HTTPException(status_code=401, detail=_GENERIC_LOGIN_ERR)
            stored_salt, stored_hash = str(row[2]), str(row[3])
            if not verify_password(password, stored_salt, stored_hash):
                raise HTTPException(status_code=401, detail=_GENERIC_LOGIN_ERR)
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
        if len(new_pwd) < 6:
            raise HTTPException(status_code=400, detail="كلمة المرور الجديدة يجب أن تكون 6 أحرف على الأقل")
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

    _RESET_CODES: dict[str, tuple[str, float]] = {}

    class GoogleAuthRequest(BaseModel):
        credential: str = ""
        code: str = ""
        redirect_uri: str = ""

    class ForgotPasswordRequest(BaseModel):
        email: str = ""

    class ResetPasswordRequest(BaseModel):
        email: str = ""
        code: str = ""
        new_password: str = ""

    @router.get("/google/config")
    async def web_auth_google_config() -> dict[str, Any]:
        cid = os.getenv("GOOGLE_CLIENT_ID", "").strip()
        return {"ok": True, "enabled": bool(cid), "client_id": cid}

    @router.post("/google")
    async def web_auth_google(req: GoogleAuthRequest, request: Request) -> dict[str, Any]:
        import asyncio
        import requests as _req

        enforce_rate_limit(f"auth_google:{client_ip(request)}", max_hits=15, window_sec=60)
        client_id = os.getenv("GOOGLE_CLIENT_ID", "").strip()
        client_secret = os.getenv("GOOGLE_CLIENT_SECRET", "").strip()
        if not client_id:
            raise HTTPException(status_code=503, detail="تسجيل الدخول عبر Google غير مفعّل حالياً")

        id_token = (req.credential or "").strip()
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
            "session_token": token,
        }

    @router.post("/forgot-password")
    async def web_auth_forgot_password(req: ForgotPasswordRequest, request: Request) -> dict[str, Any]:
        enforce_rate_limit(f"auth_forgot:{client_ip(request)}", max_hits=5, window_sec=300)
        email = (req.email or "").strip().lower()
        if not _EMAIL_RE.match(email):
            raise HTTPException(status_code=400, detail="أدخل بريداً إلكترونياً صالحاً")

        with _auth_db() as conn:
            row = conn.execute("SELECT user_name FROM web_accounts WHERE email = ?", (email,)).fetchone()
        if row:
            code = f"{secrets.randbelow(900000) + 100000}"
            _RESET_CODES[email] = (code, time.time() + 900)
            try:
                from core.email_service import send_email_bg
                send_email_bg(
                    email,
                    to_name=str(row[0] or ""),
                    subject="رمز استعادة كلمة المرور — A3MELY",
                    title="رمز إعادة تعيين كلمة المرور",
                    message=f"رمز التحقق الخاص بك هو: {code} (صالح لمدة 15 دقيقة). لو لم تطلب ذلك تجاهل هذه الرسالة.",
                )
            except Exception:
                pass
        return {"ok": True, "message": _GENERIC_FORGOT_MSG}

    @router.post("/reset-password")
    async def web_auth_reset_password(req: ResetPasswordRequest, request: Request) -> dict[str, Any]:
        enforce_rate_limit(f"auth_reset:{client_ip(request)}", max_hits=10, window_sec=300)
        email = (req.email or "").strip().lower()
        code = (req.code or "").strip()
        new_pwd = req.new_password or ""
        if len(new_pwd) < 6:
            raise HTTPException(status_code=400, detail="كلمة المرور الجديدة يجب أن تكون 6 أحرف على الأقل")
        entry = _RESET_CODES.get(email)
        if not entry or entry[1] < time.time() or not hmac.compare_digest(entry[0], code):
            raise HTTPException(status_code=400, detail="رمز التحقق غير صحيح أو منتهي الصلاحية")
        salt_hex, hash_hex = hash_password(new_pwd)
        with _auth_db() as conn:
            conn.execute("UPDATE web_accounts SET pwd_salt = ?, pwd_hash = ? WHERE email = ?", (salt_hex, hash_hex, email))
            conn.commit()
        _RESET_CODES.pop(email, None)
        return {"ok": True, "message": "تم تحديث كلمة المرور بنجاح — يمكنك تسجيل الدخول الآن."}

    return router
