"""Main AI Agent execution loop: Voyager fast-path, Student Cascade, Gemini AFC, Guards, and Distillation."""
from __future__ import annotations

import asyncio
import logging
import os
import re
import time as _time
from zoneinfo import ZoneInfo
from aiogram import Bot
from google.genai import types

from core.agent_runtime.context_builder import (
    _build_dynamic_system_prompt,
    _is_compound_request,
    _should_inject_web_session_context,
)
from core.agent_runtime.distill_hooks import run_post_turn_learning
from core.agent_runtime.helpers import (
    _EMPTY_EXECUTION_FALLBACK_MSG,
    _clean_telegram_text,
    _extract_response_text,
    _is_model_not_found_error,
    _is_transient_model_error,
    get_agent_model_chain,
    get_ai_semaphore,
    get_genai_client,
    mark_model_quota_exhausted,
    resolve_agent_reply,
    select_smart_model_for_turn,
    send_chat_message_maybe_streaming,
)
from core.agent_runtime.groq_fallback import run_groq_tool_fallback, run_openrouter_tool_fallback
from core.agent_runtime.model_config import (
    build_gemini_generation_config,
    compute_output_token_budget,
    response_was_token_starved,
)
from core.agent_runtime.post_processors import (
    CLAIM_WITHOUT_TOOL_KWS,
    LIVE_WEB_TOOLS,
    run_post_generation_guards,
)
from core.db import get_recent_messages
from core.groq_client import groq_chat_sync
from core.language_policy import is_unexpected_english_drift, resolve_target_language
from core.progress_tracker import LiveProgressTracker
from core.student_model import (
    DEFAULT_CONFIDENCE_THRESHOLD,
    LORA_REPO as STUDENT_LORA_REPO,
    execute_student_agent_turn,
    get_effective_student_routing_mode,
    is_student_hybrid_eligible,
    is_student_live_serving_enabled,
    log_student_eval,
    score_shadow_comparison,
)
from core.tools import build_user_tools
from core.web_session_memory import has_active_web_session
from features.live_article_reader import is_factual_followup_question
from features.live_search_engines import needs_live_web_grounding
from features.photo_workflows import build_photo_workflow_prompt
from features.vision_screen_agent import remember_last_screen_image
from knowledge import get_user_style
from knowledge.episodic_consolidation import (
    format_persona_rules_for_student,
    record_daily_episode,
)


_REMINDER_INTENT_RE = re.compile(
    r"(?:فكرني|تفكرني|ذكرني|تذكرني|نبهني|تنبهني|صحيني|تصحيني|ابعتلي\s+اشعار|"
    r"متنساش\s+تقولي|قولي\s+لما|اضبط\s+تذكير|اعمل\s+تذكير|"
    r"\b(?:remind\s+me|wake\s+me|ping\s+me|alert\s+me|notify\s+me)\b)",
    re.IGNORECASE,
)
_REMINDER_TIME_RE = re.compile(
    r"(?:بعد\s+(?:\d+|نص|ربع|تلت|ساع|دقيق|دقايق|شوي)|كمان\s+(?:\d+|نص|ربع|ساع|دقيق|دقايق)|"
    r"الساع[ةه]\s*\d|بكر[ةه]|النهارد[ةه]\s+(?:بالليل|المغرب|العشا|الضهر|العصر)|"
    r"الصبح|بالليل|\b(?:in\s+\d+\s*(?:min|minute|minutes|hr|hour|hours)|at\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)?|tomorrow)\b)",
    re.IGNORECASE,
)
_GOAL_WATCH_SUBJECT_RE = re.compile(
    r"(?:مشاريع|مشروع|شغل|فرص|وظايف|وظائف|سعر|اسعار|تخفيض|عرض|عروض|خبر|اخبار|تحديث|راقبلي|تابعلي|"
    r"\b(?:job|jobs|project|freelance|price|deal|offer|discount|stock|release)\b)",
    re.IGNORECASE,
)
_GOAL_WATCH_COND_RE = re.compile(
    r"(?:لو\s+|لما\s+(?:تلاقي|ينزل|يتغير|يقل|يوصل)|اول\s+ما|أول\s+ما|ملقتش|ملقيتش|"
    r"راقب|تابع|غير\s+كده|بلاش\s+تبعتلي|لو\s+لقيت|"
    r"\b(?:if\s+you\s+find|when\s+it\s+drops|watch\s+for|monitor|notify\s+me\s+when|alert\s+me\s+if)\b)",
    re.IGNORECASE,
)


