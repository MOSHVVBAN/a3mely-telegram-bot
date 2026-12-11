"""Main AI Agent execution loop: Voyager fast-path, Student Cascade, Gemini AFC, Critic Loop, and Distillation."""
from __future__ import annotations

import asyncio
import logging
import os
from zoneinfo import ZoneInfo
from aiogram import Bot
from google.genai import types

from core.agent_runtime.context_builder import (
    _build_dynamic_system_prompt,
    _should_inject_web_session_context,
)
from core.agent_runtime.helpers import (
    _EMPTY_EXECUTION_FALLBACK_MSG,
    _clean_telegram_text,
    _extract_response_text,
    _is_model_not_found_error,
    _is_transient_model_error,
    get_agent_model_chain,
    get_ai_semaphore,
    get_genai_client,
    resolve_agent_reply,
)
from core.critic_loop import (
    critique_and_refine_output,
    detect_critic_task_type,
    detect_reply_intent_mismatch,
)
from core.db import get_recent_messages
from core.groq_client import groq_chat_sync
from core.language_policy import (
    is_unexpected_english_drift,
    resolve_target_language,
    strip_unrequested_search_urls,
    user_explicitly_requested_links,
)
from core.progress_tracker import LiveProgressTracker
from core.student_model import (
    DEFAULT_CONFIDENCE_THRESHOLD,
    LORA_REPO as STUDENT_LORA_REPO,
    evaluate_student_shadow_turn,
    execute_student_agent_turn,
    get_effective_student_routing_mode,
    is_student_hybrid_eligible,
    is_student_live_serving_enabled,
    log_student_eval,
    score_shadow_comparison,
    should_run_student_runtime,
)
from core.tools import build_user_tools
from core.web_session_memory import format_recent_web_links_for_agent, has_active_web_session
from features.photo_workflows import build_photo_workflow_prompt
from features.vision_screen_agent import remember_last_screen_image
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


