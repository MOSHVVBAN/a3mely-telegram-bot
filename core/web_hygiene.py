"""Session & Environment Hygiene: Edge-first execution, human-like pacing/jitter, domain cooldowns & TTL cache.

Reduces CAPTCHA / WAF triggers at the source by:
1. Prioritizing user-owned residential IP devices (paired Phone/PC with persistent cookies) over cloud IPs.
2. Enforcing per-domain human-like pacing + randomized jitter on background Radar & Watchdog polls.
3. Caching public page snapshots briefly in RAM to prevent repetitive rate-limiting hits.
"""
from __future__ import annotations

import asyncio
import random
import threading
import time
from typing import Any
from urllib.parse import urlparse

_LOCK = threading.Lock()

# domain -> monotonic timestamp of last outbound request
_DOMAIN_LAST_HIT: dict[str, float] = {}
# domain -> monotonic timestamp until which background cloud hits should cool down (after 429/403/CAPTCHA)
_DOMAIN_COOLDOWN_UNTIL: dict[str, float] = {}
# cache_key -> (expires_monotonic, payload)
_RESPONSE_CACHE: dict[str, tuple[float, Any]] = {}
_MAX_CACHE_ITEMS = 160


def extract_host(url: str) -> str:
    try:
        return (urlparse(url or "").hostname or "").lower().removeprefix("www.")
    except Exception:
        return ""


def compute_jittered_delay(base_seconds: float, jitter_ratio: float = 0.25) -> float:
    """Return a human-like randomized delay around `base_seconds` (e.g. ±25%)."""
    base = max(0.0, float(base_seconds))
    ratio = max(0.0, min(float(jitter_ratio), 0.5))
    if base <= 0.0 or ratio <= 0.0:
        return base
    low = base * (1.0 - ratio)
    high = base * (1.0 + ratio)
    return round(random.uniform(low, high), 3)


def mark_domain_challenge_cooldown(url: str, cooldown_sec: float = 600.0) -> None:
    """Back off cloud requests to a domain that just returned 429/403/CAPTCHA."""
    host = extract_host(url)
    if not host:
        return
    with _LOCK:
        _DOMAIN_COOLDOWN_UNTIL[host] = max(
            _DOMAIN_COOLDOWN_UNTIL.get(host, 0.0),
            time.monotonic() + max(30.0, float(cooldown_sec)),
        )


def is_domain_in_cooldown(url: str) -> bool:
    host = extract_host(url)
    if not host:
        return False
    with _LOCK:
        until = _DOMAIN_COOLDOWN_UNTIL.get(host, 0.0)
        if until <= time.monotonic():
            _DOMAIN_COOLDOWN_UNTIL.pop(host, None)
            return False
        return True


def enforce_domain_pacing_sync(url: str, min_gap_sec: float = 1.8, jitter_sec: float = 0.9) -> float:
    """Sleep briefly if the same domain was hit too recently (synchronous worker threads)."""
    host = extract_host(url)
    if not host:
        return 0.0
    wait_for = 0.0
    with _LOCK:
        now = time.monotonic()
        last = _DOMAIN_LAST_HIT.get(host, 0.0)
        gap = max(0.0, float(min_gap_sec)) + (random.uniform(0.0, max(0.0, float(jitter_sec))) if jitter_sec > 0 else 0.0)
        elapsed = now - last
        if last > 0 and elapsed < gap:
            wait_for = min(gap - elapsed, 8.0)
        _DOMAIN_LAST_HIT[host] = now + wait_for
    if wait_for > 0:
        time.sleep(wait_for)
    return wait_for


async def enforce_domain_pacing_async(url: str, min_gap_sec: float = 1.8, jitter_sec: float = 0.9) -> float:
    """Async equivalent of `enforce_domain_pacing_sync`."""
    host = extract_host(url)
    if not host:
        return 0.0
    wait_for = 0.0
    with _LOCK:
        now = time.monotonic()
        last = _DOMAIN_LAST_HIT.get(host, 0.0)
        gap = max(0.0, float(min_gap_sec)) + (random.uniform(0.0, max(0.0, float(jitter_sec))) if jitter_sec > 0 else 0.0)
        elapsed = now - last
        if last > 0 and elapsed < gap:
            wait_for = min(gap - elapsed, 8.0)
        _DOMAIN_LAST_HIT[host] = now + wait_for
    if wait_for > 0:
        await asyncio.sleep(wait_for)
    return wait_for


