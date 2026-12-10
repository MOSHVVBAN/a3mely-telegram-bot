"""Smart 8-Gate Universal Freelance & Job Radar + Optional Auto-Apply Autopilot.

Monitors ANY specified website, custom careers/job-board URL, and multi-platform feeds
(Mostaql, Khamsat, Kafiil, Nafezly, Wuzzuf, RemoteOK, Upwork, LinkedIn, Indeed, Fiverr,
Bayt, Freelancer, or ANY arbitrary public/logged-in site URL) in the background,
runs every candidate through A3MELY's 8 permanent quality gates (Workflow Read Gate,
Duplicate Prevention, Project Matcher against real Skills Profile, Risk Analyzer,
Fair Price & Duration Estimator, and Anti-Fabrication Proposal Validator), and:
- In default Alert Mode (`auto_apply=0`): notifies ONLY for strong viable opportunities,
  ready for 1-Tap Confirmation Card review (`fr_apply:<id>`) or 1-tap copyable draft (`fr_prop:<id>`).
- In explicit Autopilot Mode (`auto_apply=1`): when ALL 8 gates pass with a strong match (>=75%)
  and low risk on a paired phone, submits directly in the background without asking first!
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
from typing import Any
from urllib.parse import quote_plus, urljoin, urlparse

import requests
from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from apscheduler.triggers.interval import IntervalTrigger
from bs4 import BeautifulSoup

from core.brain_backup import backup_db_snapshot
from core.db import get_db, record_local_brain_hit
from core.groq_client import groq_chat_sync
from core.self_healing_dom import extract_listings_self_healing_sync
from core.web_session_memory import record_browsed_output, record_read_page_snapshot

_MOSTAQL_URL = "https://mostaql.com/projects"
_KHAMSAT_URL = "https://khamsat.com/community/requests"
_KAFIIL_URL = "https://kafiil.com/projects"
_NAFEZLY_URL = "https://nafezly.com/projects"
_REMOTEOK_API_URL = "https://remoteok.com/api"
_DEFAULT_PLATFORMS = "all"

_PLATFORM_DOMAINS: dict[str, str] = {
    "mostaql": "mostaql.com",
    "khamsat": "khamsat.com",
    "kafiil": "kafiil.com",
    "nafezly": "nafezly.com",
    "wuzzuf": "wuzzuf.net",
    "upwork": "upwork.com",
    "linkedin": "linkedin.com/jobs",
    "indeed": "indeed.com",
    "fiverr": "fiverr.com",
    "freelancer": "freelancer.com",
    "bayt": "bayt.com",
    "bahr": "bahr.sa",
    "forasna": "forasna.com",
    "glassdoor": "glassdoor.com",
    "wellfound": "wellfound.com",
    "remoteok": "remoteok.com",
    "tanqeeb": "tanqeeb.com",
    "peopleperhour": "peopleperhour.com",
}

_PLATFORM_AR_NAMES: dict[str, str] = {
    "mostaql": "مستقل",
    "khamsat": "خمسات",
    "kafiil": "كفيل",
    "nafezly": "نفذلي",
    "wuzzuf": "وظف",
    "upwork": "أبوورك",
    "linkedin": "لينكدإن",
    "indeed": "إنديد",
    "fiverr": "فايفر",
    "freelancer": "فريلانسر",
    "bayt": "بيت.كوم",
    "bahr": "بحر",
    "forasna": "فرصنا",
    "glassdoor": "جلاسدور",
    "wellfound": "ويلفاوند",
    "remoteok": "ريموت أوك",
    "tanqeeb": "تنقيب",
    "peopleperhour": "بيبول بير أور",
}

_LISTING_HREF_CUES = (
    "/project/",
    "/projects/",
    "/community/requests/",
    "/job/",
    "/jobs/",
    "/vacancy/",
    "/vacancies/",
    "/opportunity/",
    "/opportunities/",
    "/career/",
    "/careers/",
    "/position/",
    "/opening/",
    "/openings/",
    "/apply",
    "/gig/",
    "/bid/",
    "/work/",
    "jobid=",
    "job_id=",
)

_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )
}
_PROJECT_CACHE: dict[str, dict[str, Any]] = {}


async def init_freelance_radar_table() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS freelance_radar_subs (
            user_id INTEGER PRIMARY KEY,
            chat_id INTEGER NOT NULL,
            keywords TEXT NOT NULL DEFAULT '',
            last_seen_ids TEXT DEFAULT '',
            active INTEGER DEFAULT 1,
            platforms TEXT DEFAULT 'all',
            auto_apply INTEGER DEFAULT 0,
            min_match_score INTEGER DEFAULT 70,
            custom_urls TEXT DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    for col_ddl in (
        "ALTER TABLE freelance_radar_subs ADD COLUMN platforms TEXT DEFAULT 'all'",
        "ALTER TABLE freelance_radar_subs ADD COLUMN auto_apply INTEGER DEFAULT 0",
        "ALTER TABLE freelance_radar_subs ADD COLUMN min_match_score INTEGER DEFAULT 70",
        "ALTER TABLE freelance_radar_subs ADD COLUMN custom_urls TEXT DEFAULT ''",
    ):
        try:
            await db.execute(col_ddl)
        except Exception:
            pass

    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS freelance_radar_items (
            item_id TEXT PRIMARY KEY,
            platform TEXT NOT NULL,
            url TEXT NOT NULL,
            title TEXT NOT NULL,
            body_text TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.commit()


def _cache_project_item(item: dict[str, Any]) -> None:
    pid = str(item["id"])
    _PROJECT_CACHE[pid] = item
    bare = pid.split(":", 1)[-1]
    if bare and bare not in _PROJECT_CACHE:
        _PROJECT_CACHE[bare] = item


async def _persist_radar_item(item: dict[str, Any], body_text: str = "") -> None:
    _cache_project_item(item)
    try:
        await init_freelance_radar_table()
        db = await get_db()
        await db.execute(
            """
            INSERT INTO freelance_radar_items (item_id, platform, url, title, body_text)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(item_id) DO UPDATE SET
                body_text = CASE WHEN excluded.body_text != '' THEN excluded.body_text ELSE freelance_radar_items.body_text END,
                title = excluded.title
            """,
            (
                str(item["id"])[:64],
                str(item.get("platform") or "Web")[:48],
                str(item["url"])[:500],
                str(item["title"])[:200],
                (body_text or item.get("snippet") or "")[:6000],
            ),
        )
        await db.commit()
    except Exception:
        logging.debug("Failed saving radar item", exc_info=True)


async def _load_radar_item(pid: str) -> dict[str, Any] | None:
    if pid in _PROJECT_CACHE:
        return _PROJECT_CACHE[pid]
    try:
        await init_freelance_radar_table()
        db = await get_db()
        row = await (
            await db.execute(
                "SELECT item_id, platform, url, title, body_text FROM freelance_radar_items WHERE item_id = ? OR item_id LIKE ? LIMIT 1",
                (pid, f"%:{pid}"),
            )
        ).fetchone()
        if row:
            item = {
                "id": str(row["item_id"]),
                "platform": str(row["platform"]),
                "url": str(row["url"]),
                "title": str(row["title"]),
                "snippet": str(row["body_text"] or row["title"])[:350],
                "full_text": str(row["body_text"] or row["title"]),
            }
            _cache_project_item(item)
            return item
    except Exception:
        pass
    return None


def _friendly_platform_label(url_or_name: str) -> tuple[str, str]:
    low = (url_or_name or "").lower().strip()
    for key, ar_lbl in _PLATFORM_AR_NAMES.items():
        if key in low or _PLATFORM_DOMAINS.get(key, key) in low:
            return key.capitalize(), ar_lbl
    if low.startswith(("http://", "https://")):
        host = (urlparse(low).netloc or "Web").removeprefix("www.")
        return host, host
    clean = (url_or_name or "Web").strip()
    return clean.capitalize(), clean


def _fetch_mostaql_projects_sync(limit: int = 10) -> list[dict[str, Any]]:
    """Fetch latest public projects from Mostaql."""
    try:
        r = requests.get(_MOSTAQL_URL, headers=_HEADERS, timeout=10)
        if not r.ok:
            return []
        soup = BeautifulSoup(r.text, "html.parser")
        projects: list[dict[str, Any]] = []
        seen: set[str] = set()
        for a in soup.select("h2 a[href*='/project/']"):
            href = (a.get("href") or "").strip()
            title = a.get_text(" ", strip=True)
            m = re.search(r"/project/(\d+)", href)
            if not m or m.group(1) in seen or not title:
                continue
            raw_pid = m.group(1)
            seen.add(raw_pid)
            url = href if href.startswith("http") else f"https://mostaql.com{href}"
            row = a.find_parent("tr") or a.find_parent("div")
            snippet = row.get_text(" ", strip=True)[:320] if row else title
            item = {
                "id": f"m_{raw_pid}",
                "raw_id": raw_pid,
                "platform": "Mostaql",
                "platform_ar": "مستقل",
                "title": title,
                "url": url,
                "snippet": snippet,
            }
            _cache_project_item(item)
            _PROJECT_CACHE[raw_pid] = item
            projects.append(item)
            if len(projects) >= limit:
                break
        if not projects and r.text:
            for item in extract_listings_self_healing_sync(
                r.text, _MOSTAQL_URL, platform_name="Mostaql", platform_ar="مستقل", limit=limit
            ):
                _cache_project_item(item)
                projects.append(item)
        return projects
    except Exception:
        logging.debug("Mostaql public feed fetch failed")
        return []


def _fetch_khamsat_requests_sync(limit: int = 10) -> list[dict[str, Any]]:
    """Fetch latest public project/service requests from Khamsat Community Requests."""
    try:
        r = requests.get(_KHAMSAT_URL, headers=_HEADERS, timeout=10)
        if not r.ok:
            return []
        soup = BeautifulSoup(r.text, "html.parser")
        items: list[dict[str, Any]] = []
        seen: set[str] = set()
        for a in soup.select("a[href*='/community/requests/']"):
            href = (a.get("href") or "").strip()
            title = a.get_text(" ", strip=True)
            m = re.search(r"/community/requests/(\d+)", href)
            if not m or m.group(1) in seen or len(title) < 6:
                continue
            raw_rid = m.group(1)
            seen.add(raw_rid)
            url = href if href.startswith("http") else f"https://khamsat.com{href}"
            row = a.find_parent("tr") or a.find_parent("div")
            snippet = row.get_text(" ", strip=True)[:320] if row else title
            item = {
                "id": f"k_{raw_rid}",
                "raw_id": raw_rid,
                "platform": "Khamsat",
                "platform_ar": "خمسات",
                "title": title,
                "url": url,
                "snippet": snippet,
            }
            _cache_project_item(item)
            items.append(item)
            if len(items) >= limit:
                break
        if not items and r.text:
            for item in extract_listings_self_healing_sync(
                r.text, _KHAMSAT_URL, platform_name="Khamsat", platform_ar="خمسات", limit=limit
            ):
                _cache_project_item(item)
                items.append(item)
        return items
    except Exception:
        logging.debug("Khamsat public feed fetch failed")
        return []


def _extract_listing_links_from_html(
    html_or_soup: Any,
    base_url: str,
    platform_name: str = "",
    platform_ar: str = "",
    limit: int = 10,
) -> list[dict[str, Any]]:
    """Universal HTML listing extractor: pulls job/project/gig cards from ANY website or career page."""
    if not platform_name or not platform_ar:
        d_plat, d_ar = _friendly_platform_label(base_url)
        platform_name = platform_name or d_plat
        platform_ar = platform_ar or d_ar

    raw_candidates: list[tuple[str, str, str, bool]] = []
    soup = html_or_soup
    if not hasattr(soup, "select"):
        try:
            soup = BeautifulSoup(str(html_or_soup)[:300_000], "html.parser")
        except Exception:
            soup = None

    if soup is not None and hasattr(soup, "select"):
        for a in soup.select("a[href]"):
            href = (a.get("href") or "").strip()
            title = a.get_text(" ", strip=True)
            in_heading = a.find_parent(["h1", "h2", "h3", "h4", "article"]) is not None
            parent = a.find_parent(["article", "li", "tr", "div"])
            parent_cls = " ".join((parent or a).get("class") or []).lower()
            snippet = parent.get_text(" ", strip=True)[:350] if parent else title
            raw_candidates.append((href, title, snippet, in_heading and any(
                tok in parent_cls for tok in ("job", "project", "career", "vacancy", "listing", "opportunity", "gig", "card", "offer")
            )))
    else:
        html_str = str(html_or_soup or "")[:300_000]
        for m_a in re.finditer(r'<a\b[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', html_str, flags=re.IGNORECASE | re.DOTALL):
            href = m_a.group(1).strip()
            title = re.sub(r"<[^>]+>", " ", m_a.group(2)).strip()
            title = re.sub(r"\s+", " ", title)
            raw_candidates.append((href, title, title, False))

    items: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    base_clean = base_url.rstrip("/")

    for href, title, snippet, cls_heading_cue in raw_candidates:
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        full_url = urljoin(base_url, href)
        if full_url.rstrip("/") == base_clean:
            continue
        low_u = full_url.lower()
        if len(title) < 5 or len(title) > 160:
            continue
        has_cue = any(seg in low_u for seg in _LISTING_HREF_CUES)
        if not (has_cue or cls_heading_cue):
            continue
        if any(skip in low_u for skip in ("/login", "/signup", "/register", "/privacy", "/terms", "facebook.com", "twitter.com")):
            continue
        if full_url in seen_urls:
            continue
        seen_urls.add(full_url)

        hid = hashlib.sha256(full_url.encode("utf-8")).hexdigest()[:12]
        pid = f"u_{hid}"
        item = {
            "id": pid,
            "raw_id": hid,
            "platform": platform_name,
            "platform_ar": platform_ar,
            "title": title,
            "url": full_url,
            "snippet": snippet,
        }
        _cache_project_item(item)
        items.append(item)
        if len(items) >= limit:
            break
    return items


def _fetch_custom_url_listings_sync(url: str, limit: int = 10) -> list[dict[str, Any]]:
    """Fetch any custom job-board, company career page, or freelance portal URL safely."""
    from core.tools import _is_safe_public_url

    clean_u = (url or "").strip()
    if not clean_u.startswith(("http://", "https://")):
        return []
    safe, _ = _is_safe_public_url(clean_u)
    if not safe:
        return []
    try:
        r = requests.get(clean_u, headers=_HEADERS, timeout=10, allow_redirects=True)
        if not r.ok:
            return []
        safe_f, _ = _is_safe_public_url(r.url)
        if not safe_f:
            return []
        extracted = _extract_listing_links_from_html(r.text, r.url, limit=limit)
        if not extracted and r.text:
            plat_n, plat_a = _friendly_platform_label(r.url)
            extracted = extract_listings_self_healing_sync(
                r.text, r.url, platform_name=plat_n, platform_ar=plat_a, limit=limit
            )
            for item in extracted:
                _cache_project_item(item)
        return extracted
    except Exception:
        logging.debug("Custom URL feed fetch failed for %s", clean_u)
        return []


def _fetch_remoteok_jobs_sync(keywords: str = "", limit: int = 6) -> list[dict[str, Any]]:
    """Fetch public remote tech/dev/design jobs from RemoteOK JSON API."""
    try:
        r = requests.get(_REMOTEOK_API_URL, headers=_HEADERS, timeout=8)
        if not r.ok:
            return []
        data = r.json()
        if not isinstance(data, list):
            return []
        kw_list = [k.strip().lower() for k in re.split(r"[,،\s]+", keywords or "") if len(k.strip()) >= 2]
        items: list[dict[str, Any]] = []
        for entry in data[1:]:
            if not isinstance(entry, dict) or not entry.get("position"):
                continue
            title = str(entry.get("position") or "").strip()
            tags = " ".join(str(t) for t in (entry.get("tags") or []))
            desc = BeautifulSoup(str(entry.get("description") or ""), "html.parser").get_text(" ", strip=True)
            url = str(entry.get("url") or "").strip()
            if not url:
                continue
            hay = f"{title} {tags} {desc[:500]}".lower()
            if kw_list and not any(k in hay for k in kw_list):
                continue
            rid = str(entry.get("id") or hashlib.sha256(url.encode("utf-8")).hexdigest()[:10])
            item = {
                "id": f"rok_{rid}",
                "raw_id": rid,
                "platform": "RemoteOK",
                "platform_ar": "ريموت أوك",
                "title": f"{title} — {entry.get('company', '')}".strip(" —"),
                "url": url,
                "snippet": f"Tags: {tags}. {desc[:300]}".strip(),
                "full_text": f"TITLE: {title}\nCOMPANY: {entry.get('company', '')}\nTAGS: {tags}\n\n{desc[:3500]}",
            }
            _cache_project_item(item)
            items.append(item)
            if len(items) >= limit:
                break
        return items
    except Exception:
        logging.debug("RemoteOK fetch failed")
        return []


def _fetch_web_search_jobs_sync(platform_keys: list[str], keywords: str = "", limit: int = 8) -> list[dict[str, Any]]:
    """Universal Web Search Discovery across ANY requested platform or domain (Upwork, LinkedIn, Wuzzuf, Indeed, etc.)."""
    try:
        from core.tools_web_docs import _sync_web_search
    except Exception:
        return []

    domains: list[str] = []
    for pk in platform_keys:
        low = pk.lower().strip()
        if low in _PLATFORM_DOMAINS:
            domains.append(_PLATFORM_DOMAINS[low])
        elif "." in low:
            domains.append(low.removeprefix("https://").removeprefix("http://").split("/")[0])

    if not domains:
        return []

    site_clause = " OR ".join(f"site:{d}" for d in domains[:5])
    kw_part = keywords.strip() if keywords.strip() else "developer OR python OR web OR freelance job"
    query = f"({site_clause}) ({kw_part})"
    raw = _sync_web_search(query, max_results=max(4, min(limit, 10)))
    if not raw or "no search results" in raw.lower() or "unavailable" in raw.lower():
        return []

    items: list[dict[str, Any]] = []
    seen_u: set[str] = set()
    # `_sync_web_search` emits blocks separated by newlines or `[title](url)` / `URL: ...`
    for line in raw.splitlines():
        m_u = re.search(r"https?://[^\s)\]>\"']+", line)
        if not m_u:
            continue
        url = m_u.group(0).rstrip(".,;:")
        if url in seen_u:
            continue
        seen_u.add(url)
        title_part = re.sub(r"https?://\S+", "", line).strip(" -•|*[]()")
        if len(title_part) < 5:
            title_part = urlparse(url).path.strip("/").replace("-", " ")[:80] or url
        plat, plat_ar = _friendly_platform_label(url)
        hid = hashlib.sha256(url.encode("utf-8")).hexdigest()[:12]
        item = {
            "id": f"ws_{hid}",
            "raw_id": hid,
            "platform": plat,
            "platform_ar": plat_ar,
            "title": title_part[:140],
            "url": url,
            "snippet": line[:350],
        }
        _cache_project_item(item)
        items.append(item)
        if len(items) >= limit:
            break
    return items


def _fetch_all_platform_feeds_sync(
    platforms: str = "all",
    limit_per_site: int = 8,
    keywords: str = "",
    custom_urls: str = "",
) -> list[dict[str, Any]]:
    """Fetch open projects/jobs across Mostaql, Khamsat, Kafiil, Nafezly, Wuzzuf, RemoteOK,
    custom URLs, AND any named platform via Universal Search Discovery."""
    raw_plats = [p.strip().lower() for p in re.split(r"[,،\s]+", platforms or "all") if p.strip()]
    is_all = not raw_plats or "all" in raw_plats or "any" in raw_plats or "الكل" in raw_plats
    plats_set = set(raw_plats)

    combined: list[dict[str, Any]] = []
    seen_urls: set[str] = set()

    def _extend_unique(batch: list[dict[str, Any]]) -> None:
        for it in batch:
            u = (it.get("url") or "").strip()
            if u and u not in seen_urls:
                seen_urls.add(u)
                combined.append(it)

    # 1. Custom user-supplied URLs (ANY job board / company career page / freelance portal)
    for cu in re.split(r"[,،\s\n]+", custom_urls or ""):
        cu = cu.strip()
        if cu.startswith(("http://", "https://")):
            _extend_unique(_fetch_custom_url_listings_sync(cu, limit=limit_per_site))

    # 2. Direct structured / HTML platform connectors
    if is_all or "mostaql" in plats_set or "مستقل" in plats_set:
        _extend_unique(_fetch_mostaql_projects_sync(limit=limit_per_site))
    if is_all or "khamsat" in plats_set or "خمسات" in plats_set:
        _extend_unique(_fetch_khamsat_requests_sync(limit=limit_per_site))
    if is_all or "kafiil" in plats_set or "كفيل" in plats_set:
        _extend_unique(_fetch_custom_url_listings_sync(_KAFIIL_URL, limit=min(6, limit_per_site)))
    if is_all or "nafezly" in plats_set or "نفذلي" in plats_set:
        _extend_unique(_fetch_custom_url_listings_sync(_NAFEZLY_URL, limit=min(6, limit_per_site)))
    if is_all or "wuzzuf" in plats_set or "وظف" in plats_set:
        q = quote_plus(keywords.strip() or "python developer")
        _extend_unique(_fetch_custom_url_listings_sync(f"https://wuzzuf.net/search/jobs/?q={q}", limit=min(6, limit_per_site)))
    if is_all or "remoteok" in plats_set:
        _extend_unique(_fetch_remoteok_jobs_sync(keywords=keywords, limit=min(6, limit_per_site)))

    # 3. Any additional named platforms/domains (Upwork, LinkedIn, Indeed, Fiverr, Freelancer, Bayt, custom domains, etc.)
    direct_handled = {"all", "any", "الكل", "mostaql", "مستقل", "khamsat", "خمسات", "kafiil", "كفيل", "nafezly", "نفذلي", "wuzzuf", "وظف", "remoteok"}
    extra_search_plats = [p for p in raw_plats if p not in direct_handled]
    if is_all and not combined:
        extra_search_plats = ["wuzzuf", "upwork", "linkedin", "indeed"]
    if extra_search_plats:
        _extend_unique(_fetch_web_search_jobs_sync(extra_search_plats, keywords=keywords, limit=limit_per_site))

    return combined


def _fetch_project_full_details_sync(url: str, fallback_text: str = "") -> str:
    """Fetch clean full project/job description, metadata, and detected submit CTA for Gate 2 (Workflow Read Gate)."""
    try:
        r = requests.get(url, headers=_HEADERS, timeout=10)
        if not r.ok:
            return fallback_text
        soup = BeautifulSoup(r.text[:250_000], "html.parser")
        btns: list[str] = []
        for b in soup.select("button, input[type='submit']")[:12]:
            bt = (b.get_text(" ", strip=True) or b.get("value") or "").strip()
            if bt and 2 <= len(bt) <= 45:
                btns.append(bt)
        for tag in soup(["script", "style", "noscript", "svg", "footer", "nav"]):
            tag.decompose()
        title = soup.title.string.strip() if soup.title and soup.title.string else ""
        text = "\n".join(ln.strip() for ln in soup.get_text(separator="\n").splitlines() if ln.strip())
        if len(text) < 40:
            return fallback_text
        btn_hdr = f"\nBUTTONS: {', '.join(btns[:6])}" if btns else ""
        return f"URL: {url}\nTITLE: {title}{btn_hdr}\n\nTEXT:\n{text[:4500]}"
    except Exception:
        return fallback_text


def _matches_keywords(project: dict[str, Any], keywords: list[str]) -> bool:
    if not keywords:
        return True
    hay = f"{project.get('title', '')} {project.get('snippet', '')} {project.get('full_text', '')}".lower()
    return any(kw.lower() in hay for kw in keywords)


def passes_radar_quality_filter(
    ev: dict[str, Any],
    keywords: list[str] | None = None,
    project: dict[str, Any] | None = None,
    min_score: int = 70,
    for_auto_apply: bool = False,
) -> tuple[bool, str]:
    """Enforce strict multi-gate quality threshold so Radar NEVER notifies on weak/scam/duplicate jobs."""
    if ev.get("duplicate"):
        return False, "duplicate"

    risk = ev.get("risk") or {}
    risk_level = risk.get("level", "low")
    if risk_level == "high":
        return False, "high_risk"
    if for_auto_apply and risk_level != "low":
        return False, f"autopilot_requires_low_risk:{risk_level}"

    match = ev.get("match") or {}
    profile = ev.get("profile") or {}
    score = match.get("score")

    if profile.get("has_profile") and score is not None:
        effective_min = max(75, int(min_score)) if for_auto_apply else int(min_score)
        if int(score) < effective_min:
            return False, f"low_match:{score}<{effective_min}"
    else:
        if for_auto_apply:
            return False, "autopilot_requires_verified_profile"
        if keywords and project and not _matches_keywords(project, keywords):
            return False, "keyword_mismatch"

    return True, "ok"


def _generate_proposal_sync(
    project: dict[str, Any],
    profile: dict[str, Any] | None = None,
    estimate: dict[str, Any] | None = None,
) -> str:
    prof = profile or {}
    smart = prof.get("smart_profile") or {}
    known_skills = ", ".join(sorted(prof.get("known_skills") or set())) or smart.get("skills", "")
    portfolio_url = smart.get("portfolio_url", "")
    role_title = smart.get("role_title", "")
    plat_ar = project.get("platform_ar") or project.get("platform") or "المنصة"
    est_hint = f"\nالتقدير المقترح: {estimate.get('summary_ar', '')}" if estimate else ""

    if prof.get("has_profile"):
        profile_block = (
            f"\nبيانات المستخدم الحقيقية (التزم بها فقط ولا تخترع أي مهارة أو سنوات خبرة غير موجودة هنا):\n"
            f"- المجال: {role_title or 'غير محدد'}\n"
            f"- المهارات الحقيقية: {known_skills or 'غير محددة'}\n"
            f"- رابط الأعمال: {portfolio_url or 'لا يوجد رابط محفوظ — لا تكتب أي رابط وهمي أو أقواس [رابط]'}\n"
        )
    else:
        profile_block = "\nملاحظة: لا تخترع سنوات خبرة أو أعمال سابقة أو روابط وهمية أو أقواس مثل [رابط معرض أعمالك].\n"

    desc = (project.get("full_text") or project.get("snippet") or "")[:900]
    prompt = (
        f"اكتب عرض عمل أو رسالة تقديم (Proposal / Cover Letter) احترافية وصادقة للفرصة دي على {plat_ar}:\n"
        f"عنوان الفرصة: {project['title']}\n"
        f"التفاصيل: {desc}{est_hint}\n"
        f"{profile_block}\n"
        "القواعد الصارمة:\n"
        "• اكتب العرض بنفس لغة الفرصة (العربية للمواقع العربية، والإنجليزية للفرص الأجنبية الواضحة).\n"
        "• ابدأ بتحية مهنية وإظهار فهمك الدقيق للمطلوب.\n"
        "• اذكر خطة تنفيذ واضحة من 3 خطوات عملية.\n"
        "• استخدم فقط المهارات الحقيقية المذكورة أعلاه، وممنوع تماماً اختلاق خبرات أو سنوات خبرة أو روابط غير موجودة.\n"
        "• بدون علامات ** أو مقدمات خارج العرض (اكتب نص العرض الجاهز مباشرة)."
    )
    out = groq_chat_sync(
        prompt,
        system_prompt="You are an honest, top-rated freelance & job application writer who never fabricates experience.",
        temperature=0.3,
        max_tokens=800,
    )
    if out:
        return out.replace("**", "").strip()
    skills_tail = f" باستخدام خبرتي في {known_skills}" if known_skills else ""
    return (
        f"مرحباً،\nاطلعت على تفاصيل «{project['title']}» ومستعد لتنفيذه{skills_tail} بأعلى جودة وفي الوقت المحدد.\n"
        "سأعمل على تقسيم التنفيذ إلى 3 مراحل واضحة: تحليل المتطلبات، بناء وتطوير الحل بشكل منظم، ثم الاختبار والتسليم النهائي.\n"
        "يسعدني تواصلك لمناقشة التفاصيل والبدء فوراً."
    )


def _detect_submit_cta_from_text(full_body: str, fallback: str = "Apply") -> str:
    m = re.search(r"^BUTTONS:\s*(.+)$", full_body or "", flags=re.MULTILINE)
    if not m:
        return fallback
    raw_btns = [b.strip() for b in m.group(1).split(",") if b.strip()]
    for b in raw_btns:
        low = b.lower()
        if any(
            cue in low
            for cue in (
                "أضف عرضك", "اضف عرضك", "أضف تعليق", "اضف تعليق",
                "تقديم", "قدم", "إرسال", "ارسال",
                "apply", "submit proposal", "place bid", "send proposal", "submit application",
            )
        ):
            return b[:40]
    return raw_btns[0][:40] if raw_btns else fallback


def _build_platform_fields_json(
    platform: str,
    proposal: str,
    rec_cost: int | str,
    rec_days: int | str,
    full_body: str = "",
) -> tuple[str, str]:
    """Return `(fields_json, submit_button_text)` tailored for Mostaql, Khamsat, or ANY job/freelance site."""
    plat_low = str(platform or "").lower()
    if plat_low == "khamsat":
        fields = [
            {
                "target": 'textarea[name="content"], textarea[name="details"], textarea',
                "label": "تفاصيل العرض",
                "value": proposal,
            },
        ]
        return json.dumps(fields, ensure_ascii=False), "أضف تعليق"
    if plat_low == "mostaql":
        fields = [
            {"target": 'input[name="period"]', "label": "مدة التنفيذ (بالأيام)", "value": str(rec_days)},
            {"target": 'input[name="cost"]', "label": "القيمة / الميزانية", "value": str(rec_cost)},
            {"target": 'textarea[name="details"]', "label": "تفاصيل العرض", "value": proposal},
        ]
        return json.dumps(fields, ensure_ascii=False), "أضف عرضك"

    # Universal adaptive form fields + live detected submit CTA for ANY website (Upwork/Wuzzuf/Kafiil/Nafezly/Careers)
    fields = [
        {
            "target": (
                'input[name="period"], input[name="duration"], input[name="days"], input[name*="duration"]'
            ),
            "label": "مدة التنفيذ (بالأيام)",
            "value": str(rec_days),
        },
        {
            "target": (
                'input[name="cost"], input[name="amount"], input[name="price"], input[name="bid"], '
                'input[name*="budget"], input[name*="salary"]'
            ),
            "label": "القيمة / الميزانية",
            "value": str(rec_cost),
        },
        {
            "target": (
                'textarea[name="details"], textarea[name="content"], textarea[name="proposal"], '
                'textarea[name*="cover"], textarea[name*="message"], textarea[name*="letter"], textarea'
            ),
            "label": "رسالة التقديم / العرض",
            "value": proposal,
        },
    ]
    cta = _detect_submit_cta_from_text(full_body, fallback="تقديم الطلب")
    return json.dumps(fields, ensure_ascii=False), cta


async def prepare_validated_radar_package(
    user_id: int,
    proj: dict[str, Any],
    *,
    keywords: list[str] | None = None,
    min_score: int = 70,
    for_auto_apply: bool = False,
) -> dict[str, Any] | None:
    """Run ALL 8 permanent gates on a Radar/Watchdog opportunity from ANY platform and prepare payload if it passes."""
    from features.job_apply_engine import (
        evaluate_project_for_user,
        validate_proposal_against_profile,
    )

    full_body = str(proj.get("full_text") or "").strip()
    if len(full_body) < 80:
        full_body = await asyncio.to_thread(_fetch_project_full_details_sync, proj["url"], proj.get("snippet", ""))
        # If cloud HTTP failed/blocked on an auth/Cloudflare site & phone is paired -> read silently via paired phone!
        if len(full_body) < 80:
            try:
                from phone.android_bridge import get_paired_device, send_command_to_phone

                if await get_paired_device(user_id):
                    ok_ph, ph_txt = await send_command_to_phone(
                        user_id, "web_read", {"url": proj["url"]}, timeout_sec=16.0
                    )
                    if ok_ph and len(ph_txt or "") > 60:
                        full_body = str(ph_txt)
            except Exception:
                pass
        proj["full_text"] = full_body

    # Satisfy Gate 2 (Workflow Read Gate) & persist snapshot/links in SQLite
    raw_doc = full_body if full_body.startswith("URL:") else f"URL: {proj['url']}\nTITLE: {proj['title']}\n\nTEXT:\n{full_body}"
    record_read_page_snapshot(user_id, proj["url"], raw_doc)
    record_browsed_output(user_id, proj["url"], raw_doc)
    await _persist_radar_item(proj, body_text=full_body)

    ev = await evaluate_project_for_user(user_id, proj["url"], full_body, project_title=proj["title"])
    ok_gate, reject_reason = passes_radar_quality_filter(
        ev,
        keywords=keywords,
        project=proj,
        min_score=min_score,
        for_auto_apply=for_auto_apply,
    )
    if not ok_gate:
        logging.debug("Radar filtered out %s (%s)", proj["url"], reject_reason)
        return None

    proposal = await asyncio.to_thread(_generate_proposal_sync, proj, ev["profile"], ev["estimate"])
    rec_cost = str(ev["estimate"].get("recommended_cost") or 50)
    rec_days = str(ev["estimate"].get("recommended_days") or 3)
    val = validate_proposal_against_profile(
        proposal_text=proposal,
        profile=ev["profile"],
        project_text=full_body,
        proposed_cost=rec_cost,
        proposed_days=rec_days,
        estimate=ev["estimate"],
    )
    if not val["ok"]:
        logging.debug("Radar proposal rejected by anti-fabrication guard: %s", val["blocking_issues"])
        return None

    fields_json, click_text = _build_platform_fields_json(
        proj.get("platform", "Web"),
        proposal,
        rec_cost,
        rec_days,
        full_body=full_body,
    )
    return {
        "project": proj,
        "ev": ev,
        "proposal": proposal,
        "rec_cost": rec_cost,
        "rec_days": rec_days,
        "fields_json": fields_json,
        "click_text": click_text,
        "warnings": val.get("warnings") or [],
    }


def _format_radar_opportunity_text(pkg: dict[str, Any], autopilot_note: str = "") -> str:
    p = pkg["project"]
    ev = pkg["ev"]
    m = ev["match"]
    r = ev["risk"]
    est = ev["estimate"]
    plat_ar = p.get("platform_ar") or p.get("platform") or "الويب"
    matched = ", ".join(m["matched_skills"][:4]) or "متوافق مع تخصصك"
    risk_line = f"\n• تنبيه: {r['risks'][0]}" if r.get("risks") else ""
    head = autopilot_note or f"🎯 فرصة قوية على {plat_ar} اجتازت الفحص بالـ 8 بوابات!"
    return (
        f"{head}\n\n"
        f"📌 {p['title']}\n"
        f"• التوافق: {m['label_ar']} ({matched})\n"
        f"• الحجم والمخاطر: {est['scope_ar']} • مخاطرة {r['label_ar']}{risk_line}\n"
        f"• التقدير العادل: {est['summary_ar']} (المقترح: {pkg['rec_cost']} {est['currency']} / {pkg['rec_days']} يوم)"
    )


async def generate_proposal_for_project_id(pid: str, user_id: int = 0) -> str:
    if user_id:
        try:
            from core.speculative_cache import get_speculative_bundle

            cached = await get_speculative_bundle(user_id, pid)
            if cached and cached.get("proposal_display"):
                return str(cached["proposal_display"])
        except Exception:
            pass
    proj = await _load_radar_item(pid)
    if not proj:
        return "⚠️ بيانات الفرصة دي انتهت صلاحيتها، ابعت «دورلي على شغل» لتحديث القائمة."
    profile = None
    header_extra = ""
    if user_id:
        from features.job_apply_engine import check_duplicate_application, evaluate_project_for_user

        dup = await check_duplicate_application(user_id, proj["url"])
        if dup:
            return f"🛑 أنت قدّمت بالفعل على «{proj['title']}» بتاريخ {str(dup.get('applied_at') or '')[:10]} — تم منع التكرار تلقائياً."
        full_body = str(proj.get("full_text") or proj.get("snippet") or "")
        ev = await evaluate_project_for_user(user_id, proj["url"], full_body, project_title=proj["title"])
        profile = ev["profile"]
        header_extra = (
            f"📊 التوافق: {ev['match']['label_ar']} | الحجم: {ev['estimate']['scope_ar']} | "
            f"المخاطر: {ev['risk']['label_ar']} | التقدير: {ev['estimate']['summary_ar']}\n\n"
        )
    proposal = await asyncio.to_thread(_generate_proposal_sync, proj, profile)
    return f"✍️ عرض جاهز للفرصة ({proj['title']}):\n{header_extra}{proposal}"


async def open_one_tap_apply_card(bot: Bot | None, user_id: int, chat_id: int, pid: str) -> str:
    """Create the interactive 1-Tap Confirm/Edit/Cancel card for ANY Radar/Watchdog opportunity (instant via Speculative Cache)."""
    from core.action_confirm import create_pending_confirmation, render_confirmation_preview
    from features.job_apply_engine import check_duplicate_application, run_pre_apply_gates

    # Zero-Latency Fast Path: serve pre-warmed proposal + DOM selectors + gates from 15-min Speculative Cache!
    try:
        from core.speculative_cache import get_speculative_bundle

        cached = await get_speculative_bundle(user_id, pid)
        if cached and isinstance(cached.get("payload"), dict):
            cached_url = str(cached.get("url") or cached["payload"].get("url") or "")
            dup = await check_duplicate_application(user_id, cached_url) if cached_url else None
            if dup:
                return f"🛑 أنت قدّمت بالفعل على «{cached.get('title') or cached_url}» بتاريخ {str(dup.get('applied_at') or '')[:10]} — تم منع التكرار."
            preview = str(cached.get("preview_html") or "") or render_confirmation_preview("web_interact", cached["payload"])
            if bot is not None:
                _, status = await create_pending_confirmation(
                    bot,
                    user_id,
                    chat_id,
                    action_type="web_interact",
                    payload=dict(cached["payload"]),
                    preview_text=preview,
                )
                return status
            return preview
    except Exception:
        pass

    proj = await _load_radar_item(pid)
    if not proj:
        return "⚠️ الفرصة دي مبقتش متاحة في القائمة، اطلب مني أفحص الفرص الجديدة تاني."

    pkg = await prepare_validated_radar_package(user_id, proj, min_score=45, for_auto_apply=False)
    if not pkg:
        dup = await check_duplicate_application(user_id, proj["url"])
        if dup:
            return f"🛑 أنت قدّمت بالفعل على «{proj['title']}» بتاريخ {str(dup.get('applied_at') or '')[:10]} — تم منع التكرار."
        return f"⚠️ الفرصة «{proj['title']}» لم تجتز بوابات الملاءمة والأمان بعد فحص التفاصيل الكاملة."

    allowed, block_msg, job_meta = await run_pre_apply_gates(
        user_id=user_id,
        url=proj["url"],
        fields_json=pkg["fields_json"],
        click_text=pkg["click_text"],
    )
    if not allowed:
        return block_msg

    payload = {
        "url": proj["url"],
        "fields_json": pkg["fields_json"],
        "click_text": pkg["click_text"],
        **job_meta,
    }
    preview = render_confirmation_preview("web_interact", payload)
    if bot is not None:
        _, status = await create_pending_confirmation(
            bot,
            user_id,
            chat_id,
            action_type="web_interact",
            payload=payload,
            preview_text=preview,
        )
        return status
    return preview


async def _try_autopilot_submit(bot: Bot, user_id: int, chat_id: int, pkg: dict[str, Any]) -> tuple[bool, str]:
    """Execute autonomous background job submission without user confirmation when Autopilot is enabled."""
    from core.action_confirm import _execute_web_interact_with_self_healing
    from features.job_apply_engine import run_pre_apply_gates
    from phone.android_bridge import get_paired_device, send_command_to_phone

    p = pkg["project"]
    ev = pkg["ev"]
    dev = await get_paired_device(user_id)
    if not dev:
        return False, "الموبايل مش مربوط حالياً — بعتلك الفرصة جاهزة على المراجعة بضغطة واحدة."

    allowed, block_msg, job_meta = await run_pre_apply_gates(
        user_id=user_id,
        url=p["url"],
        fields_json=pkg["fields_json"],
        click_text=pkg["click_text"],
    )
    if not allowed:
        return False, block_msg

    ok, result_html = await _execute_web_interact_with_self_healing(
        user_id=user_id,
        raw_url=p["url"],
        fields_json=pkg["fields_json"],
        click_text=pkg["click_text"],
        send_fn=send_command_to_phone,
        job_apply=bool(job_meta.get("job_apply", True)),
        job_assessment=job_meta.get("job_assessment"),
    )
    if ok:
        msg = (
            f"⚡ <b>تم التقديم التلقائي بنجاح بدون الرجوع إليك!</b>\n\n"
            f"📌 {p['title']}\n"
            f"• الموقع: {p.get('platform_ar') or p.get('platform')}\n"
            f"• التوافق: {ev['match']['label_ar']} | المخاطر: {ev['risk']['label_ar']}\n"
            f"• السعر والمدة: {pkg['rec_cost']} {ev['estimate']['currency']} • {pkg['rec_days']} يوم\n\n"
            f"{result_html}"
        )
        await bot.send_message(chat_id=chat_id, text=msg, parse_mode="HTML", disable_web_page_preview=True)
        return True, result_html

    return False, result_html


async def subscribe_radar(
    user_id: int,
    chat_id: int,
    keywords: str = "",
    platforms: str = "all",
    auto_apply: bool = False,
    min_match_score: int = 70,
    custom_urls: str = "",
) -> None:
    await init_freelance_radar_table()
    clean_kw = keywords.strip()
    if not clean_kw:
        from features.job_apply_engine import load_user_skills_profile

        prof = await load_user_skills_profile(user_id)
        if prof.get("known_skills"):
            clean_kw = ", ".join(sorted(prof["known_skills"])[:8])
    db = await get_db()
    await db.execute(
        """
        INSERT INTO freelance_radar_subs
            (user_id, chat_id, keywords, active, platforms, auto_apply, min_match_score, custom_urls)
        VALUES (?, ?, ?, 1, ?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            chat_id=excluded.chat_id,
            keywords=CASE WHEN excluded.keywords != '' THEN excluded.keywords ELSE freelance_radar_subs.keywords END,
            active=1,
            platforms=excluded.platforms,
            auto_apply=excluded.auto_apply,
            min_match_score=excluded.min_match_score,
            custom_urls=CASE WHEN excluded.custom_urls != '' THEN excluded.custom_urls ELSE freelance_radar_subs.custom_urls END
        """,
        (
            user_id,
            chat_id,
            clean_kw,
            (platforms or "all").strip(),
            1 if auto_apply else 0,
            int(min_match_score),
            (custom_urls or "").strip()[:1000],
        ),
    )
    await db.commit()
    try:
        asyncio.create_task(backup_db_snapshot())
    except RuntimeError:
        pass


async def set_radar_auto_apply(user_id: int, enabled: bool) -> bool:
    await init_freelance_radar_table()
    db = await get_db()
    cur = await db.execute(
        "UPDATE freelance_radar_subs SET auto_apply = ?, active = 1 WHERE user_id = ?",
        (1 if enabled else 0, user_id),
    )
    await db.commit()
    return cur.rowcount > 0


async def get_radar_status(user_id: int) -> dict[str, Any] | None:
    await init_freelance_radar_table()
    db = await get_db()
    row = await (
        await db.execute(
            "SELECT user_id, chat_id, keywords, active, platforms, auto_apply, min_match_score, custom_urls "
            "FROM freelance_radar_subs WHERE user_id = ?",
            (user_id,),
        )
    ).fetchone()
    return dict(row) if row else None


async def stop_radar(user_id: int) -> None:
    await init_freelance_radar_table()
    db = await get_db()
    await db.execute("UPDATE freelance_radar_subs SET active=0 WHERE user_id=?", (user_id,))
    await db.commit()


async def run_freelance_radar_scan(
    bot: Bot,
    *,
    target_user_id: int | None = None,
    send_empty_notice: bool = False,
) -> int:
    """Scan all configured platforms & custom URLs, run 8-gate evaluation on unseen projects, and alert/auto-apply."""
    await init_freelance_radar_table()
    db = await get_db()
    cols = "user_id, chat_id, keywords, last_seen_ids, platforms, auto_apply, min_match_score, custom_urls"
    if target_user_id is not None:
        cur = await db.execute(f"SELECT {cols} FROM freelance_radar_subs WHERE user_id = ?", (target_user_id,))
    else:
        cur = await db.execute(f"SELECT {cols} FROM freelance_radar_subs WHERE active = 1")
    subs = await cur.fetchall()
    if not subs:
        return 0

    total_notified = 0
    feed_cache: dict[tuple[str, str, str], list[dict[str, Any]]] = {}

    for s in subs:
        uid = int(s["user_id"])
        chat_id = int(s["chat_id"])
        plat_spec = str(s["platforms"] or "all").strip()
        custom_urls = str(s["custom_urls"] or "").strip()
        kw_raw = str(s["keywords"] or "").strip()
        cache_key = (plat_spec, kw_raw[:60], custom_urls)

        if cache_key not in feed_cache:
            feed_cache[cache_key] = await asyncio.to_thread(
                _fetch_all_platform_feeds_sync,
                plat_spec,
                8,
                kw_raw,
                custom_urls,
            )
        all_projects = feed_cache[cache_key]
        if not all_projects:
            continue

        raw_plats = {p.strip().lower() for p in re.split(r"[,،\s]+", plat_spec) if p.strip()}
        is_all = not raw_plats or "all" in raw_plats or "any" in raw_plats or "الكل" in raw_plats
        custom_hosts = {urlparse(u.strip()).netloc.removeprefix("www.").lower() for u in re.split(r"[,،\s\n]+", custom_urls) if u.strip().startswith("http")}

        auto_apply = bool(s["auto_apply"])
        min_score = int(s["min_match_score"] or 70)
        kws = [k.strip() for k in re.split(r"[,،\s]+", kw_raw) if len(k.strip()) >= 2]
        seen = {x for x in str(s["last_seen_ids"] or "").split(",") if x}
        new_seen = set(seen)
        sent_count = 0

        for p in all_projects:
            p_plat_low = str(p.get("platform") or "").lower()
            p_host = urlparse(str(p.get("url") or "")).netloc.removeprefix("www.").lower()
            if not is_all:
                in_custom = p_host in custom_hosts
                in_plats = any(req in p_plat_low or req in p_host or _PLATFORM_DOMAINS.get(req, req) in p_host for req in raw_plats)
                if not in_custom and not in_plats:
                    continue

            if p["id"] in seen or p.get("raw_id") in seen:
                continue
            new_seen.add(p["id"])

            pkg = await prepare_validated_radar_package(
                uid,
                p,
                keywords=kws,
                min_score=min_score,
                for_auto_apply=auto_apply,
            )
            if pkg is None and auto_apply:
                pkg = await prepare_validated_radar_package(
                    uid, p, keywords=kws, min_score=min_score, for_auto_apply=False
                )
                allow_auto_this = False
            else:
                allow_auto_this = auto_apply

            if pkg is None:
                continue

            if allow_auto_this:
                auto_ok, fallback_reason = await _try_autopilot_submit(bot, uid, chat_id, pkg)
                if auto_ok:
                    sent_count += 1
                    total_notified += 1
                    if sent_count >= 2:
                        break
                    continue
                extra_note = f"⚠️ مقدرتش أكمّل التقديم التلقائي ({fallback_reason[:90]}) — جهزتهالك للمراجعة بضغطة واحدة:"
            else:
                extra_note = ""

            kb = InlineKeyboardMarkup(
                inline_keyboard=[
                    [InlineKeyboardButton(text="🚀 راجع وقدّم بضغطة واحدة", callback_data=f"fr_apply:{p['id']}")],
                    [
                        InlineKeyboardButton(text="✍️ نص العرض", callback_data=f"fr_prop:{p['id']}"),
                        InlineKeyboardButton(text="🔗 فتح الفرصة", url=p["url"]),
                    ],
                ]
            )
            try:
                await bot.send_message(
                    chat_id=chat_id,
                    text=_format_radar_opportunity_text(pkg, autopilot_note=extra_note),
                    reply_markup=kb,
                )
                # Speculative Execution: pre-warm proposal + Critic check + DOM selectors in background (15-min cache)!
                try:
                    from core.speculative_cache import schedule_speculative_lead_prep

                    schedule_speculative_lead_prep(uid, pkg)
                except Exception:
                    pass
                sent_count += 1
                total_notified += 1
                if sent_count >= 2:
                    break
            except Exception:
                logging.debug("Radar alert failed for %s", chat_id)

        if new_seen != seen:
            trimmed = ",".join(list(new_seen)[-80:])
            await db.execute("UPDATE freelance_radar_subs SET last_seen_ids=? WHERE user_id=?", (trimmed, uid))

    await db.commit()
    if send_empty_notice and target_user_id is not None and total_notified == 0:
        await bot.send_message(
            chat_id=int(subs[0]["chat_id"]),
            text="🔎 فحصت أحدث الفرص على المواقع المطلوبة بالـ 8 بوابات، ومفيش فرص جديدة قوية تطابق مهاراتك دلوقتي (استبعدت الضعيف والمكرر وعالي المخاطرة).",
        )
    return total_notified


def register_freelance_radar_job(scheduler, bot: Bot) -> None:
    """Check subscribed platforms & custom URLs every 10 minutes with 8-gate filtering + optional Autopilot."""

    async def _radar_tick() -> None:
        await run_freelance_radar_scan(bot)

    scheduler.add_job(_radar_tick, trigger=IntervalTrigger(minutes=10), id="mostaql_radar_tick", replace_existing=True)


def _detect_platforms_from_text(norm: str, raw: str = "") -> str:
    aliases = (
        ("mostaql", ("مستقل", "mostaql")),
        ("khamsat", ("خمسات", "khamsat")),
        ("kafiil", ("كفيل", "kafiil")),
        ("nafezly", ("نفذلي", "nafezly")),
        ("wuzzuf", ("وظف", "wuzzuf")),
        ("upwork", ("ابوورك", "اب وورك", "ابورك", "upwork")),
        ("linkedin", ("لينكدان", "لينكد", "linkedin")),
        ("indeed", ("انديد", "indeed")),
        ("fiverr", ("فايفر", "fiverr")),
        ("freelancer", ("فريلانسر", "freelancer")),
        ("bayt", ("بيت", "bayt")),
        ("forasna", ("فرصنا", "forasna")),
        ("remoteok", ("remoteok", "ريموت")),
        ("glassdoor", ("جلاسدور", "glassdoor")),
    )
    found = []
    low = (raw or "").lower()
    for key, cues in aliases:
        if any(c in norm or c in low for c in cues):
            found.append(key)
    return ",".join(found) if found else "all"


async def try_local_freelance_radar(
    bot: Bot | None, user_id: int, chat_id: int, norm: str, clean_raw: str, today_str: str
) -> str | None:
    if any(k in norm for k in ("وقف رادار مستقل", "ايقاف رادار مستقل", "الغي رادار مستقل", "وقف رادار الفريلانس", "ايقاف رادار الفريلانس", "الغي رادار الفريلانس", "وقف رادار الوظايف", "وقف رادار الوظائف")):
        await stop_radar(user_id)
        await record_local_brain_hit(today_str)
        return "🛑 تم إيقاف رادار الفرص والوظائف بنجاح."

    if any(k in norm for k in ("وقف التقديم التلقائي", "الغي التقديم التلقائي", "ارجعلي قبل التقديم")):
        updated = await set_radar_auto_apply(user_id, False)
        await record_local_brain_hit(today_str)
        return (
            "🛑 تم إيقاف التقديم التلقائي — هبعتلك الفرص القوية تراجعها بضغطة واحدة الأول."
            if updated
            else "ℹ️ الرادار غير مفعل حالياً — تقدر تشغله عبر «شغل رادار الوظائف» أو بإضافة أي رابط موقع."
        )

    auto_flag = any(
        k in norm
        for k in ("من غير ما ترجعلي", "بدون ما ترجعلي", "متسألنيش", "تقديم تلقائي", "قدم تلقائي", "تلقائيا", "ميرجعليش")
    )

    m = re.search(r"رادار\s+(?:مستقل(?:\s+وخمسات)?|خمسات|الفريلانس|الوظايف|الوظائف|الفرص|عام)\s*[:،,-]?\s*(.*)", clean_raw.strip())
    if m or any(k in norm for k in ("شغل رادار الفريلانس", "فعل رادار الفريلانس", "شغل رادار مستقل", "فعل رادار مستقل", "فعل رادار خمسات", "شغل رادار الوظايف", "فعل رادار الوظائف")):
        kws = (m.group(1).strip() if m else "")
        urls = re.findall(r"https?://\S+", clean_raw)
        for u in urls:
            kws = kws.replace(u, "").strip()
        for strip_tok in ("من غير ما ترجعلي", "بدون ما ترجعلي", "تلقائي", "تلقائيا"):
            kws = kws.replace(strip_tok, "").strip(" ،,-")
        plats = _detect_platforms_from_text(norm, clean_raw)
        await subscribe_radar(
            user_id,
            chat_id,
            keywords=kws,
            platforms=plats,
            auto_apply=auto_flag,
            custom_urls=",".join(urls),
        )
        await record_local_brain_hit(today_str)
        scope_label = "كل مواقع الفريلانس والوظائف المناسبة" if plats == "all" else plats
        mode_msg = (
            "⚡ التقديم التلقائي مفعل: لو لقيت فرصة مناسبة (>=75٪) ومخاطرتها منخفضة هقدم عليها تلقائي بدون ما أرجعلك!"
            if auto_flag
            else "🚀 نظام الفحص بالـ 8 بوابات مفعل: هبعتلك الفرص القوية فقط جاهزة للمراجعة والتقديم بضغطة واحدة!"
        )
        return f"🎯 تم تفعيل رادار الفرص الذكي ({scope_label})!\n{mode_msg}"

    if any(k in norm for k in ("مشاريع مستقل", "هات مشاريع مستقل", "شغل مستقل", "فرص الفريلانس", "طلبات خمسات")) or (
        any(site in norm for site in ("مستقل", "خمسات", "فريلانس", "كفيل", "نفذلي", "وظف", "ابوورك", "لينكدان"))
        and any(w in norm for w in ("وظايف", "وظائف", "مشاريع", "فرص", "شغل"))
    ):
        await record_local_brain_hit(today_str)
        plats = _detect_platforms_from_text(norm, clean_raw)
        projects = await asyncio.to_thread(_fetch_all_platform_feeds_sync, plats, 5)
        if not projects:
            return "⚠️ تعذر جلب الفرص حالياً، جرب تاني بعد لحظة."
        if bot is not None:
            buttons = []
            lines = ["🎯 أحدث الفرص المتاحة:\n"]
            for i, p in enumerate(projects[:5], 1):
                lines.append(f"{i}. [{p['platform_ar']}] {p['title']}")
                buttons.append(
                    [
                        InlineKeyboardButton(text=f"🚀 راجع وقدّم #{i}", callback_data=f"fr_apply:{p['id']}"),
                        InlineKeyboardButton(text=f"✍️ عرض #{i}", callback_data=f"fr_prop:{p['id']}"),
                        InlineKeyboardButton(text=f"🔗 #{i}", url=p["url"]),
                    ]
                )
            await bot.send_message(
                chat_id=chat_id,
                text="\n".join(lines),
                reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
            )
            return "__QR_SENT__"
    return None


def build_freelance_radar_agent_tools(bot: Bot, user_id: int, chat_id: int, _mark) -> list:
    """Expose Smart 8-Gate Universal Job/Freelance Radar & Autopilot configuration to the AI Agent."""

    async def manage_freelance_radar(
        action: str = "enable",
        keywords: str = "",
        platforms: str = "all",
        auto_apply: bool = False,
        min_match_score: int = 70,
        custom_urls: str = "",
    ) -> str:
        """Control A3MELY's simple continuous 8-Gate Freelance & Job Radar across ANY site!
        ONLY use for simple open-ended radar toggles ('شغل الرادار', 'وقف الرادار', 'افحص الفرص دلوقتي', 'حالة الرادار')
        OR explicit background Autopilot ('تقديم تلقائي بدون ما تسألني').
        CRITICAL: DO NOT call this tool if the user gives ANY budget minimum, client rating filter,
        approval-card proposal drafting, deadline ('لحد بكره الساعة 9'), market summary ('ملخص السوق'),
        or silence-if-none condition ('لو ملقتش حاجة بلاش تبعتلي') — call `manage_autonomous_goal(action='create', ...)` instead!
        `action`: 'enable' (activate/update radar), 'scan' (scan & filter right now),
        'auto_apply_on', 'auto_apply_off', 'status', or 'disable'.
        `platforms`: 'all' (default — scans across platforms) or comma-separated names/domains (e.g. 'wuzzuf,linkedin,upwork').
        `custom_urls`: optional comma-separated custom job-board/careers URLs on ANY site to monitor too."""
        _mark(
            "manage_freelance_radar",
            action=action,
            auto_apply=auto_apply,
            platforms=platforms,
            custom_urls=custom_urls[:120],
        )
        act = (action or "enable").strip().lower()
        if act == "disable":
            await stop_radar(user_id)
            return "🛑 تم إيقاف رادار الفرص بنجاح."
        if act == "auto_apply_on":
            st = await get_radar_status(user_id)
            if not st:
                await subscribe_radar(
                    user_id,
                    chat_id,
                    keywords=keywords,
                    platforms=platforms or "all",
                    auto_apply=True,
                    min_match_score=max(75, int(min_match_score)),
                    custom_urls=custom_urls,
                )
            else:
                await set_radar_auto_apply(user_id, True)
            return "⚡ تم تفعيل التقديم التلقائي بدون الرجوع إليك لأي فرصة مناسبة (>=75%) ومضمونة بعد اجتياز الـ 8 بوابات!"
        if act == "auto_apply_off":
            await set_radar_auto_apply(user_id, False)
            return "👍 تم التحويل لوضع المراجعة بضغطة واحدة قبل التقديم."
        if act == "status":
            st = await get_radar_status(user_id)
            if not st or not st.get("active"):
                return "رادار الفرص غير مفعّل حالياً."
            mode_ar = "تقديم تلقائي بدون رجوع إليك (Autopilot)" if st.get("auto_apply") else "إشعار بالفرص القوية فقط + مراجعة بضغطة واحدة"
            return (
                f"🎯 حالة الرادار الذكي: مفعل\n"
                f"• المواقع/المنصات: {st.get('platforms')}\n"
                f"• روابط مخصصة: {st.get('custom_urls') or 'لا يوجد'}\n"
                f"• الكلمات/المهارات: {st.get('keywords') or 'حسب ملف مهاراتك'}\n"
                f"• الحد الأدنى للتوافق: {st.get('min_match_score')}%\n"
                f"• الوضع: {mode_ar}"
            )

        await subscribe_radar(
            user_id,
            chat_id,
            keywords=keywords,
            platforms=(platforms or "all").strip(),
            auto_apply=bool(auto_apply),
            min_match_score=max(60, min(95, int(min_match_score or (75 if auto_apply else 70)))),
            custom_urls=custom_urls,
        )
        if act == "scan" and bot is not None:
            found_n = await run_freelance_radar_scan(bot, target_user_id=user_id, send_empty_notice=True)
            return f"✅ تم تشغيل الرادار وفحص أحدث الفرص الآن (تمت معالجة {found_n} فرصة قوية مطابقة للـ 8 بوابات)."
        scope_desc = "جميع المنصات والمواقع المتاحة" if (platforms or "all").strip().lower() == "all" else platforms
        extra_u = f" + الروابط المخصصة ({custom_urls[:80]})" if custom_urls else ""
        mode_desc = (
            "التقديم التلقائي بدون رجوع إليك (للفرص >=75% ومنخفضة المخاطر فقط)"
            if auto_apply
            else "تنبيه بالفرص القوية فقط وجاهزة للمراجعة بضغطة واحدة"
        )
        return (
            f"🎯 تم تفعيل رادار الفرص الذكي على ({scope_desc}{extra_u}) بنظام الـ 8 بوابات!\n"
            f"• الوضع: {mode_desc}."
        )

    return [manage_freelance_radar]
