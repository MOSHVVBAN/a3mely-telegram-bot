from core.dom_healing.store import *  # noqa: F401,F403
from core.dom_healing.parser import *  # noqa: F401,F403

# ---------------------------------------------------------------------------

def _default_llm_discover_selectors_sync(
    domain: str,
    page_kind: str,
    skeleton: str,
) -> dict[str, str]:
    """Ask LLM ONCE for stable CSS/XPath selectors on a compact HTML skeleton."""
    if not skeleton.strip():
        return {}

    task_desc = (
        "extract repeating job/freelance/product/article listing cards (container + title + link + optional snippet/price)"
        if page_kind == "listings"
        else (
            "extract the main product price (and optional title) on this store page"
            if page_kind == "price"
            else (
                "extract the main article/research/documentation container (`item_selector` for the primary content block, `title_selector` for headline, optional `price_selector` if product/market page, and `snippet_selector` for key summary/paragraphs)"
                if page_kind == "article"
                else "extract main readable content blocks"
            )
        )
    )
    prompt = (
        f"Domain: {domain}\nPage type: {page_kind} ({task_desc})\n\n"
        f"Compact DOM skeleton:\n{skeleton[:5200]}\n\n"
        "Return ONLY valid JSON with standard CSS selectors (and optional xpath_hint) tailored to THIS HTML skeleton:\n"
        '{"item_selector": "...", "title_selector": "...", "link_selector": "...", '
        '"price_selector": "...", "snippet_selector": "...", "xpath_hint": "..."}'
    )
    sys_prompt = (
        "You are a precision Web DOM Selector Engineer. "
        "Output ONLY a single valid JSON object with working CSS selectors matching the exact tags/classes/ids present in the skeleton. "
        "Use empty string \"\" for unused fields. Never wrap in prose."
    )
    raw = groq_chat_sync(prompt, system_prompt=sys_prompt, temperature=0.1, max_tokens=500, record_trace=False) or ""
    if not raw and os.getenv("GEMINI_API_KEY", "").strip():
        try:
            from google import genai
            client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
            resp = client.models.generate_content(model="gemini-3.5-flash-lite", contents=f"{sys_prompt}\n\n{prompt}")
            raw = (getattr(resp, "text", "") or "").strip()
        except Exception:
            raw = ""

    m_json = re.search(r"\{[\s\S]*\}", raw)
    if not m_json:
        return {}
    try:
        parsed = json.loads(m_json.group(0))
        if not isinstance(parsed, dict):
            return {}
        return {
            "item_selector": str(parsed.get("item_selector") or "").strip(),
            "title_selector": str(parsed.get("title_selector") or "").strip(),
            "link_selector": str(parsed.get("link_selector") or "").strip(),
            "price_selector": str(parsed.get("price_selector") or "").strip(),
            "snippet_selector": str(parsed.get("snippet_selector") or "").strip(),
            "xpath_hint": str(parsed.get("xpath_hint") or "").strip(),
        }
    except Exception:
        return {}


# Alias overridable/mockable in tests & failover
_discover_selectors_with_llm = _default_llm_discover_selectors_sync


