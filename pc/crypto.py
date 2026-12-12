"""Zero-dependency authenticated payload encryption for A3MELY PC <-> Bot Firebase Relay.

Uses Encrypt-then-MAC (random 16-byte nonce + SHA-256 CTR keystream + HMAC-SHA256 tag)
using pure Python stdlib so both the HF server and the <15MB Windows Tray Agent share
identical cryptography with ZERO heavy C-extension dependencies.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets
from typing import Any

_PREFIX = "v1:"


def _derive_keys(secret: str, nonce: bytes) -> tuple[bytes, bytes]:
    master = hashlib.sha256(secret.encode("utf-8")).digest()
    enc_key = hmac.new(master, b"a3mely-pc-enc:" + nonce, hashlib.sha256).digest()
    mac_key = hmac.new(master, b"a3mely-pc-mac:" + nonce, hashlib.sha256).digest()
    return enc_key, mac_key


def _xor_keystream(data: bytes, enc_key: bytes, nonce: bytes) -> bytes:
    out = bytearray(len(data))
    offset = 0
    counter = 0
    while offset < len(data):
        block = hashlib.sha256(enc_key + nonce + counter.to_bytes(4, "big")).digest()
        chunk = data[offset : offset + len(block)]
        for i, b in enumerate(chunk):
            out[offset + i] = b ^ block[i]
        offset += len(block)
        counter += 1
    return bytes(out)


def encrypt_payload(payload: dict[str, Any], secret: str) -> dict[str, Any]:
    """Encrypt a JSON-serializable dict into a Firebase-safe authenticated envelope."""
    if not secret:
        return dict(payload)
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    nonce = secrets.token_bytes(16)
    enc_key, mac_key = _derive_keys(secret, nonce)
    ciphertext = _xor_keystream(raw, enc_key, nonce)
    tag = hmac.new(mac_key, nonce + ciphertext, hashlib.sha256).digest()
    blob = base64.b64encode(nonce + tag + ciphertext).decode("ascii")
    return {"enc": _PREFIX + blob}


def decrypt_payload(envelope: Any, secret: str) -> dict[str, Any] | None:
    """Decrypt and authenticate an envelope; returns None on tamper or bad key."""
    if not isinstance(envelope, dict):
        return None
    enc_val = envelope.get("enc")
    if not isinstance(enc_val, str):
        # Allow plaintext dict ONLY when no secret is configured (e.g. legacy/mock)
        return dict(envelope) if not secret else None
    if not secret or not enc_val.startswith(_PREFIX):
        return None
    try:
        raw_blob = base64.b64decode(enc_val[len(_PREFIX) :].encode("ascii"))
        if len(raw_blob) < 48:
            return None
        nonce = raw_blob[:16]
        tag = raw_blob[16:48]
        ciphertext = raw_blob[48:]
        enc_key, mac_key = _derive_keys(secret, nonce)
        expected = hmac.new(mac_key, nonce + ciphertext, hashlib.sha256).digest()
        if not hmac.compare_digest(tag, expected):
            return None
        plain = _xor_keystream(ciphertext, enc_key, nonce)
        parsed = json.loads(plain.decode("utf-8"))
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None
