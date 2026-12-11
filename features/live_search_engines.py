"""Resilient Multi-Engine Live Web & News Search + Universal Live-Fact Detector for A3MELY.

Eliminates stale LLM training-data hallucinations across ALL time-sensitive & current-world topics
(news, sports/players/transfers/matches, prices/currency/gold/crypto, tech releases, politics/leaders,
movies, events, company updates, etc.) by combining:
1. Universal `needs_live_web_grounding(text)` & `is_news_or_fresh_query(text)` detectors.
2. Conversational Arabic/English query cleaner (`clean_search_query`) so filler words never hurt recall.
3. Multi-engine live search cascade with real `<pubDate>` timestamps & clean decoded URLs:
   - Bing News RSS (fast, datacenter-friendly, zero Cloudflare, dated Arabic & English news)
   - DDGS News + DDGS Text (when installed)
   - Google News RSS (Arabic + English fallback)
   - DuckDuckGo HTML fallback
   - Live Wikipedia API (Arabic + English) for up-to-date entity/person/club/leader status
4. Hard Anti-Hallucination Grounding Wrapper (`format_grounded_search_results`) so the LLM NEVER
   guesses outdated facts from training memory when live search is empty or contradicts old weights.
"""
from __future__ import annotations

import html as _html
import json
import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from typing import Any

_STDLIB_HEADERS: dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/133.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ar-EG,ar;q=0.9,en-US;q=0.8,en;q=0.7",
    "Accept": "application/rss+xml, application/xml, text/xml, text/html;q=0.9, */*;q=0.8",
}

_NEWS_FRESH_CUES: tuple[str, ...] = (
    "اخبار", "خبر", "احدث", "اخر اخبار", "اخر التطورات", "الجديد", "ايه الجديد", "اي الجديد",
    "عاجل", "النهارده", "اليوم", "حاليا", "دلوقتي", "هذا الاسبوع", "هذا الشهر", "السنه دي",
    "ماتش", "مباراه", "مباريات", "نتيجه", "نتايج", "الدوري", "انتقل", "انتقال", "صفقه", "بيلعب فين",
    "اصابه", "نادي", "فريق", "بطوله", "كاس", "تشكيل", "ترتيب",
    "سعر", "اسعار", "الدولار", "الدهب", "الذهب", "بيتكوين", "بورصه", "عملات", "طقس", "حراره",
    "اصدار", "تحديث", "نزل", "اطلاق", "اعلان", "رييس", "وزير", "حرب", "انتخابات",
    "2025", "2026", "2027",
    "news", "latest", "recent", "breaking", "today", "currently", "right now", "update", "updates",
    "transfer", "plays for", "current club", "current team", "match", "score", "standings",
    "price", "exchange rate", "stock", "bitcoin", "weather", "release", "released", "ceo", "president",
)

_LIVE_FACT_QUESTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"(?:احدث|اخر)\s+(?:اخبار|تطورات|تحديث|اصدار|نتايج|اسعار)", re.IGNORECASE),
    re.compile(r"(?:اخبار|خبر)\s+\S+", re.IGNORECASE),
    re.compile(r"(?:بيلعب|يلعب|انتقل|راح|ساب|ترك)\s+(?:فين|اي|ايه|نادي|فريق|لفين|لامتي)?", re.IGNORECASE),
    re.compile(r"(?:مين|من)\s+(?:رييس|مدرب|وزير|بطل|متصدر|حاكم|مدير)", re.IGNORECASE),
    re.compile(r"(?:سعر|اسعار)\s+(?:الدولار|الدهب|الذهب|اليورو|البيتكوين|البنزين|\S+)", re.IGNORECASE),
    re.compile(r"(?:نتيجه|ميعاد|موعد)\s+(?:ماتش|مباراه|مباريات)", re.IGNORECASE),
    re.compile(r"(?:ايه|اي|ما)\s+(?:الجديد|اللي حصل|حصل|اخبار)\s+(?:عن|في|ف|ل)", re.IGNORECASE),
    re.compile(r"\b(?:latest|breaking|recent)\s+(?:\w+\s+){0,3}(?:news|updates|release|version|model|price|score|transfer|standings)\b", re.IGNORECASE),
    re.compile(r"\b(?:who\s+is\s+(?:the\s+)?current|where\s+does\s+.+\s+play|what\s+happened\s+to)\b", re.IGNORECASE),
)