def extract_listings_with_pattern(
    html_or_soup: Any,
    base_url: str,
    pattern: dict[str, Any],
    platform_name: str = "",
    platform_ar: str = "",
    limit: int = 10,
) -> list[dict[str, Any]]:
    """Apply CSS/XPath pattern locally at $0 cost to extract structured listing cards."""
    dom = _parse_dom(html_or_soup)
    item_sel = str(pattern.get("item_selector") or "").strip()
    link_sel = str(pattern.get("link_selector") or "").strip() or "a[href]"
    title_sel = str(pattern.get("title_selector") or "").strip()
    snip_sel = str(pattern.get("snippet_selector") or "").strip()
    xpath_hint = str(pattern.get("xpath_hint") or "").strip()

    containers = _safe_select(dom, item_sel) if item_sel else []
    if not containers and xpath_hint:
        containers = _safe_select(dom, xpath_hint)
    if not containers and link_sel:
        containers = _safe_select(dom, link_sel)

    host_lbl = normalize_domain(base_url) or "Web"
    plat = platform_name or host_lbl
    plat_ar = platform_ar or host_lbl

    items: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    base_clean = (base_url or "").rstrip("/")

    for box in containers:
        # Locate link element
        tag_name = getattr(box, "name", None) or getattr(box, "tag", "")
        a_el = box if tag_name == "a" and (box.attrs or {}).get("href") else None
        if a_el is None:
            links_in = _safe_select(box, link_sel) or _safe_select(box, "a[href]")
            a_el = links_in[0] if links_in else None
        if a_el is None:
            continue

        href = str((a_el.attrs or {}).get("href") or "").strip()
        if not href or href.startswith(("#", "javascript:", "mailto:", "tel:")):
            continue
        full_url = urljoin(base_url, href)
        if not full_url.startswith(("http://", "https://")) or full_url.rstrip("/") == base_clean:
            continue
        if any(bad in full_url.lower() for bad in ("/login", "/signup", "/register", "/privacy", "/terms")):
            continue
        if full_url in seen_urls:
            continue

        title = ""
        if title_sel:
            t_els = _safe_select(box, title_sel)
            if t_els:
                title = t_els[0].get_text(" ", strip=True)
        if not title:
            title = a_el.get_text(" ", strip=True)
        if len(title) < 4 or len(title) > 180:
            continue

        snippet = ""
        if snip_sel:
            s_els = _safe_select(box, snip_sel)
            if s_els:
                snippet = s_els[0].get_text(" ", strip=True)[:350]
        if not snippet:
            snippet = box.get_text(" ", strip=True)[:350] or title

        seen_urls.add(full_url)
        hid = hashlib.sha256(full_url.encode("utf-8")).hexdigest()[:12]
        items.append(
            {
                "id": f"sh_{hid}",
                "raw_id": hid,
                "platform": plat,
                "platform_ar": plat_ar,
                "title": title,
                "url": full_url,
                "snippet": snippet,
            }
        )
        if len(items) >= limit:
            break
    return items


def extract_price_with_pattern(html_or_soup: Any, pattern: dict[str, Any]) -> str:
    """Apply cached `price_selector` locally at $0 to extract a clean price string."""
    dom = _parse_dom(html_or_soup)
    price_sel = str(pattern.get("price_selector") or "").strip() or str(pattern.get("xpath_hint") or "").strip()
    if not price_sel:
        return ""
    for el in _safe_select(dom, price_sel):
        txt = el.get_text(" ", strip=True)
        if not txt:
            continue
        m_cur = _PRICE_NUM_RE.search(txt)
        if m_cur:
            return (m_cur.group(1) or m_cur.group(2) or "").strip()
        m_num = _PLAIN_NUM_RE.search(txt)
        if m_num:
            return m_num.group(1).strip()
    return ""


