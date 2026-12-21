"""Episodic Memory Consolidation ("Nightly Bot Dreams") & User Behavioral Graph (`user_persona_rules`).

Instead of letting daily interactions pile up or expire silently after rolling history limits:
1. Lightweight daily episodes (`daily_episode_buffer`) capture chats, confirmation edits/cancellations,
   and timing signals (local hour) throughout the day.
2. A Nightly Dawn Cron Job (03:30 AM user timezone) wakes up while the user sleeps, reviews the day's
   episodes + recent confirmations + job applications + study/work habits, and extracts stable
   behavioral rules into SQLite `user_persona_rules` (User Behavioral Graph).
3. Active `user_persona_rules` are automatically injected into BOTH:
   - The Cloud Agent System Prompt (`core/agent.py`),
   - The Fine-Tuned Student LoRA System Prompt (`core/student_model.py`),
   - The Tree-of-Thoughts Critic Loop (`core/critic_loop.py`).
4. Strong extracted rules also feed the LoRA distillation flywheel (`training_traces` + `dynamic_eval_cases`)
   so A3MELY's student model natively learns to respect behavioral persona rules.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import hashlib
import json
import logging
import os
import re
from typing import Any
from zoneinfo import ZoneInfo

from apscheduler.triggers.cron import CronTrigger

from core.brain_backup import backup_db_snapshot
from core.db import get_db
from core.groq_client import groq_chat_sync
from knowledge.text_utils import normalize_text

CONSOLIDATION_GROQ_MODEL = os.getenv("CONSOLIDATION_GROQ_MODEL", "openai/gpt-oss-20b").strip() or "openai/gpt-oss-20b"

VALID_RULE_CATEGORIES: tuple[str, ...] = (
    "work_preferences",
    "communication_style",
    "study_habits",
    "schedule_habits",
    "negotiation_style",
    "general",
)

_CATEGORY_AR: dict[str, str] = {
    "work_preferences": "تفضيلات الشغل والمشاريع",
    "communication_style": "أسلوب التواصل والكتابة",
    "study_habits": "عادات المذاكرة",
    "schedule_habits": "مواعيد وعادات يومية",
    "negotiation_style": "أسلوب التفاوض والتسعير",
    "general": "تفضيلات عامة",
}

_SENSITIVE_EPISODE_KWS = ("باسورد", "باسوورد", "كلمة السر", "كلمه السر", "password", "pass:", "otp", "cvv", "secret")

_STUDY_CUES = (
    "مذاكر", "اذاكر", "ذاكر", "امتحان", "كويز", "محاضر", "شيت", "بومودورو", "مراجع",
    "study", "exam", "quiz", "lecture", "pomodoro", "revision",
)

_EXPLICIT_RULE_PATTERNS: tuple[tuple[re.Pattern, str], ...] = (
    (
        re.compile(
            r"(?:انا\s+)?(?:برفض|ارفض|بكره|مش\s+بحب|مابحبش|ما\s+تقبلش|متقترحش|لا\s+اقبل|لا\s+أقبل)\s+(?:دايما|دائما|أبدا|ابدا)?\s*(.{8,120})",
            re.IGNORECASE,
        ),
        "work_preferences",
    ),
    (
        re.compile(
            r"(?:انا\s+)?(?:بفضل|أفضل|افضل|بحب|دايما\s+ب|دائما\s+ب|اسلوبي|أسلوبي)\s+(.{8,120})",
            re.IGNORECASE,
        ),
        "general",
    ),
)


from knowledge.episodic.store import (
    _get_default_tz,
    _make_rule_key,
    build_persona_rules_prompt_section,
    collect_user_daily_episodes,
    delete_persona_rule,
    format_persona_rules_for_student,
    get_user_persona_rules,
    init_episodic_memory_tables,
    record_daily_episode,
    upsert_persona_rule,
)
from knowledge.episodic.extractors import (
    _extract_deterministic_behavioral_rules,
    _extract_persona_rules_groq_sync,
)

async def consolidate_user_episodic_memory(
    user_id: int,
    *,
    tz: ZoneInfo | None = None,
    use_llm: bool = True,
) -> dict[str, Any]:
    """Run Episodic Memory Consolidation ('Bot Dream') for one user: extract & reinforce `user_persona_rules`, link graph, and train LoRA."""
    await init_episodic_memory_tables()
    bundle = await collect_user_daily_episodes(user_id)
    ep_list = bundle["episodes"]
    total_signals = len(ep_list) + len(bundle["recent_messages"]) + len(bundle["confirmations"])
    if total_signals == 0:
        return {"user_id": user_id, "episodes_processed": 0, "rules_added": 0, "rules_reinforced": 0, "rules": []}

    det_rules = _extract_deterministic_behavioral_rules(bundle)
    llm_rules: list[dict[str, Any]] = []
    if use_llm:
        try:
            llm_rules = await asyncio.to_thread(_extract_persona_rules_groq_sync, bundle)
        except Exception:
            logging.debug("LLM episodic consolidation fallback to deterministic only", exc_info=True)

    # Merge deterministic + LLM rules (LLM takes phrasing priority when rule_key matches)
    merged: dict[str, dict[str, Any]] = {}
    for r in det_rules + llm_rules:
        rk = _make_rule_key(r["rule_text"], r["category"])
        prev = merged.get(rk)
        if not prev or float(r["confidence"]) >= float(prev["confidence"]):
            merged[rk] = r

    added = 0
    reinforced = 0
    saved_rules: list[dict[str, Any]] = []
    for r in merged.values():
        rid, is_new = await upsert_persona_rule(
            user_id=user_id,
            rule_text=r["rule_text"],
            category=r["category"],
            confidence=float(r["confidence"]),
            evidence_summary=str(r.get("evidence") or ""),
            source="nightly_dream",
        )
        if not rid:
            continue
        if is_new:
            added += 1
        else:
            reinforced += 1
        saved_rules.append({"id": rid, "is_new": is_new, **r})

        # Link new behavioral rule into Semantic Memory Graph (User Behavioral Graph!)
        try:
            from knowledge.semantic_memory_graph import ingest_semantic_memory_event

            await ingest_semantic_memory_event(
                user_id=user_id,
                source_type="persona_rule",
                raw_text=f"قاعدة سلوكية للمستخدم ({r['category']}): {r['rule_text']}",
                assistant_reply="",
                ref=f"persona_rule:{rid}",
                tz=tz or _get_default_tz(),
            )
        except Exception:
            pass

        # Feed strong rules into LoRA distillation flywheel so the Student Model learns to follow persona rules!
        if float(r["confidence"]) >= 0.78:
            try:
                from knowledge.distillation.regression_flywheel import capture_persona_rule_trace

                await capture_persona_rule_trace(
                    user_id=user_id,
                    rule_text=r["rule_text"],
                    category=r["category"],
                )
            except Exception:
                pass

    # Mark buffered daily episodes consolidated & compact old consolidated rows (>7 days)
    db = await get_db()
    if ep_list:
        max_ep_id = max(int(e["id"]) for e in ep_list)
        await db.execute(
            "UPDATE daily_episode_buffer SET consolidated = 1 WHERE user_id = ? AND id <= ?",
            (int(user_id), max_ep_id),
        )
    cutoff_prune = (datetime.now() - timedelta(days=7)).strftime("%Y-%m-%d %H:%M:%S")
    await db.execute(
        "DELETE FROM daily_episode_buffer WHERE consolidated = 1 AND created_at < ?",
        (cutoff_prune,),
    )
    summary = f"added={added}, reinforced={reinforced}, episodes={len(ep_list)}"
    await db.execute(
        """
        INSERT INTO episodic_consolidation_runs
            (user_id, episodes_processed, rules_added, rules_reinforced, summary_text)
        VALUES (?, ?, ?, ?, ?)
        """,
        (int(user_id), len(ep_list), added, reinforced, summary),
    )
    await db.commit()

    return {
        "user_id": user_id,
        "episodes_processed": len(ep_list),
        "rules_added": added,
        "rules_reinforced": reinforced,
        "rules": saved_rules,
    }


async def run_nightly_episodic_consolidation_job(bot=None) -> dict[str, int]:
    """Dawn Cron Job: consolidates daily episodic memory across all recently active users."""
    await init_episodic_memory_tables()
    db = await get_db()
    user_ids: set[int] = set()
    try:
        rows = await (
            await db.execute("SELECT DISTINCT user_id FROM daily_episode_buffer WHERE consolidated = 0")
        ).fetchall()
        user_ids.update(int(r[0]) for r in rows if r[0])
    except Exception:
        pass
    try:
        cutoff = (datetime.now() - timedelta(hours=36)).strftime("%Y-%m-%d %H:%M:%S")
        rows_m = await (
            await db.execute("SELECT DISTINCT user_id FROM messages WHERE created_at >= ?", (cutoff,))
        ).fetchall()
        user_ids.update(int(r[0]) for r in rows_m if r[0])
    except Exception:
        pass

    totals = {"users_processed": 0, "rules_added": 0, "rules_reinforced": 0}
    tz = _get_default_tz()
    for uid in sorted(user_ids):
        try:
            res = await consolidate_user_episodic_memory(uid, tz=tz, use_llm=True)
            totals["users_processed"] += 1
            totals["rules_added"] += int(res.get("rules_added", 0))
            totals["rules_reinforced"] += int(res.get("rules_reinforced", 0))
            await asyncio.sleep(0.1)
        except Exception:
            logging.exception("Nightly episodic consolidation failed for user %s", uid)

    if totals["rules_added"] > 0 or totals["rules_reinforced"] > 0:
        try:
            await backup_db_snapshot()
        except Exception:
            pass
    logging.info("Nightly Episodic Memory Consolidation finished: %s", totals)
    return totals


def register_episodic_consolidation_job(scheduler, bot=None) -> None:
    """Schedule Nightly Episodic Memory Consolidation once daily at Dawn (03:30 AM local time)."""
    scheduler.add_job(
        run_nightly_episodic_consolidation_job,
        trigger=CronTrigger(hour=3, minute=30, timezone=_get_default_tz()),
        args=[bot],
        id="nightly_episodic_memory_consolidation",
        replace_existing=True,
    )


def build_persona_rules_agent_tools(user_id: int, tz: ZoneInfo, _mark) -> list:
    """Agent tool allowing the user to inspect, add, delete, or immediately consolidate their behavioral persona rules."""

    async def manage_persona_rules(
        action: str = "list",
        rule_text: str = "",
        category: str = "general",
        rule_id: int = 0,
    ) -> str:
        """View, add, delete, or consolidate the user's learned behavioral persona rules (`user_persona_rules`).
        - action='list': list all active rules learned about the user's preferences, work filters, email style, and study habits.
        - action='add': save an explicit permanent behavioral rule (`rule_text`, optional `category`: work_preferences|communication_style|study_habits|schedule_habits|negotiation_style|general).
        - action='delete': remove a learned rule by `rule_id`.
        - action='consolidate_now': run episodic memory consolidation right now on today's interactions and report newly learned rules."""
        _mark("manage_persona_rules", action=action)
        act = (action or "list").strip().lower()

        if act == "add":
            if not (rule_text or "").strip():
                return "اكتب القاعدة السلوكية اللي عايزني أحفظها وألتزم بيها دايماً."
            rid, is_new = await upsert_persona_rule(
                user_id=user_id,
                rule_text=rule_text.strip(),
                category=category or "general",
                confidence=0.95,
                evidence_summary="explicitly added by user",
                source="manual",
            )
            if not rid:
                return "⚠️ القاعدة قصيرة جداً — وضّحها في جملة كاملة عشان أحفظها صح."
            try:
                from knowledge.distillation.regression_flywheel import capture_persona_rule_trace

                await capture_persona_rule_trace(user_id=user_id, rule_text=rule_text.strip(), category=category or "general")
            except Exception:
                pass
            verb = "حفظت" if is_new else "أكدت وحدّثت"
            return f"OK: {verb} القاعدة السلوكية [#{rid}]: «{rule_text.strip()}» وهلتزم بيها تلقائياً في كل شغلنا الجاي."

        if act in ("delete", "remove"):
            if not rule_id:
                return "حدد رقم القاعدة (rule_id) اللي عايز تمسحها."
            ok = await delete_persona_rule(user_id, int(rule_id))
            return f"OK: تم حذف القاعدة السلوكية [#{rule_id}]." if ok else f"لم أجد قاعدة نشطة برقم [#{rule_id}]."

        if act in ("consolidate_now", "consolidate", "dream"):
            res = await consolidate_user_episodic_memory(user_id, tz=tz, use_llm=True)
            rules_out = res.get("rules") or []
            if not rules_out:
                return (
                    f"راجعت تفاعلات اليوم ({res.get('episodes_processed', 0)} تفاعل) — "
                    "مفيش قواعد سلوكية جديدة اتضافت حالياً، وقواعدك الحالية محفوظة وفعّالة."
                )
            lines = [
                f"✨ تم تلخيص ذاكرة اليوم واستخلاص/تحديث {len(rules_out)} قاعدة سلوكية:\n"
            ]
            for r in rules_out:
                tag = "جديدة" if r.get("is_new") else "مُؤكَّدة"
                lines.append(f"• [#{r['id']}] ({tag}) {r['rule_text']}")
            return "\n".join(lines)

        rules = await get_user_persona_rules(user_id, active_only=True, limit=20, min_confidence=0.55)
        if not rules:
            return "لسه مفيش قواعد سلوكية متسجلة في ذاكرتك الشخصية — بتعلم أسلوبك وتفضيلاتك تلقائياً كل ليلة، وتقدر تقولي أي قاعدة تحب أحفظها فوراً!"
        lines = [f"🧠 القواعد السلوكية اللي فاهمها عنك وبلتزم بيها تلقائياً ({len(rules)}):\n"]
        for r in rules:
            cat_ar = _CATEGORY_AR.get(r.get("category") or "general", "تفضيلات عامة")
            lines.append(f"• [#{r['id']}] {r['rule_text']} ({cat_ar})")
        return "\n".join(lines)

    return [manage_persona_rules]
