"""Post-generation response verification & refinement guards for `core/agent_runtime/runner.py`.
Handles claimed-without-tool recovery, live-fact grounding, intent-coherence checking,
raw tool envelope sanitization, language drift repair, URL stripping, and Critic refinement.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from core.agent_runtime.helpers import (
    _EMPTY_EXECUTION_FALLBACK_MSG,
    _clean_telegram_text,
    _extract_response_text,
    resolve_agent_reply,
)
from core.critic_loop import (
    critique_and_refine_output,
    detect_critic_task_type,
    detect_reply_intent_mismatch,
)
from core.groq_client import groq_chat_sync
from core.language_policy import (
    is_unexpected_english_drift,
    resolve_target_language,
    strip_unrequested_search_urls,
    user_explicitly_requested_links,
)
from features.live_article_reader import (
    build_contextual_search_query,
    detect_speculative_missing_fact_reply,
)
from knowledge import get_user_style

CLAIM_WITHOUT_TOOL_KWS: tuple[str, ...] = (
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
    "حفظتلك", "حفظتها", "حفظته", "حفظتهالك", "حفظت النوت", "حفظت الملاحظة", "حفظت الملاحظه",
    "مسحت المنبه", "مسحت كل", "قفلت المنبه", "قفلت كل المنبهات", "لغيت المنبه", "ألغيت المنبه",
    "saved the note", "saved it to", "turned off all alarms", "dismissed the alarm", "cancelled all alarms",
)

LIVE_WEB_TOOLS: frozenset[str] = frozenset({
    "web_search",
    "deep_research_web",
    "read_webpage",
    "browse_website_via_phone",
    "browse_or_open_website_smart",
    "browse_website_securely",
    "secure_website_login_and_read",
    "browser_interact",
    "compare_product_prices_egypt",
})


async def run_post_generation_guards(
    *,
    chat: Any,
    user_id: int,
    trimmed_msg: str,
    clean_reply: str,
    history: list[dict],
    tools: list,
    tool_tracker: dict,
    is_image: bool,
    max_output_tokens: int,
    explicit_timed_reminder_req: bool,
    explicit_goal_watch_req: bool,
    needs_live_web_fact: bool,
) -> str:
    """Run all post-generation grounding, coherence, language, URL, and Critic refinement guards."""
    import core.agent as _agent_mod

    _groq_chat = getattr(_agent_mod, "groq_chat_sync", groq_chat_sync)
    _aio = getattr(_agent_mod, "asyncio", asyncio)

    # Long custom prompts & uploaded documents (e.g. university lecture explanations) MUST NEVER
    # be hijacked by short-command guards (Mostaql radar, reminder claims, or English-drift rewrites).
    if len(trimmed_msg) > 600 or "[محتوى الملف المرفق:" in trimmed_msg:
        return clean_reply

    # 1. Claimed-without-tool guard (triggers ONLY when the model's own reply falsely claims
    # it executed an action without calling any tool — NEVER from bare keywords in the user's message!)
    is_short_action_claim = len(clean_reply) <= 320 and "```" not in clean_reply
    claimed_without_tool = (
        not tool_tracker["calls"]
        and is_short_action_claim
        and any(k in clean_reply.lower() for k in CLAIM_WITHOUT_TOOL_KWS)
    )
    if claimed_without_tool:
        if chat is not None:
            try:
                retry_resp = await chat.send_message(
                    "SYSTEM: You claimed in text that a goal/monitoring/reminder/action was set or listed active goals/tasks WITHOUT calling ANY tool! "
                    "NEVER say 'تمام ظبطتها' or invent fake goals/tasks (like CS101/lectures/habits)! "
                    "If the user asked for conditional project monitoring ('لو ملقتش مشاريع... بلاش تبعتلي، غير كده...'), IMMEDIATELY call `manage_autonomous_goal(action='create', ..., send_summary_if_none=False)` RIGHT NOW! "
                    "If the user asked to view active goals/tasks, call `manage_autonomous_goal(action='list')` and report ONLY real rows from `Active Autonomous Goals` / `Open Tasks` (or say honestly there are NONE). "
                    "Otherwise call the exact required tool (`manage_phone_notes`, `dismiss_phone_native_alarm`, `set_phone_native_alarm`, `find_installed_phone_apps`, `create_reminder`, `read_phone_alarms_and_reminders`, `launch_phone_app_or_action`, `update_exam_or_quiz`), "
                    "then give a brief, natural confirmation in the user's language based strictly on what the tool actually returned. "
                    "STRICTLY NEVER mention system glitches, internal tools, or unrelated actions!"
                )
                retry_text = _extract_response_text(retry_resp)
                retry_resolved, still_empty = resolve_agent_reply(retry_text, tool_tracker["calls"])
                if not still_empty:
                    clean_reply = "__SILENT__" if retry_resolved == "__SILENT__" else _clean_telegram_text(retry_resolved)
            except Exception:
                pass
        elif explicit_timed_reminder_req or explicit_goal_watch_req:
            clean_reply = (
                "⚠️ حصل ضغط مؤقت على السيرفر فالمهمة/الهدف ماتسجلش فعلياً في قاعدة البيانات دلوقتي — "
                "ابعتلي الطلب تاني بعد ثواني عشان أسجلهولك فعلياً بأمان."
            )

    # 2. Universal Live-Fact & Anti-Speculation Grounding Guard
    called_live_web = any(c.get("name") in LIVE_WEB_TOOLS for c in tool_tracker["calls"])
    speculative_or_missing = detect_speculative_missing_fact_reply(clean_reply)
    if needs_live_web_fact and (not called_live_web or speculative_or_missing):
        guard_reason = "answered without web search" if not called_live_web else "speculative/missing-detail reply"
        logging.warning("Live-fact grounding guard triggered (%s): %s", guard_reason, trimmed_msg[:80])
        ws_fn = next((fn for fn in tools if getattr(fn, "__name__", "") == "web_search"), None)
        ctx_query = build_contextual_search_query(trimmed_msg, history) or trimmed_msg[:180]
        live_ctx = ""
        if ws_fn is not None:
            try:
                live_ctx = await ws_fn(query=ctx_query)
            except Exception:
                live_ctx = ""
        if chat is not None and live_ctx:
            try:
                g_resp = await chat.send_message(
                    "SYSTEM ANTI-STALE-KNOWLEDGE OVERRIDE: Your previous draft either skipped live search or gave up / speculated "
                    "('غالباً' / 'عادةً' / outdated players/names from old training memory!).\n"
                    f"Here are the REAL LIVE full-article excerpts fetched RIGHT NOW for `{ctx_query}`:\n\n"
                    f"{live_ctx[:4800]}\n\n"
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
        elif live_ctx and not live_ctx.startswith("LIVE_SEARCH_EMPTY"):
            try:
                g_groq = await _aio.to_thread(
                    _groq_chat,
                    f"السؤال: {ctx_query}\n\nنتائج ومقتطفات المقالات الحية الآن:\n{live_ctx[:4200]}\n\n"
                    "أجب بشكل منظم ومختصر بالعربي اعتماداً فقط على الحقائق والتفاصيل الدقيقة في المقتطفات أعلاه، "
                    "بدون أي تخمين أو كلمة 'غالباً' أو أسماء من ذاكرة قديمة، بدون روابط أو إنجليزي غير مطلوب، وبدون رموز ماركداون.",
                    system_prompt="You are a sharp Arabic fact-checker & news summarizer. Rely ONLY on the provided full-article excerpts. Zero guessing or speculation. Output clean Egyptian Arabic without raw URLs or markdown asterisks.",
                    temperature=0.15,
                    max_tokens=max_output_tokens,
                    record_trace=False,
                ) or ""
                if g_groq:
                    clean_reply = _clean_telegram_text(g_groq)
            except Exception:
                pass
        elif live_ctx.startswith("LIVE_SEARCH_EMPTY"):
            clean_reply = (
                "⚠️ معرفتش أجيب نتائج بحث حية دلوقتي للموضوع ده، ومش هخمن معلومات قديمة ممكن تكون اتغيرت — "
                "جرب تسألني تاني بعد لحظات أو ابعتلي رابط مصدر مباشر أقرأهولك فوراً."
            )

    # 3. Intent-Coherence Guard
    mismatch_code, mismatch_reason = detect_reply_intent_mismatch(
        trimmed_msg, clean_reply, tool_calls=tool_tracker["calls"]
    )
    if mismatch_code:
        logging.warning("Intent-coherence guard triggered (%s): %s", mismatch_code, mismatch_reason)
        if chat is not None:
            try:
                if mismatch_code == "web_context_leak_on_goals_query":
                    fix_instr = (
                        "SYSTEM: Your previous draft went OFF-TOPIC by describing website sections/profile links "
                        "instead of answering the user's question about their active goals/tasks/radar! "
                        "IMMEDIATELY call `manage_autonomous_goal(action='list')` and report ONLY the real active goals/radar "
                        "from SQLite in clear natural Arabic. DO NOT mention Mostaql homepage categories or unrelated links!"
                    )
                else:
                    fix_instr = (
                        f"SYSTEM: {mismatch_reason} "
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

        still_bad, _ = detect_reply_intent_mismatch(
            trimmed_msg, clean_reply, tool_calls=tool_tracker["calls"]
        )
        if still_bad == "web_context_leak_on_goals_query":
            try:
                from features.goal_agent import list_autonomous_goals

                clean_reply = _clean_telegram_text(await list_autonomous_goals(user_id))
            except Exception:
                pass

    # 4. Raw-Tool-Envelope Leak Guard
    if any(
        mk in clean_reply
        for mk in ("LIVE WEB SEARCH RESULTS", "LIVE_SEARCH_EMPTY", "STRICT ANTI-HALLUCINATION RULE")
    ):
        logging.warning("Raw internal tool envelope detected in reply — synthesizing cleanly.")
        synth = ""
        if chat is not None:
            try:
                s_resp = await chat.send_message(
                    "SYSTEM: Your previous output accidentally echoed raw internal search headers/URLs. "
                    "Synthesize the newest facts cleanly into crisp, well-organized natural Arabic (matching the user's language) "
                    "with short bullet points, ZERO internal headers, and ZERO URLs unless the user asked for links."
                )
                synth = _extract_response_text(s_resp)
            except Exception:
                synth = ""
        if not synth or "LIVE WEB SEARCH RESULTS" in synth:
            try:
                synth = await _aio.to_thread(
                    _groq_chat,
                    f"السؤال: {trimmed_msg}\n\nالمعطيات:\n{clean_reply[:3400]}\n\n"
                    "لخّص أحدث المعلومات فقط بالعربي بشكل منظم ومرتب في نقاط قصيرة، بدون أي روابط أو عناوين إنجليزية خام أو رموز ماركداون.",
                    system_prompt="You are a concise Arabic assistant. Output ONLY clean, well-organized Arabic bullets with no raw headers or URLs.",
                    temperature=0.2,
                    max_tokens=max_output_tokens,
                    record_trace=False,
                ) or ""
            except Exception:
                synth = ""
        if synth and "LIVE WEB SEARCH RESULTS" not in synth:
            clean_reply = _clean_telegram_text(synth)

    # 5. Language Policy & Anti-English-Drift Guard
    user_style_now = await get_user_style(user_id)
    lang_decision = resolve_target_language(
        trimmed_msg, has_image=is_image, stored_dialect=user_style_now.get("dialect", "ar_eg")
    )
    wants_links = user_explicitly_requested_links(trimmed_msg)
    if is_unexpected_english_drift(clean_reply, lang_decision):
        ar_text = ""
        link_rule = (
            "keep every accurate link intact"
            if wants_links
            else "DO NOT include raw URLs/links since the user did not ask for links"
        )
        if chat is not None:
            try:
                ar_resp = await chat.send_message(
                    "SYSTEM: Your previous reply contained unrequested English text/headlines, but the user wrote in Arabic and did NOT ask for English. "
                    f"Rewrite the ENTIRE answer clearly in clean, organized natural Arabic right now (keep essential tech names like Python/FastAPI/WordPress inline, {link_rule}). "
                    "Output ONLY the Arabic reply with no apology or meta-commentary."
                )
                ar_text = _extract_response_text(ar_resp)
            except Exception:
                ar_text = ""
        if not ar_text or is_unexpected_english_drift(ar_text, lang_decision):
            try:
                ar_text = await _aio.to_thread(
                    _groq_chat,
                    f"Rewrite this response clearly in clean, organized natural Arabic. Keep essential tech names (Python, FastAPI, WordPress, React) inline and {link_rule}. Output ONLY the Arabic text:\n\n{clean_reply}",
                    system_prompt="You are a precise Arabic translator and editor. Output ONLY the natural Arabic version without markdown asterisks.",
                    temperature=0.2,
                    max_tokens=max_output_tokens,
                    record_trace=False,
                ) or ""
            except Exception:
                ar_text = ""
        if ar_text and not is_unexpected_english_drift(ar_text, lang_decision):
            clean_reply = _clean_telegram_text(ar_text)

    # 6. Strip unrequested raw web/search URLs
    used_search_tool = any(
        c.get("name") in ("web_search", "deep_research_web") for c in tool_tracker["calls"]
    )
    if (used_search_tool or needs_live_web_fact) and not wants_links and "http" in clean_reply:
        clean_reply = _clean_telegram_text(strip_unrequested_search_urls(clean_reply))

    # 7. Tree-of-Thoughts Critic Loop Refinement (proposals, formal emails, negotiations, deep research)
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

    return clean_reply


__all__ = [
    "CLAIM_WITHOUT_TOOL_KWS",
    "LIVE_WEB_TOOLS",
    "run_post_generation_guards",
]
