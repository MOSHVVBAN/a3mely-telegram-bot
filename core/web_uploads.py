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


# Per-thread uploaded document memory so follow-up messages can access ALL previously
# uploaded files in the same conversation (e.g. 6+ lectures uploaded across multiple turns).
_THREAD_DOCS_TTL_SEC = 3 * 3600
_MAX_DOCS_PER_THREAD = 12
_MAX_THREADS_CACHED = 80
# (user_id, thread_id) -> list[{"filename": str, "text": str, "ts": float}]
_THREAD_DOCS: dict[tuple[int, str], list[dict[str, Any]]] = {}


def remember_thread_document(user_id: int, thread_id: str, filename: str, extracted_text: str) -> None:
    """Remember extracted text of an uploaded document for follow-up turns in the same thread."""
    clean_text = (extracted_text or "").strip()
    if not clean_text:
        return
    tid = (thread_id or "default").strip()[:64] or "default"
    fname = (filename or "document").strip()[:120]
    now = time.time()
    key = (int(user_id), tid)

    # Evict expired threads
    for k in list(_THREAD_DOCS.keys()):
        docs = [d for d in _THREAD_DOCS[k] if (now - float(d.get("ts", 0))) < _THREAD_DOCS_TTL_SEC]
        if docs:
            _THREAD_DOCS[k] = docs
        else:
            _THREAD_DOCS.pop(k, None)
    if key not in _THREAD_DOCS and len(_THREAD_DOCS) >= _MAX_THREADS_CACHED:
        oldest_k = min(_THREAD_DOCS.items(), key=lambda kv: kv[1][-1]["ts"])[0]
        _THREAD_DOCS.pop(oldest_k, None)

    bucket = _THREAD_DOCS.setdefault(key, [])
    # Deduplicate by filename (update in place if re-uploaded)
    bucket = [d for d in bucket if d.get("filename") != fname]
    bucket.append({"filename": fname, "text": clean_text[:16000], "ts": now})
    _THREAD_DOCS[key] = bucket[-_MAX_DOCS_PER_THREAD:]


def list_thread_documents(user_id: int, thread_id: str) -> list[dict[str, Any]]:
    tid = (thread_id or "default").strip()[:64] or "default"
    now = time.time()
    docs = _THREAD_DOCS.get((int(user_id), tid), [])
    return [d for d in docs if (now - float(d.get("ts", 0))) < _THREAD_DOCS_TTL_SEC]


def get_thread_documents_context(
    user_id: int,
    thread_id: str,
    *,
    exclude_filenames: set[str] | None = None,
    max_total_chars: int = 24000,
) -> str:
    """Return a compact, structured context block of all earlier uploaded documents in this thread."""
    docs = list_thread_documents(user_id, thread_id)
    if exclude_filenames:
        docs = [d for d in docs if d.get("filename") not in exclude_filenames]
    if not docs:
        return ""
    per_doc_cap = max(2000, max_total_chars // len(docs))
    parts: list[str] = [f"[ملفات مرفوعة سابقاً في هذه المحادثة ({len(docs)} ملف):]"]
    for idx, d in enumerate(docs, 1):
        txt = str(d.get("text") or "")[:per_doc_cap]
        parts.append(f"--- ملف سابق {idx}: {d.get('filename', 'document')} ---\n{txt}")
    return "\n\n".join(parts)