def get_cached_web_response(cache_key: str) -> Any | None:
    """Return a cached response payload if still within its TTL."""
    key = (cache_key or "").strip()
    if not key:
        return None
    with _LOCK:
        entry = _RESPONSE_CACHE.get(key)
        if not entry:
            return None
        expires_at, payload = entry
        if time.monotonic() > expires_at:
            _RESPONSE_CACHE.pop(key, None)
            return None
        return payload


def set_cached_web_response(cache_key: str, payload: Any, ttl_sec: float = 300.0) -> None:
    """Store a public web snapshot/feed in RAM with bounded size to prevent redundant scraping."""
    key = (cache_key or "").strip()
    if not key or ttl_sec <= 0:
        return
    with _LOCK:
        if len(_RESPONSE_CACHE) >= _MAX_CACHE_ITEMS:
            now = time.monotonic()
            expired = [k for k, (exp, _) in _RESPONSE_CACHE.items() if exp <= now]
            for k in expired:
                _RESPONSE_CACHE.pop(k, None)
            if len(_RESPONSE_CACHE) >= _MAX_CACHE_ITEMS:
                oldest_key = min(_RESPONSE_CACHE, key=lambda k: _RESPONSE_CACHE[k][0])
                _RESPONSE_CACHE.pop(oldest_key, None)
        _RESPONSE_CACHE[key] = (time.monotonic() + float(ttl_sec), payload)


def clear_web_hygiene_state() -> None:
    """Reset in-memory pacing, cooldowns, and cache (primarily for tests)."""
    with _LOCK:
        _DOMAIN_LAST_HIT.clear()
        _DOMAIN_COOLDOWN_UNTIL.clear()
        _RESPONSE_CACHE.clear()


def looks_like_captcha_output(text: str) -> bool:
    """Return True when a Phone/PC/Cloud reader output explicitly signals a blocking CAPTCHA/WAF challenge."""
    raw = (text or "").strip()
    if not raw:
        return False
    upper = raw.upper()
    if "CAPTCHA_CHALLENGE_DETECTED" in upper or "LOGIN_BLOCKED_CAPTCHA" in upper:
        return True
    from features.login_diagnostics import is_blocking_captcha_interstitial

    return is_blocking_captcha_interstitial("", visible_text=raw, has_password_input=False)


async def fetch_via_user_edge_first(
    user_id: int,
    url: str,
    *,
    timeout_sec: float = 18.0,
) -> tuple[str | None, str]:
    """Try reading `url` from the user's own residential IP device (online Phone or Windows PC) FIRST!
    Returns `(raw_content_or_None, source_tag)` where `source_tag` is `'phone' | 'pc' | ''`."""
    try:
        from pc.device_orchestrator import choose_best_device

        dec = await choose_best_device(user_id, "web_read", preferred="auto", hint=url)
    except Exception:
        return None, ""

    chosen = dec.get("chosen", "none")
    if chosen == "none":
        return None, ""

    order = ("phone", "pc") if chosen == "phone" else ("pc", "phone")
    for dev in order:
        if dev == "phone" and dec.get("phone_online"):
            try:
                from phone.android_bridge import send_command_to_phone

                ok_ph, ph_msg = await send_command_to_phone(
                    user_id, "web_read", {"url": url}, timeout_sec=timeout_sec
                )
                if ok_ph and ph_msg and len(str(ph_msg).strip()) >= 40:
                    return str(ph_msg), "phone"
            except Exception:
                pass
        elif dev == "pc" and dec.get("pc_online"):
            try:
                from pc.pc_bridge import send_command_to_pc

                ok_pc, _, pc_data = await send_command_to_pc(
                    user_id, "web_read", {"url": url}, timeout_sec=timeout_sec
                )
                content = str((pc_data or {}).get("content") or "")
                if ok_pc and len(content.strip()) >= 40:
                    return content, "pc"
            except Exception:
                pass
    return None, ""