# Queries purely about the user's OWN personal data/device MUST NOT trigger live web fact enforcement
_PERSONAL_OR_DEVICE_EXCLUSIONS: tuple[str, ...] = (
    "فكرني", "ذكرني", "منبه", "مهامي", "تاسكاتي", "مصاريفي", "صرفت", "دفعت", "امتحاناتي", "كويزاتي",
    "موبايلي", "ملفاتي", "افتح تطبيق", "افتح واتس", "ابعت رساله", "ابعت sms", "اقفل الشاشه",
    "كشاف", "صامت", "ذاكرتي", "شخصيه", "برسونالتي", "ملخص يومي", "ملاحظه", "ملاحظاتي",
    "pdf", "excel", "cv", "سيره ذاتيه", "رادار", "راقبلي", "مستقل", "خمسات", "فايفر", "ابوورك",
)

_FILLER_PREFIX_RE = re.compile(
    r"^(?:لو سمحت|ممكن|قولي|قلي|عرفني|هاتلي|جيبلي|وريني|ابحثلي عن|ابحث عن|دورلي على|دور على|شوفلي|"
    r"عايز اعرف|عاوز اعرف|محتاج اعرف|عايز|عاوز|محتاج|ايه هي|اي هي|ما هي|ايه|اي|ما)\s+",
    re.IGNORECASE,
)
_NEWS_WRAPPER_RE = re.compile(
    r"^(?:احدث|اخر|آخر|أحدث|كل|اهم|أهم)\s+(?:الاخبار|الأخبار|اخبار|أخبار|التطورات|المستجدات)\s+(?:عن|حول|في|لـ?)\s*",
    re.IGNORECASE,
)


def _norm_ar(text: str) -> str:
    s = (text or "").strip().lower()
    s = s.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ة", "ه").replace("ى", "ي").replace("ؤ", "و").replace("ئ", "ي")
    s = re.sub(r"[\u064b-\u065f\u0670]", "", s)
    return " ".join(s.split())


def is_news_or_fresh_query(query: str) -> bool:
    """Return True if the search query asks for recent news, current events, sports, prices, or live facts."""
    norm = _norm_ar(query)
    if not norm:
        return False
    return any(cue in norm for cue in _NEWS_FRESH_CUES)


def needs_live_web_grounding(user_message: str) -> bool:
    """Return True when the user asks a time-sensitive / current-world question that MUST be grounded via live search."""
    raw = (user_message or "").strip()
    if not raw or len(raw) < 5 or "http://" in raw or "https://" in raw:
        return False
    norm = _norm_ar(raw)
    if any(ex in norm for ex in _PERSONAL_OR_DEVICE_EXCLUSIONS):
        return False
    if any(pat.search(norm) for pat in _LIVE_FACT_QUESTION_PATTERNS):
        return True
    # Explicit news/latest cues combined with a subject (at least 3 words or clear cue)
    strong_cues = (
        "اخبار ", "الاخبار", "احدث ", "اخر اخبار", "عاجل", "بيلعب فين", "نادي ",
        "سعر الدولار", "سعر الذهب", "سعر الدهب", "سعر البيتكوين", "نتيجه ماتش", "ماتش ",
        "latest news", "breaking news", "current club", "plays for", "exchange rate",
    )
    return any(c in norm for c in strong_cues)


