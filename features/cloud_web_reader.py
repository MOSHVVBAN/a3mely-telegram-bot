"""Lightweight Zero-Install Cloud-First web reader for Hugging Face Spaces.

Tier 1: Fast direct HTTP fetch with realistic browser headers (zero Chromium RAM).
Tier 2: Free Jina Reader (`https://r.jina.ai/<url>`) fallback for JS/SPA pages or
        datacenter-IP soft blocks (403/429/503).
"""
from __future__ import annotations

import re
from html import unescape
from typing import Tuple

_DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "ar,en-US;q=0.9,en;q=0.8",
    "Cache-Control": "no-cache",
}

_TAG_STRIP_RE = re.compile(r"<(script|style|noscript|svg|template)[^>]*>.*?</\1>", re.I | re.S)
_HTML_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\n{3,}")


def _html_to_text(html: str, max_chars: int = 8000) -> str:
    cleaned = _TAG_STRIP_RE.sub(" ", html or "")
    cleaned = re.sub(r"</?(p|div|br|li|h[1-6]|tr|section|article)[^>]*>", "\n", cleaned, flags=re.I)
    cleaned = _HTML_TAG_RE.sub(" ", cleaned)
    cleaned = unescape(cleaned)
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in cleaned.splitlines()]
    text = "\n".join(ln for ln in lines if ln)
    text = _WS_RE.sub("\n\n", text)
    return text[:max_chars].strip()


async def _fetch_direct_http(url: str, timeout_sec: float = 9.0) -> Tuple[int, str]:
    try:
        import httpx
    except Exception:
        return 0, ""
    try:
        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=timeout_sec,
            headers=_DEFAULT_HEADERS,
        ) as client:
            resp = await client.get(url)
            ctype = (resp.headers.get("content-type") or "").lower()
            if resp.status_code != 200:
                return resp.status_code, ""
            if "text/html" in ctype or "application/xhtml" in ctype:
                return 200, _html_to_text(resp.text)
            if "text/" in ctype or "json" in ctype:
                return 200, (resp.text or "")[:8000].strip()
            return 200, ""
    except Exception:
        return 0, ""


async def _fetch_jina_reader(url: str, timeout_sec: float = 12.0) -> str:
    try:
        import httpx
    except Exception:
        return ""
    jina_url = f"https://r.jina.ai/{url}"
    try:
        async with httpx.AsyncClient(
            follow_redirects=True,
            timeout=timeout_sec,
            headers={
                "User-Agent": _DEFAULT_HEADERS["User-Agent"],
                "Accept": "text/plain,text/markdown;q=0.9,*/*;q=0.8",
            },
        ) as client:
            resp = await client.get(jina_url)
            if resp.status_code != 200:
                return ""
            body = (resp.text or "").strip()
            if len(body) < 80:
                return ""
            return body[:8000]
    except Exception:
        return ""


async def fetch_public_cloud_page(url: str) -> Tuple[str, str]:
    """Fetch a public URL without requiring any user app (returns `(text, source_label)`)."""
    from core.web_hygiene import looks_like_captcha_output
    from features.playwright_navigator import is_js_spa_empty_shell
    from features.web_session_agent import _is_safe_public_url

    ok_u, _ = _is_safe_public_url(url)
    if not ok_u:
        return "", ""

    status, text = await _fetch_direct_http(url)
    if status == 200 and text and len(text) >= 180 and not is_js_spa_empty_shell(text) and not looks_like_captcha_output(text):
        return text, "☁️ عبر السحابة مباشرة"

    # Soft block (403/429/503), network error, or JS/SPA shell -> try free Jina Reader
    jina_text = await _fetch_jina_reader(url)
    if jina_text and not is_js_spa_empty_shell(jina_text) and not looks_like_captcha_output(jina_text):
        return jina_text, "☁️ عبر القارئ السحابي"

    # Tier 3: Lexmount Cloud Browser (full JS rendering with zero local Chromium RAM)
    try:
        from features.lexmount_client import is_lexmount_available, lexmount_read_page

        if is_lexmount_available():
            lm_text = await lexmount_read_page(url)
            if lm_text and not is_js_spa_empty_shell(lm_text) and not looks_like_captcha_output(lm_text):
                return lm_text, "☁️ عبر متصفح Lexmount السحابي"
    except Exception:
        pass

    return "", ""
