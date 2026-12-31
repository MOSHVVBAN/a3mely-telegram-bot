"""Anti-Bot, Anti-Brute-Force, Disposable Email Filter, Reset-Code Burn & Owner Intrusion Alerts."""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
import secrets
import threading
import time
from collections import defaultdict, deque
from typing import Any

import requests
from fastapi import HTTPException

GENERIC_REGISTER_ERR = "تعذّر إنشاء الحساب بهذه البيانات، جرّب تسجيل الدخول أو استخدام بريد آخر."
GENERIC_LOCKOUT_ERR = "محاولات كثيرة جداً — يرجى المحاولة بعد قليل."

# Common disposable / throwaway email domains blocked at registration
DISPOSABLE_EMAIL_DOMAINS: frozenset[str] = frozenset(
    {
        "10minutemail.com", "10minutemail.net", "20minutemail.com", "burnermail.io",
        "dispostable.com", "dropmail.me", "emailondeck.com", "fakeinbox.com",
        "fakemail.net", "getairmail.com", "getnada.com", "guerrillamail.biz",
        "guerrillamail.com", "guerrillamail.de", "guerrillamail.info", "guerrillamail.net",
        "guerrillamail.org", "harakirimail.com", "inboxkitten.com", "jetable.org",
        "mailcatch.com", "maildrop.cc", "mailinator.com", "mailinator.net",
        "mailnesia.com", "mintemail.com", "mohmal.com", "moakt.com", "mytemp.email",
        "nada.email", "sharklasers.com", "spam4.me", "spamgourmet.com",
        "temp-mail.io", "temp-mail.org", "tempail.com", "tempmail.com",
        "tempmail.net", "tempmailaddress.com", "tempmailo.com", "throwawaymail.com",
        "tmpmail.net", "tmpmail.org", "trashmail.com", "trashmail.me", "trashmail.net",
        "wegwerfmail.de", "yopmail.com", "yopmail.fr", "yopmail.net",
    }
)

_LOCKOUT_WINDOW_SEC = 15 * 60
_LOCKOUT_DURATION_SEC = 15 * 60
_LOCKOUT_MAX_FAILS = 5

_VIOLATION_WINDOW_SEC = 10 * 60
_VIOLATION_ALERT_THRESHOLD = 3
_ALERT_COOLDOWN_SEC = 30 * 60

_RESET_CODE_TTL_SEC = 10 * 60
_RESET_CODE_MAX_ATTEMPTS = 5

_LOCK = threading.Lock()
_AUTH_FAILS: dict[str, deque[float]] = defaultdict(deque)
_LOCKED_UNTIL: dict[str, float] = {}
_IP_VIOLATIONS: dict[str, deque[float]] = defaultdict(deque)
_ALERT_LAST_SENT: dict[str, float] = {}
# email -> {"code": str, "exp": float, "attempts": int}
_RESET_CODES: dict[str, dict[str, Any]] = {}


def reset_security_state() -> None:
    """Clear in-memory security buckets (used by unit tests)."""
    with _LOCK:
        _AUTH_FAILS.clear()
        _LOCKED_UNTIL.clear()
        _IP_VIOLATIONS.clear()
        _ALERT_LAST_SENT.clear()
        _RESET_CODES.clear()


def is_disposable_email(email: str) -> bool:
    raw = (email or "").strip().lower()
    if "@" not in raw:
        return False
    domain = raw.rsplit("@", 1)[1].strip()
    if domain in DISPOSABLE_EMAIL_DOMAINS:
        return True
    parts = domain.split(".")
    if len(parts) > 2 and ".".join(parts[-2:]) in DISPOSABLE_EMAIL_DOMAINS:
        return True
    return False


def validate_human_submission(
    hp_field: str = "",
    form_opened_at: float | int = 0,
    *,
    min_elapsed_sec: float = 1.5,
) -> None:
    """Reject bot submissions via off-screen Honeypot field and minimum human fill time."""
    if (hp_field or "").strip():
        raise HTTPException(status_code=400, detail=GENERIC_REGISTER_ERR)
    if form_opened_at and float(form_opened_at) > 0:
        opened = float(form_opened_at)
        if opened > 1e12:
            opened = opened / 1000.0
        elapsed = time.time() - opened
        if elapsed < min_elapsed_sec:
            raise HTTPException(status_code=400, detail=GENERIC_REGISTER_ERR)


def get_turnstile_site_key() -> str:
    return os.getenv("TURNSTILE_SITE_KEY", "").strip()