def clean_search_query(query: str) -> str:
    """Strip conversational Arabic/English filler wrappers so RSS/News/Wikipedia engines get crisp entity keywords."""
    q = (query or "").strip()
    for _ in range(3):
        prev = q
        q = _FILLER_PREFIX_RE.sub("", q).strip()
        q = _NEWS_WRAPPER_RE.sub("", q).strip()
        if q == prev:
            break
    q = re.sub(r"[؟?!]+$", "", q).strip()
    return q or (query or "").strip()


def _has_arabic(text: str) -> bool:
    return bool(re.search(r"[\u0600-\u06FF]", text or ""))


def _decode_bing_news_url(raw_link: str) -> str:
    """Unwrap `bing.com/news/apiclick.aspx?...&url=<real_url>` into the clean publisher URL."""
    link = (raw_link or "").strip()
    if "bing.com/news/apiclick" in link and "url=" in link:
        try:
            qs = urllib.parse.parse_qs(urllib.parse.urlparse(link).query)
            if qs.get("url"):
                decoded = urllib.parse.unquote(qs["url"][0]).strip()
                if decoded.startswith(("http://", "https://")):
                    return decoded
        except Exception:
            pass
    return link


def _strip_html(raw: str) -> str:
    txt = _html.unescape(raw or "")
    txt = re.sub(r"<[^>]+>", " ", txt)
    return " ".join(txt.split()).strip()


def _parse_rss_items(xml_bytes: bytes, max_results: int = 6, source_fallback: str = "") -> list[dict[str, str]]:
    """Parse RSS XML items cleanly using Python stdlib (`xml.etree.ElementTree`) — zero external dependencies."""
    if not xml_bytes:
        return []
    try:
        root = ET.fromstring(xml_bytes)
    except Exception:
        return []
    out: list[dict[str, str]] = []
    for it in root.findall(".//item"):
        title = _strip_html(it.findtext("title") or "")
        link = _decode_bing_news_url((it.findtext("link") or "").strip())
        desc = _strip_html(it.findtext("description") or "")
        pub_date = (it.findtext("pubDate") or "").strip()[:40]
        src_name = ""
        for child in it:
            tag_low = child.tag.lower()
            if tag_low.endswith("source") and (child.text or "").strip():
                src_name = (child.text or "").strip()[:60]
                break
        if not title or not link.startswith(("http://", "https://")):
            continue
        out.append({
            "title": title[:190],
            "href": link,
            "body": desc[:320] if desc else title[:240],
            "published": pub_date,
            "source": src_name or source_fallback,
        })
        if len(out) >= max_results:
            break
    return out


def bing_news_rss_search_sync(query: str, max_results: int = 6) -> list[dict[str, str]]:
    """Fetch real-time dated headlines via Bing News RSS (fast, reliable on datacenter IPs, Arabic & English)."""
    q = clean_search_query(query)
    if not q:
        return []
    mkt = "ar-EG" if _has_arabic(q) else "en-US"
    url = f"https://www.bing.com/news/search?q={urllib.parse.quote_plus(q)}&format=rss&mkt={mkt}"
    try:
        req = urllib.request.Request(url, headers=_STDLIB_HEADERS)
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = resp.read(300_000)
        return _parse_rss_items(data, max_results=max_results, source_fallback="Bing News")
    except Exception:
        return []


def google_news_rss_search_sync(query: str, max_results: int = 6) -> list[dict[str, str]]:
    """Fetch real-time dated headlines via Google News RSS (secondary news fallback)."""
    q = clean_search_query(query)
    if not q:
        return []
    if _has_arabic(q):
        url = f"https://news.google.com/rss/search?q={urllib.parse.quote_plus(q)}&hl=ar&gl=EG&ceid=EG:ar"
    else:
        url = f"https://news.google.com/rss/search?q={urllib.parse.quote_plus(q)}&hl=en-US&gl=US&ceid=US:en"
    try:
        req = urllib.request.Request(url, headers=_STDLIB_HEADERS)
        with urllib.request.urlopen(req, timeout=7) as resp:
            data = resp.read(300_000)
        return _parse_rss_items(data, max_results=max_results, source_fallback="Google News")
    except Exception:
        return []


