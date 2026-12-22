"""Slim Dynamic System Prompt Orchestrator for A3MELY.
Combines on-demand modular prompt playbooks (`prompt_modules/`) with precision-gated
SQLite/session context sections (`context_gates.py` + `context_sections.py`).
"""
from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from core.agent_runtime.context_gates import (
    _EXPLICIT_WEB_REFERENCE_CUES,
    _INTERNAL_STATE_QUERY_CUES,
    _is_compound_request,
    _should_inject_web_session_context,
    select_prompt_domains,
)
from core.agent_runtime.context_sections import (
    build_goals_and_radar_sections,
    build_profile_and_memory_sections,
    build_schedule_and_tasks_sections,
    build_session_overlay_sections,
    build_time_header,
)
from core.agent_runtime.prompt_modules import assemble_modular_system_prompt
from core.db import get_user_active_reminders
from core.language_policy import resolve_target_language
from core.web_session_memory import has_active_web_session
from features.live_search_engines import needs_live_web_grounding
from features.photo_workflows import PHOTO_WORKFLOW_PIPELINE_PROMPT
from knowledge import build_style_prompt_hint, get_user_style


async def _build_dynamic_system_prompt(
    user_id: int,
    tz: ZoneInfo,
    user_first_name: str = "",
    user_query: str = "",
    has_image: bool = False,
    recent_history: list[dict] | None = None,
) -> str:
    """Assemble a focused, low-bloat system prompt containing ONLY rules & context needed for this turn."""
    import core.agent as _agent_mod

    _dt_cls = getattr(_agent_mod, "datetime", datetime)
    _get_rems = getattr(_agent_mod, "get_user_active_reminders", get_user_active_reminders)
    now_dt = _dt_cls.now(tz)

    is_long_doc_or_prompt = len(user_query or "") > 600 or "[محتوى الملف المرفق:" in (user_query or "")
    if is_long_doc_or_prompt:
        focused_sections: list[str] = [
            "You are A3MELY, an expert, thorough AI assistant. "
            "The user sent a detailed custom prompt and/or an uploaded document. "
            "STRICTLY obey EVERY single instruction, rule, persona, section structure, page-tracking rule, "
            "language pairing rule (e.g. keeping original English statements/formulas intact and explaining in Egyptian Arabic), "
            "and completeness requirement in the user's prompt. "
            "NEVER summarize or skip academic content if the user asked for full explanation. "
            "Format math cleanly with LaTeX (`$...$` inline and `$$...$$` display blocks) and code with fenced blocks (```` ```lang ````). "
            "Do NOT inject unrelated topics (such as freelance radars, goals, or phone actions) unless explicitly requested.",
            build_time_header(now_dt),
        ]
        if user_first_name:
            focused_sections.append(f"Current User Name: {user_first_name}")
        return "\n\n".join(focused_sections)

    style = await get_user_style(user_id)
    lang_decision = resolve_target_language(
        user_query, has_image=has_image, stored_dialect=style.get("dialect", "ar_eg")
    )

    has_active_pdf = False
    try:
        from features.pdf_editor import has_active_pdf_doc

        has_active_pdf = has_active_pdf_doc(user_id)
    except Exception:
        has_active_pdf = False

    prompt_domains = select_prompt_domains(
        user_query,
        has_image=has_image,
        has_active_web=has_active_web_session(user_id),
        has_active_pdf=has_active_pdf,
        recent_history=recent_history,
    )
    needs_live_web = (not has_image) and bool(user_query.strip()) and needs_live_web_grounding(user_query)

    modular_base = assemble_modular_system_prompt(
        prompt_domains,
        has_image=has_image,
        needs_live_web=needs_live_web,
    )

    sections: list[str] = [
        modular_base,
        build_style_prompt_hint(style, target_lang=lang_decision["target"]),
        build_time_header(now_dt),
    ]
    if user_first_name:
        sections.append(f"Current User Name (Telegram): {user_first_name}")

    try:
        from features.user_dossier import build_compact_user_dossier

        dossier_txt = build_compact_user_dossier(user_id, user_first_name=user_first_name)
        if dossier_txt:
            sections.append(dossier_txt)
    except Exception:
        pass

    sections.extend(
        await build_profile_and_memory_sections(
            user_id,
            tz,
            now_dt,
            user_query,
            prompt_domains,
            has_image=has_image,
        )
    )
    sections.extend(
        await build_schedule_and_tasks_sections(
            user_id,
            tz,
            now_dt,
            get_reminders_fn=_get_rems,
        )
    )
    sections.extend(await build_goals_and_radar_sections(user_id))
    sections.extend(await build_session_overlay_sections(user_id, user_query, prompt_domains))

    if has_image:
        sections.append(PHOTO_WORKFLOW_PIPELINE_PROMPT)

    if _is_compound_request(user_query):
        sections.append(
            "EXPLICIT PLAN -> EXECUTE -> DELIVER DIRECTIVE:\n"
            "This user request contains MULTIPLE steps (e.g. browse store -> check stock/orders -> generate Excel/PDF or alert). "
            "Internally plan Step 1 -> Step 2 -> Step 3, execute EVERY tool sequentially in this SAME turn passing real outputs "
            "from earlier steps into later steps (NEVER stop after Step 1!), and deliver the final verified file/result at the end."
        )

    sections.append(lang_decision["prompt_directive"])
    return "\n".join(sections)


__all__ = [
    "_EXPLICIT_WEB_REFERENCE_CUES",
    "_INTERNAL_STATE_QUERY_CUES",
    "_build_dynamic_system_prompt",
    "_is_compound_request",
    "_should_inject_web_session_context",
]