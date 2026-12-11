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


async def create_autonomous_goal(
    user_id: int,
    chat_id: int,
    goal_text: str,
    *,
    keywords: str = "",
    platforms: str = "",
    custom_urls: str = "",
    min_budget: float | None = None,
    min_client_rating: float | None = None,
    min_match_score: int = 70,
    action_mode: str = "",
    deadline_hours: float | None = None,
    deadline_at: str = "",
    send_summary_if_none: bool = True,
    goal_type: str = "",
    phone_actions_json: str = "",
    tz: ZoneInfo | None = None,
) -> tuple[int, str]:
    """Create and persist a Goal-Driven Background Agent mission in SQLite (freelance OR universal web+phone)."""
    await init_goal_agent_tables()
    used_tz = tz or get_tz()
    parsed = parse_goal_constraints(goal_text, tz=used_tz)

    from features.goal_planner import build_universal_goal_plan, is_universal_or_phone_goal

    is_universal = is_universal_or_phone_goal(goal_text, explicit_goal_type=goal_type, phone_actions_json=phone_actions_json)
    univ_plan = (
        build_universal_goal_plan(
            goal_text,
            custom_urls=custom_urls or parsed["custom_urls"],
            keywords=keywords or parsed["keywords"],
            phone_actions_json=phone_actions_json,
        )
        if is_universal
        else {}
    )
    final_goal_type = str(univ_plan.get("goal_type") or "freelance") if is_universal else "freelance"
    final_phone_actions = list(univ_plan.get("phone_actions") or [])

    final_kw = keywords.strip() or parsed["keywords"]
    final_plats = platforms.strip() or parsed["platforms"] or "all"
    final_urls = custom_urls.strip() or parsed["custom_urls"]
    final_budget = float(min_budget) if (min_budget is not None and float(min_budget) > 0) else parsed["min_budget"]
    final_rating = float(min_client_rating) if (min_client_rating is not None and float(min_client_rating) > 0) else parsed["min_client_rating"]
    final_action = (action_mode.strip().lower() if action_mode.strip() else parsed["action_mode"])
    if final_action not in ("prepare_approval_card", "notify_only", "auto_apply", "phone_action"):
        final_action = "phone_action" if final_phone_actions else "prepare_approval_card"
    elif is_universal and final_phone_actions and not action_mode.strip():
        final_action = "phone_action"

    final_deadline = deadline_at.strip()
    if not final_deadline:
        if deadline_hours and float(deadline_hours) > 0:
            final_deadline = (datetime.now(used_tz) + timedelta(hours=float(deadline_hours))).isoformat()
        else:
            final_deadline = parsed["deadline_at"]
    final_send_summary = bool(send_summary_if_none) and bool(parsed.get("send_summary_if_none", True))

    init_stats = {
        "runs": 0,
        "scanned": 0,
        "matched": 0,
        "rejected_keyword": 0,
        "rejected_budget": 0,
        "rejected_rating": 0,
        "rejected_quality": 0,
        "budgets_seen": [],
        "ratings_seen": [],
        "sample_titles": [],
        "reject_log": [],
    }

    db = await get_db()
    cur = await db.execute(
        """
        INSERT INTO autonomous_goals (
            user_id, chat_id, goal_text, keywords, platforms, custom_urls,
            min_budget, min_client_rating, min_match_score, action_mode,
            deadline_at, send_summary_if_none, seen_urls_json, stats_json, status,
            goal_type, plan_json, step_state_json, phone_actions_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '[]', ?, 'active', ?, ?, '{}', ?)
        """,
        (
            user_id,
            chat_id,
            goal_text.strip()[:500],
            final_kw[:200],
            final_plats[:120],
            final_urls[:500],
            final_budget,
            final_rating,
            max(40, min(95, int(min_match_score or 70))),
            final_action,
            final_deadline,
            1 if final_send_summary else 0,
            json.dumps(init_stats, ensure_ascii=False),
            final_goal_type,
            json.dumps(univ_plan, ensure_ascii=False),
            json.dumps(final_phone_actions, ensure_ascii=False),
        ),
    )
    await db.commit()
    goal_id = int(cur.lastrowid)
    try:
        asyncio.create_task(backup_db_snapshot())
    except RuntimeError:
        pass

    if is_universal:
        src_lbl = univ_plan.get("watch_source", "web_search")
        act_names = ", ".join(a.get("action", "") for a in final_phone_actions) or "تنبيه فوري على تليجرام"
        return (
            goal_id,
            f"🤖 تم تشغيل وكيل المهام الذاتية المستقلة #{goal_id} بنجاح!\n\n"
            f"• الهدف: {goal_text.strip()[:180]}\n"
            f"• مصدر المراقبة التكيفي: {src_lbl}\n"
            f"• التنفيذ التلقائي عند تحقق الشرط: {act_names}\n"
            f"• الموعد النهائي: {final_deadline[:16].replace('T', ' ')}\n\n"
            "الوكيل شغال في الخلفية باستمرار، بيتكيّف تلقائياً مع أي تغيير في المصادر، وهينفّذ خطوة بخطوة فور تحقق الشرط.",
        )

    conds: list[str] = []
    if final_kw:
        conds.append(f"• التخصص/الكلمات: {final_kw}")
    conds.append(f"• المنصات: {final_plats}")
    if final_budget is not None:
        conds.append(f"• الحد الأدنى للميزانية: ${final_budget:g}")
    if final_rating is not None:
        conds.append(f"• الحد الأدنى لتقييم العميل: {final_rating:g}/5")
    action_ar = {
        "prepare_approval_card": "كتابة عرض مخصص وتجهيزه في كارت الموافقة بضغطة واحدة",
        "auto_apply": "تقديم تلقائي بعد اجتياز الـ 8 بوابات والشروط بالكامل",
        "notify_only": "تنبيه فوري بتفاصيل الفرصة",
        "phone_action": "تنفيذ تلقائي على الموبايل عند تحقق الشرط",
    }[final_action]
    conds.append(f"• التصرف عند التطابق: {action_ar}")
    if final_deadline:
        conds.append(f"• موعد تقرير ملخص السوق (لو مفيش مطابق): {final_deadline[:16].replace('T', ' ')}")

    return (
        goal_id,
        f"🤖 تم تشغيل وكيل المهام الخلفية للهدف #{goal_id} بنجاح!\n\n"
        + "\n".join(conds)
        + "\n\nالوكيل هيفحص السوق باستمرار، يتجاهل المشاريع الضعيفة تلقائياً، ويتحرك فوراً مع الفرص القوية فقط.",
    )


