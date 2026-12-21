"""Zero-Knowledge One-Time AES-256-GCM Credential Vault over Firebase Relay.

- Generates a fresh 256-bit (2^256 possibilities) AES-GCM key per login request.
- Key is passed ONLY in URL fragment (#s=...&k=...) so no web server ever logs it.
- User's browser encrypts credentials client-side with WebCrypto AES-256-GCM.
- Bot fetches ciphertext, IMMEDIATELY deletes it from Firebase, decrypts in RAM only,
  and never stores passwords in DB, logs, or training_traces.
"""
import asyncio
import base64
import json
import os
import secrets
import time
from typing import Any

from phone.firebase_relay import _fb_delete, _fb_get

SECURE_LOGIN_WEB_URL = os.getenv(
    "SECURE_LOGIN_WEB_URL",
    "https://a3mely-telegram-bot-web-secure-logi.vercel.app",
).rstrip("/")

# In-memory pending sessions: {session_id: {"key": bytes, "expires": float, "user_id": int}}
_PENDING_SESSIONS: dict[str, dict[str, Any]] = {}


def _b64u_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64u_decode(s: str) -> bytes:
    pad = "=" * (-len(s) % 4)
    return base64.urlsafe_b64decode(s + pad)


def create_secure_login_session(user_id: int, site_label: str, ttl_sec: int = 180) -> tuple[str, str]:
    """Create a 1-time 256-bit AES-GCM login session and return (session_id, secure_url)."""
    session_id = secrets.token_urlsafe(18)  # 144-bit random ID
    key_bytes = secrets.token_bytes(32)     # 256-bit AES key (2^256 possibilities)
    _PENDING_SESSIONS[session_id] = {
        "key": key_bytes,
        "expires": time.time() + ttl_sec,
        "user_id": user_id,
    }
    key_b64 = _b64u_encode(key_bytes)
    site_b64 = _b64u_encode(site_label[:80].encode("utf-8"))
    # Fragment (#...) is NEVER sent to any web server!
    url = f"{SECURE_LOGIN_WEB_URL}/#s={session_id}&k={key_b64}&site={site_b64}"
    return session_id, url


def decrypt_aes256_gcm_payload(key_bytes: bytes, iv_b64: str, ct_b64: str) -> dict:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    iv = _b64u_decode(iv_b64)
    ct = _b64u_decode(ct_b64)
    plain = AESGCM(key_bytes).decrypt(iv, ct, None)
    return json.loads(plain.decode("utf-8"))


async def wait_and_consume_credentials(session_id: str, timeout_sec: float = 175.0) -> tuple[str, str] | None:
    """Wait for encrypted payload in Firebase, IMMEDIATELY wipe it, decrypt in RAM, and return (user, pass)."""
    meta = _PENDING_SESSIONS.get(session_id)
    if not meta:
        return None

    fb_path = f"secure_login/{session_id}"
    deadline = min(time.time() + timeout_sec, meta["expires"])
    try:
        while time.time() < deadline:
            try:
                blob = await asyncio.to_thread(_fb_get, fb_path)
            except Exception:
                await asyncio.sleep(1.0)
                continue
            if isinstance(blob, dict) and blob.get("iv") and blob.get("ct"):
                # Delete from Firebase IMMEDIATELY before doing anything else!
                try:
                    await asyncio.to_thread(_fb_delete, fb_path)
                except Exception:
                    pass
                try:
                    data = decrypt_aes256_gcm_payload(meta["key"], str(blob["iv"]), str(blob["ct"]))
                except Exception:
                    return None
                u = str(data.get("u") or "").strip()
                p = str(data.get("p") or "")
                if u and p:
                    return u, p
                return None
            await asyncio.sleep(0.9)
        return None
    finally:
        # Wipe key from RAM & ensure Firebase path is deleted
        _PENDING_SESSIONS.pop(session_id, None)
        asyncio.create_task(asyncio.to_thread(_fb_delete, fb_path))