def extract_listings_self_healing_sync(
    html_text: str,
    url: str,
    platform_name: str = "",
    platform_ar: str = "",
    limit: int = 10,
    force_repair: bool = False,
) -> list[dict[str, Any]]:
    """Extract listings using SQLite cached CSS/XPath selectors ($0); auto-heal ONCE via LLM if broken/changed."""
    dom_name = normalize_domain(url)
    if not dom_name or len((html_text or "").strip()) < 60:
        return []
    parsed_dom = _parse_dom(html_text)

    # 1) Try cached SQLite pattern at $0 cost
    cached = None if force_repair else get_cached_dom_pattern_sync(dom_name, "listings")
    cached_just_broke = False
    if cached:
        items = extract_listings_with_pattern(
            parsed_dom,
            url,
            cached,
            platform_name=platform_name,
            platform_ar=platform_ar,
            limit=limit,
        )
        if items:
            _bump_pattern_telemetry_sync(dom_name, "listings", succeeded=True)
            _LAST_REPAIR_ATTEMPT.pop((dom_name, "listings"), None)
            return items
        # Site layout changed! Mark miss and allow immediate re-healing if not already broken repeatedly
        _bump_pattern_telemetry_sync(dom_name, "listings", succeeded=False)
        cached_just_broke = int(cached.get("fail_count") or 0) == 0
        logging.info("SelfHealingDOM: cached listings selector missed on %s; repairing automatically.", dom_name)

    # 2) Respect short cooldown only when no working cache just broke (avoids spamming CAPTCHA/empty pages)
    now_ts = time.time()
    key = (dom_name, "listings")
    if not force_repair and not cached_just_broke and (now_ts - _LAST_REPAIR_ATTEMPT.get(key, 0.0)) < _REPAIR_COOLDOWN_SEC:
        return []
    _LAST_REPAIR_ATTEMPT[key] = now_ts

    # 3) 1-shot LLM discovery over compact HTML skeleton
    skeleton = compact_html_skeleton(html_text)
    new_pattern = _discover_selectors_with_llm(dom_name, "listings", skeleton)
    if not new_pattern:
        return []

    healed_items = extract_listings_with_pattern(
        parsed_dom,
        url,
        new_pattern,
        platform_name=platform_name,
        platform_ar=platform_ar,
        limit=limit,
    )
    if healed_items:
        save_dom_pattern_sync(dom_name, "listings", new_pattern, reset_fail=True)
        _LAST_REPAIR_ATTEMPT.pop(key, None)
        logging.info(
            "SelfHealingDOM: discovered & verified new listings selectors for %s (%d items).",
            dom_name,
            len(healed_items),
        )
    return healed_items


def extract_price_self_healing_sync(
    html_text: str,
    url: str,
    force_repair: bool = False,
) -> str:
    """Extract product price using SQLite cached `price_selector` ($0); auto-heal ONCE via LLM if missing/redesigned."""
    dom_name = normalize_domain(url)
    if not dom_name or len((html_text or "").strip()) < 60:
        return ""
    parsed_dom = _parse_dom(html_text)

    cached = None if force_repair else get_cached_dom_pattern_sync(dom_name, "price")
    cached_just_broke = False
    if cached:
        val = extract_price_with_pattern(parsed_dom, cached)
        if val:
            _bump_pattern_telemetry_sync(dom_name, "price", succeeded=True)
            _LAST_REPAIR_ATTEMPT.pop((dom_name, "price"), None)
            return val
        _bump_pattern_telemetry_sync(dom_name, "price", succeeded=False)
        cached_just_broke = int(cached.get("fail_count") or 0) == 0
        logging.info("SelfHealingDOM: cached price selector missed on %s; repairing automatically.", dom_name)

    now_ts = time.time()
    key = (dom_name, "price")
    if not force_repair and not cached_just_broke and (now_ts - _LAST_REPAIR_ATTEMPT.get(key, 0.0)) < _REPAIR_COOLDOWN_SEC:
        return ""
    _LAST_REPAIR_ATTEMPT[key] = now_ts

    skeleton = compact_html_skeleton(html_text)
    new_pattern = _discover_selectors_with_llm(dom_name, "price", skeleton)
    if not new_pattern:
        return ""

    val = extract_price_with_pattern(parsed_dom, new_pattern)
    if val:
        save_dom_pattern_sync(dom_name, "price", new_pattern, reset_fail=True)
        _LAST_REPAIR_ATTEMPT.pop(key, None)
        logging.info("SelfHealingDOM: discovered & saved price_selector `%s` for %s.", new_pattern.get("price_selector"), dom_name)
    return val


