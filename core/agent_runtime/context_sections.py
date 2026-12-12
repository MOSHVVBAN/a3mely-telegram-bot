"""Modular SQLite & session section builders for `_build_dynamic_system_prompt`.
Each helper renders one compact, authoritative context block without duplicating logic.
"""
from __future__ import annotations

import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from core.agent_runtime.context_gates import (
    _should_inject_web_session_context,
    select_relevant_user_facts,
    should_inject_active_pdf_context,
    should_inject_applied_jobs,
    should_inject_smart_profile,
)
from core.db import get_memories, get_tasks, get_user_active_reminders
from core.web_session_memory import format_recent_web_links_for_agent
from features.exam_coach import get_upcoming_exams
from features.memory_migration import build_migrated_memory_context
from features.smart_profile import format_profile_for_agent
from features.vision_screen_agent import build_vision_screen_context_for_agent
from knowledge.episodic_consolidation import build_persona_rules_prompt_section
from knowledge.feedback_trainer import build_lessons_prompt_section
from knowledge.semantic_memory_graph import build_semantic_proactive_context
from phone.android_bridge import get_paired_device


def build_time_header(now_dt: datetime) -> str:
    """Format unambiguous 12h + 24h + weekday + Arabic day-part timestamp string."""
    hour24 = now_dt.hour
    if 0 <= hour24 < 5:
        day_part = "Late Night / فجر بعد نص الليل"
    elif 5 <= hour24 < 12:
        day_part = "Morning / الصبح"
    elif 12 <= hour24 < 17:
        day_part = "Afternoon / الضهر والعصر"
    else:
        day_part = "Evening / بالليل"
    return (
        f"Now: {now_dt.strftime('%Y-%m-%d %I:%M %p')} "
        f"(24h: {now_dt.strftime('%H:%M')} | {now_dt.strftime('%A')} | {now_dt.tzname() or 'Cairo'} — {day_part})"
    )


async def build_schedule_and_tasks_sections(
    user_id: int,
    tz: ZoneInfo,
    now_dt: datetime,
    *,
    get_reminders_fn=get_user_active_reminders,
) -> list[str]:
    """Render authoritative SQLite exams, strictly-upcoming reminders, and open tasks."""
    sections: list[str] = []
    today_d = now_dt.date()

    try:
        upcoming_exams = await get_upcoming_exams(user_id, tz)
    except Exception:
        upcoming_exams = []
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

    try:
        active_reminders = await get_reminders_fn(user_id)
    except Exception:
        active_reminders = []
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
                    diff_sec = (rdt - now_dt).total_seconds()
                    if diff_sec <= -60:
                        continue
                    if diff_sec < 60:
                        rem_delta = " [remaining from Now: <1m]"
                    else:
                        diff_m = int(round(diff_sec / 60.0))
                        h_rem, m_rem = divmod(diff_m, 60)
                        rem_delta = (
                            f" [remaining from Now: {h_rem}h {m_rem}m]"
                            if h_rem
                            else f" [remaining from Now: {m_rem}m]"
                        )
                except Exception:
                    pass
            rem_lines.append(f"- [#{r['id']}] {r['text']}" + (f" @ {when_str}{rem_delta}" if when_str else ""))
        if rem_lines:
            sections.append(
                "Active Reminders (STRICTLY upcoming only — may include quizzes, classes, or deadlines):\n"
                + "\n".join(rem_lines)
            )

    try:
        from core.db import get_recent_fired_reminders

        recent_fired = await get_recent_fired_reminders(user_id, within_minutes=15, limit=3)
    except Exception:
        recent_fired = []
    if recent_fired:
        fired_lines = [
            f"- [#{r['id']}] {r['text']} (fired at {str(r.get('fired_at') or '')[:16].replace('T', ' ')}, "
            f"{'recurring' if r.get('cron_expr') else 'one-time already finished'})"
            for r in recent_fired
        ]
        sections.append(
            "Recently Fired Reminders (sent within last 15 min — NEVER claim they 'never existed'!):\n"
            + "\n".join(fired_lines)
        )

    open_tasks = await get_tasks(user_id, include_done=False)
    if open_tasks:
        task_lines = "\n".join(
            f"- [#{t['id']}] {t['title']}" + (f" ({t['due_date']})" if t["due_date"] else "")
            for t in open_tasks[:12]
        )
        sections.append(f"Open Tasks (authoritative SQLite DB — ONLY list these!):\n{task_lines}")
    else:
        sections.append("Open Tasks (authoritative SQLite DB): NONE (0 open tasks — NEVER invent fake tasks or habits!).")

    return sections


async def build_goals_and_radar_sections(user_id: int) -> list[str]:
    """Render authoritative SQLite Active Autonomous Goals & Freelance Radar subscription."""
    sections: list[str] = []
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

    return sections


async def build_profile_and_memory_sections(
    user_id: int,
    tz: ZoneInfo,
    now_dt: datetime,
    user_query: str,
    prompt_domains: set[str],
    *,
    has_image: bool = False,
) -> list[str]:
    """Render connected devices, relevance-gated profile/migrated memory, top User Facts, lessons & persona rules."""
    sections: list[str] = []

    paired_ph = await get_paired_device(user_id)
    if paired_ph:
        sections.append(f"Connected Devices:\n- Android Phone: PAIRED ({paired_ph['device_name']})")

    if should_inject_smart_profile(user_query, prompt_domains, has_image=has_image):
        smart_prof_sec = await format_profile_for_agent(user_id)
        if smart_prof_sec:
            sections.append(smart_prof_sec)
        migrated_mem_sec = await build_migrated_memory_context(user_id, user_query=user_query)
        if migrated_mem_sec:
            sections.append(migrated_mem_sec)

    memories = await get_memories(user_id)
    selected_facts = select_relevant_user_facts(memories, user_query, max_facts=12)
    if selected_facts:
        mem_lines = "\n".join(f"- [#{m['id']}] {m['fact']}" for m in selected_facts)
        sections.append(f"User Facts:\n{mem_lines}")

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

    return sections


async def build_session_overlay_sections(
    user_id: int,
    user_query: str,
    prompt_domains: set[str],
) -> list[str]:
    """Render strictly relevance-gated Web Session, Active PDF, Vision Screen, and Applied Jobs overlays."""
    sections: list[str] = []

    if _should_inject_web_session_context(user_query):
        web_mem_sec = format_recent_web_links_for_agent(user_id, user_query=user_query)
        if web_mem_sec:
            sections.append(web_mem_sec)

    if should_inject_active_pdf_context(user_query, prompt_domains):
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

    if should_inject_applied_jobs(user_query):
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

    return sections


__all__ = [
    "build_goals_and_radar_sections",
    "build_profile_and_memory_sections",
    "build_schedule_and_tasks_sections",
    "build_session_overlay_sections",
    "build_time_header",
]
