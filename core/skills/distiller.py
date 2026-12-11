"""Voyager-Style Skill Distiller: converts successful multi-step Agent traces into reusable Skills."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from typing import Any

from core.groq_client import groq_chat_sync
from core.skills.store import extract_skill_tokens, upsert_synthesized_skill
from knowledge.text_utils import normalize_text

DISTILLER_GROQ_MODEL = os.getenv("SKILL_DISTILLER_MODEL", "openai/gpt-oss-20b").strip() or "openai/gpt-oss-20b"

# Never auto-distill destructive, one-off mutating, or open-ended reasoning/news tools into blind replay skills
_UNSAFE_FOR_AUTO_REPLAY = frozenset({
    "send_or_draft_gmail",
    "lock_phone",
    "focus_lock",
    "delete_exam_or_quiz",
    "delete_user_task",
    "manage_synthesized_skills",
    "manage_persona_rules",
    "toggle_smart_secretary_mode",
    "web_search",
    "deep_research_web",
    "read_webpage",
    "recall_semantic_memory",
    "analyze_mobile_screen_ui",
    "execute_mobile_ui_macro",
})

# Read/search/browse/data-gathering tools that shine in Voyager-style reusable multi-step pipelines
_DATA_PIPELINE_TOOLS = frozenset({
    "browse_website_via_phone",
    "list_user_tasks",
    "list_user_reminders",
    "get_expenses_summary",
    "list_exams_and_quizzes",
    "evaluate_job_opportunity",
    "compare_product_prices_egypt",
    "compare_prices",
    "manage_freelance_radar",
    "manage_price_watchdog",
    "get_islamic_prayer_times",
})

_AVG_PRICE_CUES = ("متوسط السعر", "متوسط سعر", "احسب متوسط", "متوسط الأسعار", "average price", "avg price", "مقارنة أسعار", "مقارنه اسعار")
_MIN_MAX_CUES = ("أرخص", "ارخص", "أقل سعر", "اقل سعر", "أعلى سعر", "اعلي سعر", "cheapest", "lowest price", "highest price")
_COUNT_CUES = ("كم عدد", "كام عدد", "عدلي", "احصي", "count how many")


def _infer_aggregator(user_query: str) -> str:
    q_norm = normalize_text(user_query or "")
    q_low = (user_query or "").lower()
    if any(normalize_text(c) in q_norm or c in q_low for c in _AVG_PRICE_CUES):
        return "average_price"
    if any(normalize_text(c) in q_norm or c in q_low for c in _MIN_MAX_CUES):
        return "min_max_price"
    if any(normalize_text(c) in q_norm or c in q_low for c in _COUNT_CUES):
        return "count_items"
    return "summary"


def is_skill_worthy_trace(
    user_query: str,
    tool_calls: list[dict[str, Any]],
    final_reply: str,
) -> bool:
    """Return True if a completed Agent turn represents a clean, reusable deterministic multi-step pipeline."""
    if not user_query or len(user_query.strip()) < 14:
        return False
    # Never distill ad-hoc single-URL navigation prompts (e.g. "ادخل هنا https://...") into blind raw-text replay skills
    if ("http://" in user_query.lower() or "https://" in user_query.lower()) and len(tool_calls) < 2:
        return False
    if not final_reply or len(final_reply.strip()) < 25:
        return False
    if not tool_calls or len(tool_calls) < 2:
        return False
    # Reject failed/error responses
    low_rep = final_reply.lower()
    if any(err in low_rep for err in ("خطأ", "فشل", "تعذر", "error:", "exception", "ماتسجلش")):
        return False

    safe_steps = 0
    distinct_tools: set[str] = set()
    for tc in tool_calls:
        if not isinstance(tc, dict):
            continue
        tname = str(tc.get("name") or "").strip()
        if not tname or tname in _UNSAFE_FOR_AUTO_REPLAY:
            return False
        args = tc.get("arguments") or tc.get("args") or {}
        if tname == "browse_website_via_phone" and str(args.get("mode") or "").lower() in ("edit", "interact"):
            return False
        distinct_tools.add(tname)
        safe_steps += 1

    # Require at least 2 DISTINCT tools (never memorize repeated calls to the same tool like web_search->web_search!)
    if len(distinct_tools) < 2:
        return False

    # Require a structured numeric/count aggregator when web browsing is involved so raw text is never blindly dumped
    if "browse_website_via_phone" in distinct_tools and _infer_aggregator(user_query) == "summary":
        return False

    return safe_steps >= 2


def _parameterize_steps(
    user_query: str,
    tool_calls: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Convert concrete tool calls into reusable parameterized steps + extracted DOM selectors."""
    steps: list[dict[str, Any]] = []
    selectors: dict[str, Any] = {}
    q_urls = re.findall(r"https?://[^\s<>\"']+", user_query or "")

    for idx, tc in enumerate(tool_calls[:6]):
        tname = str(tc.get("name") or "").strip()
        raw_args = tc.get("arguments") or tc.get("args") or {}
        if not isinstance(raw_args, dict):
            raw_args = {}

        clean_args: dict[str, Any] = {}
        for k, v in raw_args.items():
            if v is None:
                continue
            if isinstance(v, str):
                # Capture any explicit CSS selector or find_text hint for reuse
                if k in ("selector", "css_selector", "item_selector", "find_text") and v.strip():
                    selectors[f"step_{idx}_{k}"] = v.strip()
                # Parameterize URL if the user explicitly typed that exact URL in their prompt
                if k == "url" and q_urls and v.strip() in q_urls:
                    clean_args[k] = "{url}"
                    selectors["default_url"] = v.strip()
                else:
                    clean_args[k] = v[:500]
            elif isinstance(v, (int, float, bool)):
                clean_args[k] = v
        steps.append({"tool": tname, "args": clean_args})
    return steps, selectors