def wikipedia_live_status_search_sync(query: str, max_results: int = 2) -> list[dict[str, str]]:
    """Query live Wikipedia API (ar/en) for up-to-date current facts on people, clubs, leaders, companies, or topics."""
    q = clean_search_query(query)
    if not q or len(q) < 2:
        return []
    lang = "ar" if _has_arabic(q) else "en"
    api_url = (
        f"https://{lang}.wikipedia.org/w/api.php?action=query&list=search"
        f"&srsearch={urllib.parse.quote_plus(q)}&srlimit={max(1, min(max_results, 3))}&format=json"
    )
    wiki_headers = {"User-Agent": "A3MELYAssistant/50.0 (live-grounding)"}
    try:
        req = urllib.request.Request(api_url, headers=wiki_headers)
        with urllib.request.urlopen(req, timeout=6) as resp:
            payload = json.loads(resp.read(120_000).decode("utf-8", errors="replace"))
        hits = (payload.get("query") or {}).get("search") or []
        if not hits:
            return []
        top_title = str(hits[0].get("title") or "").strip()
        if not top_title:
            return []
        # Fetch crisp live intro summary (REST summary API includes the freshest current paragraph!)
        sum_url = f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{urllib.parse.quote(top_title.replace(' ', '_'))}"
        extract = _strip_html(hits[0].get("snippet") or "")
        page_url = f"https://{lang}.wikipedia.org/wiki/{urllib.parse.quote(top_title.replace(' ', '_'))}"
        pub_ts = str(hits[0].get("timestamp") or "")[:10]
        try:
            with urllib.request.urlopen(urllib.request.Request(sum_url, headers=wiki_headers), timeout=6) as sresp:
                sdata = json.loads(sresp.read(80_000).decode("utf-8", errors="replace"))
            if sdata.get("extract"):
                extract = str(sdata["extract"]).strip()[:420]
            if (sdata.get("content_urls") or {}).get("desktop", {}).get("page"):
                page_url = sdata["content_urls"]["desktop"]["page"]
            if sdata.get("timestamp"):
                pub_ts = str(sdata["timestamp"])[:10]
        except Exception:
            pass
        return [{
            "title": f"{top_title} (Wikipedia Live)",
            "href": page_url,
            "body": extract,
            "published": f"Updated {pub_ts}" if pub_ts else "",
            "source": f"Wikipedia ({lang})",
        }]
    except Exception:
        return []


