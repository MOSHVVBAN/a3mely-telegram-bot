"""Lightweight Groq API client via standard `requests`.
Supports both plain text completions (`groq_chat_sync`) and OpenAI-compatible
function-calling completions (`groq_chat_with_tools_sync`) for resilient agent fallback.
"""
from __future__ import annotations

import logging
import os
import time
from typing import Any
import requests

from core.api_usage_tracker import record_api_call

_GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"

_GROQ_MODELS = ("openai/gpt-oss-20b", "openai/gpt-oss-120b")
_GROQ_TOOL_MODELS = ("openai/gpt-oss-20b", "openai/gpt-oss-120b")
_MODEL_429_COOLDOWN: dict[str, float] = {}
_DEAD_GROQ_MODELS: set[str] = set()


def groq_chat_sync(
    user_prompt: str,
    system_prompt: str = "You are a helpful, accurate assistant.",
    model: str | None = None,
    temperature: float = 0.2,
    max_tokens: int = 4096,
    record_trace: bool = True,
) -> str | None:
    from core.api_key_pool import iter_groq_api_keys, report_key_error

    if not iter_groq_api_keys():
        return None
    candidates = (model,) if model else _GROQ_MODELS
    now_ts = time.monotonic()
    active_candidates = [
        m for m in candidates
        if m not in _DEAD_GROQ_MODELS and _MODEL_429_COOLDOWN.get(m, 0.0) <= now_ts
    ] or [m for m in candidates if m not in _DEAD_GROQ_MODELS]
    for m in active_candidates:
        for api_key in iter_groq_api_keys(m):
            t0 = time.monotonic()
            try:
                is_oss = "gpt-oss" in m
                req_json: dict[str, Any] = {
                    "model": m,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    "temperature": temperature,
                    "max_completion_tokens": max(int(max_tokens), 1024) if is_oss else int(max_tokens),
                }
                if is_oss:
                    req_json["reasoning_effort"] = "low"
                r = requests.post(
                    _GROQ_URL,
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json=req_json,
                    timeout=35,
                )
                ms = int((time.monotonic() - t0) * 1000)
                if r.ok:
                    choices = r.json().get("choices") or []
                    if choices:
                        msg_obj = choices[0].get("message") or {}
                        txt = (msg_obj.get("content") or "").strip()
                        if txt:
                            record_api_call("groq_chat", ok=True, latency_ms=ms)
                            if record_trace:
                                try:
                                    from knowledge.distillation import record_groq_trace_sync

                                    record_groq_trace_sync(user_prompt, txt, model_name=m, system_prompt=system_prompt)
                                except Exception:
                                    pass
                            return txt
                    logging.debug("Groq model %s returned empty content; trying next fallback.", m)
                    break
                record_api_call("groq_chat", ok=False, latency_ms=ms, detail=f"status={r.status_code}")
                if r.status_code == 404:
                    _DEAD_GROQ_MODELS.add(m)
                    break
                if r.status_code == 400 and "tool_use_failed" in (r.text or ""):
                    logging.debug("Groq model %s emitted unwanted tool call; failing over to next model.", m)
                    break
                if r.status_code in (401, 403, 429, 503):
                    report_key_error("groq", api_key, f"{r.status_code} {r.text[:120]}", model=m)
                    continue
                logging.warning("Groq model %s status %s: %s", m, r.status_code, r.text[:160])
                break
            except Exception:
                record_api_call("groq_chat", ok=False, latency_ms=int((time.monotonic() - t0) * 1000))
                logging.exception("Groq API call failed for %s", m)
                break
        else:
            _MODEL_429_COOLDOWN[m] = time.monotonic() + 65.0
    return None


def groq_chat_with_tools_sync(
    messages: list[dict[str, Any]],
    tools_schema: list[dict[str, Any]] | None = None,
    model: str | None = None,
    temperature: float = 0.25,
    max_tokens: int = 4096,
) -> dict[str, Any] | None:
    """Call Groq `/chat/completions` with OpenAI-compatible function-calling tools.
    Returns `{"content": str, "tool_calls": list[dict], "model": str}` or `None` on failure.
    """
    from core.api_key_pool import get_groq_api_key

    api_key = get_groq_api_key()
    if not api_key:
        return None

    candidates = (model,) if model else _GROQ_TOOL_MODELS
    for m in candidates:
        payload: dict[str, Any] = {
            "model": m,
            "messages": messages,
            "temperature": temperature,
            "max_completion_tokens": int(max_tokens),
        }
        if tools_schema:
            payload["tools"] = tools_schema
            payload["tool_choice"] = "auto"

        try:
            r = requests.post(
                _GROQ_URL,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json=payload,
                timeout=35,
            )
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
            logging.warning("Groq tool model %s status %s: %s", m, r.status_code, r.text[:180])
        except Exception:
            logging.exception("Groq tool API call failed for %s", m)
    return None