def _refine_skill_metadata_groq_sync(
    user_query: str,
    steps: list[dict[str, Any]],
    aggregator: str,
) -> dict[str, Any] | None:
    """Optional fast $0 Groq (`openai/gpt-oss-20b`) naming & trigger-keyword refinement."""
    sys_prompt = (
        "You are A3MELY's Voyager Skill Distiller. Given a successful multi-step tool sequence, "
        "return ONLY a JSON object with a concise Arabic skill name, description, and 5-8 Arabic/English "
        "trigger keywords so future similar requests replay instantly without an LLM.\n"
        'Schema: {"name": "اسم المهارة بالعربي", "description": "وصف مختصر", "trigger_keywords": ["..."]}'
    )
    user_prompt = (
        f"USER REQUEST: {user_query[:300]}\n"
        f"STEPS: {json.dumps(steps, ensure_ascii=False)[:1200]}\n"
        f"AGGREGATOR: {aggregator}\n"
        "Return ONLY valid JSON:"
    )
    raw = groq_chat_sync(
        user_prompt=user_prompt,
        system_prompt=sys_prompt,
        model=DISTILLER_GROQ_MODEL,
        temperature=0.1,
        max_tokens=300,
        record_trace=False,
    )
    if not raw:
        return None
    m = re.search(r"\{[\s\S]*\}", raw)
    if not m:
        return None
    try:
        parsed = json.loads(m.group(0))
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


async def distill_skill_from_turn(
    user_id: int,
    user_query: str,
    tool_calls: list[dict[str, Any]],
    final_reply: str,
    *,
    use_llm_naming: bool = True,
    record_training: bool = True,
) -> dict[str, Any] | None:
    """Distill a successful multi-step Agent execution into a reusable SQLite skill + LoRA training trace."""
    if not is_skill_worthy_trace(user_query, tool_calls, final_reply):
        return None

    steps, selectors = _parameterize_steps(user_query, tool_calls)
    if len(steps) < 2:
        return None

    aggregator = _infer_aggregator(user_query)
    base_tokens = extract_skill_tokens(user_query)
    tool_names = [s["tool"] for s in steps]
    default_name = f"مهارة: {user_query.strip()[:64]}"
    default_desc = f"تسلسل جاهز ({' ← '.join(tool_names)})"

    # Pull any cached self-healing DOM selectors for URLs touched during this skill
    for s in steps:
        u = str(s.get("args", {}).get("url") or selectors.get("default_url") or "")
        if u.startswith("http"):
            try:
                from core.self_healing_dom import get_cached_dom_pattern

                pat = await get_cached_dom_pattern(u)
                if pat and pat.get("selectors"):
                    selectors["dom_pattern"] = pat["selectors"]
                    break
            except Exception:
                pass

    skill_name = default_name
    skill_desc = default_desc
    trigger_kws = list(base_tokens[:10])

    if use_llm_naming:
        try:
            meta = await asyncio.to_thread(_refine_skill_metadata_groq_sync, user_query, steps, aggregator)
            if meta:
                if str(meta.get("name") or "").strip():
                    skill_name = str(meta["name"]).strip()[:100]
                if str(meta.get("description") or "").strip():
                    skill_desc = str(meta["description"]).strip()[:240]
                if isinstance(meta.get("trigger_keywords"), list):
                    for k in meta["trigger_keywords"]:
                        ks = str(k or "").strip()
                        if len(ks) >= 2 and ks not in trigger_kws:
                            trigger_kws.append(ks)
        except Exception:
            logging.debug("Skill distiller LLM naming fallback to deterministic", exc_info=True)

    skill_id, is_new = await upsert_synthesized_skill(
        user_id=user_id,
        name=skill_name,
        description=skill_desc,
        trigger_keywords=trigger_kws,
        steps=steps,
        selectors=selectors,
        aggregator=aggregator,
        sample_query=user_query[:360],
    )
    if not skill_id:
        return None

    # Feed distilled skill into LoRA Regression Flywheel so Student Model learns reusable skill invocation!
    if record_training:
        try:
            from knowledge.distillation.regression_flywheel import capture_distilled_skill_trace

            await capture_distilled_skill_trace(
                user_id=user_id,
                skill_id=skill_id,
                skill_name=skill_name,
                sample_query=user_query,
                steps=steps,
                final_reply=final_reply,
            )
        except Exception:
            logging.debug("Distilled skill LoRA trace capture skipped", exc_info=True)

    return {
        "skill_id": skill_id,
        "is_new": is_new,
        "name": skill_name,
        "aggregator": aggregator,
        "steps": steps,
    }
