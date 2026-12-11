"""Dynamic context & prompt assembly from SQLite, semantic memory, web sessions, and user profile."""
from __future__ import annotations

import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from core.agent_runtime.prompts import BASE_SYSTEM_PROMPT
from core.db import get_memories, get_tasks, get_user_active_reminders
from core.language_policy import resolve_target_language
from core.tool_router import is_chat_proposal_draft_request
from core.web_session_memory import format_recent_web_links_for_agent
from features.exam_coach import get_upcoming_exams
from features.memory_migration import build_migrated_memory_context
from features.photo_workflows import PHOTO_WORKFLOW_PIPELINE_PROMPT
from features.smart_profile import format_profile_for_agent
from features.vision_screen_agent import build_vision_screen_context_for_agent
from knowledge import build_style_prompt_hint, get_user_style
from knowledge.episodic_consolidation import build_persona_rules_prompt_section
from knowledge.feedback_trainer import build_lessons_prompt_section
from knowledge.semantic_memory_graph import build_semantic_proactive_context
from knowledge.text_utils import normalize_text
from phone.android_bridge import get_paired_device


def _is_compound_request(text: str) -> bool:
    """Detect multi-step user requests that benefit from explicit plan-and-execute ordering."""
    t = (text or "").strip().lower()
    if len(t) < 25:
        return False
    action_cues = (
        "ابحث", "دور", "راقب", "قارن", "سجل", "ضيف", "اضف", "فكرني", "ذكرني",
        "منبه", "افتح", "اقفل", "ابعت", "ارسل", "احفظ", "لخص", "اعمل", "حول",
        "search", "watch", "compare", "add", "remind", "alarm", "send", "save",
    )
    hits = sum(1 for kw in action_cues if kw in t)
    has_connector = any(c in t for c in (" و", "،", ",", " وبعدها ", " ثم ", " وبعدين ", " and ", " then "))
    return hits >= 2 and has_connector


_INTERNAL_STATE_QUERY_CUES: tuple[str, ...] = (
    "اهداف", "الاهداف", "اهدافي", "هدف",
    "مهام", "المهام", "مهامي", "تاسك",
    "تذكير", "تذكيرات", "منبه", "منبهات",
    "عادات", "عاداتي", "مصاريف", "مصاريفي",
    "امتحان", "امتحانات", "جدولي", "رادار", "مراقبات",
    "goals", "tasks", "reminders", "alarms", "habits", "radar",
)

_EXPLICIT_WEB_REFERENCE_CUES: tuple[str, ...] = (
    "http://", "https://", "www.", ".com", ".net", ".org", ".io",
    "موقع", "صفحه", "صفحة", "رابط", "لينك", "بروفايل", "بورتفوليو", "النبذه", "النبذة",
    "مستقل", "خمسات", "فايفر", "ابوورك", "اب وورك", "وظف", "لينكد", "كفيل", "نفذلي",
    "جوا", "افتح", "ادخل", "اقرا", "اقرأ", "قدّم", "قدملي", "قدم على", "بروبوزال", "فورم",
    "mostaql", "khamsat", "fiverr", "upwork", "wuzzuf", "linkedin", "kafiil", "nafezly",
    "portfolio", "profile", "bio", "gigs", "orders", "messages", "dashboard", "page", "site", "link", "url", "apply",
)


def _should_inject_web_session_context(user_query: str) -> bool:
    """Relevance gate for `web_session_memory`: NEVER dump stale browsed site links/pages
    (like Mostaql's homepage categories) into internal DB queries OR pure chat proposal drafts."""
    raw = (user_query or "").strip()
    if not raw:
        return True
    if is_chat_proposal_draft_request(raw):
        return False
    low = raw.lower()
    norm = normalize_text(raw)
    if any(k in low or normalize_text(k) in norm for k in _EXPLICIT_WEB_REFERENCE_CUES):
        return True
    if any(normalize_text(k) in norm or k in low for k in _INTERNAL_STATE_QUERY_CUES):
        return False
    return True


