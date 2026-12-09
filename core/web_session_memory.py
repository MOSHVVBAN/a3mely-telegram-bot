"""Per-user ephemeral Web Session Link Memory for autonomous multi-site browsing & applying.

Whenever `browse_website_via_phone(mode='read')`, `read_webpage`, `web_search`, or
`web_login_done` runs, discovered `(title, url)` links and the last visited URL are
recorded here (2-hour TTL, max 80 links per user) so follow-up commands like
'قدملي علي ده' or 'apply to the second job' ALWAYS have the exact real URL without
ever asking the user to manually copy/paste links!
"""
from __future__ import annotations

import re
import time
from urllib.parse import urlparse

from knowledge.text_utils import normalize_text

_TTL_SECONDS = 7200.0
_MAX_LINKS_PER_USER = 80

# user_id -> {"updated_at": float, "last_url": str, "links": list[tuple[str, str]]}
_WEB_SESSIONS: dict[int, dict] = {}

_LINK_ARROW_RE = re.compile(r"^(.+?)\s*->\s*(https?://\S+)$")
_SEARCH_PAREN_RE = re.compile(r"^-\s*(.+?):\s*.*?\((https?://[^)\s]+)\)\s*$")
_RAW_URL_RE = re.compile(r"https?://[^\s<>\"'()]+")

_NOISE_PATH_TOKENS = (
    "/login", "/signin", "/signup", "/register", "/privacy", "/terms",
    "/cookies", "/help", "/support", "/about", "/contact", "/faq",
    "javascript:", "mailto:", "tel:",
)


def _is_useful_link(url: str) -> bool:
    u = (url or "").strip()
    if not u.startswith(("http://", "https://")) or len(u) < 12:
        return False
    low = u.lower()
    if any(tok in low for tok in _NOISE_PATH_TOKENS):
        return False
    parsed = urlparse(u)
    return bool(parsed.netloc)


def _prune_if_expired(user_id: int) -> dict | None:
    entry = _WEB_SESSIONS.get(user_id)
    if not entry:
        return None
    if (time.monotonic() - float(entry.get("updated_at", 0.0))) > _TTL_SECONDS:
        _WEB_SESSIONS.pop(user_id, None)
        return None
    return entry


def clear_web_session_memory(user_id: int) -> None:
    _WEB_SESSIONS.pop(user_id, None)


def record_browsed_links(
    user_id: int,
    page_url: str,
    links: list[tuple[str, str]] | None = None,
) -> None:
    """Store the latest visited URL and discovered `(title, url)` pairs for `user_id`."""
    now = time.monotonic()
    entry = _prune_if_expired(user_id) or {"updated_at": now, "last_url": "", "links": []}
    entry["updated_at"] = now
    clean_page = (page_url or "").strip()
    if clean_page.startswith(("http://", "https://")):
        entry["last_url"] = clean_page

    existing: list[tuple[str, str]] = list(entry.get("links") or [])
    by_url: dict[str, str] = {u: t for t, u in existing}
    order: list[str] = [u for _, u in existing]

    for raw_title, raw_url in (links or []):
        u = (raw_url or "").strip().rstrip(".,;:!)")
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
            title, url = m_arrow.group(1).strip(), m_arrow.group(2).strip()
            if url not in seen and _is_useful_link(url):
                seen.add(url)
                found.append((title, url))
            continue
        m_search = _SEARCH_PAREN_RE.match(s)
        if m_search:
            title, url = m_search.group(1).strip(), m_search.group(2).strip()
            if url not in seen and _is_useful_link(url):
                seen.add(url)
                found.append((title, url))
            continue
        if s.startswith("URL:"):
            u = s[4:].strip()
            if u not in seen and _is_useful_link(u):
                seen.add(u)
                found.append((u, u))
            continue
        for u in _RAW_URL_RE.findall(s):
            clean_u = u.rstrip(".,;:!)")
            if clean_u not in seen and _is_useful_link(clean_u):
                seen.add(clean_u)
                label = s.replace(u, "").strip(" -•:()[]")[:120] or clean_u
                found.append((label, clean_u))
    return found


def record_browsed_output(user_id: int, page_url: str, raw_text: str) -> list[tuple[str, str]]:
    """Extract and record links from any web tool output for future follow-ups."""
    links = extract_links_from_tool_output(raw_text)
    record_browsed_links(user_id, page_url, links)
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
        hay = normalize_text(f"{title} {url}")
        hits = sum(2 if tok in normalize_text(title) else 1 for tok in q_tokens if tok in hay)
        # Boost direct listing/project/job/apply URLs
        low_u = url.lower()
        if any(
            seg in low_u
            for seg in ("/project/", "/projects/", "/job/", "/jobs/", "/gig/", "/service/", "/apply", "/vacancy", "/opportunity")
        ):
            hits += 1
        scored.append((hits, idx, title, url))

    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [(t, u) for _, _, t, u in scored[:limit]]


def format_recent_web_links_for_agent(user_id: int, user_query: str = "", limit: int = 12) -> str:
    """Build a compact prompt section giving the agent REAL discovered URLs for autonomous follow-ups."""
    entry = _prune_if_expired(user_id)
    if not entry:
        return ""
    last_url = str(entry.get("last_url") or "")
    links: list[tuple[str, str]] = list(entry.get("links") or [])
    if not last_url and not links:
        return ""

    ranked = score_links_against_query(links, user_query, limit=limit)
    lines = [
        "Recently Browsed Web Context (REAL URLs discovered earlier — use them directly with "
        "`browse_website_via_phone` to read forms and apply! NEVER ask the user to manually open "
        "a page or copy/paste a link!):"
    ]
    if last_url:
        lines.append(f"- Last visited/logged-in URL: {last_url}")
    for title, url in ranked:
        if title == url:
            lines.append(f"- {url}")
        else:
            lines.append(f"- {title} -> {url}")
    return "\n".join(lines)
