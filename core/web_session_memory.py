"""Per-user persistent Web Session Link & Snapshot Memory for autonomous multi-site browsing & applying.

Whenever `browse_website_via_phone(mode='read')`, `read_webpage`, `web_search`, or
`web_login_done` runs, discovered `(title, url)` links, the last visited URL, and
verbatim read page snapshots are persisted in SQLite (`web_session_state`,
`web_session_links`, `web_session_read_pages`, backed up automatically with `a3mely.db`)
with an in-memory hot cache (2-hour TTL, max 80 links & 25 read pages per user).
Even if the server restarts, active sessions (Fiverr, Mostaql, Upwork, etc.) remain intact!
"""
from __future__ import annotations

import logging
import re
import sqlite3
import time
from pathlib import Path
from urllib.parse import quote, unquote, urlparse, urlunparse

from core.db import get_db
from knowledge.text_utils import normalize_text

_TTL_SECONDS = 7200.0
_MAX_LINKS_PER_USER = 80
_MAX_READ_PAGES_PER_USER = 25

# Hot RAM cache: user_id -> {"updated_at": float, "last_url": str, "links": list, "read_pages": dict, "_db": str}
_WEB_SESSIONS: dict[int, dict] = {}

_SESSION_TABLES_SQL = (
    """
    CREATE TABLE IF NOT EXISTS web_session_state (
        user_id INTEGER PRIMARY KEY,
        last_url TEXT NOT NULL DEFAULT '',
        updated_epoch REAL NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS web_session_links (
        user_id INTEGER NOT NULL,
        url TEXT NOT NULL,
        title TEXT NOT NULL,
        sort_order INTEGER NOT NULL DEFAULT 0,
        updated_epoch REAL NOT NULL,
        PRIMARY KEY (user_id, url)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS web_session_read_pages (
        user_id INTEGER NOT NULL,
        canonical_key TEXT NOT NULL,
        url TEXT NOT NULL,
        title TEXT NOT NULL,
        body_text TEXT NOT NULL,
        read_epoch REAL NOT NULL,
        PRIMARY KEY (user_id, canonical_key)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_ws_links_user ON web_session_links(user_id, sort_order)",
    "CREATE INDEX IF NOT EXISTS idx_ws_pages_user ON web_session_read_pages(user_id, read_epoch DESC)",
)


def _get_db_path() -> Path | None:
    try:
        import core.db as core_db

        raw = getattr(core_db, "DB_PATH", None)
        if not raw:
            return None
        p = Path(raw)
        return p if p.parent.exists() else None
    except Exception:
        return None


def _open_sync_db() -> Any:
    from core.db_pg import is_postgres_enabled
    from core.db_pg_sync import get_sync_db
    db_path = _get_db_path()
    if db_path is None and not is_postgres_enabled():
        return None
    try:
        conn = get_sync_db(db_path, timeout=3.0)
        for ddl in _SESSION_TABLES_SQL:
            conn.execute(ddl)
        return conn
    except Exception:
        logging.debug("Web session DB unavailable", exc_info=True)
        return None


async def init_web_session_memory_tables() -> None:
    """Create persistent web session tables, prune expired rows, and warm hot RAM cache."""
    db = await get_db()
    for ddl in _SESSION_TABLES_SQL:
        await db.execute(ddl)
    cutoff = time.time() - _TTL_SECONDS
    await db.execute("DELETE FROM web_session_state WHERE updated_epoch < ?", (cutoff,))
    await db.execute("DELETE FROM web_session_links WHERE updated_epoch < ?", (cutoff,))
    await db.execute("DELETE FROM web_session_read_pages WHERE read_epoch < ?", (cutoff,))
    await db.commit()

    db_key = str(_get_db_path() or "")
    cur = await db.execute("SELECT user_id FROM web_session_state")
    uids = [int(r[0]) for r in await cur.fetchall()]
    for uid in uids:
        entry = _load_user_from_db_sync(uid)
        if entry:
            entry["_db"] = db_key
            _WEB_SESSIONS[uid] = entry

_LINK_ARROW_RE = re.compile(r"^(.+?)\s*->\s*(https?://\S+)$")
_SEARCH_PAREN_RE = re.compile(r"^-\s*(.+?):\s*.*?\((https?://[^)\s]+)\)\s*$")
_RAW_URL_RE = re.compile(r"https?://[^\s<>\"'()]+")
_CANONICAL_ID_PATH_RE = re.compile(
    r"^(/[^/]+/\d+)(?:-[^/]+)$",
    re.IGNORECASE,
)

_NOISE_PATH_TOKENS = (
    "/login", "/signin", "/signup", "/register", "/privacy", "/terms",
    "/cookies", "/help", "/support", "/about", "/contact", "/faq",
    "javascript:", "mailto:", "tel:",
)

_FIELD_LABEL_MAP: dict[str, str] = {
    "cost": "القيمة / الميزانية",
    "price": "السعر",
    "budget": "الميزانية",
    "amount": "المبلغ",
    "salary": "الراتب المتوقع",
    "period": "مدة التنفيذ (بالأيام)",
    "duration": "مدة التنفيذ",
    "days": "عدد الأيام",
    "deadline": "الموعد",
    "details": "تفاصيل العرض",
    "description": "التفاصيل",
    "proposal": "نص العرض",
    "cover_letter": "خطاب التقديم",
    "coverletter": "خطاب التقديم",
    "message": "الرسالة",
    "body": "النص",
    "content": "المحتوى",
    "bio": "النبذة التعريفية",
    "about": "نبذة عني",
    "title": "العنوان",
    "subject": "الموضوع",
    "name": "الاسم",
    "full_name": "الاسم الكامل",
    "email": "البريد الإلكتروني",
    "phone": "رقم الهاتف",
    "mobile": "رقم الموبايل",
    "notes": "ملاحظات",
    "note": "ملاحظة",
    "comment": "تعليق",
    "url": "الرابط",
    "portfolio": "رابط الأعمال",
    "linkedin": "حساب لينكدإن",
    "github": "حساب GitHub",
}


def humanize_form_field_label(selector: str) -> str:
    """Convert raw CSS selectors like `input[name="cost"]` or `textarea[name="details"]` into clean Arabic labels."""
    raw = (selector or "").strip()
    if not raw:
        return "حقل"
    # Extract name="..." / id="..." / placeholder="..."
    m_attr = re.search(r"""(?:name|id|placeholder|aria-label)\s*=\s*['"]?([^'"\]]+)['"]?""", raw, re.IGNORECASE)
    key = m_attr.group(1).strip() if m_attr else raw
    key = re.sub(r"^(?:input|textarea|select|div|span)\b", "", key, flags=re.IGNORECASE).strip()
    key = key.strip("#.[]\"' ")
    if not key or "contenteditable" in raw.lower() or "role=" in raw.lower():
        return "النص / التفاصيل"
    norm_key = re.sub(r"[\s\-]+", "_", key.lower())
    if norm_key in _FIELD_LABEL_MAP:
        return _FIELD_LABEL_MAP[norm_key]
    for token, ar_label in _FIELD_LABEL_MAP.items():
        if token in norm_key:
            return ar_label
    return key.replace("_", " ").replace("-", " ").strip().title()


def build_canonical_short_url(url: str) -> str:
    """If a URL has a numeric listing ID + huge Arabic slug (e.g. /project/1297704-%D9%85...), return the clean canonical ID URL."""
    u = (url or "").strip()
    if not u.startswith(("http://", "https://")):
        return u
    parsed = urlparse(u)
    m = _CANONICAL_ID_PATH_RE.match(parsed.path or "")
    if not m:
        return u
    return urlunparse((parsed.scheme, parsed.netloc, m.group(1), "", parsed.query, ""))


def _repair_percent_encoding(url: str) -> str:
    """Repair truncated or invalid percent-encoding (e.g. trailing `%D8%R` that causes HTTP 400 Bad Request)."""
    u = (url or "").strip().rstrip(".,;:!)")
    if not u.startswith(("http://", "https://")):
        return u
    parsed = urlparse(u)
    raw_path = parsed.path or ""
    # Strip any corrupted percent token (e.g. %D8%R or dangling % at end)
    has_bad_pct = bool(re.search(r"%(?![0-9a-fA-F]{2})", raw_path))
    if has_bad_pct:
        # If this is a numeric-ID listing URL with a corrupted slug, prefer the clean canonical ID path!
        canon = build_canonical_short_url(u)
        if canon != u:
            return canon
        raw_path = re.sub(r"%(?![0-9a-fA-F]{2}).*$", "", raw_path)
    try:
        decoded_path = unquote(raw_path, errors="ignore")
        # Remove Unicode replacement chars left by truncated multi-byte UTF-8 sequences
        decoded_path = decoded_path.replace("\ufffd", "").rstrip("-")
        clean_path = quote(decoded_path, safe="/:@!$&'()*+,;=-._~")
    except Exception:
        clean_path = raw_path
    return urlunparse((parsed.scheme, parsed.netloc, clean_path, parsed.params, parsed.query, ""))


def sanitize_and_repair_url(raw_url: str, user_id: int = 0) -> str:
    """Resolve truncated/garbled/relative/empty LLM URLs back to exact cached valid URLs or active last_url."""
    u = (raw_url or "").strip().rstrip(".,;:!)")
    entry = _prune_if_expired(user_id) if user_id else None
    last_u = str(entry.get("last_url") or "") if entry else ""
    if not u and last_u:
        return last_u
    if u.startswith("/") and last_u.startswith(("http://", "https://")):
        lp = urlparse(last_u)
        if lp.scheme and lp.netloc:
            u = f"{lp.scheme}://{lp.netloc}{u}"
    if not u.startswith(("http://", "https://")):
        return u
    parsed = urlparse(u)
    host = (parsed.netloc or "").lower()
    id_match = re.search(r"/(\d{4,})\b", parsed.path or "")

    if entry:
        cached_urls = [cu for _, cu in (entry.get("links") or [])]
        last_u = str(entry.get("last_url") or "")
        if last_u:
            cached_urls.append(last_u)
        if u in cached_urls and not re.search(r"%(?![0-9a-fA-F]{2})", u):
            return u
        # Match by same host + numeric listing ID (e.g. /project/1297704)
        if id_match:
            id_tok = f"/{id_match.group(1)}"
            for cu in reversed(cached_urls):
                cp = urlparse(cu)
                if (cp.netloc or "").lower() == host and id_tok in (cp.path or "") and not re.search(r"%(?![0-9a-fA-F]{2})", cu):
                    return cu
        # Match by same host + shared path prefix
        prefix = (parsed.path or "")[:24]
        if len(prefix) >= 8:
            for cu in reversed(cached_urls):
                cp = urlparse(cu)
                if (cp.netloc or "").lower() == host and (cp.path or "").startswith(prefix) and not re.search(r"%(?![0-9a-fA-F]{2})", cu):
                    return cu

    return _repair_percent_encoding(u)


def format_short_display_url(url: str, max_len: int = 44) -> str:
    """Format any URL into a short, clean, human-readable label (no `%D9%85` wall of text!)."""
    u = (url or "").strip()
    if not u.startswith(("http://", "https://")):
        return u[:max_len]
    canon = build_canonical_short_url(u)
    parsed = urlparse(canon)
    host = (parsed.netloc or "").removeprefix("www.")
    try:
        path = unquote(parsed.path or "", errors="ignore").replace("\ufffd", "").rstrip("/")
    except Exception:
        path = (parsed.path or "").rstrip("/")
    short = f"{host}{path}" if path else host
    if len(short) > max_len:
        short = short[: max_len - 1].rstrip("-/") + "…"
    return short


def _is_useful_link(url: str) -> bool:
    u = (url or "").strip()
    if not u.startswith(("http://", "https://")) or len(u) < 12:
        return False
    low = u.lower()
    if any(tok in low for tok in _NOISE_PATH_TOKENS):
        return False
    parsed = urlparse(u)
    return bool(parsed.netloc)


def _load_user_from_db_sync(user_id: int) -> dict | None:
    if not user_id:
        return None
    db_path = _get_db_path()
    if db_path is None or not db_path.exists():
        return None
    conn = _open_sync_db()
    if conn is None:
        return None
    try:
        row = conn.execute(
            "SELECT last_url, updated_epoch FROM web_session_state WHERE user_id = ?",
            (user_id,),
        ).fetchone()
        if not row:
            return None
        last_url = str(row[0] or "")
        updated_epoch = float(row[1] or 0.0)
        if (time.time() - updated_epoch) > _TTL_SECONDS:
            conn.execute("DELETE FROM web_session_state WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM web_session_links WHERE user_id = ?", (user_id,))
            conn.execute("DELETE FROM web_session_read_pages WHERE user_id = ?", (user_id,))
            conn.commit()
            return None

        links = [
            (str(t), str(u))
            for t, u in conn.execute(
                "SELECT title, url FROM web_session_links WHERE user_id = ? ORDER BY sort_order ASC",
                (user_id,),
            ).fetchall()
        ]
        read_pages: dict[str, dict] = {}
        for ckey, url, title, body_text, read_epoch in conn.execute(
            "SELECT canonical_key, url, title, body_text, read_epoch FROM web_session_read_pages WHERE user_id = ? ORDER BY read_epoch ASC",
            (user_id,),
        ).fetchall():
            read_pages[str(ckey)] = {
                "url": str(url),
                "canonical_key": str(ckey),
                "title": str(title),
                "text": str(body_text),
                "read_at": float(read_epoch),
            }
        return {
            "updated_at": updated_epoch,
            "last_url": last_url,
            "links": links,
            "read_pages": read_pages,
            "_db": str(db_path),
        }
    except Exception:
        logging.debug("Failed loading web session from SQLite", exc_info=True)
        return None
    finally:
        conn.close()


def _delete_user_from_db_sync(user_id: int) -> None:
    db_path = _get_db_path()
    if not user_id or db_path is None or not db_path.exists():
        return
    conn = _open_sync_db()
    if conn is None:
        return
    try:
        conn.execute("DELETE FROM web_session_state WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM web_session_links WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM web_session_read_pages WHERE user_id = ?", (user_id,))
        conn.commit()
    except Exception:
        logging.debug("Failed deleting web session from SQLite", exc_info=True)
    finally:
        conn.close()


def _persist_links_sync(user_id: int, last_url: str, links: list[tuple[str, str]], now_epoch: float) -> None:
    if not user_id:
        return
    conn = _open_sync_db()
    if conn is None:
        return
    try:
        conn.execute(
            """
            INSERT INTO web_session_state (user_id, last_url, updated_epoch)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                last_url = excluded.last_url,
                updated_epoch = excluded.updated_epoch
            """,
            (user_id, last_url[:1000], now_epoch),
        )
        conn.execute("DELETE FROM web_session_links WHERE user_id = ?", (user_id,))
        if links:
            conn.executemany(
                """
                INSERT OR REPLACE INTO web_session_links (user_id, url, title, sort_order, updated_epoch)
                VALUES (?, ?, ?, ?, ?)
                """,
                [(user_id, u[:1200], t[:200], idx, now_epoch) for idx, (t, u) in enumerate(links)],
            )
        conn.commit()
    except Exception:
        logging.debug("Failed persisting web session links", exc_info=True)
    finally:
        conn.close()


def _persist_read_pages_sync(
    user_id: int, last_url: str, read_pages: dict[str, dict], now_epoch: float
) -> None:
    if not user_id:
        return
    conn = _open_sync_db()
    if conn is None:
        return
    try:
        conn.execute(
            """
            INSERT INTO web_session_state (user_id, last_url, updated_epoch)
            VALUES (?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                last_url = CASE WHEN web_session_state.last_url = '' THEN excluded.last_url ELSE web_session_state.last_url END,
                updated_epoch = excluded.updated_epoch
            """,
            (user_id, last_url[:1000], now_epoch),
        )
        conn.execute("DELETE FROM web_session_read_pages WHERE user_id = ?", (user_id,))
        if read_pages:
            conn.executemany(
                """
                INSERT OR REPLACE INTO web_session_read_pages
                (user_id, canonical_key, url, title, body_text, read_epoch)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        user_id,
                        str(ckey)[:400],
                        str(snap.get("url") or "")[:1200],
                        str(snap.get("title") or "")[:200],
                        str(snap.get("text") or "")[:6000],
                        float(snap.get("read_at") or now_epoch),
                    )
                    for ckey, snap in read_pages.items()
                ],
            )
        conn.commit()
    except Exception:
        logging.debug("Failed persisting web session snapshots", exc_info=True)
    finally:
        conn.close()


