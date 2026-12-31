"""Authenticated upload store for `/api/web/upload` -> `/api/web/chat` with Cloudinary persistence."""
from __future__ import annotations

import logging
import secrets
import time
from typing import Any

from core.db_pg_sync import get_sync_db
from core.media_storage import download_url_bytes, is_cloudinary_configured, upload_bytes

_UPLOAD_CACHE: dict[str, tuple[int, str, str, bytes, float]] = {}
_TABLE_READY = False


def _ensure_upload_table(conn: Any) -> None:
    global _TABLE_READY
    if _TABLE_READY:
        return
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS web_upload_refs (
            file_id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            filename TEXT NOT NULL,
            mime TEXT NOT NULL,
            cloud_url TEXT NOT NULL,
            expires_at REAL NOT NULL
        )
        """
    )
    conn.commit()
    _TABLE_READY = True


def store_web_upload(user_id: int, filename: str, mime: str, raw_bytes: bytes) -> str:
    now = time.time()
    for k in [k for k, v in _UPLOAD_CACHE.items() if v[4] < now]:
        _UPLOAD_CACHE.pop(k, None)
    if len(_UPLOAD_CACHE) >= 25:
        oldest = min(_UPLOAD_CACHE.items(), key=lambda kv: kv[1][4])[0]
        _UPLOAD_CACHE.pop(oldest, None)

    file_id = secrets.token_urlsafe(12)
    clean_name = (filename or "file").strip()[:120]
    clean_mime = (mime or "application/octet-stream").strip()[:80]
    exp_ts = now + 3600

    _UPLOAD_CACHE[file_id] = (int(user_id), clean_name, clean_mime, raw_bytes, exp_ts)

    # Persist to Cloudinary so uploads survive HF Space restarts (graceful local fallback if unset)
    if is_cloudinary_configured() and raw_bytes:
        try:
            up = upload_bytes(
                raw_bytes,
                folder="a3mely/uploads",
                filename=clean_name,
                mime_type=clean_mime,
                public_id=f"up_{file_id}",
            )
            if up and up.get("url"):
                with get_sync_db() as conn:
                    _ensure_upload_table(conn)
                    conn.execute(
                        "INSERT INTO web_upload_refs (file_id, user_id, filename, mime, cloud_url, expires_at) "
                        "VALUES (?, ?, ?, ?, ?, ?) "
                        "ON CONFLICT(file_id) DO UPDATE SET cloud_url = EXCLUDED.cloud_url, expires_at = EXCLUDED.expires_at",
                        (file_id, int(user_id), clean_name, clean_mime, str(up["url"]), exp_ts),
                    )
                    conn.commit()
        except Exception:
            logging.debug("Cloudinary persistence skipped for upload %s", file_id, exc_info=True)

    return file_id


def get_web_upload(file_id: str, user_id: int) -> tuple[str, str, bytes] | None:
    fid = (file_id or "").strip()
    if not fid:
        return None
    entry = _UPLOAD_CACHE.get(fid)
    if entry:
        uid, fname, fmime, raw_bytes, exp = entry
        if uid == int(user_id) and exp >= time.time():
            return fname, fmime, raw_bytes

    # Fallback to Cloudinary reference stored in DB (survives Space restarts)
    try:
        with get_sync_db() as conn:
            _ensure_upload_table(conn)
            row = conn.execute(
                "SELECT user_id, filename, mime, cloud_url, expires_at FROM web_upload_refs WHERE file_id = ?",
                (fid,),
            ).fetchone()
        if not row or int(row["user_id"]) != int(user_id) or float(row["expires_at"]) < time.time():
            return None
        raw = download_url_bytes(str(row["cloud_url"] or ""))
        if not raw:
            return None
        fname, fmime = str(row["filename"]), str(row["mime"])
        _UPLOAD_CACHE[fid] = (int(user_id), fname, fmime, raw, float(row["expires_at"]))
        return fname, fmime, raw
    except Exception:
        return None
