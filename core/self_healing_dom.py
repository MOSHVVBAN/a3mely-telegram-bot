"""Self-Healing Web DOM Extractor (`site_dom_patterns` SQLite cache + 1-shot LLM CSS/XPath discovery).

Zero-maintenance web extraction:
1. Checks cached CSS/XPath selectors in SQLite (`site_dom_patterns`) first -> runs 100% locally at $0 cost.
2. When a site changes its HTML layout or `BackgroundWebReader` / HTTP scraping yields empty/sparse results,
   builds a compact token-lean DOM skeleton (`compact_html_skeleton`) and queries the LLM ONCE to discover
   updated CSS/XPath selectors (`item_selector`, `title_selector`, `link_selector`, `price_selector`, etc.).
3. Immediately validates candidate selectors against the live HTML before persisting to SQLite — saving
   verified patterns so every subsequent run costs $0, and auto-re-healing if the site redesigns again later.
"""
from __future__ import annotations

from html.parser import HTMLParser
import hashlib
import json
import logging
import os
import re
import sqlite3
import time
from typing import Any
from urllib.parse import urljoin, urlparse

try:
    from bs4 import BeautifulSoup
except ImportError:  # pragma: no cover
    BeautifulSoup = None  # type: ignore[assignment]

import core.db as _db_mod
from core.groq_client import groq_chat_sync

# Prevent hammering LLM repeatedly within 30m if a site is genuinely empty / CAPTCHA-walled
_LAST_REPAIR_ATTEMPT: dict[tuple[str, str], float] = {}
_REPAIR_COOLDOWN_SEC = 1800

_PRICE_NUM_RE = re.compile(
    r"(?:egp|ج\.?م|جنيه|sar|ريال|aed|د\.إ|\$|usd|eur|€)\s*([\d,]+(?:\.\d{1,2})?)|"
    r"([\d,]+(?:\.\d{1,2})?)\s*(?:egp|ج\.?م|جنيه|sar|ريال|aed|د\.إ|\$|usd|eur|€)",
    re.IGNORECASE,
)
_PLAIN_NUM_RE = re.compile(r"([\d,]+(?:\.\d{1,2})?)")

