"""Multi-platform & custom-URL project/job feed fetchers, category filters, and budget extractors."""
from __future__ import annotations

import hashlib
import logging
import re
from typing import Any
from urllib.parse import quote_plus, urljoin, urlparse

import requests
from bs4 import BeautifulSoup

from core.self_healing_dom import extract_listings_self_healing_sync
from features.radar.store import (
    _HEADERS,
    _KAFIIL_URL,
    _KHAMSAT_URL,
    _LISTING_HREF_CUES,
    _MOSTAQL_URL,
    _NAFEZLY_URL,
    _PLATFORM_DOMAINS,
    _PROJECT_CACHE,
    _REMOTEOK_API_URL,
    _cache_project_item,
    _friendly_platform_label,
)

_BUDGET_EXTRACT_RE = re.compile(
    r"(?:"
    r"\$\s*\d[\d,]*(?:\.\d+)?(?:\s*[-–—toإلى]+\s*\$?\s*\d[\d,]*(?:\.\d+)?)?"
    r"|\d[\d,]*(?:\.\d+)?(?:\s*[-–—toإلى]+\s*\d[\d,]*(?:\.\d+)?)?\s*(?:دولار|ريال|جنيه|usd|sar|egp|eur|\$)"
    r"|(?:ميزانية|الميزانية|السعر|الراتب|budget|salary|price)\s*[:：]?\s*\$?\s*\d[\d,]*(?:\.\d+)?(?:\s*[-–—]\s*\$?\s*\d[\d,]*(?:\.\d+)?)?"
    r")",
    re.IGNORECASE,
)

_CATEGORY_URL_HINTS: dict[str, dict[str, str]] = {
    "mostaql": {
        "برمجة": "https://mostaql.com/projects?category=development",
        "تطوير": "https://mostaql.com/projects?category=development",
        "موقع": "https://mostaql.com/projects?category=development",
        "تطبيق": "https://mostaql.com/projects?category=development",
        "تصميم": "https://mostaql.com/projects?category=design",
        "تسويق": "https://mostaql.com/projects?category=marketing",
        "كتابة": "https://mostaql.com/projects?category=writing",
        "ترجمة": "https://mostaql.com/projects?category=writing",
        "ذكاء": "https://mostaql.com/projects?category=ai-machine-learning",
    },
    "khamsat": {
        "برمجة": "https://khamsat.com/community/requests?category=programming",
        "تطوير": "https://khamsat.com/community/requests?category=programming",
        "تصميم": "https://khamsat.com/community/requests?category=design",
        "تسويق": "https://khamsat.com/community/requests?category=marketing",
        "كتابة": "https://khamsat.com/community/requests?category=writing",
    },
}

_GENERIC_CAT_WORDS = {"برمجة", "تطوير", "تصميم", "تسويق", "كتابة", "ترجمة"}


def _extract_budget_label(text: str) -> str:
    m = _BUDGET_EXTRACT_RE.search(text or "")
    return re.sub(r"\s+", " ", m.group(0)).strip() if m else ""


def _resolve_category_or_search_url(platform_key: str, base_url: str, keywords: str) -> str:
    kw_low = (keywords or "").lower().strip()
    if not kw_low:
        return base_url
    cat_map = _CATEGORY_URL_HINTS.get(platform_key, {})
    for cue, target_u in cat_map.items():
        if cue in kw_low:
            return target_u
    sep = "&" if "?" in base_url else "?"
    return f"{base_url}{sep}keyword={quote_plus(keywords.strip())}"


def _extract_query_keywords_from_text(clean_raw: str) -> str:
    noise = (
        r"\b(?:ادخل|شوف|هات|جيب|اعرض|ابحث|دور|علي|على|احدث|أحدث|مشاريع|فرص|وظايف|وظائف|طلبات|شغل|"
        r"مستقل|خمسات|كفيل|نفذلي|وظف|ابوورك|لينكدان|فايفر|فريلانسر|في|من|دلوقتي|الآن|لو سمحت)\b"
    )
    cleaned = re.sub(noise, " ", clean_raw or "", flags=re.IGNORECASE)
    cleaned = re.sub(r"[^\w\s\u0600-\u06FF+#.-]", " ", cleaned)
    tokens = [t.strip() for t in cleaned.split() if len(t.strip()) >= 2]
    return " ".join(tokens[:4])


def _matches_keywords(project: dict[str, Any], keywords: list[str]) -> bool:
    if not keywords:
        return True
    hay = f"{project.get('title', '')} {project.get('snippet', '')} {project.get('full_text', '')}".lower()
    return any(kw.lower() in hay for kw in keywords)