def _prune_if_expired(user_id: int) -> dict | None:
    if not user_id:
        return None
    db_key = str(_get_db_path() or "")
    entry = _WEB_SESSIONS.get(user_id)
    if entry is None or (db_key and entry.get("_db") and entry.get("_db") != db_key):
        loaded = _load_user_from_db_sync(user_id)
        if loaded is None:
            if entry is not None and db_key and entry.get("_db") != db_key:
                _WEB_SESSIONS.pop(user_id, None)
            return None
        _WEB_SESSIONS[user_id] = loaded
        entry = loaded

    if (time.time() - float(entry.get("updated_at", 0.0))) > _TTL_SECONDS:
        _WEB_SESSIONS.pop(user_id, None)
        _delete_user_from_db_sync(user_id)
        return None
    return entry


def clear_web_session_memory(user_id: int) -> None:
    _WEB_SESSIONS.pop(user_id, None)
    _delete_user_from_db_sync(user_id)


def has_active_web_session(user_id: int) -> bool:
    """Return True if `user_id` has an active logged-in or recently browsed website in session memory."""
    entry = _prune_if_expired(user_id)
    if not entry:
        return False
    return bool(entry.get("last_url") or entry.get("links") or entry.get("read_pages"))


def record_browsed_links(
    user_id: int,
    page_url: str,
    links: list[tuple[str, str]] | None = None,
) -> None:
    """Store the latest visited URL and discovered `(title, url)` pairs for `user_id` (RAM + SQLite)."""
    now = time.time()
    db_key = str(_get_db_path() or "")
    entry = _prune_if_expired(user_id) or {"updated_at": now, "last_url": "", "links": [], "read_pages": {}, "_db": db_key}
    entry["updated_at"] = now
    entry["_db"] = db_key
    clean_page = (page_url or "").strip()
    if clean_page.startswith(("http://", "https://")):
        entry["last_url"] = clean_page

    existing: list[tuple[str, str]] = list(entry.get("links") or [])
    by_url: dict[str, str] = {u: t for t, u in existing}
    order: list[str] = [u for _, u in existing]

    for raw_title, raw_url in (links or []):
        u = _repair_percent_encoding(raw_url)
        if not _is_useful_link(u):
            continue
        t = re.sub(r"\s+", " ", (raw_title or "").strip())[:140] or u
        if u not in by_url:
            order.append(u)
        if len(t) >= len(by_url.get(u, "")) or by_url.get(u, "").startswith("http"):
            by_url[u] = t

    if len(order) > _MAX_LINKS_PER_USER:
        order = order[-_MAX_LINKS_PER_USER:]

    entry["links"] = [(by_url[u], u) for u in order if u in by_url]
    _WEB_SESSIONS[user_id] = entry
    _persist_links_sync(user_id, str(entry.get("last_url") or ""), entry["links"], now)


