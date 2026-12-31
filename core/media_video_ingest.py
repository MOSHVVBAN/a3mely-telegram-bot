"""General-purpose full-video (audio + visual) ingestion via Gemini Files API (`google-genai`).

Supports:
  - Google Drive links (`drive.google.com/file/d/...`, `open?id=...`, `uc?id=...`, `drive.usercontent.google.com`)
    streamed directly to `/tmp` (zero RAM buffering) with large-file `confirm=t` handling & 1.5GB safety cap.
  - Direct video uploads (`video/*`).
  - Automatic Gemini Files API upload + ACTIVE polling with live SSE status callbacks & guaranteed `/tmp` cleanup.
  - 47-hour thread-scoped `file_uri` cache so follow-up questions in the same chat reuse the video instantaneously.
"""
from __future__ import annotations

import asyncio
import logging
import mimetypes
import os
import re
import tempfile
import time
from typing import Any, Callable
from urllib.parse import parse_qs, unquote, urlparse

logger = logging.getLogger("a3mely.video_ingest")

VIDEO_TTL_SECONDS = 47 * 3600  # Gemini Files API keeps uploads for 48h; keep 1h safety margin
MAX_VIDEO_BYTES = 1_500_000_000  # 1.5 GB cap
MAX_VIDEOS_PER_THREAD = 6
LONG_VIDEO_SEC_THRESHOLD = 40 * 60  # 40 minutes -> auto LOW media_resolution
LONG_VIDEO_BYTES_THRESHOLD = 150_000_000  # ~150 MB heuristic when duration metadata is absent

PRIVATE_DRIVE_ARABIC_MSG = (
    "رابط Google Drive ده مقفول (Private) ومش مسموح بالوصول ليه. "
    "افتح إعدادات المشاركة في Google Drive، غيّر الصلاحية إلى «أي شخص لديه الرابط (Anyone with the link)» وابعته تاني."
)

_DRIVE_URL_RE = re.compile(
    r"https?://(?:drive\.google\.com|drive\.usercontent\.google\.com|docs\.google\.com)/[^\s<>\"'\]\)]+",
    re.IGNORECASE,
)
_DRIVE_FILE_D_RE = re.compile(r"/file/d/([A-Za-z0-9_-]{10,120})")
_DRIVE_ID_PARAM_RE = re.compile(r"^[A-Za-z0-9_-]{10,120}$")
_CONFIRM_INPUT_RE = re.compile(r'name=["\'](confirm|uuid)["\'][^>]*value=["\']([^"\']+)["\']', re.I)
_PRIVATE_HTML_MARKERS = (
    "accounts.google.com",
    "servicelogin",
    "you need access",
    "request access",
    "sign in - google accounts",
    "تحتاج إلى إذن",
    "طلب الإذن",
)

# Keyed by (user_id, thread_id) -> list of video ref dicts
_THREAD_VIDEOS: dict[tuple[int, str], list[dict[str, Any]]] = {}


class VideoIngestError(RuntimeError):
    """User-facing error raised when a video cannot be fetched or processed."""


class DriveAccessDeniedError(VideoIngestError):
    """Raised when a Google Drive link is private or requires Google login."""


def extract_drive_file_ids(text: str, *, limit: int = 4) -> list[str]:
    """Extract unique Google Drive file IDs from any Drive URLs in `text`."""
    if not text:
        return []
    found: list[str] = []
    for m in _DRIVE_URL_RE.finditer(text):
        url = m.group(0).rstrip(".,;:!?،؛")
        fid = ""
        m_d = _DRIVE_FILE_D_RE.search(url)
        if m_d:
            fid = m_d.group(1)
        else:
            qs = parse_qs(urlparse(url).query)
            cand = (qs.get("id") or [""])[0].strip()
            if _DRIVE_ID_PARAM_RE.match(cand):
                fid = cand
        if fid and fid not in found:
            found.append(fid)
            if len(found) >= limit:
                break
    return found


def _prune_expired(now: float | None = None) -> None:
    ts = now if now is not None else time.time()
    empty_keys = []
    for k, items in _THREAD_VIDEOS.items():
        alive = [it for it in items if float(it.get("expires_at") or 0) > ts]
        if alive:
            _THREAD_VIDEOS[k] = alive
        else:
            empty_keys.append(k)
    for k in empty_keys:
        _THREAD_VIDEOS.pop(k, None)


