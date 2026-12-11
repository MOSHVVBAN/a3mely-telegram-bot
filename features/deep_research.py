"""Live Deep Research & Self-Healing Universal Web Browser Engine for A3MELY.

Combines:
1. Multi-backend resilient live web search (`DDGS` + DuckDuckGo HTML fallback) with query decomposition.
2. SSRF-safe multi-hop full webpage fetcher wired directly into `core/self_healing_dom.py`
   (JSON-LD/OpenGraph + self-healing `article` + `price` + `listings` extraction at $0 cached cost).
3. Automatic paired-phone `BackgroundWebReader` fallback when a site blocks server HTTP (403/Cloudflare/JS-SPA).
4. Parallel multi-source Deep Research (`run_deep_research`) that reads 3-5 live pages simultaneously,
   extracts verified facts/prices/dates/citations, updates `web_session_memory`, and indexes findings
   into `semantic_memory_graph`.
"""
from __future__ import annotations

import asyncio
import ipaddress
import logging
import re
import socket
from typing import Any
from urllib.parse import quote_plus, unquote, urljoin, urlparse
from zoneinfo import ZoneInfo

try:
    import requests
    from bs4 import BeautifulSoup
    from ddgs import DDGS
except ImportError:  # pragma: no cover
    requests = BeautifulSoup = DDGS = None  # type: ignore[assignment]

from core.self_healing_dom import (
    extract_article_self_healing_sync,
    extract_listings_self_healing_sync,
    extract_price_self_healing_sync,
    normalize_domain,
)
from core.web_session_memory import record_browsed_output

_BROWSER_HEADERS: dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ar-EG,ar;q=0.9,en-US;q=0.8,en;q=0.7",
    "Cache-Control": "no-cache",
}

_SKIP_RESEARCH_DOMAINS: tuple[str, ...] = (
    "facebook.com",
    "instagram.com",
    "tiktok.com",
    "snapchat.com",
    "pinterest.com",
    "x.com",
    "twitter.com",
    "youtube.com",
    "youtu.be",
)

_PRICE_QUERY_CUES: tuple[str, ...] = (
    "سعر", "اسعار", "أسعار", "جنيه", "دولار", "ريال", "ارخص", "أرخص", "سوق", "شراء", "مقارنة",
    "price", "prices", "cost", "buy", "market", "store", "egp", "usd",
)

_BLOCKED_PAGE_CUES: tuple[str, ...] = (
    "just a moment...",
    "enable javascript and cookies",
    "attention required! | cloudflare",
    "access denied",
    "cf-browser-verification",
    "verify you are human",
)