def search_live_web_multi_engine_sync(
    query: str,
    *,
    max_results: int = 6,
    region: str = "wt-wt",
    timelimit: str | None = None,
    ddgs_cls: Any = None,
    ddg_html_fn: Any = None,
) -> list[dict[str, str]]:
    """Execute resilient multi-engine live search combining News RSS + DDGS + HTML + Live Wikipedia."""
    raw_q = (query or "").strip()[:220]
    if not raw_q:
        return []
    cap = max(1, min(int(max_results or 6), 12))
    fresh = is_news_or_fresh_query(raw_q) or bool(timelimit)
    clean_q = clean_search_query(raw_q)
    collected: list[dict[str, Any]] = []

    # 1) For news / current events / prices / sports -> ALWAYS prioritize dated real-time News engines first!
    if fresh:
        collected.extend(bing_news_rss_search_sync(clean_q, max_results=cap))
        if ddgs_cls is not None and hasattr(ddgs_cls, "news"):
            try:
                news_hits = list(ddgs_cls().news(clean_q, max_results=min(cap, 6)) or [])
                for nh in news_hits:
                    if isinstance(nh, dict):
                        collected.append({
                            "title": nh.get("title") or "",
                            "href": nh.get("url") or nh.get("href") or "",
                            "body": nh.get("body") or nh.get("excerpt") or "",
                            "published": str(nh.get("date") or "")[:32],
                            "source": str(nh.get("source") or ""),
                        })
            except Exception:
                pass
        if len(collected) < 3:
            collected.extend(google_news_rss_search_sync(clean_q, max_results=cap))

    # 2) General web search via DDGS().text() (also runs when fresh search needs broader context)
    if ddgs_cls is not None and (not fresh or len(collected) < cap):
        try:
            kwargs: dict[str, Any] = {"max_results": cap}
            if region:
                kwargs["region"] = region
            if timelimit:
                kwargs["timelimit"] = timelimit
            collected.extend(list(ddgs_cls().text(raw_q, **kwargs) or []))
        except Exception:
            try:
                collected.extend(list(ddgs_cls().text(raw_q, max_results=cap) or []))
            except Exception:
                pass

    # 3) Fallback to Bing News RSS even for non-news queries if DDGS returned empty (e.g. datacenter rate limit)
    if not collected and not fresh:
        collected.extend(bing_news_rss_search_sync(clean_q, max_results=cap))

    # 4) DuckDuckGo HTML fallback when still sparse
    if len(collected) < 2 and callable(ddg_html_fn):
        try:
            collected.extend(ddg_html_fn(clean_q or raw_q, max_results=cap) or [])
        except Exception:
            pass

    # 5) Live Wikipedia status context when results are still short OR query asks about a real-world entity
    if len(collected) < cap:
        wiki_hits = wikipedia_live_status_search_sync(clean_q, max_results=1)
        if wiki_hits:
            collected.extend(wiki_hits)

    # Deduplicate & normalize
    deduped: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    seen_titles: set[str] = set()
    for r in collected:
        if not isinstance(r, dict):
            continue
        href = str(r.get("href") or r.get("url") or "").strip()
        title = _strip_html(str(r.get("title") or ""))
        body = _strip_html(str(r.get("body") or r.get("snippet") or ""))
        pub = str(r.get("published") or r.get("date") or "").strip()[:40]
        src = str(r.get("source") or "").strip()[:60]
        if not href.startswith(("http://", "https://")) or href in seen_urls:
            continue
        t_key = _norm_ar(title)[:70]
        if t_key and t_key in seen_titles:
            continue
        seen_urls.add(href)
        if t_key:
            seen_titles.add(t_key)
        deduped.append({
            "title": title[:190],
            "href": href,
            "body": body[:340],
            "published": pub,
            "source": src,
        })
        if len(deduped) >= cap:
            break
    return deduped


def format_grounded_search_results(
    query: str,
    hits: list[dict[str, str]],
    *,
    today_str: str = "",
) -> str:
    """Format live search hits with explicit fetch date & strict anti-stale-knowledge instructions."""
    day_lbl = today_str or datetime.utcnow().strftime("%Y-%m-%d")
    if not hits:
        return (
            f"LIVE_SEARCH_EMPTY (Date: {day_lbl}): No live web results were retrieved right now for '{query}'.\n"
            "STRICT ANTI-HALLUCINATION RULE: DO NOT fill in or guess current news, teams, transfers, prices, "
            "leaders, or recent events from your outdated training memory! Retry `web_search` with shorter/English "
            "keywords, OR honestly tell the user live search could not fetch fresh results right now."
        )
    lines = [
        f"LIVE WEB SEARCH RESULTS (Fetched {day_lbl} — STRICTLY TRUST THESE DATED LIVE FACTS OVER OLD TRAINING MEMORY):",
    ]
    for r in hits:
        meta = " | ".join(x for x in (r.get("published", ""), r.get("source", "")) if x)
        meta_tag = f" [{meta}]" if meta else ""
        lines.append(f"- {r.get('title', '')}{meta_tag}: {r.get('body', '')[:280]} ({r.get('href', '')})")
    return "\n\n".join(lines)