async def list_autonomous_goals(user_id: int) -> str:
    await init_goal_agent_tables()
    db = await get_db()
    rows = await (
        await db.execute(
            "SELECT id, goal_text, keywords, platforms, min_budget, min_client_rating, action_mode, status, deadline_at, send_summary_if_none, stats_json "
            "FROM autonomous_goals WHERE user_id = ? AND status = 'active' ORDER BY id DESC LIMIT 15",
            (user_id,),
        )
    ).fetchall()

    # Also check if a general Freelance Radar subscription is active so the user sees the complete picture!
    radar_status: dict[str, Any] | None = None
    try:
        from features.freelance_radar import get_radar_status

        st_r = await get_radar_status(user_id)
        if st_r and int(st_r.get("active") or 0) == 1:
            radar_status = st_r
    except Exception:
        radar_status = None

    if not rows and not radar_status:
        return "🤖 مفيش أهداف خلفية أو رادارات مراقبة نشطة حالياً في قاعدة البيانات."

    lines: list[str] = []
    if rows:
        lines.append(f"🤖 أهدافك الخلفية النشطة ({len(rows)}):\n")
        mode_map = {
            "prepare_approval_card": "تجهيز عرض في كارت الموافقة",
            "auto_apply": "تقديم تلقائي",
            "notify_only": "تنبيه فقط",
        }
        for r in rows:
            try:
                st = json.loads(r["stats_json"] or "{}")
            except Exception:
                st = {}
            bud = f"≥${r['min_budget']:g}" if r["min_budget"] is not None else "غير محدد"
            rat = f"≥{r['min_client_rating']:g}/5" if r["min_client_rating"] is not None else "غير محدد"
            mode_ar = mode_map.get(str(r["action_mode"] or ""), "كارت الموافقة")
            sum_ar = "ملخص السوق عند الانتهاء" if int(r["send_summary_if_none"] or 0) else "صامت تماماً لو مفيش مطابق"
            dl = str(r["deadline_at"] or "")[:16].replace("T", " ") or "غير محدد"
            lines.append(
                f"• [هدف #{r['id']}] {r['goal_text'][:120]}\n"
                f"  - الكلمات: {r['keywords'] or 'عام'} | المنصات: {r['platforms']}\n"
                f"  - الميزانية: {bud} | تقييم العميل: {rat}\n"
                f"  - التصرف: {mode_ar} | عند عدم وجود مطابق: {sum_ar}\n"
                f"  - الموعد النهائي: {dl} | جولات الفحص: {st.get('runs', 0)} (فُحص {st.get('scanned', 0)} / مطابق {st.get('matched', 0)})"
            )
        lines.append("\nلإيقاف أي هدف اكتب: «وقف الهدف رقم 1»")
    else:
        lines.append("🤖 مفيش أهداف مشروطة (Autonomous Goals) مسجلة حالياً.")

    if radar_status:
        r_plats = radar_status.get("platforms") or "all"
        r_kws = radar_status.get("keywords") or "حسب بروفايلك"
        r_auto = "تقديم تلقائي" if int(radar_status.get("auto_apply") or 0) else "كارت موافقة قبل التقديم"
        lines.append(
            f"\n🎯 رادار الفرص العام نشط حالياً:\n"
            f"  - المنصات: {r_plats} | الكلمات: {r_kws} | الوضع: {r_auto}"
        )
    return "\n".join(lines)