async def run_agent(
    bot: Bot,
    user_id: int,
    chat_id: int,
    user_message: str = "",
    user_first_name: str = "",
    media_bytes: bytes | None = None,
    media_mime_type: str | None = None,
) -> tuple[str, int | None]:
    """Run agent (with optional Student Shadow/Hybrid/Primary routing) and distill new knowledge.
    Returns (clean_reply, optional_kb_cache_id_for_voting)."""
    tz = ZoneInfo(os.getenv("DEFAULT_TIMEZONE", "Africa/Cairo"))
    max_input_chars = int(os.getenv("MAX_INPUT_CHARS", "12000"))
    configured_max_tokens = int(os.getenv("MAX_OUTPUT_TOKENS", "2048") or "2048")
    max_output_tokens = max(configured_max_tokens, 2048)

    trimmed_msg = user_message.strip()[:max_input_chars]
    is_image = bool(media_bytes and media_mime_type and media_mime_type.startswith("image/"))
    if is_image and media_bytes:
        remember_last_screen_image(user_id, media_bytes, media_mime_type or "image/jpeg")
    import core.agent as _agent_mod

    _types = getattr(_agent_mod, "types", types)
    _build_sys = getattr(_agent_mod, "_build_dynamic_system_prompt", _build_dynamic_system_prompt)
    _build_tools = getattr(_agent_mod, "build_user_tools", build_user_tools)
    _get_client = getattr(_agent_mod, "get_genai_client", get_genai_client)
    _groq_chat = getattr(_agent_mod, "groq_chat_sync", groq_chat_sync)
    _rec_trace = getattr(_agent_mod, "record_training_trace", record_training_trace)
    _aio = getattr(_agent_mod, "asyncio", asyncio)

    system_instruction = await _build_sys(
        user_id,
        tz,
        user_first_name=user_first_name,
        user_query=trimmed_msg,
        has_image=is_image,
    )
    tool_tracker: dict = {"called": False, "calls": []}
    progress = LiveProgressTracker(bot, chat_id)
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

    # Voyager-Style Skill Fast Path: replay a proven multi-step distilled skill directly in Python (~1s, $0 Cloud LLM)!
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

    history = await get_recent_messages(user_id, limit=14)
    routing_mode = await get_effective_student_routing_mode()
    if routing_mode in ("cascade", "hybrid", "primary") and not is_student_live_serving_enabled():
        routing_mode = "shadow"

    model_name = (
        os.getenv("GEMINI_VISION_MODEL", "gemini-3.5-flash-lite")
        if media_bytes
        else os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    )

    sem = get_ai_semaphore()
    clean_reply = _EMPTY_EXECUTION_FALLBACK_MSG
    served_by_student = False
    _CLAIM_KWS = (
        "ظبطت", "ظبطتها", "ظبطتهالك", "ضبطت", "ضبطتها", "عدلت", "منبهك", "المنبه", "الكشاف", "صامت", "قفلت الشاشه", "قفلت الموبايل",
        "هبعتلك تذكير", "هبعتلك رساله", "هبعتلك رسالة", "هبعتلك في الشات", "هبعتلك ف الشات",
        "هيبعتلك", "هيوصل", "هفكرك", "سجلتلك", "سجلت التذكير", "سجلت الهدف", "تم جدولة", "جدولتلك",
        "فعلت الهدف", "فعّلت الهدف", "فعلت المراقبة", "فعّلت المراقبة", "هراقبلك", "راقبتلك", "براقبلك",
        "الهدف الشغال", "الهدف الشغالة", "الأهداف الشغالة", "المهام الشغالة", "المهام المتوقفة",
        "متسجل", "متسجلين", "متسجلة", "متسجله", "شغالين تمام", "من المرة اللي فاتت", "مضبوطة", "مظبوط",
        "فتحته قدامك", "فتحتلك", "بحثتلك", "دورتلك",
        "will remind you", "i'll remind you", "scheduled a reminder", "already scheduled", "opened it for you",
        "بعتلك ال pdf", "بعتلك الملف", "بعتّهولك", "جهزتلك ال pdf", "جهزتلك الملف", "ارسلت الملف",
        "sent the pdf", "generated and sent", "sent you the file",
        "تم تحديث", "تم تعديل", "تم تاجيل", "تم تأجيل", "تم حذف", "تم الغاء", "تم إلغاء",
        "حدثت ميعاد", "عدلت ميعاد", "اجلت كويز", "أجلت كويز", "وبقى الأسبوع", "وبقي الاسبوع",
    )
    _u_low = trimmed_msg.lower()
    _explicit_timed_reminder_req = (
        any(k in _u_low for k in ("فكرني", "تفكرني", "ذكرني", "تذكرني", "نبهني", "تنبهني", "remind me"))
        and any(
            t in _u_low
            for t in ("بعد", "كمان", "دقايق", "دقيقة", "دقيقه", "ساعة", "ساعه", "ساعتين", "الساعة", "الساعه", "بكرة", "بكره", "minutes", "min", "hour", "at ")
        )
    )
    _explicit_goal_watch_req = (
        any(k in _u_low for k in ("مشاريع", "مشروع", "شغل", "فرص", "وظايف", "وظائف", "راقبلي"))
        and any(c in _u_low for c in ("لو ", "ملقتش", "ملقيتش", "راقبلي", "غير كده", "بلاش تبعتلي", "لو لقيت"))
    )
    from features.live_article_reader import (
        build_contextual_search_query,
        detect_speculative_missing_fact_reply,
        is_factual_followup_question,
    )
    from features.live_search_engines import needs_live_web_grounding

    _needs_live_web_fact = (not media_bytes) and (
        needs_live_web_grounding(trimmed_msg) or is_factual_followup_question(trimmed_msg, history)
    )
    _LIVE_WEB_TOOLS = frozenset({
        "web_search",
        "deep_research_web",
        "read_webpage",
        "browse_website_via_phone",
        "compare_product_prices_egypt",
    })
    cascade_escalation_info: dict | None = None
    try:
        async with sem:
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
                import time as _time

                _st_t0 = _time.perf_counter()
                student_persona_sec = ""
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
                _st_latency_ms = int((_time.perf_counter() - _st_t0) * 1000)
                if st_res.get("ok"):
                    st_reply = st_res["reply"]
                    st_clean = "__SILENT__" if st_reply == "__SILENT__" else _clean_telegram_text(st_reply)
                    st_called_live_web = any(c.get("name") in _LIVE_WEB_TOOLS for c in tool_tracker["calls"])
                    st_claimed_without_tool = (
                        not tool_tracker["calls"]
                        and (_explicit_timed_reminder_req or any(k in st_clean.lower() for k in _CLAIM_KWS))
                    ) or (_needs_live_web_fact and not st_called_live_web)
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
                                ar_st = await asyncio.to_thread(
                                    groq_chat_sync,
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
                        _st_score = score_shadow_comparison(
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
                            score_dict=_st_score,
                            latency_ms=_st_latency_ms,
                            confidence=float(st_res.get("confidence", 1.0)),
                            escalated=False,
                        )
                    else:
                        cascade_escalation_info = {
                            "confidence": min(float(st_res.get("confidence", 0.5)), 0.45),
                            "reason": "claimed_without_tool",
                            "student_raw": str(st_res.get("raw") or st_clean)[:400],
                            "latency_ms": _st_latency_ms,
                        }
                elif st_res.get("escalated") and st_res.get("reason") != "runtime_unavailable":
                    cascade_escalation_info = {
                        "confidence": float(st_res.get("confidence", 0.0)),
                        "reason": str(st_res.get("reason") or "low_confidence"),
                        "student_raw": str(st_res.get("raw") or "")[:400],
                        "latency_ms": _st_latency_ms,
                    }

            chat = None
            raw_text = ""
            last_exc: Exception | None = None

            if not served_by_student:
                client = _get_client()
                chat_history = [
                    _types.Content(
                        role="user" if m["role"] == "user" else "model",
                        parts=[_types.Part.from_text(text=m["content"])],
                    )
                    for m in history
                ]
                message_parts: list = []
                if media_bytes and media_mime_type:
                    message_parts.append(_types.Part.from_bytes(data=media_bytes, mime_type=media_mime_type))
                if is_image:
                    message_parts.append(_types.Part.from_text(text=build_photo_workflow_prompt(trimmed_msg)))
                elif trimmed_msg:
                    message_parts.append(_types.Part.from_text(text=trimmed_msg))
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
                            chat = client.aio.chats.create(
                                model=candidate_model,
                                history=chat_history,
                                config=_types.GenerateContentConfig(
                                    system_instruction=system_instruction,
                                    tools=tools,
                                    temperature=0.5,
                                    max_output_tokens=max_output_tokens,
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

                if last_exc is not None:
                    if not media_bytes and trimmed_msg and _is_transient_model_error(last_exc):
                        groq_history = "\n".join(
                            f"{'User' if m['role'] == 'user' else 'Assistant'}: {m['content'][:400]}"
                            for m in history[-6:]
                        )
                        groq_prompt = (
                            f"Recent chat context:\n{groq_history}\n\nLatest user message:\n{trimmed_msg}"
                            if groq_history
                            else trimmed_msg
                        )
                        groq_reply = await asyncio.to_thread(
                            _groq_chat,
                            groq_prompt,
                            system_prompt=system_instruction[:6000],
                            temperature=0.4,
                            max_tokens=max_output_tokens,
                            record_trace=False,
                        )
                        if groq_reply:
                            logging.warning("All Gemini models unavailable; answered cleanly via Groq fallback.")
                            raw_text = groq_reply
                            active_model = "groq-fallback"
                            last_exc = None
                            chat = None
                    if last_exc is not None:
                        raise last_exc

                model_name = active_model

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

                clean_reply = "__SILENT__" if resolved == "__SILENT__" else _clean_telegram_text(resolved)

                _claimed_without_tool = not tool_tracker["calls"] and (
                    _explicit_timed_reminder_req
                    or _explicit_goal_watch_req
                    or any(k in clean_reply.lower() for k in _CLAIM_KWS)
                )
                if _claimed_without_tool:
                    if chat is not None:
                        try:
                            retry_resp = await chat.send_message(
                                "SYSTEM: You claimed in text that a goal/monitoring/reminder/action was set or listed active goals/tasks WITHOUT calling ANY tool! "
                                "NEVER say 'تمام ظبطتها' or invent fake goals/tasks (like CS101/lectures/habits)! "
                                "If the user asked for conditional project monitoring ('لو ملقتش مشاريع... بلاش تبعتلي، غير كده...'), IMMEDIATELY call `manage_autonomous_goal(action='create', ..., send_summary_if_none=False)` RIGHT NOW! "
                                "If the user asked to view active goals/tasks, call `manage_autonomous_goal(action='list')` and report ONLY real rows from `Active Autonomous Goals` / `Open Tasks` (or say honestly there are NONE). "
                                "Otherwise call the exact required tool (`create_reminder`, `read_phone_alarms_and_reminders`, `launch_phone_app_or_action`, `update_exam_or_quiz`), "
                                "then give a brief, natural confirmation in the user's language. "
                                "STRICTLY NEVER mention system glitches, internal tools, or unrelated actions!"
                            )
                            retry_text = _extract_response_text(retry_resp)
                            retry_resolved, still_empty = resolve_agent_reply(retry_text, tool_tracker["calls"])
                            if not still_empty:
                                clean_reply = "__SILENT__" if retry_resolved == "__SILENT__" else _clean_telegram_text(retry_resolved)
                        except Exception:
                            pass
                    elif _explicit_timed_reminder_req or _explicit_goal_watch_req:
                        clean_reply = (
                            "⚠️ حصل ضغط مؤقت على السيرفر فالمهمة/الهدف ماتسجلش فعلياً في قاعدة البيانات دلوقتي — "
                            "ابعتلي الطلب تاني بعد ثواني عشان أسجلهولك فعلياً بأمان."
                        )

                # Universal Live-Fact & Anti-Speculation Grounding Guard:
                # 1) Never let the LLM answer live/follow-up real-world questions without live search.
                # 2) Never let the LLM lazily give up or speculate ("لم تُسرد... وغالباً <اسم قديم>") without a contextual full-article search!
                _called_live_web = any(c.get("name") in _LIVE_WEB_TOOLS for c in tool_tracker["calls"])
                _speculative_or_missing = detect_speculative_missing_fact_reply(clean_reply)
                if _needs_live_web_fact and (not _called_live_web or _speculative_or_missing):
                    _guard_reason = "answered without web search" if not _called_live_web else "speculative/missing-detail reply"
                    logging.warning("Live-fact grounding guard triggered (%s): %s", _guard_reason, trimmed_msg[:80])
                    _ws_fn = next((fn for fn in tools if getattr(fn, "__name__", "") == "web_search"), None)
                    _ctx_query = build_contextual_search_query(trimmed_msg, history) or trimmed_msg[:180]
                    _live_ctx = ""
                    if _ws_fn is not None:
                        try:
                            _live_ctx = await _ws_fn(query=_ctx_query)
                        except Exception:
                            _live_ctx = ""
                    if chat is not None and _live_ctx:
                        try:
                            g_resp = await chat.send_message(
                                "SYSTEM ANTI-STALE-KNOWLEDGE OVERRIDE: Your previous draft either skipped live search or gave up / speculated "
                                "('غالباً' / 'عادةً' / outdated players/names from old training memory!).\n"
                                f"Here are the REAL LIVE full-article excerpts fetched RIGHT NOW for `{_ctx_query}`:\n\n"
                                f"{_live_ctx[:4800]}\n\n"
                                "Rewrite your ENTIRE answer grounded STRICTLY in these dated live facts. "
                                "Extract exact verified details (names, scorers, minutes, numbers, prices, specs) directly from the Full Article Excerpts above. "
                                "Present ONLY the newest updates in crisp, well-organized bullet points in the user's language "
                                "(translate any English headlines into natural Arabic when the user wrote in Arabic), "
                                "DO NOT paste raw URLs/links unless the user explicitly asked for links, "
                                "NEVER speculate with 'غالباً' or mention outdated players/teams/facts from old training data, "
                                "and if a specific detail is genuinely absent from ALL live excerpts, simply state that briefly and honestly without guessing!"
                            )
                            g_text = _extract_response_text(g_resp)
                            g_res, g_empty = resolve_agent_reply(g_text, tool_tracker["calls"])
                            if not g_empty:
                                clean_reply = "__SILENT__" if g_res == "__SILENT__" else _clean_telegram_text(g_res)
                        except Exception:
                            pass
                    elif _live_ctx and not _live_ctx.startswith("LIVE_SEARCH_EMPTY"):
                        try:
                            g_groq = await _aio.to_thread(
                                _groq_chat,
                                f"السؤال: {_ctx_query}\n\nنتائج ومقتطفات المقالات الحية الآن:\n{_live_ctx[:4200]}\n\n"
                                "أجب بشكل منظم ومختصر بالعربي اعتماداً فقط على الحقائق والتفاصيل الدقيقة في المقتطفات أعلاه، "
                                "بدون أي تخمين أو كلمة 'غالباً' أو أسماء من ذاكرة قديمة، بدون روابط أو إنجليزي غير مطلوب، وبدون رموز ماركداون.",
                                system_prompt="You are a sharp Arabic fact-checker & news summarizer. Rely ONLY on the provided full-article excerpts. Zero guessing or speculation. Output clean Egyptian Arabic without raw URLs or markdown asterisks.",
                                temperature=0.15,
                                max_tokens=max_output_tokens,
                                record_trace=False,
                            )
                            if g_groq:
                                clean_reply = _clean_telegram_text(g_groq)
                        except Exception:
                            pass
                    elif _live_ctx.startswith("LIVE_SEARCH_EMPTY"):
                        clean_reply = (
                            "⚠️ معرفتش أجيب نتائج بحث حية دلوقتي للموضوع ده، ومش هخمن معلومات قديمة ممكن تكون اتغيرت — "
                            "جرب تسألني تاني بعد لحظات أو ابعتلي رابط مصدر مباشر أقرأهولك فوراً."
                        )

                _mismatch_code, _mismatch_reason = detect_reply_intent_mismatch(
                    trimmed_msg, clean_reply, tool_calls=tool_tracker["calls"]
                )
                if _mismatch_code:
                    logging.warning(
                        "Intent-coherence guard triggered (%s): %s", _mismatch_code, _mismatch_reason
                    )
                    if chat is not None:
                        try:
                            if _mismatch_code == "web_context_leak_on_goals_query":
                                fix_instr = (
                                    "SYSTEM: Your previous draft went OFF-TOPIC by describing website sections/profile links "
                                    "instead of answering the user's question about their active goals/tasks/radar! "
                                    "IMMEDIATELY call `manage_autonomous_goal(action='list')` and report ONLY the real active goals/radar "
                                    "from SQLite in clear natural Arabic. DO NOT mention Mostaql homepage categories or unrelated links!"
                                )
                            else:
                                fix_instr = (
                                    f"SYSTEM: {_mismatch_reason} "
                                    "IMMEDIATELY call `manage_autonomous_goal(action='create', goal_text=<user's full request>, ...)` "
                                    "preserving EVERY constraint (keywords, platforms, min_budget, min_client_rating, approval card, deadline, market summary / no empty alerts), "
                                    "then confirm naturally summarizing all saved conditions!"
                                )
                            fix_resp = await chat.send_message(fix_instr)
                            fix_text = _extract_response_text(fix_resp)
                            fix_resolved, fix_empty = resolve_agent_reply(fix_text, tool_tracker["calls"])
                            if not fix_empty:
                                clean_reply = "__SILENT__" if fix_resolved == "__SILENT__" else _clean_telegram_text(fix_resolved)
                        except Exception:
                            pass

                    _still_bad, _ = detect_reply_intent_mismatch(
                        trimmed_msg, clean_reply, tool_calls=tool_tracker["calls"]
                    )
                    if _still_bad == "web_context_leak_on_goals_query":
                        try:
                            from features.goal_agent import list_autonomous_goals

                            clean_reply = _clean_telegram_text(await list_autonomous_goals(user_id))
                        except Exception:
                            pass

                # Raw-Tool-Envelope Leak Guard: NEVER let internal search headers leak raw to the user!
                if any(
                    mk in clean_reply
                    for mk in ("LIVE WEB SEARCH RESULTS", "LIVE_SEARCH_EMPTY", "STRICT ANTI-HALLUCINATION RULE")
                ):
                    logging.warning("Raw internal tool envelope detected in reply — synthesizing cleanly.")
                    _synth = ""
                    if chat is not None:
                        try:
                            _s_resp = await chat.send_message(
                                "SYSTEM: Your previous output accidentally echoed raw internal search headers/URLs. "
                                "Synthesize the newest facts cleanly into crisp, well-organized natural Arabic (matching the user's language) "
                                "with short bullet points, ZERO internal headers, and ZERO URLs unless the user asked for links."
                            )
                            _synth = _extract_response_text(_s_resp)
                        except Exception:
                            _synth = ""
                    if not _synth or "LIVE WEB SEARCH RESULTS" in _synth:
                        try:
                            _synth = await _aio.to_thread(
                                _groq_chat,
                                f"السؤال: {trimmed_msg}\n\nالمعطيات:\n{clean_reply[:3400]}\n\n"
                                "لخّص أحدث المعلومات فقط بالعربي بشكل منظم ومرتب في نقاط قصيرة، بدون أي روابط أو عناوين إنجليزية خام أو رموز ماركداون.",
                                system_prompt="You are a concise Arabic assistant. Output ONLY clean, well-organized Arabic bullets with no raw headers or URLs.",
                                temperature=0.2,
                                max_tokens=max_output_tokens,
                                record_trace=False,
                            ) or ""
                        except Exception:
                            _synth = ""
                    if _synth and "LIVE WEB SEARCH RESULTS" not in _synth:
                        clean_reply = _clean_telegram_text(_synth)

                user_style_now = await get_user_style(user_id)
                lang_decision = resolve_target_language(
                    trimmed_msg, has_image=is_image, stored_dialect=user_style_now.get("dialect", "ar_eg")
                )
                _wants_links = user_explicitly_requested_links(trimmed_msg)
                if is_unexpected_english_drift(clean_reply, lang_decision):
                    ar_text = ""
                    _link_rule = (
                        "keep every accurate link intact"
                        if _wants_links
                        else "DO NOT include raw URLs/links since the user did not ask for links"
                    )
                    if chat is not None:
                        try:
                            ar_resp = await chat.send_message(
                                "SYSTEM: Your previous reply contained unrequested English text/headlines, but the user wrote in Arabic and did NOT ask for English. "
                                f"Rewrite the ENTIRE answer clearly in clean, organized natural Arabic right now (keep essential tech names like Python/FastAPI/WordPress inline, {_link_rule}). "
                                "Output ONLY the Arabic reply with no apology or meta-commentary."
                            )
                            ar_text = _extract_response_text(ar_resp)
                        except Exception:
                            ar_text = ""
                    if not ar_text or is_unexpected_english_drift(ar_text, lang_decision):
                        try:
                            ar_text = await asyncio.to_thread(
                                groq_chat_sync,
                                f"Rewrite this response clearly in clean, organized natural Arabic. Keep essential tech names (Python, FastAPI, WordPress, React) inline and {_link_rule}. Output ONLY the Arabic text:\n\n{clean_reply}",
                                system_prompt="You are a precise Arabic translator and editor. Output ONLY the natural Arabic version without markdown asterisks.",
                                temperature=0.2,
                                max_tokens=max_output_tokens,
                                record_trace=False,
                            ) or ""
                        except Exception:
                            ar_text = ""
                    if ar_text and not is_unexpected_english_drift(ar_text, lang_decision):
                        clean_reply = _clean_telegram_text(ar_text)

                # Strip unrequested raw web/search URLs when the user did NOT ask for links/sources
                _used_search_tool = any(
                    c.get("name") in ("web_search", "deep_research_web") for c in tool_tracker["calls"]
                )
                if (_used_search_tool or _needs_live_web_fact) and not _wants_links and "http" in clean_reply:
                    clean_reply = _clean_telegram_text(strip_unrequested_search_urls(clean_reply))

                critic_task = detect_critic_task_type(trimmed_msg, tool_calls=tool_tracker["calls"])
                if (
                    critic_task
                    and clean_reply not in ("__SILENT__", _EMPTY_EXECUTION_FALLBACK_MSG)
                    and not clean_reply.startswith("⚠️")
                    and len(clean_reply) >= 60
                    and "تأكيد وتنفيذ الآن" not in clean_reply
                ):
                    try:
                        async def _agent_critic_rewrite(weak_draft: str, crit_info: dict) -> str | None:
                            if chat is None:
                                return None
                            issues_str = "\n".join(f"- {x}" for x in (crit_info.get("issues") or [])) or "- Needs higher specificity."
                            fix_note = str(crit_info.get("fix_instructions") or "")
                            tot_angle = str(crit_info.get("tot_recommended_angle") or "technical_execution_plan")
                            try:
                                r_resp = await chat.send_message(
                                    f"SYSTEM INTERNAL CRITIC (score {crit_info.get('score', 0)}/10 < 8/10 — NEVER mention this review to the user):\n"
                                    f"Rewrite your previous output using Tree-of-Thoughts angle `{tot_angle}` to fix ALL defects:\n"
                                    f"{issues_str}\n{fix_note}\n"
                                    "STRICT RULES: Use ONLY verified facts from the user's profile, obey ALL User Behavioral Persona Rules, "
                                    "address concrete specifics from the request/client, avoid generic clichés and raw Markdown (** / ### / ```). "
                                    "Output ONLY the upgraded final reply."
                                )
                                txt = _extract_response_text(r_resp)
                                return _clean_telegram_text(txt) if txt else None
                            except Exception:
                                return None

                        crit_res = await critique_and_refine_output(
                            user_id=user_id,
                            task_type=critic_task,
                            draft_text=clean_reply,
                            request_context=trimmed_msg,
                            target_lang=lang_decision["target"],
                            rewrite_fn=_agent_critic_rewrite if chat is not None else None,
                            max_revisions=2,
                            record_training=True,
                        )
                        if crit_res.get("revised") and crit_res.get("final_text"):
                            clean_reply = _clean_telegram_text(crit_res["final_text"])
                    except Exception:
                        logging.debug("Critic loop refinement skipped", exc_info=True)
    finally:
        await progress.finish_all(delete_message=True)

    if (
        not served_by_student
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

    return clean_reply, learned_cache_id