_CREATE_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS site_dom_patterns (
    domain TEXT NOT NULL,
    page_kind TEXT NOT NULL,
    item_selector TEXT NOT NULL DEFAULT '',
    title_selector TEXT NOT NULL DEFAULT '',
    link_selector TEXT NOT NULL DEFAULT '',
    price_selector TEXT NOT NULL DEFAULT '',
    snippet_selector TEXT NOT NULL DEFAULT '',
    xpath_hint TEXT NOT NULL DEFAULT '',
    fail_count INTEGER NOT NULL DEFAULT 0,
    success_count INTEGER NOT NULL DEFAULT 0,
    last_repaired_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (domain, page_kind)
)
"""


def normalize_domain(url_or_domain: str) -> str:
    raw = (url_or_domain or "").strip().lower()
    if not raw:
        return ""
    if raw.startswith(("http://", "https://")):
        host = urlparse(raw).netloc
    else:
        host = raw.split("/", 1)[0]
    return host.split(":", 1)[0].removeprefix("www.")[:120]


def _sync_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(str(_db_mod.DB_PATH), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 15000")
    conn.execute(_CREATE_TABLE_SQL)
    return conn


async def init_self_healing_dom_table() -> None:
    db = await _db_mod.get_db()
    await db.execute(_CREATE_TABLE_SQL)
    await db.commit()


def get_cached_dom_pattern_sync(domain_or_url: str, page_kind: str = "listings") -> dict[str, Any] | None:
    dom = normalize_domain(domain_or_url)
    if not dom:
        return None
    try:
        with _sync_conn() as conn:
            row = conn.execute(
                "SELECT * FROM site_dom_patterns WHERE domain = ? AND page_kind = ? LIMIT 1",
                (dom, (page_kind or "listings").strip().lower()),
            ).fetchone()
            return dict(row) if row else None
    except Exception:
        return None


async def get_cached_dom_pattern(domain_or_url: str, page_kind: str = "listings") -> dict[str, Any] | None:
    return get_cached_dom_pattern_sync(domain_or_url, page_kind)


def save_dom_pattern_sync(
    domain_or_url: str,
    page_kind: str,
    pattern: dict[str, Any],
    reset_fail: bool = True,
) -> bool:
    dom = normalize_domain(domain_or_url)
    if not dom or not isinstance(pattern, dict):
        return False
    kind = (page_kind or "listings").strip().lower()
    item_sel = str(pattern.get("item_selector") or "").strip()[:240]
    title_sel = str(pattern.get("title_selector") or "").strip()[:240]
    link_sel = str(pattern.get("link_selector") or "").strip()[:240]
    price_sel = str(pattern.get("price_selector") or "").strip()[:240]
    snip_sel = str(pattern.get("snippet_selector") or "").strip()[:240]
    xpath_hint = str(pattern.get("xpath_hint") or "").strip()[:300]
    if not any((item_sel, title_sel, link_sel, price_sel, xpath_hint)):
        return False
    try:
        with _sync_conn() as conn:
            conn.execute(
                """
                INSERT INTO site_dom_patterns (
                    domain, page_kind, item_selector, title_selector, link_selector,
                    price_selector, snippet_selector, xpath_hint,
                    fail_count, success_count, last_repaired_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
                ON CONFLICT(domain, page_kind) DO UPDATE SET
                    item_selector = excluded.item_selector,
                    title_selector = excluded.title_selector,
                    link_selector = excluded.link_selector,
                    price_selector = excluded.price_selector,
                    snippet_selector = excluded.snippet_selector,
                    xpath_hint = excluded.xpath_hint,
                    fail_count = CASE WHEN ? THEN 0 ELSE site_dom_patterns.fail_count END,
                    success_count = site_dom_patterns.success_count + 1,
                    last_repaired_at = CURRENT_TIMESTAMP,
                    updated_at = CURRENT_TIMESTAMP
                """,
                (
                    dom,
                    kind,
                    item_sel,
                    title_sel,
                    link_sel,
                    price_sel,
                    snip_sel,
                    xpath_hint,
                    1 if reset_fail else 0,
                ),
            )
            conn.commit()
        return True
    except Exception:
        logging.debug("Failed saving site_dom_patterns for %s", dom, exc_info=True)
        return False


def _bump_pattern_telemetry_sync(domain_or_url: str, page_kind: str, succeeded: bool) -> None:
    dom = normalize_domain(domain_or_url)
    if not dom:
        return
    kind = (page_kind or "listings").strip().lower()
    try:
        with _sync_conn() as conn:
            if succeeded:
                conn.execute(
                    "UPDATE site_dom_patterns SET success_count = success_count + 1, fail_count = 0, updated_at = CURRENT_TIMESTAMP "
                    "WHERE domain = ? AND page_kind = ?",
                    (dom, kind),
                )
            else:
                conn.execute(
                    "UPDATE site_dom_patterns SET fail_count = fail_count + 1, updated_at = CURRENT_TIMESTAMP "
                    "WHERE domain = ? AND page_kind = ?",
                    (dom, kind),
                )
            conn.commit()
    except Exception:
        pass


# ---------------------------------------------------------------------------
# Pure-Python DOM Parser Fallback (works even when `bs4` is minimal/missing)
# ---------------------------------------------------------------------------

class _DOMNode:
    __slots__ = ("tag", "attrs", "text_parts", "children", "parent")

    def __init__(self, tag: str, attrs: dict[str, str], parent: "_DOMNode | None" = None):
        self.tag = tag.lower()
        self.attrs = attrs
        self.text_parts: list[str] = []
        self.children: list[_DOMNode] = []
        self.parent = parent

    def get(self, key: str, default: Any = None) -> Any:
        val = self.attrs.get(key)
        if key == "class":
            return val.split() if isinstance(val, str) else (default if default is not None else [])
        return val if val is not None else default

    def get_text(self, separator: str = " ", strip: bool = True) -> str:
        chunks: list[str] = list(self.text_parts)
        for ch in self.children:
            sub = ch.get_text(separator=separator, strip=strip)
            if sub:
                chunks.append(sub)
        joined = separator.join(chunks)
        return re.sub(r"\s+", " ", joined).strip() if strip else joined

    def select(self, selector: str) -> list["_DOMNode"]:
        return _mini_css_select(self, selector)

    def select_one(self, selector: str) -> "_DOMNode | None":
        res = _mini_css_select(self, selector)
        return res[0] if res else None


class _MiniTreeBuilder(HTMLParser):
    _VOID = {"br", "hr", "img", "input", "meta", "link", "source", "area", "base", "col", "embed", "param", "track", "wbr"}
    _SKIP = {"script", "style", "noscript", "svg", "template"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _DOMNode("document", {})
        self.stack: list[_DOMNode] = [self.root]
        self._skip_depth = 0

    def handle_starttag(self, tag: str, attrs_list: list[tuple[str, str | None]]) -> None:
        t = tag.lower()
        if t in self._SKIP:
            self._skip_depth += 1
            return
        if self._skip_depth > 0:
            return
        attrs = {str(k).lower(): str(v or "") for k, v in attrs_list}
        node = _DOMNode(t, attrs, parent=self.stack[-1])
        self.stack[-1].children.append(node)
        if t not in self._VOID:
            self.stack.append(node)

    def handle_endtag(self, tag: str) -> None:
        t = tag.lower()
        if t in self._SKIP:
            if self._skip_depth > 0:
                self._skip_depth -= 1
            return
        if self._skip_depth > 0:
            return
        for idx in range(len(self.stack) - 1, 0, -1):
            if self.stack[idx].tag == t:
                del self.stack[idx:]
                break

    def handle_data(self, data: str) -> None:
        if self._skip_depth > 0:
            return
        txt = re.sub(r"\s+", " ", data).strip()
        if txt:
            self.stack[-1].text_parts.append(txt)


def _parse_dom(html_or_soup: Any) -> Any:
    if hasattr(html_or_soup, "select"):
        return html_or_soup
    html_str = str(html_or_soup or "")[:300_000]
    try:
        soup = BeautifulSoup(html_str, "html.parser")
        if hasattr(soup, "select"):
            return soup
    except Exception:
        pass
    builder = _MiniTreeBuilder()
    try:
        builder.feed(html_str)
    except Exception:
        pass
    return builder.root


def _xpath_to_css(xpath: str) -> str:
    """Translate common XPath queries (`//div[@class='job-card']//a`) cleanly into CSS selectors."""
    xp = (xpath or "").strip()
    if not xp or not xp.startswith("/"):
        return xp
    xp = re.sub(r"^/+", "", xp)
    parts = [p for p in re.split(r"/{1,2}", xp) if p]
    css_parts: list[str] = []
    for part in parts:
        # Match tag[predicates]
        m = re.match(r"^([a-zA-Z0-9_*]+)(.*)$", part)
        if not m:
            continue
        tag = "" if m.group(1) == "*" else m.group(1).lower()
        preds = m.group(2)
        suff = ""
        for pm in re.finditer(r"\[([^\]]+)\]", preds):
            expr = pm.group(1).strip()
            mc = re.match(r"contains\(@class,\s*['\"]([^'\"]+)['\"]\)", expr)
            if mc:
                suff += f".{mc.group(1).strip().replace(' ', '.')}"
                continue
            me = re.match(r"@class\s*=\s*['\"]([^'\"]+)['\"]", expr)
            if me:
                suff += "".join(f".{c}" for c in me.group(1).split() if c)
                continue
            mi = re.match(r"@id\s*=\s*['\"]([^'\"]+)['\"]", expr)
            if mi:
                suff += f"#{mi.group(1).strip()}"
                continue
            ma = re.match(r"@([a-zA-Z0-9_-]+)\s*=\s*['\"]([^'\"]+)['\"]", expr)
            if ma:
                suff += f"[{ma.group(1)}='{ma.group(2)}']"
                continue
            mhas = re.match(r"contains\(@([a-zA-Z0-9_-]+),\s*['\"]([^'\"]+)['\"]\)", expr)
            if mhas:
                suff += f"[{mhas.group(1)}*='{mhas.group(2)}']"
        css_parts.append((tag or "*") + suff)
    return " ".join(css_parts)


def _match_simple_selector(node: _DOMNode, token: str) -> bool:
    if not token or node.tag == "document":
        return False
    # Split optional [attr...] predicates first
    attrs_cond: list[tuple[str, str, str]] = []
    base = token
    for am in re.finditer(r"\[([a-zA-Z0-9_-]+)(\*=|\^=|\$=|=)?['\"]?([^'\"\]]*)['\"]?\]", token):
        attrs_cond.append((am.group(1).lower(), am.group(2) or "", am.group(3)))
    base = re.sub(r"\[[^\]]+\]", "", base)

    tag_req = ""
    id_req = ""
    cls_reqs: list[str] = []
    if base and base != "*":
        parts = re.split(r"([#.])", base)
        idx = 0
        if parts[0] and parts[0] not in ("#", "."):
            tag_req = parts[0].lower()
            idx = 1
        elif len(parts) > 0 and not parts[0]:
            idx = 1
        while idx + 1 < len(parts):
            sym, val = parts[idx], parts[idx + 1]
            if sym == "#":
                id_req = val
            elif sym == "." and val:
                cls_reqs.append(val.lower())
            idx += 2

    if tag_req and node.tag != tag_req:
        return False
    if id_req and node.attrs.get("id", "") != id_req:
        return False
    node_classes = {c.lower() for c in (node.attrs.get("class") or "").split()}
    for c in cls_reqs:
        if c not in node_classes:
            return False
    for a_name, op, a_val in attrs_cond:
        if a_name not in node.attrs:
            return False
        actual = str(node.attrs.get(a_name) or "")
        if op == "=" and actual != a_val:
            return False
        if op == "*=" and a_val not in actual:
            return False
        if op == "^=" and not actual.startswith(a_val):
            return False
        if op == "$=" and not actual.endswith(a_val):
            return False
    return True


def _walk_descendants(root: _DOMNode) -> list[_DOMNode]:
    out: list[_DOMNode] = []
    stack = list(reversed(root.children))
    while stack:
        cur = stack.pop()
        out.append(cur)
        if cur.children:
            stack.extend(reversed(cur.children))
    return out


def _mini_css_select(root: _DOMNode, selector: str) -> list[_DOMNode]:
    sel = (selector or "").strip()
    if not sel:
        return []
    if sel.startswith("/"):
        sel = _xpath_to_css(sel)
    results: list[_DOMNode] = []
    seen_ids: set[int] = set()
    for branch in [b.strip() for b in sel.split(",") if b.strip()]:
        tokens = [t.strip() for t in re.split(r"\s*>\s*|\s+", branch) if t.strip()]
        # Preserve direct child combinators by splitting carefully
        raw_parts = re.findall(r">|[^\s>]+", branch)
        if not raw_parts:
            continue
        current_nodes: list[_DOMNode] = [root]
        direct_child = False
        for part in raw_parts:
            if part == ">":
                direct_child = True
                continue
            next_nodes: list[_DOMNode] = []
            local_seen: set[int] = set()
            for cur in current_nodes:
                pool = cur.children if direct_child else _walk_descendants(cur)
                for cand in pool:
                    if id(cand) not in local_seen and _match_simple_selector(cand, part):
                        local_seen.add(id(cand))
                        next_nodes.append(cand)
            direct_child = False
            current_nodes = next_nodes
        for n in current_nodes:
            if id(n) not in seen_ids:
                seen_ids.add(id(n))
                results.append(n)
    return results


def _safe_select(node: Any, selector: str) -> list[Any]:
    sel = (selector or "").strip()
    if not sel or node is None:
        return []
    if sel.startswith("/"):
        sel = _xpath_to_css(sel)
    try:
        return list(node.select(sel))
    except Exception:
        return []


# ---------------------------------------------------------------------------
# Compact Token-Lean DOM Skeleton for 1-Shot LLM Selector Discovery
# ---------------------------------------------------------------------------

def compact_html_skeleton(html_text: str, max_chars: int = 5500) -> str:
    """Compress raw HTML into a tiny structural skeleton preserving tags, classes, ids, hrefs, and short text."""
    raw = re.sub(r"<!--[\s\S]*?-->", "", str(html_text or "")[:250_000])
    raw = re.sub(r"<(script|style|noscript|svg|template)\b[^>]*>[\s\S]*?</\1>", "", raw, flags=re.IGNORECASE)
    dom = _parse_dom(raw)

    lines: list[str] = []

    def _visit(node: Any, depth: int = 0) -> None:
        if sum(len(ln) + 1 for ln in lines) >= max_chars or depth > 11:
            return
        tag = getattr(node, "name", None) or getattr(node, "tag", "")
        if not tag or tag in ("[document]", "document", "html", "head"):
            for ch in getattr(node, "children", []):
                if getattr(ch, "name", None) or getattr(ch, "tag", None):
                    _visit(ch, depth)
            return

        if tag in ("script", "style", "noscript", "svg", "path", "meta", "link"):
            return

        attrs = getattr(node, "attrs", {}) or {}
        attr_bits: list[str] = []
        if attrs.get("id"):
            attr_bits.append(f'id="{str(attrs["id"])[:40]}"')
        cls_val = attrs.get("class")
        if cls_val:
            cls_str = " ".join(cls_val) if isinstance(cls_val, list) else str(cls_val)
            if cls_str.strip():
                attr_bits.append(f'class="{cls_str.strip()[:70]}"')
        if tag == "a" and attrs.get("href"):
            href_val = str(attrs["href"]).strip()
            if not href_val.startswith(("data:", "javascript:")):
                attr_bits.append(f'href="{href_val[:90]}"')
        for extra_k in ("role", "data-testid", "itemprop", "aria-label"):
            if attrs.get(extra_k):
                attr_bits.append(f'{extra_k}="{str(attrs[extra_k])[:45]}"')

        # Direct own text (without children spam)
        own_text = ""
        if hasattr(node, "text_parts"):
            own_text = " ".join(node.text_parts)[:60]
        elif hasattr(node, "find_all"):
            own_text = " ".join(str(t).strip() for t in node.find_all(string=True, recursive=False) if str(t).strip())[:60]

        children_tags = [
            ch for ch in getattr(node, "children", [])
            if getattr(ch, "name", None) or getattr(ch, "tag", None)
        ]

        # Skip pure empty structural wrappers that have neither attributes nor own text nor leaf importance
        attr_s = (" " + " ".join(attr_bits)) if attr_bits else ""
        if attr_bits or own_text or tag in ("a", "h1", "h2", "h3", "article", "li", "tr", "main", "section"):
            indent = "  " * min(depth, 6)
            txt_part = f": {own_text}" if own_text else ""
            lines.append(f"{indent}<{tag}{attr_s}>{txt_part}")

        for ch in children_tags[:45]:
            _visit(ch, depth + 1)

    _visit(dom, 0)
    out = "\n".join(lines)
    return out[:max_chars]


# ---------------------------------------------------------------------------
# 1-Shot LLM Selector Discovery & Self-Validation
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

