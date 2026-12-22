"""Temporary authenticated in-memory upload store for `/api/web/upload` -> `/api/web/chat`."""
from __future__ import annotations

import secrets
import time

_UPLOAD_CACHE: dict[str, tuple[int, str, str, bytes, float]] = {}


def store_web_upload(user_id: int, filename: str, mime: str, raw_bytes: bytes) -> str:
    now = time.time()
    for k in [k for k, v in _UPLOAD_CACHE.items() if v[4] < now]:
        _UPLOAD_CACHE.pop(k, None)
    if len(_UPLOAD_CACHE) >= 60:
        oldest = min(_UPLOAD_CACHE.items(), key=lambda kv: kv[1][4])[0]
        _UPLOAD_CACHE.pop(oldest, None)

    file_id = secrets.token_urlsafe(12)
    _UPLOAD_CACHE[file_id] = (
        int(user_id),
        (filename or "file").strip()[:120],
        (mime or "application/octet-stream").strip()[:80],
        raw_bytes,
        now + 1800,
    )
    return file_id


def get_web_upload(file_id: str, user_id: int) -> tuple[str, str, bytes] | None:
    entry = _UPLOAD_CACHE.get((file_id or "").strip())
    if not entry:
        return None
    uid, fname, fmime, raw_bytes, exp = entry
    if uid != int(user_id) or exp < time.time():
        return None
    return fname, fmime, raw_bytes