async def cancel_autonomous_goal(user_id: int, goal_id: int) -> bool:
    await init_goal_agent_tables()
    db = await get_db()
    cur = await db.execute(
        "UPDATE autonomous_goals SET status = 'paused', updated_at = CURRENT_TIMESTAMP WHERE id = ? AND user_id = ? AND status = 'active'",
        (goal_id, user_id),
    )
    await db.commit()
    return cur.rowcount > 0


def _build_market_summary_report(goal: dict[str, Any], stats: dict[str, Any]) -> str:
    """Build a crisp Arabic Market Summary Report when a goal deadline arrives with 0 qualifying matches."""
    scanned = int(stats.get("scanned", 0))
    runs = int(stats.get("runs", 0))
    rej_kw = int(stats.get("rejected_keyword", 0))
    rej_bud = int(stats.get("rejected_budget", 0))
    rej_rat = int(stats.get("rejected_rating", 0))
    rej_qual = int(stats.get("rejected_quality", 0))
    budgets = [float(b) for b in (stats.get("budgets_seen") or []) if isinstance(b, (int, float))]
    ratings = [float(r) for r in (stats.get("ratings_seen") or []) if isinstance(r, (int, float))]
    titles = list(stats.get("sample_titles") or [])[:5]

    kw_lbl = goal.get("keywords") or "المجال المطلوب"
    plats = goal.get("platforms") or "المنصات المختارة"
    avg_b = round(sum(budgets) / len(budgets), 1) if budgets else None
    max_b = round(max(budgets), 1) if budgets else None
    avg_r = round(sum(ratings) / len(ratings), 2) if ratings else None

    lines = [
        f"📊 ملخص السوق — الهدف #{goal['id']} ({kw_lbl} على {plats})",
        "",
        f"انتهت مهلة المتابعة بدون ظهور مشروع واحد يستوفي كل شروطك معاً، وده ملخص اللي رصدته خلال {max(1, runs)} جولة فحص:",
        f"• إجمالي المشاريع التي تم فحصها: {scanned} مشروع",
    ]
    if avg_b is not None:
        lines.append(f"• متوسط الميزانيات المرصودة: ${avg_b:g} (أعلى ميزانية: ${max_b:g})")
    if avg_r is not None:
        lines.append(f"• متوسط تقييم أصحاب المشاريع: {avg_r:g}/5")

    reasons: list[str] = []
    if rej_bud:
        reasons.append(f"{rej_bud} بميزانية أقل من الحد المطلوب")
    if rej_rat:
        reasons.append(f"{rej_rat} بتقييم عميل أقل من المطلوب")
    if rej_kw:
        reasons.append(f"{rej_kw} خارج تخصص ({kw_lbl})")
    if rej_qual:
        reasons.append(f"{rej_qual} لم تجتز فحص الجودة والمخاطر بالـ 8 بوابات")
    if reasons:
        lines.append("• أسباب الاستبعاد: " + "، ".join(reasons))
    if titles:
        lines.append("\n📌 أمثلة من المشاريع اللي نزلت في السوق:")
        for t in titles:
            lines.append(f"  - {t[:90]}")

    # Optional short strategic advice
    if rej_bud and not rej_kw:
        tip = "السوق فيه طلب فعلي لكن الميزانيات كانت أقل من شرطك؛ ممكن تجرب خفض حد الميزانية شوية أو توسيع المنصات (مثل Upwork / RemoteOK)."
    elif scanned == 0 or rej_kw == scanned:
        tip = f"كان في هدوء ملحوظ في مشاريع «{kw_lbl}» خلال الفترة دي؛ ممكن أكمّل المتابعة يومين كمان أو أوسّع الكلمات المفتاحية."
    else:
        tip = "تقدر تقولي «شغّل هدف جديد» بشروط أوسع لو حابب نكمل المتابعة."
    lines.append(f"\n💡 التوصية: {tip}")
    return "\n".join(lines)


