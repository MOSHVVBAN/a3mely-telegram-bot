"""Autonomous Multi-Step Background Agent (Async Goal-Driven Agent).

Turns open-ended user goals into persistent, autonomous background missions stored in SQLite:
Example goal:
  "راقبلي مشاريع الـ Next.js على مستقل، أول ما ينزل مشروع ميزانيته فوق 200 دولار وتقييم صاحبه
   فوق 4.5، اكتبلي عرض مناسب لخبراتي، وحضّرهولي في كارت الموافقة، ولو مجاش مشاريع لحد بكره
   بالليل ابعتلي ملخص السوق كان عامل إزاي."

Unlike a dumb Cron Job, each tick:
1. Fetches candidates across target platforms / custom URLs (using Self-Healing DOM + phone fallback).
2. Inspects full project details, parses real budget & client rating, and makes autonomous sub-decisions:
   - Ignores weak / low-budget / low-rating / high-risk / duplicate / mismatched candidates (recording why).
   - Evaluates strong candidates through all 8 permanent Job Application Gates.
   - Drafts a profile-grounded proposal and opens an interactive 1-Tap Approval Card (`web_interact`)
     or executes Autopilot if explicitly requested.
3. Tracks market telemetry across every scan so if the deadline expires with 0 matches, it sends a
   structured Arabic Market Summary Report automatically and closes the mission cleanly.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
import json
import logging
import re
from typing import Any
from zoneinfo import ZoneInfo

from aiogram import Bot
from apscheduler.triggers.interval import IntervalTrigger

from core.brain_backup import backup_db_snapshot
from core.db import get_db, record_local_brain_hit
from core.groq_client import groq_chat_sync
from core.scheduler import get_tz
import features.freelance_radar as _fr
from features.freelance_radar import (
    _detect_platforms_from_text,
    _matches_keywords,
    prepare_validated_radar_package,
)
from features.job_apply_engine import run_pre_apply_gates
from knowledge.text_utils import normalize_text


async def init_goal_agent_tables() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS autonomous_goals (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            chat_id INTEGER NOT NULL,
            goal_text TEXT NOT NULL,
            keywords TEXT NOT NULL DEFAULT '',
            platforms TEXT NOT NULL DEFAULT 'all',
            custom_urls TEXT NOT NULL DEFAULT '',
            min_budget REAL DEFAULT NULL,
            min_client_rating REAL DEFAULT NULL,
            min_match_score INTEGER NOT NULL DEFAULT 70,
            action_mode TEXT NOT NULL DEFAULT 'prepare_approval_card',
            deadline_at TEXT NOT NULL DEFAULT '',
            send_summary_if_none INTEGER NOT NULL DEFAULT 1,
            seen_urls_json TEXT NOT NULL DEFAULT '[]',
            stats_json TEXT NOT NULL DEFAULT '{}',
            status TEXT NOT NULL DEFAULT 'active',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS autonomous_goal_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            goal_id INTEGER NOT NULL,
            scanned_count INTEGER NOT NULL DEFAULT 0,
            matched_count INTEGER NOT NULL DEFAULT 0,
            decisions_json TEXT NOT NULL DEFAULT '[]',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_auto_goals_status ON autonomous_goals(status, user_id)"
    )
    for col_sql in (
        "ALTER TABLE autonomous_goals ADD COLUMN goal_type TEXT NOT NULL DEFAULT 'freelance'",
        "ALTER TABLE autonomous_goals ADD COLUMN plan_json TEXT NOT NULL DEFAULT '{}'",
        "ALTER TABLE autonomous_goals ADD COLUMN step_state_json TEXT NOT NULL DEFAULT '{}'",
        "ALTER TABLE autonomous_goals ADD COLUMN phone_actions_json TEXT NOT NULL DEFAULT '[]'",
    ):
        try:
            await db.execute(col_sql)
        except Exception:
            pass
    await db.commit()


def extract_client_rating(text: str) -> float | None:
    """Extract client/employer rating (out of 5.0) from Arabic or English project pages."""
    raw = text or ""
    patterns = (
        r"(?:تقييم\s*(?:صاحب\s*المشروع|العميل|المعلن)?|التقييم|client\s*rating|employer\s*rating|rating)\s*[:\-]?\s*(\d(?:\.\d{1,2})?)(?:\s*/\s*5)?",
        r"(\d(?:\.\d{1,2})?)\s*(?:/\s*5|من\s*5|نجوم|نجمة|stars?)",
        r"[★⭐]\s*(\d(?:\.\d{1,2})?)",
    )
    for pat in patterns:
        m = re.search(pat, raw, flags=re.IGNORECASE)
        if m:
            try:
                val = float(m.group(1))
                if 0.0 < val <= 5.0:
                    return round(val, 2)
            except ValueError:
                continue
    return None


def extract_project_budget_usd(text: str) -> tuple[float | None, float | None]:
    """Return `(budget_min, budget_max)` extracted from project description or Mostaql/Upwork card."""
    raw = text or ""
    # Range patterns: "$50 - $80", "$300-$400", "200 - 350 دولار", "200 إلى 400 $"
    m_range = re.search(
        r"\$\s*(\d[\d,]*(?:\.\d+)?)\s*(?:-|–|—|to|إلى|الى)\s*\$?\s*(\d[\d,]*(?:\.\d+)?)",
        raw,
        flags=re.IGNORECASE,
    )
    if not m_range:
        m_range = re.search(
            r"(\d[\d,]*(?:\.\d+)?)\s*(?:-|–|—|to|إلى|الى)\s*(\d[\d,]*(?:\.\d+)?)\s*(?:\$|دولار|usd)",
            raw,
            flags=re.IGNORECASE,
        )
    if m_range:
        try:
            a = float(m_range.group(1).replace(",", ""))
            b = float(m_range.group(2).replace(",", ""))
            return min(a, b), max(a, b)
        except ValueError:
            pass

    # Single explicit budget: "الميزانية $300", "ميزانية 250 دولار", "$250"
    m_single = re.search(
        r"(?:ميزاني[هة]|الميزاني[هة]|budget)\s*[:\-]?\s*\$?\s*(\d[\d,]*(?:\.\d+)?)\s*(?:دولار|\$|usd)?",
        raw,
        flags=re.IGNORECASE,
    )
    if not m_single:
        m_single = re.search(r"\$\s*(\d[\d,]*(?:\.\d+)?)", raw)
    if not m_single:
        m_single = re.search(r"(\d[\d,]*(?:\.\d+)?)\s*(?:دولار|usd)", raw, flags=re.IGNORECASE)
    if m_single:
        try:
            v = float(m_single.group(1).replace(",", ""))
            return v, v
        except ValueError:
            pass
    return None, None


def parse_goal_constraints(
    goal_text: str,
    tz: ZoneInfo | None = None,
    ref_dt: datetime | None = None,
    now_dt: datetime | None = None,
) -> dict[str, Any]:
    """Parse structured constraints (keywords, platforms, min_budget, min_client_rating, deadline, action_mode) from natural text."""
    raw = (goal_text or "").strip()
    norm = normalize_text(raw)
    now_dt = ref_dt or now_dt or datetime.now(tz or get_tz())

    platforms = _detect_platforms_from_text(norm, raw)
    urls = [u.rstrip(".,،)") for u in re.findall(r"https?://\S+", raw)]

    # 1. Min budget
    min_budget: float | None = None
    m_bud = re.search(
        r"(?:ميزانيت[هها]|الميزاني[هة]|سعر[هها]?|budget)\s*(?:فوق|اكتر من|أكثر من|اعلى من|أعلى من|تزيد عن|لا تقل عن|من|>=|>|above|over|min)?\s*\$?\s*(\d[\d,]*(?:\.\d+)?)",
        raw,
        flags=re.IGNORECASE,
    )
    if not m_bud:
        m_bud = re.search(
            r"(?:فوق|اكتر من|أكثر من|أعلى من|over|above)\s*\$?\s*(\d[\d,]*(?:\.\d+)?)\s*(?:دولار|\$|usd|جنيه|egp)",
            raw,
            flags=re.IGNORECASE,
        )
    if m_bud:
        try:
            min_budget = float(m_bud.group(1).replace(",", ""))
        except ValueError:
            min_budget = None

    # 2. Min client rating (numeric OR qualitative Arabic like "تقييم صاحبه كويس / ممتاز / عالي")
    min_rating: float | None = None
    m_rat = re.search(
        r"(?:تقييم\s*(?:صاحب[هها]?|العميل)?|rating)\s*(?:فوق|اكتر من|أكثر من|اعلى من|أعلى من|>=|>|above|over|min)?\s*(\d(?:\.\d{1,2})?)",
        raw,
        flags=re.IGNORECASE,
    )
    if m_rat:
        try:
            rv = float(m_rat.group(1))
            if 0.0 < rv <= 5.0:
                min_rating = rv
        except ValueError:
            min_rating = None
    if min_rating is None and ("تقييم" in norm or "rating" in raw.lower()):
        if any(w in norm for w in ("ممتاز", "عالي", "عالى", "قوي", "high", "excellent")):
            min_rating = 4.5
        elif any(w in norm for w in ("كويس", "جيد", "محترم", "مقبول", "good")):
            min_rating = 4.0

    # 3. Keywords (tech/domain terms mentioned in the goal)
    kw_hits: list[str] = []
    tech_candidates = (
        "Next.js", "NextJS", "React", "TypeScript", "JavaScript", "Python", "FastAPI", "Django",
        "Node.js", "Laravel", "PHP", "WordPress", "Shopify", "Flutter", "Android", "iOS",
        "AI", "LLM", "Telegram", "Scraping", "UI/UX", "Figma", "SEO", "Vue", "Angular", "SQL",
    )
    low_raw = raw.lower()
    for tc in tech_candidates:
        t_low = tc.lower()
        if t_low in ("ai", "sql", "php", "seo", "ios", "vue"):
            if re.search(rf"(?<![a-z0-9]){re.escape(t_low)}(?![a-z0-9])", low_raw):
                kw_hits.append(tc)
        elif t_low in low_raw:
            kw_hits.append(tc)
    if "نكست" in norm and "Next.js" not in kw_hits:
        kw_hits.append("Next.js")
    if "رياكت" in norm and "React" not in kw_hits:
        kw_hits.append("React")
    if "بايثون" in norm and "Python" not in kw_hits:
        kw_hits.append("Python")
    if "ووردبريس" in norm or "وردبريس" in norm:
        if "WordPress" not in kw_hits:
            kw_hits.append("WordPress")

    # 4. Deadline inference (respect explicit clock hour like "لحد بكره الساعة 9 الصبح" FIRST!)
    deadline_dt: datetime | None = None
    m_clock = re.search(
        r"(?:الساع[هة]|ساع[هة]|at)\s*(\d{1,2})(?::(\d{2}))?\s*(الصبح|صباحا|صباحاً|مساء|مساءً|بالليل|بليل|الضهر|الظهر|العصر|am|pm)?",
        raw,
        flags=re.IGNORECASE,
    )
    has_tomorrow = any(k in norm for k in ("بكره", "بكرة", "غدا", "tomorrow"))
    has_today_only = any(k in norm for k in ("النهارده", "النهاردة", "اليوم", "today")) and not has_tomorrow
    if m_clock and (has_tomorrow or has_today_only or "لحد" in norm or "حتى" in norm):
        hr = int(m_clock.group(1))
        mn = int(m_clock.group(2) or 0)
        period = normalize_text(m_clock.group(3) or "").lower()
        if period in ("مساء", "بالليل", "بليل", "العصر", "pm") and 1 <= hr <= 11:
            hr += 12
        elif period in ("الصبح", "صباحا", "am") and hr == 12:
            hr = 0
        hr = max(0, min(23, hr))
        mn = max(0, min(59, mn))
        base_day = (now_dt + timedelta(days=1)) if has_tomorrow else now_dt
        deadline_dt = base_day.replace(hour=hr, minute=mn, second=0, microsecond=0)
        if not has_tomorrow and deadline_dt <= now_dt:
            deadline_dt += timedelta(days=1)
    elif any(k in norm for k in ("بكره بالليل", "بكرة بالليل", "بكره بليل", "بكرة بليل", "غدا مساء", "tomorrow night", "tomorrow evening")):
        tmr = now_dt + timedelta(days=1)
        deadline_dt = tmr.replace(hour=21, minute=0, second=0, microsecond=0)
    elif any(k in norm for k in ("بكره الصبح", "بكرة الصبح", "tomorrow morning")):
        tmr = now_dt + timedelta(days=1)
        deadline_dt = tmr.replace(hour=9, minute=0, second=0, microsecond=0)
    elif any(k in norm for k in ("لحد بكره", "لحد بكرة", "حتى غدا", "until tomorrow")):
        tmr = now_dt + timedelta(days=1)
        deadline_dt = tmr.replace(hour=21, minute=0, second=0, microsecond=0)
    elif any(k in norm for k in ("النهارده بالليل", "النهاردة بالليل", "tonight")):
        deadline_dt = now_dt.replace(hour=22, minute=0, second=0, microsecond=0)
        if deadline_dt <= now_dt:
            deadline_dt += timedelta(days=1)
    else:
        m_hrs = re.search(r"(?:لمد[هة]|خلال|لحد|for)\s*(\d{1,3})\s*(?:ساع[هة]|ساعات|hours?|hrs?)", raw, flags=re.IGNORECASE)
        m_days = re.search(r"(?:لمد[هة]|خلال|لحد|for)\s*(\d{1,2})\s*(?:يوم|ايام|أيام|days?)", raw, flags=re.IGNORECASE)
        if m_hrs:
            deadline_dt = now_dt + timedelta(hours=max(1, min(168, int(m_hrs.group(1)))))
        elif m_days:
            deadline_dt = now_dt + timedelta(days=max(1, min(14, int(m_days.group(1)))))
        else:
            deadline_dt = now_dt + timedelta(hours=36)

    # 5. Action mode
    if any(k in norm for k in ("من غير ما ترجعلي", "بدون ما ترجعلي", "تلقائي بدون", "قدم تلقائيا", "auto apply", "auto_apply")):
        action_mode = "auto_apply"
    elif any(k in norm for k in ("كارت الموافق", "بطاقه التاكيد", "حضرهولي", "حضرلي", "اكتبلي عرض", "اجهزهولي", "approval card")):
        action_mode = "prepare_approval_card"
    else:
        action_mode = "prepare_approval_card"

    # Distinguish "ابعتلي ملخص السوق وبلاش تبعتلي تنبيهات فاضية" (summary=True, no empty spam!)
    # from "لو ملقتش حاجة بلاش تبعتلي حاجة" (summary=False, 100% silent if none!)
    explicit_summary_req = any(
        k in norm for k in ("ملخص السوق", "ملخص", "تقرير السوق", "تقرير", "قولي كان عامل ازاي", "summary", "report")
    )
    explicit_no_summary = any(k in norm for k in ("بلاش ملخص", "بدون ملخص", "متبعتش ملخص", "no summary"))
    silence_if_none = any(
        k in norm for k in ("بلاش تبعتلي حاج", "متبعتش حاج", "ماتبعتش حاج", "بلاش تبعتلي", "متبعتش", "ماتبعتش", "اسكت", "لا ترسل", "don't send")
    )
    if explicit_no_summary:
        send_summary = False
    elif explicit_summary_req:
        send_summary = True
    else:
        send_summary = not silence_if_none

    return {
        "keywords": ", ".join(kw_hits),
        "platforms": platforms,
        "custom_urls": ", ".join(urls),
        "min_budget": min_budget,
        "min_client_rating": min_rating,
        "action_mode": action_mode,
        "deadline_at": deadline_dt.isoformat() if deadline_dt else "",
        "send_summary_if_none": send_summary,
    }

__all__ = ['annotations', 'asyncio', 'datetime', 'timedelta', 'json', 'logging', 're', 'Any', 'ZoneInfo', 'Bot', 'IntervalTrigger', 'backup_db_snapshot', 'get_db', 'record_local_brain_hit', 'groq_chat_sync', 'get_tz', '_fr', '_detect_platforms_from_text', '_matches_keywords', 'prepare_validated_radar_package', 'run_pre_apply_gates', 'normalize_text', 'init_goal_agent_tables', 'extract_client_rating', 'extract_project_budget_usd', 'parse_goal_constraints']