def is_safe_public_url(url: str) -> tuple[bool, str]:
    """Validate public http(s) URLs and block SSRF into private/loopback/internal IP ranges."""
    parsed = urlparse((url or "").strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False, "Only valid public http:// and https:// URLs are allowed."
    try:
        infos = socket.getaddrinfo(parsed.hostname, None)
        for info in infos:
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False, "Access to private or internal network addresses is blocked."
    except Exception:
        return False, "Could not resolve hostname."
    return True, ""


def _ddg_html_fallback_search_sync(query: str, max_results: int = 6) -> list[dict[str, str]]:
    """Resilient fallback using DuckDuckGo HTML endpoint if `ddgs` raises or returns empty."""
    if requests is None or BeautifulSoup is None:
        return []
    try:
        resp = requests.get(
            f"https://html.duckduckgo.com/html/?q={quote_plus(query)}",
            headers=_BROWSER_HEADERS,
            timeout=9,
        )
        if resp.status_code != 200 or not resp.text:
            return []
        soup = BeautifulSoup(resp.text[:200_000], "html.parser")
        out: list[dict[str, str]] = []
        for res in soup.select(".result")[: max_results * 2]:
            a_el = res.select_one("a.result__a")
            if not a_el:
                continue
            href = str(a_el.get("href") or "").strip()
            if "uddg=" in href:
                m_u = re.search(r"uddg=([^&]+)", href)
                if m_u:
                    href = unquote(m_u.group(1))
            if not href.startswith(("http://", "https://")):
                continue
            title = a_el.get_text(" ", strip=True)[:180]
            snip_el = res.select_one(".result__snippet")
            snippet = snip_el.get_text(" ", strip=True)[:300] if snip_el else ""
            if title:
                out.append({"title": title, "href": href, "body": snippet})
            if len(out) >= max_results:
                break
        return out
    except Exception:
        return []


def live_web_search_structured_sync(
    query: str,
    max_results: int = 6,
    region: str = "wt-wt",
    timelimit: str | None = None,
) -> list[dict[str, str]]:
    """Search the live internet and return deduplicated structured results: `[{title, href, body}]`."""
    q = (query or "").strip()[:220]
    if not q:
        return []
    cap = max(1, min(int(max_results or 6), 12))
    raw_results: list[dict[str, Any]] = []

    if DDGS is not None:
        try:
            kwargs: dict[str, Any] = {"max_results": cap}
            if region:
                kwargs["region"] = region
            if timelimit:
                kwargs["timelimit"] = timelimit
            raw_results = list(DDGS().text(q, **kwargs) or [])
        except Exception:
            try:
                raw_results = list(DDGS().text(q, max_results=cap) or [])
            except Exception:
                raw_results = []

    if not raw_results:
        raw_results = _ddg_html_fallback_search_sync(q, max_results=cap)

    deduped: list[dict[str, str]] = []
    seen: set[str] = set()
    for r in raw_results:
        if not isinstance(r, dict):
            continue
        href = str(r.get("href") or r.get("url") or "").strip()
        title = str(r.get("title") or "").strip()
        body = str(r.get("body") or r.get("snippet") or "").strip()
        if not href.startswith(("http://", "https://")) or href in seen:
            continue
        seen.add(href)
        deduped.append({"title": title[:180], "href": href, "body": body[:320]})
        if len(deduped) >= cap:
            break
    return deduped


def live_web_search_sync(
    query: str,
    max_results: int = 5,
    region: str = "wt-wt",
    timelimit: str | None = None,
) -> str:
    """Format live web search results cleanly for agent consumption (backward-compatible signature)."""
    results = live_web_search_structured_sync(
        query, max_results=max_results, region=region, timelimit=timelimit
    )
    if not results:
        return "No search results found."
    return "\n\n".join(
        f"- {r['title']}: {r['body'][:260]} ({r['href']})"
        for r in results
    )


def _fetch_html_safe_sync(url: str, timeout: int = 10, max_hops: int = 3) -> tuple[str, str, int, str]:
    """Fetch public webpage HTML with SSRF-checked redirects. Returns `(final_url, html, status_code, error)`."""
    if requests is None:
        return url, "", 0, "HTTP client unavailable."
    cur_url = (url or "").strip()
    for _ in range(max_hops + 1):
        safe, reason = is_safe_public_url(cur_url)
        if not safe:
            return cur_url, "", 0, f"Blocked URL: {reason}"
        try:
            resp = requests.get(cur_url, headers=_BROWSER_HEADERS, timeout=timeout, allow_redirects=False)
        except Exception as exc:
            return cur_url, "", 0, f"Request failed: {exc}"
        if resp.is_redirect or resp.is_permanent_redirect:
            loc = (resp.headers.get("Location") or "").strip()
            if not loc:
                break
            cur_url = urljoin(cur_url, loc)
            continue
        status = int(getattr(resp, "status_code", 200) or 200)
        if status >= 400:
            return getattr(resp, "url", cur_url) or cur_url, "", status, f"HTTP {status}"
        return getattr(resp, "url", cur_url) or cur_url, (resp.text or "")[:280_000], status, ""
    return cur_url, "", 0, "Too many redirects."


def smart_read_webpage_sync(
    url: str,
    max_chars: int = 4800,
    include_price: bool = True,
) -> dict[str, Any]:
    """Fetch and parse ANY public webpage using JSON-LD + Self-Healing DOM (`article` + `price` + `listings`)."""
    final_url, html, status, err = _fetch_html_safe_sync(url)
    if err or not html.strip():
        return {
            "ok": False,
            "blocked": status in (401, 403, 429, 503),
            "url": final_url,
            "domain": normalize_domain(final_url),
            "error": err or "Empty response",
            "formatted": err or "Failed to read webpage.",
        }

    low_html = html[:6000].lower()
    if any(cue in low_html for cue in _BLOCKED_PAGE_CUES) and len(html) < 20_000:
        return {
            "ok": False,
            "blocked": True,
            "url": final_url,
            "domain": normalize_domain(final_url),
            "error": "Site requires browser verification (Cloudflare/JS challenge).",
            "formatted": f"BLOCKED_NEEDS_BROWSER: {final_url}",
        }

    article = extract_article_self_healing_sync(html, final_url, max_chars=3400)
    price_val = article.get("price") or ""
    if include_price and not price_val:
        if any(c in low_html for c in ("price", "egp", "usd", "sar", "جنيه", "سعر", "cart", "add-to-cart")):
            try:
                price_val = extract_price_self_healing_sync(html, final_url)
            except Exception:
                price_val = ""

    # Extract high-value links cleanly
    prio_links: list[str] = []
    rest_links: list[str] = []
    seen_urls: set[str] = set()
    if BeautifulSoup is not None:
        try:
            soup = BeautifulSoup(html, "html.parser")
            for a_tag in soup.find_all("a", href=True):
                href = str(a_tag.get("href") or "").strip()
                if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
                    continue
                abs_url = urljoin(final_url, href)
                low_u = abs_url.lower()
                if not low_u.startswith(("http://", "https://")) or abs_url in seen_urls:
                    continue
                if any(bad in low_u for bad in ("/login", "/register", "/privacy", "/terms", "/cookies")):
                    continue
                lbl = " ".join(a_tag.get_text(" ", strip=True).split())[:90]
                if len(lbl) < 2:
                    continue
                seen_urls.add(abs_url)
                entry = f"{lbl} -> {abs_url}"
                if any(
                    seg in low_u
                    for seg in (
                        "/project", "/job", "/apply", "/bid", "/offer", "/service", "/gig",
                        "/vacancy", "/career", "/opportunity", "/product", "/item", "/listing", "/article",
                    )
                ) or len(lbl) >= 16:
                    if len(prio_links) < 25:
                        prio_links.append(entry)
                elif len(rest_links) < 10:
                    rest_links.append(entry)
        except Exception:
            pass

    all_links = prio_links + rest_links
    if not prio_links:
        try:
            healed_list = extract_listings_self_healing_sync(html, final_url, limit=10)
            if healed_list:
                healed_entries = [f"{it['title']} -> {it['url']}" for it in healed_list]
                all_links = healed_entries + [ln for ln in all_links if ln not in healed_entries]
        except Exception:
            pass

    title = article.get("title") or ""
    main_text = article.get("main_text") or ""
    pub_date = article.get("published_date") or ""
    author = article.get("author") or ""
    currency = article.get("currency") or ""

    header_bits = [f"URL: {final_url}"]
    if title:
        header_bits.append(f"Title: {title}")
    if pub_date:
        header_bits.append(f"Published: {pub_date}")
    if author:
        header_bits.append(f"Author: {author}")
    if price_val:
        header_bits.append(f"Detected Price: {price_val} {currency}".strip())

    formatted = "\n".join(header_bits) + f"\n\n{main_text[:3400]}"
    if all_links:
        formatted += "\n\nLINKS:\n" + "\n".join(all_links[:30])

    return {
        "ok": bool(main_text.strip() or all_links),
        "blocked": False,
        "url": final_url,
        "domain": normalize_domain(final_url),
        "title": title,
        "published_date": pub_date,
        "author": author,
        "price": f"{price_val} {currency}".strip() if price_val else "",
        "main_text": main_text,
        "links": all_links[:30],
        "extraction_source": article.get("extraction_source", ""),
        "formatted": formatted[:max_chars],
    }


async def smart_read_webpage(
    user_id: int,
    url: str,
    *,
    allow_phone_fallback: bool = True,
    max_chars: int = 5200,
) -> dict[str, Any]:
    """Async smart reader with automatic paired-phone browser fallback on 403/Cloudflare/JS walls."""
    res = await asyncio.to_thread(smart_read_webpage_sync, url, max_chars)
    if res.get("ok") and not res.get("blocked"):
        return res

    if allow_phone_fallback and user_id and res.get("blocked"):
        try:
            from phone.android_bridge import get_paired_device, send_command_to_phone

            dev = await get_paired_device(user_id)
            if dev:
                ph_res = await send_command_to_phone(
                    user_id,
                    "web_read",
                    {"url": url, "wait_sec": 5},
                    timeout=26,
                )
                if ph_res and ph_res.get("ok") and str(ph_res.get("output") or "").strip():
                    out_txt = str(ph_res.get("output") or "").strip()
                    return {
                        "ok": True,
                        "blocked": False,
                        "url": url,
                        "domain": normalize_domain(url),
                        "title": "",
                        "main_text": out_txt[:3400],
                        "price": "",
                        "published_date": "",
                        "extraction_source": "paired_phone_browser",
                        "formatted": f"URL: {url}\nSource: Live Phone Browser\n\n{out_txt[:4600]}"[:max_chars],
                    }
        except Exception:
            logging.debug("Paired-phone fallback skipped during smart_read_webpage", exc_info=True)

    return res


def _build_research_queries(topic: str, focus: str) -> list[str]:
    clean = (topic or "").strip()[:180]
    if not clean:
        return []
    f_low = (focus or "general").strip().lower()
    queries = [clean]
    is_price = f_low in ("market_prices", "price", "prices") or any(c in clean.lower() for c in _PRICE_QUERY_CUES)
    if is_price and "price" not in clean.lower() and "سعر" not in clean:
        queries.append(f"{clean} سعر السعر الحالي")
    elif f_low == "comparison" and "vs" not in clean.lower() and "مقارنة" not in clean:
        queries.append(f"{clean} comparison benchmark pros cons")
    elif f_low == "news" and "2026" not in clean and "أحدث" not in clean:
        queries.append(f"{clean} latest news updates")
    elif f_low == "technical" and "documentation" not in clean.lower():
        queries.append(f"{clean} official docs guide")
    return queries[:2]


async def run_deep_research(
    user_id: int,
    topic: str,
    *,
    focus: str = "general",
    max_sources: int = 4,
    tz: ZoneInfo | None = None,
) -> dict[str, Any]:
    """Execute live multi-source Deep Research: search -> parallel self-healing page reads -> cited dossier."""
    clean_topic = (topic or "").strip()
    if not clean_topic:
        return {"ok": False, "dossier": "حدد الموضوع أو السؤال اللي عايز أعملك عنه بحث عميق.", "sources": []}

    cap = max(2, min(int(max_sources or 4), 5))
    queries = _build_research_queries(clean_topic, focus)

    # 1) Gather search candidates across decomposed queries
    search_tasks = [
        asyncio.to_thread(live_web_search_structured_sync, q, 6)
        for q in queries
    ]
    search_batches = await asyncio.gather(*search_tasks, return_exceptions=True)

    candidates: list[dict[str, str]] = []
    seen_domains: set[str] = set()
    seen_urls: set[str] = set()
    for batch in search_batches:
        if not isinstance(batch, list):
            continue
        for item in batch:
            href = item.get("href", "")
            dom = normalize_domain(href)
            if not href or not dom or href in seen_urls:
                continue
            if any(dom == bad or dom.endswith("." + bad) for bad in _SKIP_RESEARCH_DOMAINS):
                continue
            seen_urls.add(href)
            # Prefer diverse domains first so the research dossier cross-checks multiple sources
            if dom not in seen_domains:
                seen_domains.add(dom)
                candidates.append(item)

    if not candidates:
        return {
            "ok": False,
            "dossier": f"لم أجد نتائج بحث حية حالياً لموضوع: {clean_topic}. جرّب صياغة أدق أو رابط مباشر.",
            "sources": [],
        }

    # 2) Fetch and parse top pages IN PARALLEL using Self-Healing DOM
    chosen = candidates[: cap + 1]

    async def _read_one(cand: dict[str, str]) -> dict[str, Any]:
        try:
            page = await asyncio.wait_for(
                asyncio.to_thread(smart_read_webpage_sync, cand["href"], 3200),
                timeout=12.0,
            )
            return {"search_meta": cand, "page": page}
        except Exception as exc:
            return {"search_meta": cand, "page": {"ok": False, "url": cand["href"], "error": str(exc)}}

    fetched = await asyncio.gather(*[_read_one(c) for c in chosen])

    # 3) Assemble Verified Multi-Source Research Dossier
    verified_sources: list[dict[str, Any]] = []
    lines: list[str] = [
        f"LIVE DEEP RESEARCH DOSSIER (Topic: {clean_topic} | Focus: {focus}):",
        "INSTRUCTIONS FOR AGENT: Synthesize a rich, clear, well-structured answer grounded STRICTLY in these live sources, "
        "compare facts/prices accurately, and cite the real source names & links cleanly at the end.",
        "",
    ]

    for entry in fetched:
        cand = entry["search_meta"]
        page = entry["page"]
        dom = page.get("domain") or normalize_domain(cand["href"])
        title = page.get("title") or cand.get("title") or dom
        excerpt = (page.get("main_text") or "").strip()[:1100]
        if not excerpt:
            excerpt = (cand.get("body") or "").strip()
        if not excerpt:
            continue
        idx = len(verified_sources) + 1
        src_obj = {
            "index": idx,
            "title": title,
            "domain": dom,
            "url": page.get("url") or cand["href"],
            "published_date": page.get("published_date") or "",
            "price": page.get("price") or "",
            "excerpt": excerpt,
            "full_read": bool(page.get("ok")),
        }
        verified_sources.append(src_obj)
        meta_bits = [f"Domain: {dom}"]
        if src_obj["published_date"]:
            meta_bits.append(f"Date: {src_obj['published_date']}")
        if src_obj["price"]:
            meta_bits.append(f"Price: {src_obj['price']}")
        meta_bits.append("Full-Page Self-Healing Read" if src_obj["full_read"] else "Search Snippet")
        lines.append(f"[{idx}] {title} ({' | '.join(meta_bits)})")
        lines.append(f"URL: {src_obj['url']}")
        lines.append(f"Content: {excerpt}")
        lines.append("")
        if len(verified_sources) >= cap:
            break

    dossier_text = "\n".join(lines).strip()[:6800]

    # Record links in web session memory & index dossier into Semantic Memory Graph
    try:
        links_blob = "LINKS:\n" + "\n".join(f"{s['title']} -> {s['url']}" for s in verified_sources)
        record_browsed_output(user_id, verified_sources[0]["url"] if verified_sources else "", links_blob)
    except Exception:
        pass
    try:
        from knowledge.semantic_memory_graph import ingest_semantic_memory_event

        brief_sources = " | ".join(f"{s['title']} ({s['domain']})" for s in verified_sources[:4])
        await ingest_semantic_memory_event(
            user_id=user_id,
            source_type="research",
            title=f"بحث عميق: {clean_topic[:80]}",
            raw_text=clean_topic,
            assistant_reply=brief_sources,
            ref=verified_sources[0]["url"] if verified_sources else "",
            concepts_override=["research_knowledge"],
            tz=tz,
        )
    except Exception:
        pass

    return {
        "ok": bool(verified_sources),
        "topic": clean_topic,
        "sources_count": len(verified_sources),
        "sources": verified_sources,
        "dossier": dossier_text,
    }
