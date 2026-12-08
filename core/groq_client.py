"""Lightweight Groq API client (`llama-3.3-70b-versatile`) via standard `requests`.
Used for ultra-fast, high-quality Markdown structuring, study plans, and text generation."""
import logging
import os
import requests

_GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"


_GROQ_MODELS = ("openai/gpt-oss-120b", "openai/gpt-oss-20b")


def groq_chat_sync(
    user_prompt: str,
    system_prompt: str = "You are a helpful, accurate assistant.",
    model: str | None = None,
    temperature: float = 0.2,
    max_tokens: int = 4096,
    record_trace: bool = True,
) -> str | None:
    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key:
        return None
    candidates = (model,) if model else _GROQ_MODELS
    for m in candidates:
        try:
            r = requests.post(
                _GROQ_URL,
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={
                    "model": m,
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                    "temperature": temperature,
                    "max_completion_tokens": max_tokens,
                },
                timeout=35,
            )
            if r.ok:
                choices = r.json().get("choices") or []
                if choices:
                    txt = (choices[0].get("message", {}).get("content") or "").strip()
                    if txt:
                        if record_trace:
                            try:
                                from knowledge.distillation import record_groq_trace_sync
                                record_groq_trace_sync(user_prompt, txt, model_name=m, system_prompt=system_prompt)
                            except Exception:
                                pass
                        return txt
            logging.warning("Groq model %s status %s: %s", m, r.status_code, r.text[:160])
        except Exception:
            logging.exception("Groq API call failed for %s", m)
    return None