def is_web_reader_output_sparse_or_failed(output_text: str, find_text: str = "") -> bool:
    """Detect when phone `BackgroundWebReader` missed page structure / selectors or returned a sparse read."""
    txt = (output_text or "").strip()
    if not txt:
        return True
    low = txt.lower()
    if any(low.startswith(p) for p in ("failed:", "error:", "timeout", "blocked")):
        return True
    body = txt.split("TEXT:", 1)[1] if "TEXT:" in txt else txt
    has_links = "LINKS:" in txt or "PORTFOLIO_OR_PROJECT_LINKS:" in txt
    if len(body.strip()) < 65:
        return True
    if find_text.strip() and not has_links:
        return True
    return False


# ---------------------------------------------------------------------------
# Structured Metadata (JSON-LD / OpenGraph) & Self-Healing Article Extractor
# ---------------------------------------------------------------------------

_DEFAULT_ARTICLE_SELECTORS: tuple[str, ...] = (
    "article",
    "main",
    "[role='main']",
    ".article-body",
    ".article-content",
    ".post-content",
    ".entry-content",
    ".story-body",
    "#mw-content-text",
    ".markdown-body",
)


def extract_structured_metadata_sync(html_text: str) -> dict[str, str]:
    """Extract zero-cost JSON-LD & OpenGraph metadata (title, description, author, date, price, currency)."""
    meta: dict[str, str] = {
        "title": "",
        "description": "",
        "author": "",
        "published_date": "",
        "price": "",
        "currency": "",
        "article_body": "",
    }
    raw = str(html_text or "")[:250_000]
    if not raw.strip():
        return meta

    # 1) JSON-LD blocks (Product, Article, NewsArticle, BlogPosting, etc.)
    for m_ld in re.finditer(
        r"<script[^>]+type=[\"']application/ld\+json[\"'][^>]*>([\s\S]*?)</script>",
        raw,
        flags=re.IGNORECASE,
    ):
        blob = m_ld.group(1).strip()
        if not blob or len(blob) > 80_000:
            continue
        try:
            data = json.loads(blob)
        except Exception:
            continue
        nodes: list[dict[str, Any]] = []
        if isinstance(data, dict):
            if isinstance(data.get("@graph"), list):
                nodes.extend(x for x in data["@graph"] if isinstance(x, dict))
            nodes.append(data)
        elif isinstance(data, list):
            nodes.extend(x for x in data if isinstance(x, dict))
        for nd in nodes:
            if not meta["title"] and isinstance(nd.get("headline") or nd.get("name"), str):
                meta["title"] = str(nd.get("headline") or nd.get("name")).strip()[:200]
            if not meta["description"] and isinstance(nd.get("description"), str):
                meta["description"] = str(nd.get("description")).strip()[:400]
            if not meta["published_date"] and isinstance(nd.get("datePublished") or nd.get("dateModified"), str):
                meta["published_date"] = str(nd.get("datePublished") or nd.get("dateModified")).strip()[:40]
            if not meta["author"]:
                auth = nd.get("author")
                if isinstance(auth, dict) and isinstance(auth.get("name"), str):
                    meta["author"] = auth["name"].strip()[:100]
                elif isinstance(auth, list) and auth and isinstance(auth[0], dict):
                    meta["author"] = str(auth[0].get("name") or "").strip()[:100]
                elif isinstance(auth, str):
                    meta["author"] = auth.strip()[:100]
            if not meta["article_body"] and isinstance(nd.get("articleBody"), str):
                meta["article_body"] = re.sub(r"\s+", " ", nd["articleBody"]).strip()[:3600]
            offers = nd.get("offers")
            if isinstance(offers, list) and offers:
                offers = offers[0]
            if isinstance(offers, dict) and not meta["price"]:
                p_val = offers.get("price") or offers.get("lowPrice")
                if p_val is not None and str(p_val).strip():
                    meta["price"] = str(p_val).strip()[:40]
                    meta["currency"] = str(offers.get("priceCurrency") or "").strip()[:12]

    # 2) OpenGraph / standard <meta> fallbacks
    def _find_meta(prop_names: tuple[str, ...]) -> str:
        for pn in prop_names:
            m1 = re.search(
                rf"<meta[^>]+(?:property|name)=[\"']{re.escape(pn)}[\"'][^>]+content=[\"']([^\"']+)[\"']",
                raw,
                flags=re.IGNORECASE,
            )
            if m1:
                return m1.group(1).strip()
            m2 = re.search(
                rf"<meta[^>]+content=[\"']([^\"']+)[\"'][^>]+(?:property|name)=[\"']{re.escape(pn)}[\"']",
                raw,
                flags=re.IGNORECASE,
            )
            if m2:
                return m2.group(1).strip()
        return ""

    if not meta["title"]:
        meta["title"] = _find_meta(("og:title", "twitter:title"))[:200]
    if not meta["description"]:
        meta["description"] = _find_meta(("og:description", "description", "twitter:description"))[:400]
    if not meta["published_date"]:
        meta["published_date"] = _find_meta(("article:published_time", "publishdate", "date"))[:40]
    if not meta["price"]:
        meta["price"] = _find_meta(("product:price:amount", "og:price:amount"))[:40]
    if not meta["currency"]:
        meta["currency"] = _find_meta(("product:price:currency", "og:price:currency"))[:12]

    return meta