async def run_autonomous_goal_tick(
    bot: Bot | None,
    *,
    target_goal_id: int | None = None,
    now_dt: datetime | None = None,
) -> dict[str, int]:
    """Run one intelligent autonomous decision cycle across active goals (evaluates, prepares cards, or sends market summary)."""
    await init_goal_agent_tables()
    tz = get_tz()
    curr = now_dt or datetime.now(tz)
    db = await get_db()

    if target_goal_id is not None:
        rows = await (
            await db.execute("SELECT * FROM autonomous_goals WHERE id = ? AND status = 'active'", (target_goal_id,))
        ).fetchall()
    else:
        rows = await (
            await db.execute("SELECT * FROM autonomous_goals WHERE status = 'active' LIMIT 30")
        ).fetchall()

    summary_counters = {"goals_checked": 0, "cards_prepared": 0, "summaries_sent": 0}

    for raw_g in rows:
        goal = dict(raw_g)
        gid = int(goal["id"])
        uid = int(goal["user_id"])
        cid = int(goal["chat_id"])
        summary_counters["goals_checked"] += 1

        try:
            seen_urls = set(json.loads(goal.get("seen_urls_json") or "[]"))
        except Exception:
            seen_urls = set()
        try:
            stats = json.loads(goal.get("stats_json") or "{}")
        except Exception:
            stats = {}
        stats.setdefault("runs", 0)
        stats.setdefault("scanned", 0)
        stats.setdefault("matched", 0)
        stats.setdefault("rejected_keyword", 0)
        stats.setdefault("rejected_budget", 0)
        stats.setdefault("rejected_rating", 0)
        stats.setdefault("rejected_quality", 0)
        stats.setdefault("budgets_seen", [])
        stats.setdefault("ratings_seen", [])
        stats.setdefault("sample_titles", [])
        stats.setdefault("reject_log", [])

        g_type = str(goal.get("goal_type") or "freelance").strip().lower()
        if g_type != "freelance":
            from features.goal_planner import (
                build_universal_goal_plan,
                evaluate_universal_condition,
                execute_goal_phone_actions,
                observe_universal_goal,
            )

            try:
                plan = json.loads(goal.get("plan_json") or "{}")
            except Exception:
                plan = {}
            if not plan:
                plan = build_universal_goal_plan(
                    str(goal.get("goal_text") or ""),
                    custom_urls=str(goal.get("custom_urls") or ""),
                    keywords=str(goal.get("keywords") or ""),
                    phone_actions_json=str(goal.get("phone_actions_json") or ""),
                )
            try:
                step_state = json.loads(goal.get("step_state_json") or "{}")
            except Exception:
                step_state = {}

            obs_ok, used_src, obs_text = await observe_universal_goal(uid, plan, step_state)
            stats["runs"] = int(stats.get("runs", 0)) + 1
            if obs_ok:
                stats["scanned"] = int(stats.get("scanned", 0)) + 1
            verdict = await evaluate_universal_condition(plan, obs_text) if obs_ok else {"matched": False, "summary_ar": "", "next_query": ""}
            if verdict.get("next_query"):
                step_state["adapted_query"] = verdict["next_query"]
            step_state["last_source"] = used_src

            u_status = "active"
            u_matched = 0
            u_decisions = [{"source": used_src, "obs_ok": obs_ok, "matched": bool(verdict.get("matched"))}]
            if verdict.get("matched"):
                u_matched = 1
                stats["matched"] = int(stats.get("matched", 0)) + 1
                await execute_goal_phone_actions(
                    bot, uid, cid, gid, plan, str(verdict.get("summary_ar") or obs_text[:350])
                )
                summary_counters["cards_prepared"] += 1
                u_status = "completed"
            else:
                deadline_str = str(goal.get("deadline_at") or "").strip()
                if deadline_str:
                    try:
                        dl_dt = datetime.fromisoformat(deadline_str)
                        if dl_dt.tzinfo is None:
                            dl_dt = dl_dt.replace(tzinfo=tz)
                        curr_cmp = curr if curr.tzinfo is not None else curr.replace(tzinfo=tz)
                        if curr_cmp >= dl_dt:
                            if bool(goal.get("send_summary_if_none", 1)) and bot is not None:
                                await bot.send_message(
                                    chat_id=cid,
                                    text=(
                                        f"📊 ملخص انتهاء الهدف الخلفي #{gid}\n\n"
                                        f"• الهدف: {str(goal.get('goal_text') or '')[:180]}\n"
                                        f"• عدد جولات المراقبة: {stats['runs']} (مصدر: {used_src})\n"
                                        f"• النتيجة: لم يتحقق الشرط حتى انتهاء المهلة."
                                    ),
                                )
                                summary_counters["summaries_sent"] += 1
                                u_status = "expired_summarized"
                            else:
                                u_status = "completed"
                    except Exception:
                        pass

            await db.execute(
                """
                UPDATE autonomous_goals
                SET stats_json = ?, step_state_json = ?, status = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (json.dumps(stats, ensure_ascii=False), json.dumps(step_state, ensure_ascii=False), u_status, gid),
            )
            await db.execute(
                """
                INSERT INTO autonomous_goal_runs (goal_id, scanned_count, matched_count, decisions_json)
                VALUES (?, ?, ?, ?)
                """,
                (gid, 1 if obs_ok else 0, u_matched, json.dumps(u_decisions, ensure_ascii=False)),
            )
            await db.commit()
            continue

        kw_list = [k.strip() for k in re.split(r"[,،]+", goal.get("keywords") or "") if len(k.strip()) >= 2]
        min_budget = goal.get("min_budget")
        min_rating = goal.get("min_client_rating")
        min_match = int(goal.get("min_match_score") or 70)
        action_mode = str(goal.get("action_mode") or "prepare_approval_card")

        feed = await asyncio.to_thread(
            _fr._fetch_all_platform_feeds_sync,
            str(goal.get("platforms") or "all"),
            10,
            str(goal.get("keywords") or ""),
            str(goal.get("custom_urls") or ""),
        )

        run_scanned = 0
        run_matched = 0
        run_decisions: list[dict[str, Any]] = []

        for proj in feed:
            purl = str(proj.get("url") or "").strip()
            if not purl or purl in seen_urls:
                continue
            seen_urls.add(purl)
            run_scanned += 1
            stats["scanned"] += 1
            if len(stats["sample_titles"]) < 12:
                stats["sample_titles"].append(str(proj.get("title") or purl)[:100])

            # Step 1: Keyword relevance sub-decision
            if kw_list and not _matches_keywords(proj, kw_list):
                stats["rejected_keyword"] += 1
                run_decisions.append({"url": purl, "decision": "ignore", "reason": "keyword_mismatch"})
                continue

            # Step 2: Inspect full page details for real budget + client rating + 8-gate evaluation
            full_body = str(proj.get("full_text") or "").strip()
            if len(full_body) < 80:
                full_body = await asyncio.to_thread(
                    _fr._fetch_project_full_details_sync, purl, str(proj.get("snippet") or "")
                )
                proj["full_text"] = full_body

            b_min, b_max = extract_project_budget_usd(f"{proj.get('title', '')}\n{proj.get('snippet', '')}\n{full_body}")
            rating = extract_client_rating(f"{proj.get('snippet', '')}\n{full_body}")
            if b_max is not None:
                stats["budgets_seen"].append(b_max)
                stats["budgets_seen"] = stats["budgets_seen"][-30:]
            if rating is not None:
                stats["ratings_seen"].append(rating)
                stats["ratings_seen"] = stats["ratings_seen"][-30:]

            # Step 3: Explicit Budget sub-decision
            if min_budget is not None:
                eff_budget = b_max if b_max is not None else b_min
                if eff_budget is None or eff_budget < float(min_budget):
                    stats["rejected_budget"] += 1
                    run_decisions.append(
                        {"url": purl, "decision": "ignore", "reason": f"budget_below:{eff_budget}<{min_budget}"}
                    )
                    continue

            # Step 4: Explicit Client Rating sub-decision
            if min_rating is not None:
                if rating is None or rating < float(min_rating):
                    stats["rejected_rating"] += 1
                    run_decisions.append(
                        {"url": purl, "decision": "ignore", "reason": f"rating_below:{rating}<{min_rating}"}
                    )
                    continue

            # Step 5: Full 8-Gate Evaluation + Profile-Grounded Proposal Drafting
            if not proj.get("id"):
                import hashlib as _hashlib

                proj["id"] = "g_" + _hashlib.sha256(purl.encode("utf-8")).hexdigest()[:12]
            pkg = await prepare_validated_radar_package(
                uid,
                proj,
                keywords=kw_list,
                min_score=min_match,
                for_auto_apply=(action_mode == "auto_apply"),
            )
            if not pkg:
                stats["rejected_quality"] += 1
                run_decisions.append({"url": purl, "decision": "ignore", "reason": "failed_8_gates"})
                continue

            # Step 6: Execute Goal Action (Prepare Interactive Approval Card!)
            run_matched += 1
            stats["matched"] += 1
            run_decisions.append(
                {
                    "url": purl,
                    "decision": "matched",
                    "action_mode": action_mode,
                    "budget": b_max,
                    "rating": rating,
                }
            )

            if bot is not None:
                if action_mode == "prepare_approval_card":
                    from core.action_confirm import create_pending_confirmation, render_confirmation_preview

                    ok_g, _, job_meta = await run_pre_apply_gates(
                        user_id=uid,
                        url=purl,
                        fields_json=pkg["fields_json"],
                        click_text=pkg["click_text"],
                    )
                    if ok_g:
                        payload = {
                            "url": purl,
                            "fields_json": pkg["fields_json"],
                            "click_text": pkg["click_text"],
                            **job_meta,
                        }
                        extra_meta = (
                            f"🎯 <b>وكيل الهدف الخلفي #{gid} وجد فرصة مطابقة لشروطك بالكامل!</b>\n"
                            f"• الميزانية المرصودة: <b>${b_max:g}</b>" if b_max is not None else f"🎯 <b>وكيل الهدف الخلفي #{gid} وجد فرصة مطابقة!</b>"
                        )
                        if rating is not None:
                            extra_meta += f" | تقييم صاحب المشروع: <b>★ {rating:g}/5</b>"
                        preview = extra_meta + "\n\n" + render_confirmation_preview("web_interact", payload)
                        await create_pending_confirmation(
                            bot,
                            uid,
                            cid,
                            action_type="web_interact",
                            payload=payload,
                            preview_text=preview,
                        )
                        summary_counters["cards_prepared"] += 1
                elif action_mode == "notify_only":
                    await bot.send_message(
                        chat_id=cid,
                        text=(
                            f"🎯 وكيل الهدف #{gid} لقى مشروع مطابق لشروطك!\n\n"
                            f"📌 {proj['title']}\n"
                            f"💰 الميزانية: ${b_max or 'غير محددة'} | ★ التقييم: {rating or 'غير محدد'}\n"
                            f"🔗 {purl}\n\n"
                            f"✍️ العرض المقترح:\n{pkg['proposal'][:1200]}"
                        ),
                    )
                    summary_counters["cards_prepared"] += 1
                elif action_mode == "auto_apply":
                    from features.freelance_radar import _try_autopilot_submit

                    sent_ok, auto_note = await _try_autopilot_submit(uid, pkg)
                    await bot.send_message(
                        chat_id=cid,
                        text=(
                            f"{'⚡ تم التقديم التلقائي' if sent_ok else '🎯 فرصة جاهزة للمراجعة'} عبر وكيل الهدف #{gid}:\n"
                            f"📌 {proj['title']}\n{auto_note}\n🔗 {purl}"
                        ),
                    )
                    summary_counters["cards_prepared"] += 1

        stats["runs"] = int(stats.get("runs", 0)) + 1
        new_status = "active"

        # Step 7: Check deadline expiration -> send Market Summary if 0 matches arrived by deadline!
        deadline_str = str(goal.get("deadline_at") or "").strip()
        if deadline_str:
            try:
                dl_dt = datetime.fromisoformat(deadline_str)
                if dl_dt.tzinfo is None:
                    dl_dt = dl_dt.replace(tzinfo=tz)
                curr_cmp = curr if curr.tzinfo is not None else curr.replace(tzinfo=tz)
                if curr_cmp >= dl_dt:
                    if int(stats.get("matched", 0)) == 0 and bool(goal.get("send_summary_if_none", 1)):
                        report_txt = _build_market_summary_report(goal, stats)
                        if bot is not None:
                            await bot.send_message(chat_id=cid, text=report_txt)
                        summary_counters["summaries_sent"] += 1
                        new_status = "expired_summarized"
                    else:
                        new_status = "completed"
            except Exception:
                pass

        await db.execute(
            """
            UPDATE autonomous_goals
            SET seen_urls_json = ?, stats_json = ?, status = ?, updated_at = CURRENT_TIMESTAMP
            WHERE id = ?
            """,
            (
                json.dumps(list(seen_urls)[-250:], ensure_ascii=False),
                json.dumps(stats, ensure_ascii=False),
                new_status,
                gid,
            ),
        )
        await db.execute(
            """
            INSERT INTO autonomous_goal_runs (goal_id, scanned_count, matched_count, decisions_json)
            VALUES (?, ?, ?, ?)
            """,
            (gid, run_scanned, run_matched, json.dumps(run_decisions[:25], ensure_ascii=False)),
        )
        await db.commit()

    return summary_counters


def register_goal_agent_job(scheduler, bot: Bot) -> None:
    """Run the Async Goal-Driven Background Agent every 15 minutes."""
    scheduler.add_job(
        run_autonomous_goal_tick,
        trigger=IntervalTrigger(minutes=15),
        args=[bot],
        id="autonomous_goal_agent_tick",
        replace_existing=True,
    )


async def try_local_goal_agent_command(
    user_id: int, chat_id: int, norm: str, clean_raw: str, today_str: str
) -> str | None:
    """Zero-API NLU for listing or pausing active autonomous background goals."""
    if norm in ("اهدافي الخلفيه", "الاهداف الخلفيه", "الاهداف النشطه", "مهام الخلفيه", "وكيل المهام"):
        await record_local_brain_hit(today_str)
        return await list_autonomous_goals(user_id)

    m_stop = re.match(r"^(?:وقف|الغي|احذف|امسح)\s+(?:الهدف|هدف)\s+(?:رقم\s+)?#?(\d+)$", norm)
    if m_stop:
        ok = await cancel_autonomous_goal(user_id, int(m_stop.group(1)))
        await record_local_brain_hit(today_str)
        return f"🛑 تم إيقاف الهدف الخلفي #{m_stop.group(1)} بنجاح." if ok else "ملقتش هدف نشط بالرقم ده."
    return None


async def get_active_autonomous_goals_rows(user_id: int) -> list[dict]:
    """Return authoritative active autonomous_goals rows for system prompt grounding (never fabricated!)."""
    await init_goal_agent_tables()
    db = await get_db()
    rows = await (
        await db.execute(
            "SELECT id, goal_text, keywords, platforms, min_budget, min_client_rating, action_mode, deadline_at, send_summary_if_none "
            "FROM autonomous_goals WHERE user_id = ? AND status = 'active' ORDER BY id DESC LIMIT 12",
            (user_id,),
        )
    ).fetchall()
    return [dict(r) for r in rows]


def build_goal_agent_tools(bot: Bot | None, user_id: int, chat_id: int, tz: ZoneInfo, _mark) -> list:
    async def manage_autonomous_goal(
        action: str = "create",
        goal_text: str = "",
        keywords: str = "",
        platforms: str = "all",
        custom_urls: str = "",
        min_budget: float = 0.0,
        min_client_rating: float = 0.0,
        min_match_score: int = 70,
        action_mode: str = "prepare_approval_card",
        deadline_hours: float = 0.0,
        send_summary_if_none: bool = True,
        goal_type: str = "",
        phone_actions_json: str = "",
        goal_id: int = 0,
    ) -> str:
        """Create, list, run immediately, or pause an Autonomous Multi-Step Background Goal Agent in SQLite!
        Handles BOTH freelance/job goals AND ANY universal web-to-phone or device-monitoring background goal
        (e.g., watching any website/price/news/SMS/battery/downloads and automatically executing phone actions
        like urgent_ring, ringer, save_note, open_app, sms_send [confirmation-gated], or ui_macro!).
        - `action`: 'create' | 'list' | 'run_now' | 'cancel'
        - `goal_type`: '' (auto-detect) | 'freelance' | 'web_to_phone' | 'device_monitor' | 'universal'
        - `phone_actions_json`: optional JSON list of phone actions `[{"action":"urgent_ring|ringer|tts|save_note|open_app|sms_send|ui_macro", "params":{...}}]`
        - `action_mode`: 'prepare_approval_card' (default), 'phone_action', 'notify_only', or 'auto_apply'."""
        _mark(
            "manage_autonomous_goal",
            action=action,
            goal_type=goal_type[:30],
            keywords=keywords[:60],
            platforms=platforms[:40],
            min_budget=min_budget,
            min_client_rating=min_client_rating,
        )
        act = (action or "create").strip().lower()
        if act == "list":
            return await list_autonomous_goals(user_id)
        if act in ("cancel", "stop", "delete"):
            ok = await cancel_autonomous_goal(user_id, int(goal_id))
            return f"🛑 تم إيقاف الهدف الخلفي #{goal_id}." if ok else f"ملقتش هدف نشط رقم #{goal_id}."
        if act == "run_now":
            res = await run_autonomous_goal_tick(bot, target_goal_id=int(goal_id) if goal_id else None)
            return (
                f"✅ تم تشغيل جولة فحص فورية للوكيل الخلفي "
                f"(أهداف: {res['goals_checked']} | إجراءات/كروت جاهزة: {res['cards_prepared']} | ملخصات: {res['summaries_sent']})."
            )

        _, msg = await create_autonomous_goal(
            user_id=user_id,
            chat_id=chat_id,
            goal_text=goal_text or f"مراقبة {keywords} على {platforms}",
            keywords=keywords,
            platforms=platforms,
            custom_urls=custom_urls,
            min_budget=min_budget if min_budget > 0 else None,
            min_client_rating=min_client_rating if min_client_rating > 0 else None,
            min_match_score=min_match_score,
            action_mode=action_mode,
            deadline_hours=deadline_hours if deadline_hours > 0 else None,
            send_summary_if_none=bool(send_summary_if_none),
            goal_type=goal_type,
            phone_actions_json=phone_actions_json,
            tz=tz,
        )
        return msg

    return [manage_autonomous_goal]
