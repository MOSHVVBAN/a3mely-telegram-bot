"""OpenRouter OpenAI-compatible client (supports free & paid models + tool calling).

Environment variables:
- OPENROUTER_API_KEY   : Required to enable OpenRouter fallback.
- OPENROUTER_MODELS    : Optional comma-separated list of model IDs to try in order.
- OPENROUTER_BASE_URL  : Optional override (default: OpenRouter `/api/v1/chat/completions`).
"""
from __future__ import annotations

import logging
import os
from typing import Any

import requests

_DEFAULT_OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"

_DEFAULT_OPENROUTER_MODELS = (
    "openrouter/free",
    "meta-llama/llama-3.3-70b-instruct:free",
    "qwen/qwen3-coder:free",
    "mistralai/mistral-small-3.1-24b-instruct:free",
    "google/gemma-3-27b-it:free",
)


def _get_url() -> str:
    raw = os.getenv("OPENROUTER_BASE_URL", "").strip()
    if not raw:
        return _DEFAULT_OPENROUTER_URL
    return raw.rstrip("/") if raw.endswith("/chat/completions") else f"{raw.rstrip('/')}/chat/completions"


def _get_models(override: str | None = None) -> tuple[str, ...]:
    if override and override.strip():
        return (override.strip(),)
    env_raw = os.getenv("OPENROUTER_MODELS", "").strip()
    if env_raw:
        parsed = tuple(m.strip() for m in env_raw.split(",") if m.strip())
        if parsed:
            return parsed
    return _DEFAULT_OPENROUTER_MODELS


def _headers(api_key: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "HTTP-Referer": os.getenv("OPENROUTER_SITE_URL", "https://a3mely.app").strip(),
        "X-Title": "A3MELY Assistant",
    }


def openrouter_chat_sync(
    user_prompt: str,
    system_prompt: str = "You are a helpful, accurate assistant.",
    model: str | None = None,
    temperature: float = 0.25,
    max_tokens: int = 4096,
    record_trace: bool = True,
) -> str | None:
    """Call OpenRouter `/chat/completions` for plain-text fallback."""
    api_key = os.getenv("OPENROUTER_API_KEY", "").strip()
    if not api_key:
        return None
    url = _get_url()
    hdrs = _headers(api_key)
    for m in _get_models(model):
        try:
            r = requests.post(
                url,
                headers=hdrs,
                json={
                    "model": m,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    "temperature": temperature,
                    "max_tokens": int(max_tokens),
                },
                timeout=35,
            )
            if r.ok:
                choices = r.json().get("choices") or []
                if choices:
                    text = ((choices[0].get("message") or {}).get("content") or "").strip()
                    if text:
                        return text
            logging.warning("OpenRouter model %s status %s: %s", m, r.status_code, r.text[:180])
        except Exception:
            logging.exception("OpenRouter API call failed for %s", m)
    return None


def openrouter_chat_with_tools_sync(
    messages: list[dict[str, Any]],
    tools_schema: list[dict[str, Any]] | None = None,
    model: str | None = None,
    temperature: float = 0.25,
    max_tokens: int = 4096,
) -> dict[str, Any] | None:
    """Call OpenRouter `/chat/completions` with OpenAI-compatible function-calling tools.
    Returns `{"content": str, "tool_calls": list[dict], "model": str}` or `None` on failure.
    """
    api_key = os.getenv("OPENROUTER_API_KEY", "").strip()
    if not api_key:
        return None
    url = _get_url()
    hdrs = _headers(api_key)
    for m in _get_models(model):
        payload: dict[str, Any] = {
            "model": m,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": int(max_tokens),
        }
        if tools_schema:
            payload["tools"] = tools_schema
            payload["tool_choice"] = "auto"
        try:
            r = requests.post(url, headers=hdrs, json=payload, timeout=35)
            if r.ok:
                choices = r.json().get("choices") or []
                if choices:
                    msg = choices[0].get("message") or {}
                    content = (msg.get("content") or "").strip()
                    tool_calls = msg.get("tool_calls") or []
                    if content or tool_calls:
                        return {
                            "content": content,
                            "tool_calls": tool_calls,
                            "model": m,
                        }
            logging.warning("OpenRouter tool model %s status %s: %s", m, r.status_code, r.text[:180])
        except Exception:
            logging.exception("OpenRouter tool API call failed for %s", m)
    return None