def is_turnstile_enabled() -> bool:
    return bool(get_turnstile_site_key() and os.getenv("TURNSTILE_SECRET_KEY", "").strip())


def verify_turnstile_token(token: str, remote_ip: str = "") -> None:
    """Verify Cloudflare Turnstile token ONLY when both site & secret keys are configured."""
    if not is_turnstile_enabled():
        return
    clean_tok = (token or "").strip()
    if not clean_tok:
        raise HTTPException(status_code=400, detail=GENERIC_REGISTER_ERR)
    secret = os.getenv("TURNSTILE_SECRET_KEY", "").strip()
    try:
        resp = requests.post(
            "https://challenges.cloudflare.com/turnstile/v0/siteverify",
            data={"secret": secret, "response": clean_tok, "remoteip": remote_ip},
            timeout=8,
        )
        ok = bool(resp.ok and resp.json().get("success"))
    except Exception:
        ok = False
    if not ok:
        raise HTTPException(status_code=400, detail=GENERIC_REGISTER_ERR)


def _send_owner_intrusion_alert(ip: str, endpoint: str, count: int) -> None:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    owners: list[int] = []
    for env_name in ("OWNER_ID", "OWNER_USER_ID", "ADMIN_USER_ID"):
        raw = os.getenv(env_name, "").strip()
        if raw.isdigit() and int(raw) not in owners:
            owners.append(int(raw))
    if not token or not owners:
        return
    msg = (
        f"[A3MELY Security Alert]\n"
        f"IP: {ip}\n"
        f"Endpoint: {endpoint}\n"
        f"Violations (10m): {count}"
    )

    def _dispatch() -> None:
        for oid in owners:
            try:
                requests.post(
                    f"https://api.telegram.org/bot{token}/sendMessage",
                    json={"chat_id": oid, "text": msg},
                    timeout=8,
                )
            except Exception:
                logging.debug("Could not send intrusion alert to owner %s", oid)

    threading.Thread(target=_dispatch, daemon=True).start()


def record_security_violation(ip: str, endpoint: str, *, force_alert: bool = False) -> bool:
    """Record rate-limit/lockout violation and notify Owner on Telegram (30m cooldown per IP)."""
    clean_ip = (ip or "unknown").strip()[:64]
    now = time.time()
    should_alert = False
    strike_count = 0
    with _LOCK:
        q = _IP_VIOLATIONS[clean_ip]
        cutoff = now - _VIOLATION_WINDOW_SEC
        while q and q[0] < cutoff:
            q.popleft()
        q.append(now)
        strike_count = len(q)
        last_sent = _ALERT_LAST_SENT.get(clean_ip, 0.0)
        if (force_alert or strike_count >= _VIOLATION_ALERT_THRESHOLD) and (now - last_sent) >= _ALERT_COOLDOWN_SEC:
            _ALERT_LAST_SENT[clean_ip] = now
            should_alert = True
    if should_alert:
        _send_owner_intrusion_alert(clean_ip, endpoint, strike_count)
    return should_alert


def check_auth_lockout(ip: str, email: str = "") -> None:
    """Raise HTTP 429 if IP or email is currently under progressive lockout."""
    now = time.time()
    keys = [f"ip:{ip}"]
    if email:
        keys.append(f"em:{email.strip().lower()}")
    with _LOCK:
        for k in keys:
            until = _LOCKED_UNTIL.get(k, 0.0)
            if until > now:
                raise HTTPException(status_code=429, detail=GENERIC_LOCKOUT_ERR)
            elif until:
                _LOCKED_UNTIL.pop(k, None)


def record_auth_failure(ip: str, email: str = "", *, endpoint: str = "/api/web/auth/login") -> bool:
    """Track failed login attempt; lock IP/email for 15 min after 5 failures in 15 min."""
    now = time.time()
    cutoff = now - _LOCKOUT_WINDOW_SEC
    keys = [f"ip:{ip}"]
    if email:
        keys.append(f"em:{email.strip().lower()}")
    triggered_lockout = False
    with _LOCK:
        for k in keys:
            q = _AUTH_FAILS[k]
            while q and q[0] < cutoff:
                q.popleft()
            q.append(now)
            if len(q) >= _LOCKOUT_MAX_FAILS:
                _LOCKED_UNTIL[k] = now + _LOCKOUT_DURATION_SEC
                q.clear()
                triggered_lockout = True
    if triggered_lockout:
        record_security_violation(ip, endpoint, force_alert=True)
    return triggered_lockout


