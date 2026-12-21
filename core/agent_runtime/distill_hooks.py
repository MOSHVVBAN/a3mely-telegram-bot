"""Post-turn shadow evaluation, LoRA flywheel distillation, Voyager skill synthesis, and memory ingestion."""
from __future__ import annotations

import asyncio
import logging
import os
from zoneinfo import ZoneInfo

from core.agent_runtime.helpers import _EMPTY_EXECUTION_FALLBACK_MSG
from core.language_policy import resolve_target_language
from core.student_model import (
    evaluate_student_shadow_turn,
    log_student_eval,
    should_run_student_runtime,
)
from core.web_session_memory import format_recent_web_links_for_agent
from knowledge import (
    get_user_style,
    learn_from_gemini_tool_calls,
    store_knowledge_entry,
)
from knowledge.distillation import (
    capture_cascade_escalation,
    capture_regression_from_correction,
    detect_correction_intent,
    record_training_trace,
)
from knowledge.episodic_consolidation import (
    format_persona_rules_for_student,
    record_daily_episode,
)
from knowledge.semantic_memory_graph import ingest_semantic_memory_event
from knowledge.text_utils import is_personal_or_contextual_query


async def run_post_turn_learning(
    *,
    user_id: int,
    tz: ZoneInfo,
    trimmed_msg: str,
    user_first_name: str,
    clean_reply: str,
    model_name: str,
    routing_mode: str,
    served_by_student: bool,
    system_instruction: str,
    tools: list,
    tool_tracker: dict,
    history: list[dict],
    cascade_escalation_info: dict | None,
    media_bytes: bytes | None,
    media_mime_type: str | None,
    is_image: bool,
) -> int | None:
    """Execute background shadow eval, flywheel capture, KB storage, skill distillation & semantic memory ingestion."""
    import core.agent as _agent_mod

    _rec_trace = getattr(_agent_mod, "record_training_trace", record_training_trace)

    # 1. Non-blocking Student Shadow Mode evaluation (opt-in in prod via STUDENT_SHADOW_EVAL=1 so ZeroGPU doesn't download 15GB on every turn)
    from core.student.inference import _ORIG_ASK_STRUCTURED, ask_student_model_structured

    _shadow_opt_in = (
        os.getenv("STUDENT_SHADOW_EVAL", "").strip().lower() in ("1", "true", "yes", "on")
        or ask_student_model_structured is not _ORIG_ASK_STRUCTURED
    )
    if (
        _shadow_opt_in
        and not served_by_student
        and routing_mode == "shadow"
        and not media_bytes
        and trimmed_msg
        and should_run_student_runtime()
    ):
        async def _bg_shadow_eval() -> None:
            try:
                u_style = await get_user_style(user_id)
                lang_dec = resolve_target_language(
                    trimmed_msg, has_image=False, stored_dialect=u_style.get("dialect", "ar_eg")
                )
                p_rules = await format_persona_rules_for_student(user_id)
                await evaluate_student_shadow_turn(
                    user_prompt=trimmed_msg,
                    system_prompt=system_instruction,
                    tools=tools,
                    teacher_model=model_name,
                    teacher_tools=list(tool_tracker["calls"]),
                    history_messages=history,
                    target_lang=lang_dec["target"],
                    persona_rules=p_rules,
                    teacher_reply=clean_reply,
                    user_id=user_id,
                )
            except Exception:
                logging.debug("Shadow evaluation background task skipped", exc_info=True)

        try:
            asyncio.create_task(_bg_shadow_eval())
        except RuntimeError:
            pass

    # 2. Flywheel regression capture, KB storage & Voyager skill distillation
    learned_cache_id: int | None = None
    if (
        not media_bytes
        and trimmed_msg
        and clean_reply not in ("__SILENT__", _EMPTY_EXECUTION_FALLBACK_MSG)
    ):
        active_web_ctx = format_recent_web_links_for_agent(user_id, user_query=trimmed_msg, limit=3)
        trace_hint = f"ctx:{active_web_ctx[:320]}" if active_web_ctx else ""
        captured_regression = False

        if not clean_reply.startswith("⚠️") and detect_correction_intent(trimmed_msg):
            try:
                prev_wrong_reply = ""
                prev_user_query = ""
                for idx in range(len(history) - 1, -1, -1):
                    m = history[idx]
                    if not prev_wrong_reply and m.get("role") == "model":
                        prev_wrong_reply = str(m.get("content") or "")
                    elif prev_wrong_reply and m.get("role") == "user":
                        prev_user_query = str(m.get("content") or "")
                        break
                cap_res = await capture_regression_from_correction(
                    user_id=user_id,
                    correction_msg=trimmed_msg,
                    original_query=prev_user_query,
                    wrong_assistant_reply=prev_wrong_reply,
                    fixed_assistant_reply=clean_reply,
                    fixed_tool_calls=tool_tracker["calls"],
                    system_hint=active_web_ctx[:350],
                    model_name=model_name,
                )
                captured_regression = bool(cap_res and cap_res.get("trace_saved"))
            except Exception:
                logging.debug("Auto-regression capture skipped", exc_info=True)

        if not served_by_student and cascade_escalation_info is not None and not clean_reply.startswith("⚠️"):
            try:
                await log_student_eval(
                    mode="cascade_escalated",
                    user_prompt=trimmed_msg,
                    teacher_model=model_name,
                    teacher_tools=list(tool_tracker["calls"]),
                    student_tools=[],
                    student_reply=cascade_escalation_info.get("student_raw", ""),
                    score_dict={
                        "score": float(cascade_escalation_info.get("confidence", 0.0)),
                        "tool_match": 0,
                        "lang_match": 1,
                        "clean_ok": 0,
                        "reason": cascade_escalation_info.get("reason", "low_confidence"),
                    },
                    latency_ms=int(cascade_escalation_info.get("latency_ms", 0)),
                    confidence=float(cascade_escalation_info.get("confidence", 0.0)),
                    escalated=True,
                )
                esc_res = await capture_cascade_escalation(
                    user_id=user_id,
                    user_prompt=trimmed_msg,
                    cloud_reply=clean_reply,
                    cloud_tool_calls=tool_tracker["calls"],
                    student_confidence=float(cascade_escalation_info.get("confidence", 0.0)),
                    escalation_reason=str(cascade_escalation_info.get("reason") or "low_confidence"),
                    student_raw_output=str(cascade_escalation_info.get("student_raw") or ""),
                    system_hint=active_web_ctx[:320],
                    model_name=model_name,
                )
                if esc_res and esc_res.get("trace_saved"):
                    captured_regression = True
            except Exception:
                logging.debug("Cascade escalation flywheel capture skipped", exc_info=True)

        if not served_by_student and not captured_regression:
            if not tool_tracker["calls"]:
                if not is_personal_or_contextual_query(trimmed_msg) and not clean_reply.startswith("⚠️"):
                    learned_cache_id = await store_knowledge_entry(
                        trimmed_msg, clean_reply, user_first_name=user_first_name
                    )
                await _rec_trace(
                    source="gemini_chat",
                    user_prompt=trimmed_msg,
                    assistant_reply=clean_reply,
                    model_name=model_name,
                    system_hint=trace_hint,
                )
            else:
                await _rec_trace(
                    source="gemini_tool",
                    user_prompt=trimmed_msg,
                    assistant_reply=clean_reply,
                    tool_calls=tool_tracker["calls"],
                    model_name=model_name,
                    system_hint=trace_hint,
                )
                if len(tool_tracker["calls"]) == 1:
                    await learn_from_gemini_tool_calls(trimmed_msg, tool_tracker["calls"])
                elif len(tool_tracker["calls"]) >= 2:
                    try:
                        from core.skills import distill_skill_from_turn

                        await distill_skill_from_turn(
                            user_id=user_id,
                            user_query=trimmed_msg,
                            tool_calls=tool_tracker["calls"],
                            final_reply=clean_reply,
                        )
                    except Exception:
                        logging.debug("Skill distillation skipped", exc_info=True)

    # 3. Semantic memory graph & episodic dream buffer ingestion
    if (trimmed_msg or media_bytes) and clean_reply not in ("__SILENT__", _EMPTY_EXECUTION_FALLBACK_MSG) and not clean_reply.startswith("⚠️"):
        try:
            if media_mime_type == "application/pdf":
                sem_src = "pdf"
            elif is_image:
                sem_src = "photo"
            elif media_bytes:
                sem_src = "doc"
            else:
                sem_src = "chat"
            await ingest_semantic_memory_event(
                user_id=user_id,
                source_type=sem_src,
                raw_text=trimmed_msg or f"[{sem_src}]",
                assistant_reply=clean_reply,
                tz=tz,
            )
            if trimmed_msg:
                await record_daily_episode(user_id, "chat_user", trimmed_msg, tz=tz)
                await record_daily_episode(user_id, "chat_assistant", clean_reply[:400], tz=tz)
        except Exception:
            logging.debug("Semantic/episodic memory ingestion skipped", exc_info=True)

    return learned_cache_id


__all__ = ["run_post_turn_learning"]
