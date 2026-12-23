"""Central Agent Tool Composer & Dynamic Router wiring for A3MELY.
Individual tool groups live in focused modules (`core/tools_productivity.py`, `core/tools_web_docs.py`,
`phone/android_tools.py`, and `features/*`).
"""
import asyncio
from zoneinfo import ZoneInfo

from aiogram import Bot

from core.tool_router import filter_tools_for_message
from core.tools_productivity import build_productivity_tools
from core.tools_web_docs import (  # noqa: F401
    _is_safe_public_url,
    _sync_read_webpage,
    _sync_web_search,
    build_web_and_doc_tools,
)
from core.web_session_memory import has_active_web_session
from phone.android_tools import build_android_agent_tools


def compute_session_extra_domains(user_id: int, user_message: str = "") -> set[str]:
    """Gate session-based extra domains so stale web/PDF sessions NEVER pollute unrelated messages."""
    extra_domains: set[str] = set()
    if has_active_web_session(user_id):
        try:
            from core.agent_runtime.context_gates import _should_inject_web_session_context

            if not user_message.strip() or _should_inject_web_session_context(user_message):
                extra_domains.add("web")
        except Exception:
            extra_domains.add("web")
    try:
        from features.pdf_editor import has_active_pdf_doc

        if has_active_pdf_doc(user_id):
            from core.agent_runtime.context_gates import should_inject_active_pdf_context

            if not user_message.strip() or should_inject_active_pdf_context(user_message, set()):
                extra_domains.add("documents")
    except Exception:
        pass
    return extra_domains


def build_user_tools(
    bot: Bot,
    user_id: int,
    chat_id: int,
    tz: ZoneInfo,
    tool_tracker: dict,
    user_message: str = "",
    has_media: bool = False,
    progress_tracker=None,
    include_all_tools: bool = False,
    recent_history: list[dict] | None = None,
) -> list:
    """Create user-scoped async tools, emit live progress updates, and dynamically route relevant tools."""

    def _mark(name: str = "other", args: dict | None = None, **kwargs) -> None:
        merged_args: dict = {}
        if isinstance(args, dict):
            merged_args.update(args)
        if kwargs:
            merged_args.update(kwargs)
        tool_tracker["called"] = True
        tool_tracker.setdefault("calls", []).append(
            {"name": name, "arguments": merged_args, "args": merged_args}
        )
        if progress_tracker is not None:
            try:
                asyncio.create_task(progress_tracker.start_step(name, merged_args))
            except RuntimeError:
                pass

    all_tools = [
        *build_productivity_tools(bot, user_id, chat_id, tz, _mark),
        *build_web_and_doc_tools(bot, user_id, chat_id, tz, _mark, user_message=user_message),
        *build_android_agent_tools(user_id, _mark, bot=bot, chat_id=chat_id, tz=tz),
        *__import__("phone.phone_notes", fromlist=["*"]).build_phone_notes_agent_tools(
            user_id, _mark, bot=bot, chat_id=chat_id
        ),
        *__import__("features.habits", fromlist=["*"]).build_habit_agent_tools(user_id, tz, _mark),
        *__import__("features.pomodoro", fromlist=["*"]).build_pomodoro_agent_tools(bot, user_id, chat_id, tz, _mark),
        *__import__("features.islamic_hub", fromlist=["*"]).build_islamic_agent_tools(bot, user_id, chat_id, _mark),
        *__import__("features.qr_maker", fromlist=["*"]).build_qr_agent_tools(bot, chat_id, _mark),
        *__import__("features.cv_builder", fromlist=["*"]).build_cv_agent_tools(bot, chat_id, _mark),
        *__import__("features.formal_letters", fromlist=["*"]).build_formal_letter_agent_tools(bot, chat_id, _mark),
        *__import__("features.exam_coach", fromlist=["*"]).build_exam_agent_tools(user_id, chat_id, tz, _mark, bot=bot),
        *__import__("features.med_tracker", fromlist=["*"]).build_med_agent_tools(user_id, chat_id, tz, _mark),
        *__import__("features.vault", fromlist=["*"]).build_vault_agent_tools(user_id, _mark),
        *__import__("features.web_workflows", fromlist=["*"]).build_web_workflow_agent_tools(user_id, chat_id, _mark),
        *__import__("phone.security_camera_tools", fromlist=["*"]).build_security_camera_agent_tools(user_id, _mark),
        *__import__("features.owner_bridge", fromlist=["*"]).build_owner_bridge_agent_tools(bot, user_id, chat_id, _mark),
        *__import__("features.browser_agent", fromlist=["*"]).build_browser_agent_tools(bot, user_id, chat_id, _mark),
        *__import__("features.lexmount_agent_tool", fromlist=["*"]).build_lexmount_interact_tools(user_id, _mark, bot=bot, chat_id=chat_id),
        *__import__("features.proactive_web_monitor", fromlist=["*"]).build_proactive_monitor_agent_tools(bot, user_id, chat_id, _mark),
        *__import__("features.smart_profile", fromlist=["*"]).build_smart_profile_agent_tools(user_id, _mark),
        *__import__("features.job_apply_engine", fromlist=["*"]).build_job_apply_agent_tools(user_id, _mark),
        *__import__("features.freelance_radar", fromlist=["*"]).build_freelance_radar_agent_tools(bot, user_id, chat_id, _mark),
        *__import__("features.goal_agent", fromlist=["*"]).build_goal_agent_tools(bot, user_id, chat_id, tz, _mark),
        *__import__("features.vision_screen_agent", fromlist=["*"]).build_vision_screen_agent_tools(bot, user_id, chat_id, tz, _mark),
        *__import__("knowledge.semantic_memory_graph", fromlist=["*"]).build_semantic_memory_agent_tools(user_id, tz, _mark),
        *__import__("knowledge.episodic_consolidation", fromlist=["*"]).build_persona_rules_agent_tools(user_id, tz, _mark),
        *__import__("knowledge.custom_personas", fromlist=["*"]).build_custom_persona_agent_tools(user_id, tz, _mark),
        *__import__("core.skills", fromlist=["*"]).build_synthesized_skills_agent_tools(user_id, tz, _mark),
        *__import__("pc.pc_tools", fromlist=["*"]).build_pc_agent_tools(bot, user_id, chat_id, tz, _mark),
        *__import__("features.instinct_bridge", fromlist=["*"]).build_instinct_agent_tools(_mark),
    ]
    if include_all_tools:
        return all_tools

    extra_domains = compute_session_extra_domains(user_id, user_message=user_message)
    return filter_tools_for_message(
        all_tools,
        user_message=user_message,
        has_media=has_media,
        extra_domains=extra_domains or None,
        recent_history=recent_history,
    )
