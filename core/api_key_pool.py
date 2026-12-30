"""Thread-safe Multi-API Key Rotation Pool for Gemini and Groq.

Supports both comma/newline-separated pools (`GEMINI_API_KEYS`, `GROQ_API_KEYS`)
and numbered fallback env vars (`GEMINI_API_KEY`, `GEMINI_API_KEY_1`..`10`,
`GROQ_API_KEY`, `GROQ_API_KEY_1`..`10`).

Automatically skips keys that hit `429 RESOURCE_EXHAUSTED` / `503 UNAVAILABLE`
(120s cooldown for transient spikes, 6h cooldown for daily Free Tier quota hits,
and 24h cooldown for invalid/revoked keys) while rotating healthy keys fairly.
"""
from __future__ import annotations

import logging
import os
import re
import threading
import time
from typing import Any

logger = logging.getLogger("a3mely.api_key_pool")

_LOCK = threading.Lock()
_RR_INDEX: dict[str, int] = {"gemini": 0, "groq": 0}
# Maps (provider, key, scope) -> monotonic expiry timestamp
_KEY_COOLDOWNS: dict[tuple[str, str, str], float] = {}
_TRANSIENT_COOLDOWN_SEC = 120.0
_DAILY_QUOTA_COOLDOWN_SEC = 21600.0  # 6 hours
_INVALID_KEY_COOLDOWN_SEC = 86400.0  # 24 hours


def _parse_env_keys(primary_var: str, list_var: str, prefix: str) -> list[str]:
    raw_items: list[str] = []
    list_val = os.getenv(list_var, "").strip()
    if list_val:
        raw_items.extend(re.split(r"[\s,;]+", list_val))
    single = os.getenv(primary_var, "").strip()
    if single:
        raw_items.append(single)
    for idx in range(1, 16):
        v = os.getenv(f"{prefix}_{idx}", "").strip()
        if v:
            raw_items.append(v)
    seen: list[str] = []
    for k in raw_items:
        clean = (k or "").strip().strip('"').strip("'")
        if clean and clean not in seen:
            seen.append(clean)
    return seen


def get_all_keys(provider: str) -> list[str]:
    p = (provider or "gemini").strip().lower()
    if p == "groq":
        return _parse_env_keys("GROQ_API_KEY", "GROQ_API_KEYS", "GROQ_API_KEY")
    return _parse_env_keys("GEMINI_API_KEY", "GEMINI_API_KEYS", "GEMINI_API_KEY")


def _is_cooling(provider: str, api_key: str, scope: str, now: float) -> bool:
    if _KEY_COOLDOWNS.get((provider, api_key, "*"), 0.0) > now:
        return True
    if scope and _KEY_COOLDOWNS.get((provider, api_key, scope), 0.0) > now:
        return True
    return False


def iter_api_keys(provider: str, *, model: str = "") -> list[str]:
    """Return all configured keys ordered with healthy round-robin keys first."""
    p = (provider or "gemini").strip().lower()
    keys = get_all_keys(p)
    if not keys:
        return []
    scope = (model or "").strip().lower()
    now = time.monotonic()
    with _LOCK:
        start = _RR_INDEX.get(p, 0) % len(keys)
        _RR_INDEX[p] = (start + 1) % len(keys)
        rotated = keys[start:] + keys[:start]
        fresh = [k for k in rotated if not _is_cooling(p, k, scope, now)]
        cooling = [k for k in rotated if k not in fresh]
    return fresh + cooling


def iter_gemini_api_keys(model: str = "", *, ai_studio_only: bool = False) -> list[str]:
    keys = iter_api_keys("gemini", model=model)
    if ai_studio_only:
        ai_keys = [k for k in keys if not k.startswith("AQ.")]
        return ai_keys or keys
    return keys


def iter_groq_api_keys(model: str = "") -> list[str]:
    return iter_api_keys("groq", model=model)


def get_gemini_api_key(model: str = "", *, ai_studio_only: bool = False) -> str:
    keys = iter_gemini_api_keys(model=model, ai_studio_only=ai_studio_only)
    return keys[0] if keys else ""


def make_genai_client(api_key: str) -> Any:
    """Create a `google.genai.Client` supporting both AI Studio (`AIza...`) and Vertex Express (`AQ....`) keys."""
    from google import genai

    if (api_key or "").startswith("AQ."):
        return genai.Client(vertexai=True, api_key=api_key)
    return genai.Client(api_key=api_key)


def get_groq_api_key(model: str = "") -> str:
    keys = iter_groq_api_keys(model=model)
    return keys[0] if keys else ""


def report_key_error(provider: str, api_key: str, exc: Exception | str, *, model: str = "") -> None:
    """Place a failing key on smart cooldown without affecting healthy sibling keys."""
    if not api_key:
        return
    p = (provider or "gemini").strip().lower()
    msg = str(exc or "")
    low = msg.lower()
    scope = (model or "").strip().lower() or "*"
    now = time.monotonic()

    if any(tok in low for tok in ("api_key_invalid", "invalid api key", "401", "403", "permission_denied", "expired")):
        dur = _INVALID_KEY_COOLDOWN_SEC
        scope = "*"
    elif any(tok in low for tok in ("perday", "per day", "daily", "generaterequestsperday", "limit: 0")):
        dur = _DAILY_QUOTA_COOLDOWN_SEC
    elif any(tok in low for tok in ("429", "resource_exhausted", "rate_limit", "rate limit", "503", "unavailable", "overloaded")):
        dur = _TRANSIENT_COOLDOWN_SEC
    else:
        return

    with _LOCK:
        _KEY_COOLDOWNS[(p, api_key, scope)] = max(_KEY_COOLDOWNS.get((p, api_key, scope), 0.0), now + dur)
    logger.warning(
        "API key pool cooldown: provider=%s key=...%s scope=%s duration=%ds",
        p,
        api_key[-4:] if len(api_key) >= 4 else "****",
        scope,
        int(dur),
    )


def get_pool_stats() -> dict[str, Any]:
    """Return safe, masked health summary for admin diagnostics."""
    now = time.monotonic()
    out: dict[str, Any] = {}
    for p in ("gemini", "groq"):
        keys = get_all_keys(p)
        healthy = sum(1 for k in keys if not _is_cooling(p, k, "*", now))
        out[p] = {"total": len(keys), "healthy": healthy}
    return out