def extract_links_from_tool_output(raw_text: str) -> list[tuple[str, str]]:
    """Parse `(title, url)` links from `BackgroundWebReader`, `read_webpage`, or `web_search` output."""
    if not raw_text:
        return []
    found: list[tuple[str, str]] = []
    seen: set[str] = set()

    for line in raw_text.splitlines():
        s = line.strip()
        if not s:
            continue
        m_arrow = _LINK_ARROW_RE.match(s)
        if m_arrow:
            title, url = m_arrow.group(1).strip(), _repair_percent_encoding(m_arrow.group(2).strip())
            if url not in seen and _is_useful_link(url):
                seen.add(url)
                found.append((title, url))
            continue
        m_search = _SEARCH_PAREN_RE.match(s)
        if m_search:
            title, url = m_search.group(1).strip(), _repair_percent_encoding(m_search.group(2).strip())
            if url not in seen and _is_useful_link(url):
                seen.add(url)
                found.append((title, url))
            continue
        if s.startswith("URL:"):
            u = _repair_percent_encoding(s[4:].strip())
            if u not in seen and _is_useful_link(u):
                seen.add(u)
                found.append((u, u))
            continue
        for u in _RAW_URL_RE.findall(s):
            clean_u = _repair_percent_encoding(u)
            if clean_u not in seen and _is_useful_link(clean_u):
                seen.add(clean_u)
                label = s.replace(u, "").strip(" -•:()[]")[:120] or clean_u
                found.append((label, clean_u))
    return found