def store_thread_video_ref(
    user_id: int,
    thread_id: str,
    ref: dict[str, Any],
    *,
    ttl_sec: int = VIDEO_TTL_SECONDS,
) -> dict[str, Any]:
    """Persist a Gemini `file_uri` video ref in the thread cache for 47 hours."""
    now = time.time()
    _prune_expired(now)
    key = (int(user_id), (thread_id or "_default").strip() or "_default")
    entry = {
        "file_uri": str(ref["file_uri"]),
        "mime_type": str(ref.get("mime_type") or "video/mp4"),
        "display_name": str(ref.get("display_name") or "فيديو")[:120],
        "source_id": str(ref.get("source_id") or ""),
        "duration_sec": int(ref.get("duration_sec") or 0),
        "size_bytes": int(ref.get("size_bytes") or 0),
        "api_key": str(ref.get("api_key") or ""),
        "expires_at": float(ref.get("expires_at") or (now + ttl_sec)),
    }
    bucket = _THREAD_VIDEOS.setdefault(key, [])
    bucket = [it for it in bucket if it.get("file_uri") != entry["file_uri"] and (not entry["source_id"] or it.get("source_id") != entry["source_id"])]
    bucket.append(entry)
    _THREAD_VIDEOS[key] = bucket[-MAX_VIDEOS_PER_THREAD:]
    return entry


def get_thread_video_refs(user_id: int, thread_id: str, *, now: float | None = None) -> list[dict[str, Any]]:
    """Return all non-expired (<47h) Gemini video refs for `(user_id, thread_id)`."""
    ts = now if now is not None else time.time()
    _prune_expired(ts)
    key = (int(user_id), (thread_id or "_default").strip() or "_default")
    return [dict(it) for it in _THREAD_VIDEOS.get(key, []) if float(it.get("expires_at") or 0) > ts]


def should_use_low_media_resolution(video_refs: list[dict[str, Any]]) -> bool:
    """Use `LOW` media_resolution automatically for >40-min videos or multiple videos."""
    if not video_refs:
        return False
    if len(video_refs) > 1:
        return True
    v = video_refs[0]
    return (
        int(v.get("duration_sec") or 0) >= LONG_VIDEO_SEC_THRESHOLD
        or int(v.get("size_bytes") or 0) >= LONG_VIDEO_BYTES_THRESHOLD
    )


def _guess_video_name_and_mime(resp: Any, file_id: str) -> tuple[str, str]:
    cd = str(resp.headers.get("content-disposition") or "")
    name = ""
    m_star = re.search(r"filename\*=UTF-8''([^;\r\n]+)", cd, re.I)
    if m_star:
        name = unquote(m_star.group(1)).strip().strip('"')
    else:
        m_fn = re.search(r'filename="?([^";\r\n]+)"?', cd, re.I)
        if m_fn:
            name = m_fn.group(1).strip()
    if not name:
        name = f"drive_video_{file_id[:8]}.mp4"
    ct = str(resp.headers.get("content-type") or "").split(";")[0].strip().lower()
    if ct.startswith("video/"):
        return name, ct
    guessed, _ = mimetypes.guess_type(name)
    if guessed and guessed.startswith("video/"):
        return name, guessed
    return name, "video/mp4"


def _is_private_drive_response(resp: Any, head_text: str = "") -> bool:
    if resp.status_code in (401, 403):
        return True
    final_url = str(getattr(resp, "url", "") or "").lower()
    if "accounts.google.com" in final_url or "servicelogin" in final_url:
        return True
    low = (head_text or "").lower()
    return any(tok in low for tok in _PRIVATE_HTML_MARKERS)


