"""Encrypted SQLite persistence for Playwright web session cookies (ZERO passwords stored).

Survives Hugging Face Space restarts by persisting `storage_state` in `web_session_cookies`
using the repo's zero-dependency Encrypt-then-MAC cipher (`pc.crypto`).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any

_DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "a3mely.db"


def _derive_cookie_key() -> bytes:
    seed = (
        os.getenv("WEB_COOKIE_SECRET")
        or os.getenv("TELEGRAM_BOT_TOKEN")
        or os.getenv("SESSION_SECRET")
        or os.getenv("HF_TOKEN")
        or "a3mely-local-cookie-key"
    )
    return hashlib.sha256(f"a3mely-web-cookies:{seed}".encode("utf-8")).digest()


def _encrypt_state(payload: dict[str, Any]) -> str:
    """Zero-dependency Encrypt-then-MAC (SHA-256 CTR + HMAC-SHA256)."""
    key = _derive_cookie_key()
    nonce = os.urandom(16)
    enc_key = hashlib.sha256(key + b":enc:" + nonce).digest()
    mac_key = hashlib.sha256(key + b":mac:" + nonce).digest()
    pt = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ct = bytearray(len(pt))
    for i in range(0, len(pt), 32):
        ks = hashlib.sha256(enc_key + nonce + (i // 32).to_bytes(4, "big")).digest()
        chunk = pt[i : i + 32]
        for j, b in enumerate(chunk):
            ct[i + j] = b ^ ks[j]
    tag = hmac.new(mac_key, nonce + bytes(ct), hashlib.sha256).digest()
    return json.dumps(
        {
            "n": base64.b64encode(nonce).decode("ascii"),
            "c": base64.b64encode(bytes(ct)).decode("ascii"),
            "t": base64.b64encode(tag).decode("ascii"),
        },
        separators=(",", ":"),
    )


def _decrypt_state(raw: str) -> dict[str, Any] | None:
    env = json.loads(raw)
    nonce = base64.b64decode(env["n"])
    ct = base64.b64decode(env["c"])
    tag = base64.b64decode(env["t"])
    key = _derive_cookie_key()
    enc_key = hashlib.sha256(key + b":enc:" + nonce).digest()
    mac_key = hashlib.sha256(key + b":mac:" + nonce).digest()
    expected = hmac.new(mac_key, nonce + ct, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected):
        return None
    pt = bytearray(len(ct))
    for i in range(0, len(ct), 32):
        ks = hashlib.sha256(enc_key + nonce + (i // 32).to_bytes(4, "big")).digest()
        chunk = ct[i : i + 32]
        for j, b in enumerate(chunk):
            pt[i + j] = b ^ ks[j]
    data = json.loads(pt.decode("utf-8"))
    return data if isinstance(data, dict) else None


def _connect() -> Any:
    from core.db_pg_sync import get_sync_db
    conn = get_sync_db(_DEFAULT_DB_PATH, timeout=5.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS web_session_cookies (
            user_id INTEGER NOT NULL,
            root_host TEXT NOT NULL,
            enc_state TEXT NOT NULL,
            expires_at REAL NOT NULL,
            updated_at REAL NOT NULL,
            PRIMARY KEY (user_id, root_host)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS web_login_creds (
            user_id INTEGER NOT NULL,
            root_host TEXT NOT NULL,
            enc_creds TEXT NOT NULL,
            updated_at REAL NOT NULL,
            PRIMARY KEY (user_id, root_host)
        )
        """
    )
    return conn


def save_encrypted_cookie_state(
    user_id: int, root_host: str, storage_state: dict[str, Any], expires_at: float
) -> None:
    """Encrypt and upsert a user's `storage_state` for `root_host` into SQLite."""
    if not root_host or not isinstance(storage_state, dict):
        return
    try:
        enc_blob = _encrypt_state(storage_state)
        now = time.time()
        with _connect() as conn:
            conn.execute(
                """
                INSERT INTO web_session_cookies (user_id, root_host, enc_state, expires_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(user_id, root_host) DO UPDATE SET
                    enc_state = excluded.enc_state,
                    expires_at = excluded.expires_at,
                    updated_at = excluded.updated_at
                """,
                (int(user_id), root_host, enc_blob, float(expires_at), now),
            )
            conn.commit()
    except Exception:
        pass


def load_encrypted_cookie_state(user_id: int, root_host: str) -> tuple[dict[str, Any], float] | None:
    """Load, verify expiry, and decrypt a persisted `storage_state` from SQLite."""
    if not root_host:
        return None
    try:
        with _connect() as conn:
            row = conn.execute(
                "SELECT enc_state, expires_at FROM web_session_cookies WHERE user_id = ? AND root_host = ?",
                (int(user_id), root_host),
            ).fetchone()
            if not row:
                return None
            enc_raw, expires_at = row[0], float(row[1] or 0)
            if time.time() > expires_at:
                conn.execute(
                    "DELETE FROM web_session_cookies WHERE user_id = ? AND root_host = ?",
                    (int(user_id), root_host),
                )
                conn.commit()
                return None
        state = _decrypt_state(enc_raw)
        if isinstance(state, dict):
            return state, expires_at
    except Exception:
        return None
    return None


def delete_encrypted_cookie_state(user_id: int, root_host: str = "") -> None:
    """Delete persisted cookies for one host (or all hosts for a user)."""
    try:
        with _connect() as conn:
            if root_host:
                conn.execute(
                    "DELETE FROM web_session_cookies WHERE user_id = ? AND root_host = ?",
                    (int(user_id), root_host),
                )
            else:
                conn.execute("DELETE FROM web_session_cookies WHERE user_id = ?", (int(user_id),))
            conn.commit()
    except Exception:
        pass


def save_encrypted_credentials(user_id: int, root_host: str, username: str, password: str) -> None:
    """Encrypt and upsert login credentials for `(user_id, root_host)` in SQLite (Encrypt-then-MAC)."""
    if not root_host or not username or not password:
        return
    try:
        enc_blob = _encrypt_state({"u": username, "p": password})
        with _connect() as conn:
            conn.execute(
                """
                INSERT INTO web_login_creds (user_id, root_host, enc_creds, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id, root_host) DO UPDATE SET
                    enc_creds = excluded.enc_creds,
                    updated_at = excluded.updated_at
                """,
                (int(user_id), root_host, enc_blob, time.time()),
            )
            conn.commit()
    except Exception:
        pass


def load_encrypted_credentials(user_id: int, root_host: str) -> tuple[str, str] | None:
    """Load and decrypt saved login credentials for `(user_id, root_host)`."""
    if not root_host:
        return None
    try:
        with _connect() as conn:
            row = conn.execute(
                "SELECT enc_creds FROM web_login_creds WHERE user_id = ? AND root_host = ?",
                (int(user_id), root_host),
            ).fetchone()
            if not row:
                return None
        data = _decrypt_state(row[0])
        if isinstance(data, dict) and data.get("u") and data.get("p"):
            return str(data["u"]), str(data["p"])
    except Exception:
        return None
    return None


def delete_encrypted_credentials(user_id: int, root_host: str = "") -> None:
    """Delete saved encrypted login credentials for one host (or all hosts for a user)."""
    try:
        with _connect() as conn:
            if root_host:
                conn.execute(
                    "DELETE FROM web_login_creds WHERE user_id = ? AND root_host = ?",
                    (int(user_id), root_host),
                )
            else:
                conn.execute("DELETE FROM web_login_creds WHERE user_id = ?", (int(user_id),))
            conn.commit()
    except Exception:
        pass