def _canonical_snapshot_key(url: str) -> str:
    u = _repair_percent_encoding(url)
    if not u.startswith(("http://", "https://")):
        return ""
    canon = build_canonical_short_url(u)
    parsed = urlparse(canon)
    host = (parsed.netloc or "").lower().removeprefix("www.")
    path = (parsed.path or "").rstrip("/")
    q_keep = ""
    if parsed.query:
        for param in parsed.query.split("&"):
            k = param.split("=", 1)[0].lower()
            if k in ("jk", "jobid", "job_id", "id", "vjk", "currentjobid"):
                q_keep = f"?{param}"
                break
    return f"{host}{path}{q_keep}".lower()


def _extract_page_title_and_body(raw_text: str) -> tuple[str, str]:
    txt = raw_text or ""
    title = ""
    m_title = re.search(r"^(?:TITLE|Title):\s*(.+)$", txt, re.MULTILINE)
    if m_title:
        title = m_title.group(1).strip()[:180]
    body = txt
    if "TEXT:" in txt:
        body = txt.split("TEXT:", 1)[1]
        for stop_hdr in ("\n\nFORM_FIELDS:", "\n\nBUTTONS:", "\n\nLINKS:"):
            if stop_hdr in body:
                body = body.split(stop_hdr, 1)[0]
    elif "\n\nLINKS:" in txt:
        body = txt.split("\n\nLINKS:", 1)[0]
    body = body.strip()
    if not title and body:
        for ln in body.splitlines():
            s = ln.strip()
            if len(s) >= 6 and not s.lower().startswith(("url:", "http")):
                title = s[:140]
                break
    return title, body[:6000]


