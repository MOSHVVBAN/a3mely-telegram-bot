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


def _sync_conn() -> Any:
    from core.db_pg_sync import get_sync_db
    conn = get_sync_db(_db_mod.DB_PATH, timeout=15)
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

__all__ = ['annotations', 'HTMLParser', 'hashlib', 'json', 'logging', 'os', 're', 'sqlite3', 'time', 'Any', 'urljoin', 'urlparse', '_db_mod', 'groq_chat_sync', '_LAST_REPAIR_ATTEMPT', '_REPAIR_COOLDOWN_SEC', '_PRICE_NUM_RE', '_PLAIN_NUM_RE', '_CREATE_TABLE_SQL', 'normalize_domain', '_sync_conn', 'init_self_healing_dom_table', 'get_cached_dom_pattern_sync', 'get_cached_dom_pattern', 'save_dom_pattern_sync', '_bump_pattern_telemetry_sync']