def download_drive_video_to_tmp(
    file_id: str,
    *,
    max_bytes: int = MAX_VIDEO_BYTES,
    on_status: Callable[[str], None] | None = None,
) -> tuple[str, str, str, int]:
    """Stream a Google Drive video directly to `/tmp` (no RAM buffering).

    Returns `(tmp_path, display_name, mime_type, size_bytes)`.
    """
    import requests

    if on_status:
        on_status("جاري سحب الفيديو من Google Drive...")

    sess = requests.Session()
    headers = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36"}
    urls = [
        f"https://drive.usercontent.google.com/download?id={file_id}&export=download&confirm=t",
        f"https://drive.google.com/uc?export=download&id={file_id}&confirm=t",
    ]
    resp = None
    for url in urls:
        r = sess.get(url, headers=headers, stream=True, allow_redirects=True, timeout=(15, 60))
        ct = str(r.headers.get("content-type") or "").lower()
        if r.status_code in (401, 403) or "accounts.google.com" in str(r.url).lower():
            r.close()
            raise DriveAccessDeniedError(PRIVATE_DRIVE_ARABIC_MSG)
        if "text/html" in ct:
            snippet = r.text[:16000]
            r.close()
            if _is_private_drive_response(r, snippet):
                raise DriveAccessDeniedError(PRIVATE_DRIVE_ARABIC_MSG)
            params = dict(_CONFIRM_INPUT_RE.findall(snippet))
            if params:
                params.update({"id": file_id, "export": "download"})
                r2 = sess.get(
                    "https://drive.usercontent.google.com/download",
                    params=params,
                    headers=headers,
                    stream=True,
                    allow_redirects=True,
                    timeout=(15, 60),
                )
                ct2 = str(r2.headers.get("content-type") or "").lower()
                if r2.status_code == 200 and "text/html" not in ct2:
                    resp = r2
                    break
                r2.close()
            continue
        if r.status_code == 200:
            resp = r
            break
        r.close()

    if resp is None:
        raise VideoIngestError("تعذر تحميل الفيديو من Google Drive — تأكد إن الرابط صحيح ومفتوح للمشاركة.")

    display_name, mime_type = _guess_video_name_and_mime(resp, file_id)
    ext = os.path.splitext(display_name)[1] or ".mp4"
    tmp_fd, tmp_path = tempfile.mkstemp(prefix="a3mely_vid_", suffix=ext, dir="/tmp")
    total = 0
    try:
        with os.fdopen(tmp_fd, "wb") as f:
            for chunk in resp.iter_content(chunk_size=262_144):
                if not chunk:
                    continue
                total += len(chunk)
                if total > max_bytes:
                    raise VideoIngestError("حجم الفيديو يتجاوز الحد الأقصى المسموح به (1.5 GB).")
                f.write(chunk)
        if total < 1024:
            raise VideoIngestError("الملف المسحوب من الرابط فارغ أو غير صالح كفيديو.")
        return tmp_path, display_name, mime_type, total
    except Exception:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        raise
    finally:
        try:
            resp.close()
        except Exception:
            pass