def record_read_page_snapshot(user_id: int, page_url: str, raw_text: str) -> None:
    """Record that `user_id` actually read the full content of `page_url` (used by Workflow Gate & Job Analyzer)."""
    clean_u = _repair_percent_encoding(page_url)
    ckey = _canonical_snapshot_key(clean_u)
    if not ckey or not (raw_text or "").strip():
        return
    title, body = _extract_page_title_and_body(raw_text)
    if len(body) < 15:
        return
    now = time.time()
    db_key = str(_get_db_path() or "")
    entry = _prune_if_expired(user_id) or {"updated_at": now, "last_url": clean_u, "links": [], "read_pages": {}, "_db": db_key}
    entry["updated_at"] = now
    entry["_db"] = db_key
    read_pages: dict[str, dict] = dict(entry.get("read_pages") or {})
    read_pages[ckey] = {
        "url": clean_u,
        "canonical_key": ckey,
        "title": title,
        "text": body,
        "read_at": now,
    }
    # Keep latest 25 read pages per user
    if len(read_pages) > _MAX_READ_PAGES_PER_USER:
        oldest = sorted(read_pages.items(), key=lambda kv: float(kv[1].get("read_at") or 0.0))
        for k, _ in oldest[:-_MAX_READ_PAGES_PER_USER]:
            read_pages.pop(k, None)
    entry["read_pages"] = read_pages
    _WEB_SESSIONS[user_id] = entry
    _persist_read_pages_sync(user_id, str(entry.get("last_url") or clean_u), read_pages, now)