def _fetch_mostaql_projects_sync(limit: int = 10, keywords: str = "") -> list[dict[str, Any]]:
    """Fetch latest public projects from Mostaql."""
    try:
        from core.web_hygiene import enforce_domain_pacing_sync, is_domain_in_cooldown, mark_domain_challenge_cooldown

        target_url = _resolve_category_or_search_url("mostaql", _MOSTAQL_URL, keywords)
        if is_domain_in_cooldown(target_url):
            return []
        enforce_domain_pacing_sync(target_url, min_gap_sec=0.8, jitter_sec=0.4)
        r = requests.get(target_url, headers=_HEADERS, timeout=10)
        if r.status_code in (403, 429):
            mark_domain_challenge_cooldown(target_url, cooldown_sec=480.0)
            return []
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
            row = (
                a.find_parent("tr")
                or a.find_parent("article")
                or a.find_parent("div", class_=re.compile(r"project|card|item|row", re.I))
                or a.find_parent("div")
            )
            snippet = row.get_text(" ", strip=True)[:380] if row else title
            budget = _extract_budget_label(snippet)
            item = {
                "id": f"m_{raw_pid}",
                "raw_id": raw_pid,
                "platform": "Mostaql",
                "platform_ar": "مستقل",
                "title": title,
                "url": url,
                "budget": budget,
                "snippet": snippet,
            }
            _cache_project_item(item)
            _PROJECT_CACHE[raw_pid] = item
            projects.append(item)
            if len(projects) >= limit:
                break
        if not projects and r.text:
            for item in extract_listings_self_healing_sync(
                r.text, target_url, platform_name="Mostaql", platform_ar="مستقل", limit=limit
            ):
                item.setdefault("budget", _extract_budget_label(item.get("snippet", "")))
                _cache_project_item(item)
                projects.append(item)
        return projects
    except Exception:
        logging.debug("Mostaql public feed fetch failed")
        return []


def _fetch_khamsat_requests_sync(limit: int = 10, keywords: str = "") -> list[dict[str, Any]]:
    """Fetch latest public project/service requests from Khamsat Community Requests."""
    try:
        from core.web_hygiene import enforce_domain_pacing_sync, is_domain_in_cooldown, mark_domain_challenge_cooldown

        target_url = _resolve_category_or_search_url("khamsat", _KHAMSAT_URL, keywords)
        if is_domain_in_cooldown(target_url):
            return []
        enforce_domain_pacing_sync(target_url, min_gap_sec=0.8, jitter_sec=0.4)
        r = requests.get(target_url, headers=_HEADERS, timeout=10)
        if r.status_code in (403, 429):
            mark_domain_challenge_cooldown(target_url, cooldown_sec=480.0)
            return []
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
            row = (
                a.find_parent("tr")
                or a.find_parent("article")
                or a.find_parent("div", class_=re.compile(r"project|card|item|row|request", re.I))
                or a.find_parent("div")
            )
            snippet = row.get_text(" ", strip=True)[:380] if row else title
            budget = _extract_budget_label(snippet)
            item = {
                "id": f"k_{raw_rid}",
                "raw_id": raw_rid,
                "platform": "Khamsat",
                "platform_ar": "خمسات",
                "title": title,
                "url": url,
                "budget": budget,
                "snippet": snippet,
            }
            _cache_project_item(item)
            items.append(item)
            if len(items) >= limit:
                break
        if not items and r.text:
            for item in extract_listings_self_healing_sync(
                r.text, target_url, platform_name="Khamsat", platform_ar="خمسات", limit=limit
            ):
                item.setdefault("budget", _extract_budget_label(item.get("snippet", "")))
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
            snippet = parent.get_text(" ", strip=True)[:380] if parent else title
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
        budget = _extract_budget_label(snippet)
        item = {
            "id": pid,
            "raw_id": hid,
            "platform": platform_name,
            "platform_ar": platform_ar,
            "title": title,
            "url": full_url,
            "budget": budget,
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
        from core.web_hygiene import enforce_domain_pacing_sync, is_domain_in_cooldown, mark_domain_challenge_cooldown

        if is_domain_in_cooldown(clean_u):
            return []
        enforce_domain_pacing_sync(clean_u, min_gap_sec=0.8, jitter_sec=0.4)
        r = requests.get(clean_u, headers=_HEADERS, timeout=10, allow_redirects=True)
        if r.status_code in (403, 429):
            mark_domain_challenge_cooldown(clean_u, cooldown_sec=480.0)
            return []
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
                item.setdefault("budget", _extract_budget_label(item.get("snippet", "")))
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
            sal_min = entry.get("salary_min")
            sal_max = entry.get("salary_max")
            budget = f"${sal_min}-${sal_max}" if sal_min and sal_max else (f"${sal_min}" if sal_min else _extract_budget_label(desc[:400]))
            item = {
                "id": f"rok_{rid}",
                "raw_id": rid,
                "platform": "RemoteOK",
                "platform_ar": "ريموت أوك",
                "title": f"{title} — {entry.get('company', '')}".strip(" —"),
                "url": url,
                "budget": budget,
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
            "budget": _extract_budget_label(line),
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
        _extend_unique(_fetch_mostaql_projects_sync(limit=limit_per_site, keywords=keywords))
    if is_all or "khamsat" in plats_set or "خمسات" in plats_set:
        _extend_unique(_fetch_khamsat_requests_sync(limit=limit_per_site, keywords=keywords))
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

    kw_tokens = [
        k.strip().lower()
        for k in re.split(r"[,،\s]+", keywords or "")
        if len(k.strip()) >= 2 and k.strip().lower() not in _GENERIC_CAT_WORDS
    ]
    if kw_tokens and combined:
        matched = [it for it in combined if _matches_keywords(it, kw_tokens)]
        if matched:
            return matched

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