def clear_auth_failures(ip: str, email: str = "") -> None:
    keys = [f"ip:{ip}"]
    if email:
        keys.append(f"em:{email.strip().lower()}")
    with _LOCK:
        for k in keys:
            _AUTH_FAILS.pop(k, None)
            _LOCKED_UNTIL.pop(k, None)


def issue_reset_code(email: str) -> str:
    """Issue a 6-digit password reset code valid for 10 minutes (max 5 verification tries)."""
    em = (email or "").strip().lower()
    code = f"{secrets.randbelow(900000) + 100000}"
    with _LOCK:
        _RESET_CODES[em] = {"code": code, "exp": time.time() + _RESET_CODE_TTL_SEC, "attempts": 0}
    return code


def verify_and_burn_reset_code(email: str, code: str) -> bool:
    """Verify 6-digit reset code; burn immediately on success, expiry, or 5 failed attempts."""
    em = (email or "").strip().lower()
    cand = (code or "").strip()
    now = time.time()
    with _LOCK:
        entry = _RESET_CODES.get(em)
        if not entry:
            return False
        if float(entry["exp"]) < now:
            _RESET_CODES.pop(em, None)
            return False
        if hmac.compare_digest(str(entry["code"]), cand):
            _RESET_CODES.pop(em, None)
            return True
        entry["attempts"] = int(entry.get("attempts", 0)) + 1
        if entry["attempts"] >= _RESET_CODE_MAX_ATTEMPTS:
            _RESET_CODES.pop(em, None)
        return False


_SCRYPT_V2_PREFIX = "v2$"


def _password_material(password: str) -> bytes:
    pepper = os.getenv("PASSWORD_PEPPER", "")
    return f"{password}{pepper}".encode("utf-8")


def hash_password(password: str, salt_hex: str | None = None) -> tuple[str, str]:
    """Hash password with scrypt (n=2**15, r=8, p=1, dklen=64), 32-byte salt, and optional PASSWORD_PEPPER."""
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(32)
    dk = hashlib.scrypt(
        _password_material(password), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024 * 1024, dklen=64
    )
    return salt.hex(), f"{_SCRYPT_V2_PREFIX}{dk.hex()}"


def _hash_password_legacy_v1(password: str, salt_hex: str) -> str:
    salt = bytes.fromhex(salt_hex)
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32).hex()


def needs_password_rehash(stored_hash: str) -> bool:
    return not str(stored_hash or "").startswith(_SCRYPT_V2_PREFIX)


def verify_password(password: str, salt_hex: str, expected_hex: str) -> bool:
    """Constant-time password verification supporting v2$ (32B salt + pepper) and legacy v1 hashes."""
    try:
        if str(expected_hex or "").startswith(_SCRYPT_V2_PREFIX):
            _, dk_v2 = hash_password(password, salt_hex=salt_hex)
            return hmac.compare_digest(dk_v2, expected_hex)
        return hmac.compare_digest(_hash_password_legacy_v1(password, salt_hex=salt_hex), expected_hex)
    except Exception:
        return False


_COMMON_WEAK_PASSWORDS: frozenset[str] = frozenset(
    {
        "12345678", "123456789", "1234567890", "00000000", "11111111",
        "password", "password1", "password123", "passw0rd", "p@ssword1",
        "qwerty123", "qwertyui", "abcd1234", "abc12345", "abc123456",
        "admin123", "admin1234", "welcome1", "welcome123", "letmein1",
        "iloveyou1", "a3mely123", "a3mely2025", "a3mely2026",
    }
)


def validate_password_strength(password: str) -> str | None:
    """Return Arabic error message if password is weak, or None when strong enough."""
    pwd = str(password or "")
    if len(pwd) < 8:
        return "كلمة المرور يجب أن تكون 8 أحرف على الأقل وتحتوي على حروف وأرقام."
    if len(pwd) > 128:
        return "كلمة المرور طويلة جداً (الحد الأقصى 128 حرف)."
    if not any(ch.isalpha() for ch in pwd) or not any(ch.isdigit() for ch in pwd):
        return "كلمة المرور ضعيفة — يجب أن تحتوي على حروف وأرقام معاً."
    if len(set(pwd.lower())) < 3:
        return "كلمة المرور ضعيفة — استخدم مزيجاً متنوعاً من الحروف والأرقام."
    if pwd.strip().lower() in _COMMON_WEAK_PASSWORDS:
        return "كلمة المرور شائعة جداً وسهلة التخمين — اختر كلمة مرور أقوى."
    return None