def extract_article_with_pattern(
    html_or_soup: Any,
    pattern: dict[str, Any],
    max_chars: int = 3800,
) -> dict[str, str]:
    """Apply cached `article` CSS/XPath selectors locally at $0 cost to extract clean main content."""
    dom = _parse_dom(html_or_soup)
    item_sel = str(pattern.get("item_selector") or "").strip()
    title_sel = str(pattern.get("title_selector") or "").strip()
    snip_sel = str(pattern.get("snippet_selector") or "").strip()
    price_sel = str(pattern.get("price_selector") or "").strip()
    xpath_hint = str(pattern.get("xpath_hint") or "").strip()

    title = ""
    if title_sel:
        t_els = _safe_select(dom, title_sel)
        if t_els:
            title = t_els[0].get_text(" ", strip=True)[:200]

    body_parts: list[str] = []
    for sel in (item_sel, xpath_hint, snip_sel):
        if not sel:
            continue
        els = _safe_select(dom, sel)
        if els:
            for el in els[:8]:
                txt = el.get_text("\n", strip=True)
                if len(txt) >= 25:
                    body_parts.append(txt)
            if body_parts:
                break

    price = extract_price_with_pattern(dom, {"price_selector": price_sel}) if price_sel else ""
    main_text = "\n\n".join(body_parts)
    main_text = re.sub(r"\n{3,}", "\n\n", main_text).strip()[:max_chars]
    return {"title": title, "main_text": main_text, "price": price}


