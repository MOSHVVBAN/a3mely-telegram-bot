"""Security layer for the A3MELY Web App API (`/api/web/*`).

Single Source of Truth for:
- HMAC-SHA256 signed session tokens (eliminates `user_id` IDOR across all endpoints)
- Sliding-window rate limiting per IP/user (protects Gemini & Lexmount quotas)
- Strict base64 upload size validation (prevents memory exhaustion)
- Client-supplied chat history sanitization (mitigates DevTools prompt injection)
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import time
from collections import defaultdict, deque
from typing import Any

from fastapi import HTTPException, Request

_RATE_BUCKETS: dict[str, deque[float]] = defaultdict(deque)
_MAX_UPLOAD_BYTES = 12 * 1024 * 1024  # 12 MB raw (~16 MB base64)
_PROMPT_INJECT_PREFIX_RE = re.compile(r"^\s*(?:SYSTEM\s*:|\[SYSTEM\b|<system>)", re.I)


def _signing_key() -> bytes:
    seed = (
        os.getenv("WEB_SESSION_SECRET", "").strip()
        or os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
        or "a3mely-dev-local-fallback-key"
    )
    return hashlib.sha256(f"a3mely-web-session-v1:{seed}".encode("utf-8")).digest()


def issue_web_session_token(user_id: int, *, ttl_seconds: int = 30 * 86400) -> str:
    """Create a signed HMAC-SHA256 Bearer token bound to `user_id`."""
    uid = int(user_id)
    exp = int(time.time()) + int(ttl_seconds)
    nonce = secrets.token_hex(6)
    payload = f"{uid}.{exp}.{nonce}"
    sig = hmac.new(_signing_key(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def issue_guest_session() -> tuple[int, str]:
    """Generate a high-entropy isolated guest user_id (>= 900B) and its signed token."""
    guest_id = 900_000_000_000 + secrets.randbelow(89_999_999_999)
    return guest_id, issue_web_session_token(guest_id, ttl_seconds=7 * 86400)


def verify_web_session_token(token: str) -> int | None:
    """Verify signature + expiry and return bound `user_id`, or None if invalid."""
    raw = (token or "").strip()
    if raw.lower().startswith("bearer "):
        raw = raw[7:].strip()
    parts = raw.split(".")
    if len(parts) != 4:
        return None
    uid_s, exp_s, nonce, sig = parts
    try:
        uid = int(uid_s)
        exp = int(exp_s)
    except ValueError:
        return None
    if uid <= 0 or exp < int(time.time()):
        return None
    payload = f"{uid_s}.{exp_s}.{nonce}"
    expected = hmac.new(_signing_key(), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return None
    return uid


def require_authenticated_user(request: Request) -> int:
    """Extract and cryptographically verify the caller's `user_id` from `X-User-Authorization` or `Authorization: Bearer`."""
    auth = request.headers.get("x-user-authorization") or request.headers.get("authorization", "")
    uid = verify_web_session_token(auth)
    if uid is None:
        raise HTTPException(status_code=401, detail="Invalid or missing session token")
    return uid


def optional_authenticated_user(request: Request) -> int | None:
    """Return verified `user_id` if a valid Bearer token is present, otherwise None."""
    auth = request.headers.get("x-user-authorization") or request.headers.get("authorization", "")
    return verify_web_session_token(auth)


def client_ip(request: Request) -> str:
    """Safely extract caller IP behind HF Spaces / Vercel / Cloudflare proxies."""
    for hdr in ("cf-connecting-ip", "x-real-ip", "x-forwarded-for"):
        raw = request.headers.get(hdr, "").strip()
        if raw:
            first = raw.split(",")[0].strip()
            if first and first.lower() != "unknown":
                return first[:64]
    return (request.client.host if request.client else "unknown")[:64]


def enforce_rate_limit(
    bucket_key: str,
    *,
    max_hits: int,
    window_sec: int = 60,
    ip: str = "",
    endpoint: str = "",
) -> None:
    """Sliding-window in-memory rate limiter raising HTTP 429 and notifying Owner on abuse."""
    now = time.time()
    cutoff = now - window_sec
    q = _RATE_BUCKETS[bucket_key]
    while q and q[0] < cutoff:
        q.popleft()
    if len(q) >= max_hits:
        try:
            from core.anti_bot import record_security_violation
            eff_ip = ip or (bucket_key.split(":", 1)[1] if ":" in bucket_key else bucket_key)
            eff_ep = endpoint or bucket_key.split(":", 1)[0]
            record_security_violation(eff_ip, eff_ep)
        except Exception:
            pass
        raise HTTPException(status_code=429, detail="محاولات كثيرة جداً — يرجى المحاولة بعد قليل.")
    q.append(now)


def validate_base64_limit(b64_data: str | None, *, max_bytes: int = _MAX_UPLOAD_BYTES) -> None:
    """Reject oversized base64 uploads BEFORE decoding into RAM."""
    if not b64_data:
        return
    # Base64 expands bytes by ~4/3; add small margin for data URL prefix
    max_chars = int(max_bytes * 1.4) + 256
    if len(b64_data) > max_chars:
        raise HTTPException(status_code=413, detail="Uploaded file exceeds 12 MB server limit.")


def sanitize_client_history(history: list[dict[str, Any]] | None) -> list[dict[str, str]] | None:
    """Sanitize client-supplied thread history to prevent oversized or SYSTEM-spoofed entries."""
    if history is None:
        return None
    clean: list[dict[str, str]] = []
    for item in history[-12:]:
        if not isinstance(item, dict):
            continue
        role = "user" if str(item.get("role", "")).lower() == "user" else "model"
        content = str(item.get("content") or "").strip()[:2500]
        if not content:
            continue
        # Strip forged SYSTEM: prefixes from client-controlled history
        content = _PROMPT_INJECT_PREFIX_RE.sub("", content).strip()
        if content:
            clean.append({"role": role, "content": content})
    return clean