def get_read_page_snapshot(user_id: int, page_url: str) -> dict | None:
    """Return the cached read snapshot if `user_id` read `page_url` within the active session TTL."""
    entry = _prune_if_expired(user_id)
    if not entry:
        return None
    read_pages: dict[str, dict] = entry.get("read_pages") or {}
    if not read_pages:
        return None
    ckey = _canonical_snapshot_key(page_url)
    if ckey in read_pages:
        return read_pages[ckey]
    # Also resolve via numeric listing ID on the same host (e.g. slug vs canonical URL)
    repaired = sanitize_and_repair_url(page_url, user_id=user_id)
    ckey2 = _canonical_snapshot_key(repaired)
    if ckey2 in read_pages:
        return read_pages[ckey2]
    return None


def record_browsed_output(user_id: int, page_url: str, raw_text: str) -> list[tuple[str, str]]:
    """Extract and record links + read-page snapshot from any web tool output for future follow-ups."""
    links = extract_links_from_tool_output(raw_text)
    clean_page = _repair_percent_encoding(page_url)
    record_browsed_links(user_id, clean_page, links)
    if clean_page.startswith(("http://", "https://")) and raw_text:
        record_read_page_snapshot(user_id, clean_page, raw_text)
    return links


def score_links_against_query(
    links: list[tuple[str, str]],
    query: str,
    limit: int = 10,
) -> list[tuple[str, str]]:
    """Rank `(title, url)` pairs by Arabic+English token overlap with `query`."""
    if not links:
        return []
    q_norm = normalize_text(query or "")
    q_tokens = [tok for tok in re.split(r"[\s:/_\-|.,،؛!?()\[\]]+", q_norm) if len(tok) >= 2]
    if not q_tokens:
        return links[-limit:][::-1]

    scored: list[tuple[int, int, str, str]] = []
    for idx, (title, url) in enumerate(links):
        hay = normalize_text(f"{title} {unquote(url, errors='ignore')}")
        hits = sum(2 if tok in normalize_text(title) else 1 for tok in q_tokens if tok in hay)
        # Boost direct listing/project/job/apply AND account-section navigation URLs
        low_u = url.lower()
        if any(
            seg in low_u
            for seg in (
                "/project/", "/projects/", "/job/", "/jobs/", "/gig/", "/manage_gigs", "/service/",
                "/apply", "/vacancy", "/opportunity", "/portfolio", "/dashboard", "/seller_dashboard",
                "/profile", "/orders", "/inbox", "/messages", "/earnings",
            )
        ):
            hits += 1
        scored.append((hits, idx, title, url))

    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [(t, u) for _, _, t, u in scored[:limit]]