def upload_video_to_gemini_files(
    tmp_path: str,
    *,
    mime_type: str = "video/mp4",
    display_name: str = "video.mp4",
    size_bytes: int = 0,
    on_status: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Upload a `/tmp` video to Gemini Files API, poll until ACTIVE, and ALWAYS delete `tmp_path`."""
    from core.api_key_pool import get_gemini_api_key, make_genai_client

    try:
        api_key = get_gemini_api_key("chat") or os.environ.get("GEMINI_API_KEY", "")
        if not api_key:
            raise VideoIngestError("مفتاح Gemini غير متوفر حالياً لتحليل الفيديو.")
        client = make_genai_client(api_key)
        if on_status:
            on_status("جاري رفع الفيديو وتجهيزه للتحليل...")

        uploaded = client.files.upload(
            file=tmp_path,
            config={"mime_type": mime_type, "display_name": display_name[:120]},
        )
        file_name = str(getattr(uploaded, "name", "") or "")
        deadline = time.monotonic() + 240.0
        cur = uploaded
        while time.monotonic() < deadline:
            state = str(getattr(getattr(cur, "state", None), "name", getattr(cur, "state", "")) or "").upper()
            if state in ("ACTIVE", ""):
                break
            if state == "FAILED":
                raise VideoIngestError("فشل تجهيز الفيديو على خوادم التحليل — جرّب صيغة MP4 أو رابط آخر.")
            if on_status:
                on_status("جاري تجهيز الفيديو للتحليل (صوت وصورة)...")
            time.sleep(2.5)
            cur = client.files.get(name=file_name)

        file_uri = str(getattr(cur, "uri", "") or getattr(uploaded, "uri", "") or "")
        if not file_uri:
            raise VideoIngestError("تعذر الحصول على رابط الفيديو بعد الرفع.")

        # Extract duration if Gemini video_metadata exposes it
        dur_sec = 0
        vmeta = getattr(cur, "video_metadata", None)
        if vmeta is not None:
            raw_dur = str(getattr(vmeta, "video_duration", "") or "")
            m_d = re.match(r"(\d+)", raw_dur)
            if m_d:
                dur_sec = int(m_d.group(1))

        return {
            "file_uri": file_uri,
            "mime_type": mime_type,
            "display_name": display_name,
            "duration_sec": dur_sec,
            "size_bytes": size_bytes or (os.path.getsize(tmp_path) if os.path.exists(tmp_path) else 0),
            "api_key": api_key,
            "expires_at": time.time() + VIDEO_TTL_SECONDS,
        }
    finally:
        try:
            if tmp_path and os.path.exists(tmp_path):
                os.unlink(tmp_path)
        except OSError:
            pass


async def ingest_turn_videos(
    user_id: int,
    thread_id: str,
    user_text: str,
    *,
    direct_video_bytes: bytes | None = None,
    direct_video_mime: str = "",
    direct_video_name: str = "",
    on_status: Callable[[str], None] | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Ingest any new Drive links / direct video uploads for this turn + return all active 47h thread videos.

    Returns `(all_active_video_refs, newly_ingested_badges)`.
    """
    existing = get_thread_video_refs(user_id, thread_id)
    by_src = {it.get("source_id"): it for it in existing if it.get("source_id")}
    new_badges: list[dict[str, str]] = []

    # 1. Direct uploaded video bytes -> stream to /tmp -> Gemini Files API
    if direct_video_bytes and direct_video_mime.startswith("video/"):
        ext = os.path.splitext(direct_video_name or "video.mp4")[1] or ".mp4"
        fd, tmp_p = tempfile.mkstemp(prefix="a3mely_upvid_", suffix=ext, dir="/tmp")
        with os.fdopen(fd, "wb") as f:
            f.write(direct_video_bytes)
        ref = await asyncio.to_thread(
            upload_video_to_gemini_files,
            tmp_p,
            mime_type=direct_video_mime,
            display_name=direct_video_name or "فيديو مرفوع.mp4",
            size_bytes=len(direct_video_bytes),
            on_status=on_status,
        )
        saved = store_thread_video_ref(user_id, thread_id, ref)
        new_badges.append({"name": saved["display_name"], "mime": saved["mime_type"], "source": "upload"})

    # 2. Google Drive links in user message
    drive_ids = extract_drive_file_ids(user_text)
    for fid in drive_ids:
        src_key = f"drive:{fid}"
        if src_key in by_src:
            new_badges.append({"name": by_src[src_key]["display_name"], "mime": by_src[src_key]["mime_type"], "source": "drive"})
            continue
        tmp_path, disp_name, mime, sz = await asyncio.to_thread(
            download_drive_video_to_tmp, fid, on_status=on_status
        )
        ref = await asyncio.to_thread(
            upload_video_to_gemini_files,
            tmp_path,
            mime_type=mime,
            display_name=disp_name,
            size_bytes=sz,
            on_status=on_status,
        )
        ref["source_id"] = src_key
        saved = store_thread_video_ref(user_id, thread_id, ref)
        new_badges.append({"name": saved["display_name"], "mime": saved["mime_type"], "source": "drive"})

    return get_thread_video_refs(user_id, thread_id), new_badges


__all__ = [
    "DriveAccessDeniedError",
    "MAX_VIDEO_BYTES",
    "PRIVATE_DRIVE_ARABIC_MSG",
    "VIDEO_TTL_SECONDS",
    "VideoIngestError",
    "download_drive_video_to_tmp",
    "extract_drive_file_ids",
    "get_thread_video_refs",
    "ingest_turn_videos",
    "should_use_low_media_resolution",
    "store_thread_video_ref",
    "upload_video_to_gemini_files",
]
