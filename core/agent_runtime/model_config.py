"""Model-aware Gemini generation configuration, thinking budget safety, and Groq fallback prompt preservation."""
from __future__ import annotations

import logging
from typing import Any

_GEMINI_4_PREFIXES: tuple[str, ...] = (
    "gemini-4-",
    "models/gemini-4-",
)

_DYNAMIC_SECTION_MARKERS: tuple[str, ...] = (
    "Now:",
    "Current User Name",
    "Connected Devices:",
    "Upcoming Exams & Quizzes",
    "Active Reminders",
    "Open Tasks",
    "Active Autonomous Goals",
    "Active Freelance Radar Subscription",
    "User Facts:",
    "USER BEHAVIORAL PERSONA RULES",
    "LAST ANALYZED MOBILE SCREEN",
    "PROACTIVE_ASSOCIATIVE_ALERT",
    "LANGUAGE POLICY",
    "STRICT LANGUAGE",
)


def is_gemini_4_model(model_name: str) -> bool:
    """Return True when `model_name` belongs to the Gemini 4 series (which rejects deprecated sampling params)."""
    low = (model_name or "").strip().lower()
    return any(low.startswith(pref) for pref in _GEMINI_4_PREFIXES)


def compute_output_token_budget(
    configured_max_tokens: int,
    *,
    is_compound: bool = False,
    retry_boost: bool = False,
) -> int:
    """Compute a balanced `max_output_tokens` budget (saves quota on normal turns while preventing starvation)."""
    base = int(configured_max_tokens or 0)
    if retry_boost:
        return max(base, 8192)
    if is_compound:
        return max(base, 4096)
    return max(base, 2048)


def _resolve_thinking_level_value(types_mod: Any, level_name: str) -> Any:
    """Resolve `ThinkingLevel` enum member when present on `types_mod`, falling back safely to uppercase string."""
    enum_cls = getattr(types_mod, "ThinkingLevel", None)
    if enum_cls is not None and hasattr(enum_cls, level_name):
        return getattr(enum_cls, level_name)
    return level_name


def build_gemini_generation_config(
    types_mod: Any,
    model_name: str,
    system_instruction: str,
    tools: list,
    *,
    max_output_tokens: int = 4096,
    is_compound: bool = False,
    relax_thinking: bool = False,
    media_resolution: str = "",
) -> Any:
    """Build a model-aware `GenerateContentConfig`:
    - Gemini 4 series: omits deprecated `temperature`, configures `thinking_config` (`LOW` / `MEDIUM`).
    - Gemini 3.x / Flash-Lite: uses tighter `temperature=0.3` for sharper tool calling & less hallucination.
    - Always provides a generous `max_output_tokens` floor so thinking never starves visible output.
    """
    is_g4 = is_gemini_4_model(model_name)
    kwargs: dict[str, Any] = {
        "system_instruction": system_instruction,
        "tools": tools,
        "max_output_tokens": int(max_output_tokens),
    }

    if not is_g4:
        kwargs["temperature"] = 0.3

    thinking_cfg_cls = getattr(types_mod, "ThinkingConfig", None)
    if thinking_cfg_cls is not None and (is_g4 or "gemini-3" in (model_name or "").lower()):
        target_level = "LOW" if (relax_thinking or not is_compound) else "MEDIUM"
        try:
            kwargs["thinking_config"] = thinking_cfg_cls(
                thinking_level=_resolve_thinking_level_value(types_mod, target_level)
            )
        except Exception:
            logging.debug("ThinkingConfig skipped for model %s", model_name, exc_info=True)

    if media_resolution:
        res_key = f"MEDIA_RESOLUTION_{media_resolution.upper()}"
        mr_enum = getattr(types_mod, "MediaResolution", None)
        kwargs["media_resolution"] = getattr(mr_enum, res_key, res_key) if mr_enum is not None else res_key

    try:
        return types_mod.GenerateContentConfig(**kwargs)
    except Exception:
        kwargs.pop("media_resolution", None)
        return types_mod.GenerateContentConfig(**kwargs)