def get_last_read_page_snapshot(user_id: int) -> dict | None:
    """Return the most recently read webpage snapshot for `user_id` (within session TTL)."""
    entry = _prune_if_expired(user_id)
    if not entry:
        return None
    read_pages: dict[str, dict] = entry.get("read_pages") or {}
    if not read_pages:
        return None
    return max(read_pages.values(), key=lambda s: float(s.get("read_at") or 0.0))


def get_last_web_url(user_id: int) -> str:
    """Return the most recently active/browsed webpage URL for `user_id` (or empty string)."""
    entry = _prune_if_expired(user_id)
    if not entry:
        return ""
    last = str(entry.get("last_url") or "").strip()
    if last:
        return last
    snap = get_last_read_page_snapshot(user_id)
    return str((snap or {}).get("url") or "").strip()


def _extract_relevant_page_excerpt(body: str, user_query: str = "", max_chars: int = 2800) -> str:
    """Return verbatim page text up to `max_chars`, centering on query-relevant sections if the page is longer."""
    txt = (body or "").strip()
    if len(txt) <= max_chars:
        return txt
    q_norm = normalize_text(user_query or "")
    # Map common Arabic follow-up words to English/Arabic section headings on profiles & listings
    extra_cues: list[str] = []
    if any(w in q_norm for w in ("نبذه", "النبذه", "وصف", "الوصف", "عني", "about", "bio", "description")):
        extra_cues.extend(["about", "bio", "description", "overview", "نبذة", "عن"])
    if any(w in q_norm for w in ("بورتفوليو", "بروتفوليو", "معرض", "مشاريع", "اعمال", "portfolio", "projects")):
        extra_cues.extend(["portfolio", "projects", "work", "showcase", "معرض", "مشاريع"])
    if any(w in q_norm for w in ("مهارات", "skills", "خبرات", "experience", "شهادات", "certifications")):
        extra_cues.extend(["skills", "experience", "certifications", "education", "مهارات"])

    low = txt.lower()
    hit_pos = -1
    for cue in extra_cues:
        idx = low.find(cue)
        if idx >= 0:
            hit_pos = idx
            break
    if hit_pos < 0:
        return txt[:max_chars]

    # Always keep the page header (first 700 chars) + the matched section verbatim
    head = txt[:700].rstrip()
    start = max(700, hit_pos - 200)
    tail_budget = max_chars - len(head) - 20
    section = txt[start : start + tail_budget].strip()
    if start <= 700:
        return txt[:max_chars]
    return f"{head}\n...\n{section}"