def _detect_explicit_turn_requirements(
    trimmed_msg: str,
    history: list[dict],
    has_media: bool,
) -> tuple[bool, bool, bool]:
    """Detect whether the turn explicitly demands a reminder tool, conditional goal watch, or live web fact."""
    # Never hijack long study/custom prompts or uploaded documents with short-command regexes!
    if len(trimmed_msg) > 500 or "[محتوى الملف المرفق:" in trimmed_msg:
        return False, False, False
    explicit_timed_reminder = bool(
        _REMINDER_INTENT_RE.search(trimmed_msg) and _REMINDER_TIME_RE.search(trimmed_msg)
    )
    explicit_goal_watch = bool(
        _GOAL_WATCH_SUBJECT_RE.search(trimmed_msg) and _GOAL_WATCH_COND_RE.search(trimmed_msg)
    )
    needs_live_web_fact = (not has_media) and (
        needs_live_web_grounding(trimmed_msg) or is_factual_followup_question(trimmed_msg, history)
    )
    return explicit_timed_reminder, explicit_goal_watch, needs_live_web_fact


async def run_agent(
    bot: Bot,
    user_id: int,
    chat_id: int,
    user_message: str = "",
    user_first_name: str = "",
    media_bytes: bytes | None = None,
    media_mime_type: str | None = None,
    history_override: list[dict] | None = None,
    on_stream_chunk=None,
    video_refs: list[dict] | None = None,
) -> tuple[str, int | None]:
    """Run agent (with optional Student Shadow/Hybrid/Primary routing) and distill new knowledge.
    Returns (clean_reply, optional_kb_cache_id_for_voting)."""
    tz = ZoneInfo(os.getenv("DEFAULT_TIMEZONE", "Africa/Cairo"))
    max_input_chars = int(os.getenv("MAX_INPUT_CHARS", "40000"))
    configured_max_tokens = int(os.getenv("MAX_OUTPUT_TOKENS", "4096") or "4096")

    trimmed_msg = user_message.strip()[:max_input_chars]
    is_long_doc_or_prompt = len(trimmed_msg) > 600 or "[محتوى الملف المرفق:" in trimmed_msg
    is_compound = _is_compound_request(trimmed_msg) or is_long_doc_or_prompt
    max_output_tokens = compute_output_token_budget(configured_max_tokens, is_compound=is_compound)
    if is_long_doc_or_prompt:
        max_output_tokens = max(max_output_tokens, 8192)

    is_image = bool(media_bytes and media_mime_type and media_mime_type.startswith("image/"))
    if is_image and media_bytes:
        remember_last_screen_image(user_id, media_bytes, media_mime_type or "image/jpeg")

    import core.agent as _agent_mod

    _types = getattr(_agent_mod, "types", types)
    _build_sys = getattr(_agent_mod, "_build_dynamic_system_prompt", _build_dynamic_system_prompt)
    _build_tools = getattr(_agent_mod, "build_user_tools", build_user_tools)
    _get_client = getattr(_agent_mod, "get_genai_client", get_genai_client)
    _groq_chat = getattr(_agent_mod, "groq_chat_sync", groq_chat_sync)
    _aio = getattr(_agent_mod, "asyncio", asyncio)

    if history_override is not None:
        history = [
            {
                "role": "user" if str(m.get("role", "")).lower() == "user" else "model",
                "content": str(m.get("content") or "")[:4000],
            }
            for m in history_override[-14:]
            if isinstance(m, dict) and str(m.get("content") or "").strip()
        ]
    else:
        history = await get_recent_messages(user_id, limit=14)
    try:
        system_instruction = await _build_sys(
            user_id,
            tz,
            user_first_name=user_first_name,
            user_query=trimmed_msg,
            has_image=is_image,
            recent_history=history[-6:],
        )
    except TypeError:
        system_instruction = await _build_sys(
            user_id,
            tz,
            user_first_name=user_first_name,
            user_query=trimmed_msg,
            has_image=is_image,
        )
    tool_tracker: dict = {"called": False, "calls": []}
    turn_started_at = _time.time()
    progress = LiveProgressTracker(bot, chat_id)
    try:
        tools = _build_tools(
            bot,
            user_id,
            chat_id,
            tz,
            tool_tracker,
            user_message=trimmed_msg,
            has_media=bool(media_bytes),
            progress_tracker=progress,
            recent_history=history[-6:],
        )
    except TypeError:
        tools = _build_tools(
            bot,
            user_id,
            chat_id,
            tz,
            tool_tracker,
            user_message=trimmed_msg,
            has_media=bool(media_bytes),
            progress_tracker=progress,
        )

    # 1. Voyager-Style Skill Fast Path: replay proven multi-step distilled skills directly in Python (~1s, $0)
    if not media_bytes and trimmed_msg and tools:
        try:
            from core.skills import try_execute_matching_skill

            skill_res = await try_execute_matching_skill(user_id, trimmed_msg, tools)
            if skill_res and skill_res.get("ok") and skill_res.get("reply"):
                await progress.finish_all(delete_message=True)
                clean_sk = str(skill_res["reply"]).strip()
                await record_daily_episode(user_id, "chat_user", trimmed_msg, tz=tz)
                await record_daily_episode(user_id, "chat_assistant", clean_sk[:400], tz=tz)
                return clean_sk, None
        except Exception:
            logging.debug("Synthesized skill fast-path skipped", exc_info=True)

    routing_mode = await get_effective_student_routing_mode()
    if routing_mode in ("cascade", "hybrid", "primary") and not is_student_live_serving_enabled():
        routing_mode = "shadow"

    model_name = select_smart_model_for_turn(
        trimmed_msg,
        is_compound=is_compound,
        has_media=bool(media_bytes),
    )

    sem = get_ai_semaphore()
    clean_reply = _EMPTY_EXECUTION_FALLBACK_MSG
    served_by_student = False
    explicit_timed_reminder_req, explicit_goal_watch_req, needs_live_web_fact = (
        _detect_explicit_turn_requirements(trimmed_msg, history, has_media=bool(media_bytes))
    )
    cascade_escalation_info: dict | None = None

    try:
        async with sem:
            # 2. Optional Local Student Model Cascade / Hybrid / Primary Path
            if (
                not media_bytes
                and trimmed_msg
                and routing_mode in ("cascade", "hybrid", "primary")
                and (
                    routing_mode in ("cascade", "primary")
                    or is_student_hybrid_eligible(
                        trimmed_msg,
                        has_media=False,
                        active_web=has_active_web_session(user_id) and _should_inject_web_session_context(trimmed_msg),
                    )
                )
            ):
                st_t0 = _time.perf_counter()
                try:
                    student_persona_sec = await format_persona_rules_for_student(user_id)
                except Exception:
                    student_persona_sec = ""
                st_res = await execute_student_agent_turn(
                    user_prompt=trimmed_msg,
                    system_prompt=system_instruction,
                    tools=tools,
                    history_messages=history,
                    min_confidence=DEFAULT_CONFIDENCE_THRESHOLD,
                    require_confidence=True,
                    persona_rules=student_persona_sec,
                )
                st_latency_ms = int((_time.perf_counter() - st_t0) * 1000)
                if st_res.get("ok"):
                    st_reply = st_res["reply"]
                    st_clean = "__SILENT__" if st_reply == "__SILENT__" else _clean_telegram_text(st_reply)
                    st_called_live_web = any(c.get("name") in LIVE_WEB_TOOLS for c in tool_tracker["calls"])
                    st_claimed_without_tool = (
                        not tool_tracker["calls"]
                        and (explicit_timed_reminder_req or any(k in st_clean.lower() for k in CLAIM_WITHOUT_TOOL_KWS))
                    ) or (needs_live_web_fact and not st_called_live_web)
                    if not st_claimed_without_tool:
                        clean_reply = st_clean
                        model_name = f"student:{STUDENT_LORA_REPO}"
                        served_by_student = True
                        user_style_st = await get_user_style(user_id)
                        lang_st = resolve_target_language(
                            trimmed_msg, has_image=False, stored_dialect=user_style_st.get("dialect", "ar_eg")
                        )
                        if is_unexpected_english_drift(clean_reply, lang_st):
                            try:
                                ar_st = await _aio.to_thread(
                                    _groq_chat,
                                    f"Rewrite this response clearly in natural Arabic. Keep technical terms, URLs, and numbers intact. Output ONLY the Arabic text:\n\n{clean_reply}",
                                    system_prompt="You are a precise Arabic translator and editor. Output ONLY the natural Arabic version without markdown asterisks.",
                                    temperature=0.2,
                                    max_tokens=max_output_tokens,
                                    record_trace=False,
                                ) or ""
                                if ar_st and not is_unexpected_english_drift(ar_st, lang_st):
                                    clean_reply = _clean_telegram_text(ar_st)
                            except Exception:
                                pass
                        st_score = score_shadow_comparison(
                            user_prompt=trimmed_msg,
                            teacher_tools=st_res.get("tool_calls") or [],
                            student_calls=st_res.get("tool_calls") or [],
                            student_reply="" if clean_reply == "__SILENT__" else clean_reply,
                            target_lang=lang_st["target"],
                        )
                        await log_student_eval(
                            mode=routing_mode,
                            user_prompt=trimmed_msg,
                            teacher_model=model_name,
                            teacher_tools=st_res.get("tool_calls") or [],
                            student_tools=st_res.get("tool_calls") or [],
                            student_reply="" if clean_reply == "__SILENT__" else clean_reply,
                            score_dict=st_score,
                            latency_ms=st_latency_ms,
                            confidence=float(st_res.get("confidence", 1.0)),
                            escalated=False,
                        )
                    else:
                        cascade_escalation_info = {
                            "confidence": min(float(st_res.get("confidence", 0.5)), 0.45),
                            "reason": "claimed_without_tool",
                            "student_raw": str(st_res.get("raw") or st_clean)[:400],
                            "latency_ms": st_latency_ms,
                        }
                elif st_res.get("escalated") and st_res.get("reason") != "runtime_unavailable":
                    cascade_escalation_info = {
                        "confidence": float(st_res.get("confidence", 0.0)),
                        "reason": str(st_res.get("reason") or "low_confidence"),
                        "student_raw": str(st_res.get("raw") or "")[:400],
                        "latency_ms": st_latency_ms,
                    }

            # 3. Cloud Gemini AFC Execution + Model-Aware Config + Starvation Recovery + DB-Safe Groq Fallback
            chat = None
            raw_text = ""
            last_exc: Exception | None = None

            if not served_by_student:
                active_videos = [v for v in (video_refs or []) if isinstance(v, dict) and v.get("file_uri")]
                vid_api_key = str(active_videos[-1].get("api_key") or "") if active_videos else ""
                if vid_api_key:
                    from core.api_key_pool import make_genai_client
                    client = make_genai_client(vid_api_key)
                else:
                    client = _get_client()
                chat_history = [
                    _types.Content(
                        role="user" if m["role"] == "user" else "model",
                        parts=[_types.Part.from_text(text=m["content"])],
                    )
                    for m in history
                ]
                message_parts: list = []
                for vr in active_videos:
                    message_parts.append(
                        _types.Part.from_uri(
                            file_uri=str(vr["file_uri"]),
                            mime_type=str(vr.get("mime_type") or "video/mp4"),
                        )
                    )
                if media_bytes and media_mime_type:
                    message_parts.append(_types.Part.from_bytes(data=media_bytes, mime_type=media_mime_type))
                if is_image:
                    message_parts.append(_types.Part.from_text(text=build_photo_workflow_prompt(trimmed_msg)))
                elif trimmed_msg:
                    prompt_body = trimmed_msg
                    if active_videos:
                        prompt_body += "\n\n(ملاحظة: الفيديوهات المرفقة متاحة صوتاً وصورة؛ أجب مباشرة على طلب المستخدم، ويمكنك ذكر التوقيتات بصيغة [MM:SS] عندما تكون مفيدة للإجابة.)"
                    message_parts.append(_types.Part.from_text(text=prompt_body))
                elif active_videos:
                    message_parts.append(_types.Part.from_text(text="حلّل الفيديو المرفق صوتاً وصورة ووضّح أهم ما فيه مع ذكر التوقيتات [MM:SS] عند الحاجة."))
                elif media_bytes:
                    prompt_hint = (
                        "اسمع الرسالة الصوتية دي كويس ورد عليها بشكل طبيعي ومختصر، ولو فيها طلب نفذه فوراً."
                        if (media_mime_type and media_mime_type.startswith("audio/"))
                        else build_photo_workflow_prompt("")
                    )
                    message_parts.append(_types.Part.from_text(text=prompt_hint))

                model_chain = get_agent_model_chain(model_name)
                active_model = model_chain[0]
                expanded_all_tools = False
                for idx, candidate_model in enumerate(model_chain):
                    max_attempts = 2 if idx == 0 else 1
                    attempt = 0
                    while attempt < max_attempts:
                        try:
                            from core.media_video_ingest import should_use_low_media_resolution
                            vid_res = "LOW" if should_use_low_media_resolution(active_videos) else ""
                            gen_config = build_gemini_generation_config(
                                _types,
                                candidate_model,
                                system_instruction,
                                tools,
                                max_output_tokens=max_output_tokens,
                                is_compound=is_compound,
                                media_resolution=vid_res,
                            )
                            chat = client.aio.chats.create(
                                model=candidate_model,
                                history=chat_history,
                                config=gen_config,
                            )
                            from core.agent_runtime.helpers import compute_adaptive_turn_timeout

                            chat_timeout = compute_adaptive_turn_timeout(
                                trimmed_msg,
                                has_media=bool(media_bytes or active_videos),
                                is_long_doc=is_long_doc_or_prompt,
                            )
                            response, raw_text = await asyncio.wait_for(
                                send_chat_message_maybe_streaming(chat, message_parts, on_stream_chunk),
                                timeout=chat_timeout,
                            )

                            # Auto-recover when thinking tokens exhausted max_output_tokens before producing visible text
                            if not tool_tracker["calls"] and response_was_token_starved(response, raw_text):
                                logging.warning(
                                    "Gemini model %s starved visible output on thinking tokens; retrying with boosted budget & LOW thinking.",
                                    candidate_model,
                                )
                                boosted_tokens = compute_output_token_budget(configured_max_tokens, retry_boost=True)
                                chat = client.aio.chats.create(
                                    model=candidate_model,
                                    history=chat_history,
                                    config=build_gemini_generation_config(
                                        _types,
                                        candidate_model,
                                        system_instruction,
                                        tools,
                                        max_output_tokens=boosted_tokens,
                                        is_compound=False,
                                        relax_thinking=True,
                                    ),
                                )
                                response = await chat.send_message(message_parts)
                                raw_text = _extract_response_text(response)

                            active_model = candidate_model
                            last_exc = None
                            break
                        except KeyError as missing_tool_err:
                            last_exc = missing_tool_err
                            if not expanded_all_tools:
                                logging.warning(
                                    "Gemini AFC called filtered-out tool %s; auto-retrying with full toolset.",
                                    missing_tool_err,
                                )
                                expanded_all_tools = True
                                try:
                                    tools = _build_tools(
                                        bot,
                                        user_id,
                                        chat_id,
                                        tz,
                                        tool_tracker,
                                        user_message="",
                                        has_media=bool(media_bytes),
                                        progress_tracker=progress,
                                        include_all_tools=True,
                                    )
                                except TypeError:
                                    tools = _build_tools(
                                        bot,
                                        user_id,
                                        chat_id,
                                        tz,
                                        tool_tracker,
                                        user_message="",
                                        has_media=bool(media_bytes),
                                        progress_tracker=progress,
                                    )
                                continue
                            raise
                        except Exception as exc:
                            last_exc = exc
                            if _is_transient_model_error(exc):
                                logging.warning(
                                    "Gemini model %s transient error (attempt %d/%d): %s",
                                    candidate_model,
                                    attempt + 1,
                                    max_attempts,
                                    str(exc)[:180],
                                )
                                if "429" in str(exc) or "RESOURCE_EXHAUSTED" in str(exc).upper():
                                    mark_model_quota_exhausted(candidate_model)
                                    break
                                attempt += 1
                                if attempt < max_attempts:
                                    await _aio.sleep(1.2 * attempt)
                                    continue
                                break
                            if idx > 0 and _is_model_not_found_error(exc):
                                logging.warning("Fallback Gemini model %s not available; trying next.", candidate_model)
                                break
                            raise
                    if last_exc is None:
                        break

                # Tool-capable + DB-truth-preserving Groq -> OpenRouter fallback whenever Gemini cannot answer
                if last_exc is not None:
                    if not media_bytes and trimmed_msg:
                        fb_reply, fb_model_lbl = await run_groq_tool_fallback(
                            user_message=trimmed_msg,
                            history=history,
                            system_instruction=system_instruction,
                            tools=tools,
                            tool_tracker=tool_tracker,
                            max_output_tokens=max_output_tokens,
                        )
                        if not fb_reply:
                            fb_reply, fb_model_lbl = await run_openrouter_tool_fallback(
                                user_message=trimmed_msg,
                                history=history,
                                system_instruction=system_instruction,
                                tools=tools,
                                tool_tracker=tool_tracker,
                                max_output_tokens=max_output_tokens,
                            )
                        if fb_reply:
                            logging.warning(
                                "All Gemini models unavailable; answered cleanly via %s (tools_called=%d).",
                                fb_model_lbl,
                                len(tool_tracker["calls"]),
                            )
                            raw_text = fb_reply
                            active_model = fb_model_lbl
                            last_exc = None
                            chat = None
                    if last_exc is not None:
                        raise last_exc

                model_name = active_model

                # Empty-reply recovery
                resolved, needs_retry = resolve_agent_reply(raw_text, tool_tracker["calls"])
                if needs_retry and chat is not None:
                    try:
                        retry_resp = await chat.send_message(
                            "SYSTEM: Your previous turn produced empty text without calling any tool. "
                            "Execute the exact tool matching the user's latest request right now (or answer directly in the user's language). "
                            "NEVER mention system glitches, internal tools, or unrelated features."
                        )
                        retry_text = _extract_response_text(retry_resp)
                        resolved, still_empty = resolve_agent_reply(retry_text, tool_tracker["calls"])
                        if still_empty:
                            resolved = _EMPTY_EXECUTION_FALLBACK_MSG
                    except Exception:
                        resolved = _EMPTY_EXECUTION_FALLBACK_MSG
                elif needs_retry:
                    resolved = _EMPTY_EXECUTION_FALLBACK_MSG

                clean_reply = (
                    "__SILENT__"
                    if resolved == "__SILENT__"
                    else _clean_telegram_text(resolved, preserve_markdown=is_long_doc_or_prompt)
                )

                # 4. Post-Generation Verification, Grounding, Language & Critic Refinement Guards
                clean_reply = await run_post_generation_guards(
                    chat=chat,
                    user_id=user_id,
                    trimmed_msg=trimmed_msg,
                    clean_reply=clean_reply,
                    history=history,
                    tools=tools,
                    tool_tracker=tool_tracker,
                    is_image=is_image,
                    max_output_tokens=max_output_tokens,
                    explicit_timed_reminder_req=explicit_timed_reminder_req,
                    explicit_goal_watch_req=explicit_goal_watch_req,
                    needs_live_web_fact=needs_live_web_fact,
                )

                # Deterministic guarantee: if user explicitly requested a website screenshot and LLM skipped it
                try:
                    from features.lexmount_agent_tool import maybe_fulfill_missed_screenshot

                    await maybe_fulfill_missed_screenshot(
                        user_id, trimmed_msg, turn_started_at, bot=bot, chat_id=chat_id, history=history
                    )
                except Exception:
                    pass
    finally:
        await progress.finish_all(delete_message=True)

    # 5. Post-Turn Shadow Evaluation, LoRA Flywheel, Voyager Skills & Semantic Memory Ingestion
    learned_cache_id = await run_post_turn_learning(
        user_id=user_id,
        tz=tz,
        trimmed_msg=trimmed_msg,
        user_first_name=user_first_name,
        clean_reply=clean_reply,
        model_name=model_name,
        routing_mode=routing_mode,
        served_by_student=served_by_student,
        system_instruction=system_instruction,
        tools=tools,
        tool_tracker=tool_tracker,
        history=history,
        cascade_escalation_info=cascade_escalation_info,
        media_bytes=media_bytes,
        media_mime_type=media_mime_type,
        is_image=is_image,
    )
    return clean_reply, learned_cache_id