def response_was_token_starved(response: Any, extracted_text: str) -> bool:
    """Return True when Gemini produced empty visible text due to MAX_TOKENS or thought-only exhaustion."""
    if (extracted_text or "").strip() or response is None:
        return False
    try:
        candidates = getattr(response, "candidates", None) or []
        for cand in candidates[:1]:
            finish = str(getattr(cand, "finish_reason", "") or "").upper()
            if "MAX_TOKENS" in finish:
                return True
            content = getattr(cand, "content", None)
            parts = getattr(content, "parts", None) or []
            has_thought = any(getattr(p, "thought", False) for p in parts)
            has_visible = any(
                (not getattr(p, "thought", False)) and bool(getattr(p, "text", None))
                for p in parts
            )
            if has_thought and not has_visible:
                return True
    except Exception:
        return False
    return False


def build_groq_fallback_system_prompt(
    system_instruction: str,
    max_chars: int = 5600,
    *,
    allow_tools: bool = False,
) -> str:
    """Build a compact, DB-truth-preserving system prompt for Groq fallback.
    NEVER blindly slices `system_instruction[:6000]` (which cuts off `Now:`, `Open Tasks`,
    `Active Autonomous Goals`, `User Facts`, `USER BEHAVIORAL PERSONA RULES`, and language policy!).
    """
    raw = (system_instruction or "").strip()
    if allow_tools:
        fallback_guard = (
            "\n\nFALLBACK TOOL MODE RULE (STRICT): You have REAL live tools attached via function calling. "
            "If the user asks to perform an action (reminder, alarm, task, expense, phone control, search, goal, PDF, exam), "
            "CALL the exact matching tool right now before confirming. "
            "NEVER claim you executed an action without actually calling the tool; use ONLY verified facts from the context below."
        )
    else:
        fallback_guard = (
            "\n\nFALLBACK MODE RULE (STRICT): Live device/DB tools are temporarily unavailable on this fallback turn. "
            "Answer questions accurately using ONLY verified facts in the context below. "
            "NEVER claim you executed an action, set a reminder/alarm/goal, opened an app, or modified the DB; "
            "if the user asked for an action that requires a tool, honestly tell them to retry in a moment."
        )

    if len(raw) + len(fallback_guard) <= max_chars:
        return raw + fallback_guard

    # Locate where the dynamic DB truth tail begins (typically starting at `Now:` or `Current User Name`)
    dyn_start = -1
    for marker in ("Now:", "Current User Name"):
        idx = raw.find(marker)
        if idx != -1 and (dyn_start == -1 or idx < dyn_start):
            dyn_start = idx

    if dyn_start == -1:
        # Fallback: collect any recognized dynamic sections + tail language directive
        kept_blocks: list[str] = []
        for line_block in raw.split("\n\n"):
            if any(m in line_block for m in _DYNAMIC_SECTION_MARKERS):
                kept_blocks.append(line_block)
        tail = "\n\n".join(kept_blocks)
        head_budget = max(800, max_chars - len(tail) - len(fallback_guard) - 40)
        head = raw[:head_budget].rstrip()
        combined = f"{head}\n\n{tail}{fallback_guard}" if tail else f"{head}{fallback_guard}"
        return combined[:max_chars]

    # Preserve compact core identity head + FULL dynamic DB truth & language tail!
    dynamic_tail = raw[dyn_start:].strip()
    available_for_tail = max_chars - len(fallback_guard) - 1600
    if len(dynamic_tail) > available_for_tail:
        # Keep the start (`Now:` + schedule + goals) AND the very end (language directive)
        keep_start = max(600, available_for_tail - 500)
        dynamic_tail = dynamic_tail[:keep_start].rstrip() + "\n...\n" + dynamic_tail[-450:].lstrip()

    head_budget = max(800, max_chars - len(dynamic_tail) - len(fallback_guard) - 20)
    core_head = raw[: min(dyn_start, head_budget)].rstrip()
    return f"{core_head}\n\n{dynamic_tail}{fallback_guard}"


__all__ = [
    "build_gemini_generation_config",
    "build_groq_fallback_system_prompt",
    "compute_output_token_budget",
    "is_gemini_4_model",
    "response_was_token_starved",
]