def format_recent_web_links_for_agent(user_id: int, user_query: str = "", limit: int = 12) -> str:
    """Build a compact prompt section giving the agent REAL discovered URLs and verbatim last-read page text."""
    entry = _prune_if_expired(user_id)
    if not entry:
        return ""
    last_url = str(entry.get("last_url") or "")
    links: list[tuple[str, str]] = list(entry.get("links") or [])
    last_snap = get_last_read_page_snapshot(user_id)
    if not last_url and not links and not last_snap:
        return ""

    ranked = score_links_against_query(links, user_query, limit=limit)
    lines = [
        "Recently Browsed Web Context — BACKGROUND WEB REFERENCE ONLY (IGNORE COMPLETELY if the user is asking about internal goals, tasks, reminders, radar, or schedule! "
        "Otherwise use these REAL discovered URLs directly with `browse_website_via_phone` to read forms and apply; NEVER ask the user to manually open a page or copy/paste a link!):"
    ]
    if last_url:
        short_last = build_canonical_short_url(last_url) if len(last_url) > 110 else last_url
        lines.append(
            f"- ACTIVE LOGGED-IN / LAST VISITED WEBSITE: {short_last} "
            "(IMPORTANT: Website follow-ups like 'Portfolio', 'البورتفوليو', 'Profile', 'Gigs', 'Dashboard', 'Orders', 'Messages', 'النبذة', or 'جوا' refer to THIS active website — NEVER jump to VORA's vora-portfolio.vercel.app unless explicitly asked about VORA, and NEVER describe this website's sections when the user asks about internal goals/tasks!)"
        )
    for title, url in ranked:
        # Prefer short canonical URL for long percent-encoded slugs so LLMs never truncate or garble `%D8%..`!
        emit_url = build_canonical_short_url(url) if ("%d8%" in url.lower() or "%d9%" in url.lower()) else url
        if title == url:
            lines.append(f"- {emit_url}")
        else:
            lines.append(f"- {title} -> {emit_url}")

    if last_snap and last_snap.get("text"):
        snap_url = str(last_snap.get("url") or last_url)
        excerpt = _extract_relevant_page_excerpt(str(last_snap.get("text") or ""), user_query=user_query)
        lines.append(
            f"\nLAST READ PAGE VERBATIM TEXT ({snap_url}) — STRICT GROUNDING RULE: "
            "Whenever the user asks what is written on this page (e.g. 'اي النبذة المكتوبة', About/Bio, Skills, Profile Strength, Projects), "
            "QUOTE ONLY EXACT VERBATIM TEXT FROM BELOW (or call `browse_website_via_phone(mode='read')` to re-read live)! "
            "NEVER invent, rewrite-as-quote, or fabricate a single sentence that does not appear verbatim below!\n"
            f"<<<PAGE_TEXT_START>>>\n{excerpt}\n<<<PAGE_TEXT_END>>>"
        )
    return "\n".join(lines)