def extract_article_self_healing_sync(
    html_text: str,
    url: str,
    max_chars: int = 3800,
    force_repair: bool = False,
) -> dict[str, str]:
    """Extract clean article/research/product main content using JSON-LD + SQLite cached selectors ($0);
    auto-heals ONCE via LLM if a custom site layout misses semantic landmarks & cached selectors."""
    dom_name = normalize_domain(url)
    meta = extract_structured_metadata_sync(html_text)
    if not dom_name or len((html_text or "").strip()) < 60:
        return {**meta, "main_text": meta.get("article_body") or meta.get("description") or ""}

    parsed_dom = _parse_dom(html_text)
    best_title = meta.get("title") or ""
    if not best_title:
        t_els = _safe_select(parsed_dom, "h1") or _safe_select(parsed_dom, "title")
        if t_els:
            best_title = t_els[0].get_text(" ", strip=True)[:200]

    # 1) Try cached SQLite `article` pattern at $0 cost
    cached = None if force_repair else get_cached_dom_pattern_sync(dom_name, "article")
    cached_just_broke = False
    if cached:
        ext = extract_article_with_pattern(parsed_dom, cached, max_chars=max_chars)
        if len(ext.get("main_text", "")) >= 120:
            _bump_pattern_telemetry_sync(dom_name, "article", succeeded=True)
            _LAST_REPAIR_ATTEMPT.pop((dom_name, "article"), None)
            return {
                **meta,
                "title": ext["title"] or best_title,
                "price": ext["price"] or meta.get("price", ""),
                "main_text": ext["main_text"],
                "extraction_source": "cached_dom",
            }
        _bump_pattern_telemetry_sync(dom_name, "article", succeeded=False)
        cached_just_broke = int(cached.get("fail_count") or 0) == 0
        logging.info("SelfHealingDOM: cached article selector missed on %s; repairing automatically.", dom_name)

    # 2) Try JSON-LD articleBody or standard semantic landmarks at $0 cost (unless a cached pattern just broke or force_repair)
    if not force_repair and not cached_just_broke:
        if len(meta.get("article_body", "")) >= 180:
            return {
                **meta,
                "title": best_title,
                "main_text": meta["article_body"][:max_chars],
                "extraction_source": "json_ld",
            }
        for sel in _DEFAULT_ARTICLE_SELECTORS:
            els = _safe_select(parsed_dom, sel)
            if els:
                txt = "\n\n".join(e.get_text("\n", strip=True) for e in els[:4] if len(e.get_text(" ", strip=True)) >= 40)
                txt = re.sub(r"\n{3,}", "\n\n", txt).strip()
                if len(txt) >= 160:
                    return {
                        **meta,
                        "title": best_title,
                        "main_text": txt[:max_chars],
                        "extraction_source": f"semantic:{sel}",
                    }

    # 3) 1-shot LLM selector discovery on custom/redesigned sites
    now_ts = time.time()
    key = (dom_name, "article")
    can_repair = force_repair or cached_just_broke or (now_ts - _LAST_REPAIR_ATTEMPT.get(key, 0.0)) >= _REPAIR_COOLDOWN_SEC
    if can_repair:
        _LAST_REPAIR_ATTEMPT[key] = now_ts
        skeleton = compact_html_skeleton(html_text)
        new_pattern = _discover_selectors_with_llm(dom_name, "article", skeleton)
        if new_pattern:
            healed = extract_article_with_pattern(parsed_dom, new_pattern, max_chars=max_chars)
            if len(healed.get("main_text", "")) >= 80:
                save_dom_pattern_sync(dom_name, "article", new_pattern, reset_fail=True)
                _LAST_REPAIR_ATTEMPT.pop(key, None)
                logging.info("SelfHealingDOM: discovered & cached article selectors for %s.", dom_name)
                return {
                    **meta,
                    "title": healed["title"] or best_title,
                    "price": healed["price"] or meta.get("price", ""),
                    "main_text": healed["main_text"],
                    "extraction_source": "self_healed_llm",
                }

    # 4) Fallback to clean full-document text
    fallback_txt = parsed_dom.get_text("\n", strip=True) if hasattr(parsed_dom, "get_text") else ""
    fallback_txt = re.sub(r"\n{3,}", "\n\n", fallback_txt).strip()[:max_chars]
    return {
        **meta,
        "title": best_title,
        "main_text": fallback_txt or meta.get("description", ""),
        "extraction_source": "fallback_text",
    }

__all__ = ['_default_llm_discover_selectors_sync', '_discover_selectors_with_llm', 'extract_listings_with_pattern', 'extract_price_with_pattern', 'extract_listings_self_healing_sync', 'extract_price_self_healing_sync', 'is_web_reader_output_sparse_or_failed', '_DEFAULT_ARTICLE_SELECTORS', 'extract_structured_metadata_sync', 'extract_article_with_pattern', 'extract_article_self_healing_sync']