async def _build_dynamic_system_prompt(
    user_id: int,
    tz: ZoneInfo,
    user_first_name: str = "",
    user_query: str = "",
    has_image: bool = False,
) -> str:
    import core.agent as _agent_mod

    _dt_cls = getattr(_agent_mod, "datetime", datetime)
    _get_rems = getattr(_agent_mod, "get_user_active_reminders", get_user_active_reminders)
    now_dt = _dt_cls.now(tz)
    hour24 = now_dt.hour
    if 0 <= hour24 < 5:
        day_part = "Late Night / فجر بعد نص الليل"
    elif 5 <= hour24 < 12:
        day_part = "Morning / الصبح"
    elif 12 <= hour24 < 17:
        day_part = "Afternoon / الضهر والعصر"
    else:
        day_part = "Evening / بالليل"
    now_str = (
        f"{now_dt.strftime('%Y-%m-%d %I:%M %p')} "
        f"(24h: {now_dt.strftime('%H:%M')} | {now_dt.strftime('%A')} | {now_dt.tzname() or 'Cairo'} — {day_part})"
    )
    today_d = now_dt.date()
    style = await get_user_style(user_id)
    lang_decision = resolve_target_language(
        user_query, has_image=has_image, stored_dialect=style.get("dialect", "ar_eg")
    )
    memories = await get_memories(user_id)
    open_tasks = await get_tasks(user_id, include_done=False)
    paired_ph = await get_paired_device(user_id)
    try:
        upcoming_exams = await get_upcoming_exams(user_id, tz)
    except Exception:
        upcoming_exams = []
    try:
        active_reminders = await _get_rems(user_id)
    except Exception:
        active_reminders = []

    sections = [
        BASE_SYSTEM_PROMPT,
        build_style_prompt_hint(style, target_lang=lang_decision["target"]),
        f"Now: {now_str}",
    ]
    if user_first_name:
        sections.append(f"Current User Name (Telegram): {user_first_name}")
    dev_lines = []
    if paired_ph:
        dev_lines.append(f"- Android Phone: PAIRED ({paired_ph['device_name']})")
    if dev_lines:
        sections.append("Connected Devices:\n" + "\n".join(dev_lines))
    smart_prof_sec = await format_profile_for_agent(user_id)
    if smart_prof_sec:
        sections.append(smart_prof_sec)
    migrated_mem_sec = await build_migrated_memory_context(user_id, user_query=user_query)
    if migrated_mem_sec:
        sections.append(migrated_mem_sec)
    if upcoming_exams:
        exam_lines: list[str] = []
        for ex in upcoming_exams[:12]:
            rem_label = ""
            try:
                diff = (datetime.strptime(ex["exam_date"], "%Y-%m-%d").date() - today_d).days
                rem_label = " (Today)" if diff == 0 else (" (Tomorrow)" if diff == 1 else f" (in {diff} days)")
            except Exception:
                pass
            t_part = f" at {ex['exam_time']}" if ex.get("exam_time") else ""
            exam_lines.append(f"- [#{ex['id']}] {ex['subject']}: {ex['exam_date']}{t_part}{rem_label}")
        sections.append("Upcoming Exams & Quizzes (authoritative DB schedule):\n" + "\n".join(exam_lines))
    if active_reminders:
        rem_lines: list[str] = []
        for r in active_reminders[:12]:
            when_str = r.get("run_at") or r.get("cron_expr") or ""
            rem_delta = ""
            if r.get("run_at") and not r.get("cron_expr"):
                try:
                    rdt = datetime.fromisoformat(str(r["run_at"]))
                    if rdt.tzinfo is None:
                        rdt = rdt.replace(tzinfo=tz)
                    diff_m = int(round((rdt - now_dt).total_seconds() / 60.0))
                    if diff_m <= 0:
                        continue
                    h_rem, m_rem = divmod(diff_m, 60)
                    rem_delta = f" [remaining from Now: {h_rem}h {m_rem}m]" if h_rem else f" [remaining from Now: {m_rem}m]"
                except Exception:
                    pass
            rem_lines.append(f"- [#{r['id']}] {r['text']}" + (f" @ {when_str}{rem_delta}" if when_str else ""))
        if rem_lines:
            sections.append("Active Reminders (STRICTLY upcoming only — may include quizzes, classes, or deadlines):\n" + "\n".join(rem_lines))
    if memories:
        mem_lines = "\n".join(f"- [#{m['id']}] {m['fact']}" for m in memories[:25])
        sections.append(f"User Facts:\n{mem_lines}")
    if open_tasks:
        task_lines = "\n".join(
            f"- [#{t['id']}] {t['title']}" + (f" ({t['due_date']})" if t["due_date"] else "")
            for t in open_tasks[:12]
        )
        sections.append(f"Open Tasks (authoritative SQLite DB — ONLY list these!):\n{task_lines}")
    else:
        sections.append("Open Tasks (authoritative SQLite DB): NONE (0 open tasks — NEVER invent fake tasks or habits!).")
    try:
        from features.goal_agent import get_active_autonomous_goals_rows

        active_goals = await get_active_autonomous_goals_rows(user_id)
    except Exception:
        active_goals = []
    if active_goals:
        g_lines = "\n".join(
            f"- [Goal #{g['id']}] {g['goal_text']}"
            + (f" | keywords={g['keywords']}" if g.get("keywords") else "")
            + (f" | platforms={g['platforms']}" if g.get("platforms") else "")
            + (f" | min_budget=${g['min_budget']:g}" if g.get("min_budget") is not None else "")
            + (f" | min_rating={g['min_client_rating']:g}/5" if g.get("min_client_rating") is not None else "")
            + (f" | mode={g['action_mode']}" if g.get("action_mode") else "")
            + (f" | deadline={str(g['deadline_at'])[:16]}" if g.get("deadline_at") else "")
            + (" | summary_if_none=True" if g.get("send_summary_if_none", 1) else " | silent_if_none=True")
            for g in active_goals[:12]
        )
        sections.append(f"Active Autonomous Goals (authoritative SQLite DB — ONLY list these!):\n{g_lines}")
    else:
        sections.append(
            "Active Autonomous Goals (authoritative SQLite DB): NONE (0 active goals — NEVER invent fake goals like CS101/lectures/habits!)."
        )
    try:
        from features.freelance_radar import get_radar_status

        radar_st = await get_radar_status(user_id)
    except Exception:
        radar_st = None
    if radar_st and int(radar_st.get("active") or 0) == 1:
        sections.append(
            "Active Freelance Radar Subscription (authoritative SQLite DB): "
            f"ACTIVE | platforms={radar_st.get('platforms') or 'all'} | "
            f"keywords={radar_st.get('keywords') or 'profile-based'} | "
            f"auto_apply={bool(radar_st.get('auto_apply'))}"
        )
    else:
        sections.append("Active Freelance Radar Subscription (authoritative SQLite DB): OFF")
    lessons_sec = await build_lessons_prompt_section(user_id)
    if lessons_sec:
        sections.append(lessons_sec)
    try:
        persona_rules_sec = await build_persona_rules_prompt_section(user_id)
        if persona_rules_sec:
            sections.append(persona_rules_sec)
    except Exception:
        logging.debug("Persona rules injection skipped", exc_info=True)
    if user_query.strip():
        try:
            sem_sec = await build_semantic_proactive_context(user_id, user_query, tz=tz, ref_dt=now_dt)
            if sem_sec:
                sections.append(sem_sec)
        except Exception:
            logging.debug("Semantic proactive context skipped", exc_info=True)
    if _should_inject_web_session_context(user_query):
        web_mem_sec = format_recent_web_links_for_agent(user_id, user_query=user_query)
        if web_mem_sec:
            sections.append(web_mem_sec)
    try:
        from features.pdf_editor import format_active_pdf_context_for_agent

        pdf_ctx_sec = format_active_pdf_context_for_agent(user_id)
        if pdf_ctx_sec:
            sections.append(pdf_ctx_sec)
    except Exception:
        logging.debug("Active PDF context injection skipped", exc_info=True)
    if user_query.strip():
        try:
            vis_sec = await build_vision_screen_context_for_agent(user_id, user_query)
            if vis_sec:
                sections.append(vis_sec)
        except Exception:
            logging.debug("Vision screen context skipped", exc_info=True)
    q_low = (user_query or "").lower()
    if any(
        kw in q_low
        for kw in (
            "شغل", "وظيف", "مشروع", "مشاريع", "مستقل", "خمسات", "فايفر", "كفيل", "نفذلي", "بحر", "وظف", "فريلانسر", "اب وورك", "ابورك", "تقديم", "قدم",
            "عرض", "بروبوزال", "فريلانس", "mostaql", "upwork", "fiverr", "wuzzuf", "khamsat", "kafiil", "nafezly", "freelancer", "job", "apply", "freelance", "gig",
        )
    ):
        try:
            from features.job_apply_engine import get_user_applied_jobs

            applied = await get_user_applied_jobs(user_id, limit=12)
            if applied:
                app_lines = [
                    "Already Applied Jobs History (STRICT DUPLICATE PREVENTION — NEVER apply again to any of these):"
                ]
                for a in applied:
                    app_lines.append(
                        f"- {a.get('canonical_key')} ({a.get('project_title') or a.get('platform')}) on {str(a.get('applied_at') or '')[:10]}"
                    )
                sections.append("\n".join(app_lines))
        except Exception:
            pass
    if has_image:
        sections.append(PHOTO_WORKFLOW_PIPELINE_PROMPT)
    if _is_compound_request(user_query):
        sections.append(
            "EXPLICIT PLAN-AND-EXECUTE DIRECTIVE:\n"
            "This user request contains MULTIPLE steps. Internally plan the exact sequence "
            "(Step 1 -> Step 2 -> Step 3), execute each tool in order passing concrete outputs "
            "(such as found URLs, prices, or times) from earlier steps into later steps, and "
            "report a concise status summary of every completed step at the end. If any step "
            "requires user confirmation (`PENDING_USER_CONFIRMATION`), execute safe steps first "
            "and clearly tell the user which final step awaits their confirmation button."
        )
    sections.append(lang_decision["prompt_directive"])
    return "\n".join(sections)