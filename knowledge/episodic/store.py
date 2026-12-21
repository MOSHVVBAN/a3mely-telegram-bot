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


def _get_default_tz() -> ZoneInfo:
    return ZoneInfo(os.getenv("DEFAULT_TIMEZONE", "Africa/Cairo"))


async def init_episodic_memory_tables() -> None:
    """Create `user_persona_rules`, `daily_episode_buffer`, and `episodic_consolidation_runs` tables."""
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS user_persona_rules (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            rule_key TEXT NOT NULL,
            rule_text TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'general',
            confidence REAL NOT NULL DEFAULT 0.78,
            evidence_count INTEGER NOT NULL DEFAULT 1,
            evidence_summary TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT 'nightly_dream',
            active INTEGER NOT NULL DEFAULT 1,
            last_reinforced_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, rule_key)
        )
        """
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS daily_episode_buffer (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            event_type TEXT NOT NULL DEFAULT 'chat_user',
            content TEXT NOT NULL,
            hour_local INTEGER NOT NULL DEFAULT -1,
            metadata_json TEXT NOT NULL DEFAULT '{}',
            consolidated INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS episodic_consolidation_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            episodes_processed INTEGER NOT NULL DEFAULT 0,
            rules_added INTEGER NOT NULL DEFAULT 0,
            rules_reinforced INTEGER NOT NULL DEFAULT 0,
            summary_text TEXT NOT NULL DEFAULT '',
            run_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_persona_rules_user_active ON user_persona_rules(user_id, active, confidence DESC)"
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_episode_buf_user_cons ON daily_episode_buffer(user_id, consolidated, created_at DESC)"
    )
    await db.commit()


def _make_rule_key(rule_text: str, category: str = "general") -> str:
    """Build a stable semantic deduplication key for a behavioral rule."""
    norm = normalize_text(rule_text or "")
    # Keep significant Arabic/English/digit tokens sorted to collapse minor phrasing variations
    tokens = [t for t in re.findall(r"[a-z0-9]+|[\u0621-\u064a]{3,}", norm) if len(t) >= 2]
    stop = {"المستخدم", "دائما", "دايما", "يكون", "تكون", "في", "من", "على", "الى", "عن", "مع", "اللي", "عشان"}
    sig_tokens = sorted({t for t in tokens if t not in stop})[:8]
    raw_sig = f"{category}|{' '.join(sig_tokens) or norm[:80]}"
    return hashlib.sha1(raw_sig.encode("utf-8")).hexdigest()[:20]


async def record_daily_episode(
    user_id: int,
    event_type: str,
    content: str,
    *,
    metadata: dict[str, Any] | None = None,
    hour_local: int | None = None,
    tz: ZoneInfo | None = None,
) -> None:
    """Append a lightweight interaction/behavioral episode for nightly Dawn consolidation."""
    raw = (content or "").strip()
    if not user_id or not raw or len(raw) < 3:
        return
    low = raw.lower()
    if any(k in low for k in _SENSITIVE_EPISODE_KWS):
        return
    try:
        await init_episodic_memory_tables()
        hr = int(hour_local) if hour_local is not None else datetime.now(tz or _get_default_tz()).hour
        db = await get_db()
        await db.execute(
            """
            INSERT INTO daily_episode_buffer (user_id, event_type, content, hour_local, metadata_json, consolidated)
            VALUES (?, ?, ?, ?, ?, 0)
            """,
            (
                int(user_id),
                (event_type or "chat_user")[:30],
                raw[:900],
                hr,
                json.dumps(metadata or {}, ensure_ascii=False)[:600],
            ),
        )
        await db.commit()
    except Exception:
        logging.debug("Failed recording daily episode", exc_info=True)


async def upsert_persona_rule(
    user_id: int,
    rule_text: str,
    category: str = "general",
    *,
    confidence: float = 0.80,
    evidence_summary: str = "",
    source: str = "nightly_dream",
) -> tuple[int, bool]:
    """Insert or reinforce a behavioral rule in `user_persona_rules`. Returns `(rule_id, is_new)`."""
    clean_rule = re.sub(r"\s+", " ", (rule_text or "").strip())[:280]
    if not user_id or len(clean_rule) < 8:
        return 0, False
    cat = category.strip().lower() if category and category.strip().lower() in VALID_RULE_CATEGORIES else "general"
    conf = round(max(0.4, min(0.99, float(confidence))), 3)
    rkey = _make_rule_key(clean_rule, cat)

    await init_episodic_memory_tables()
    db = await get_db()
    existing = await (
        await db.execute(
            """
            SELECT id, confidence, evidence_count, active
            FROM user_persona_rules
            WHERE user_id = ? AND rule_key = ?
            """,
            (int(user_id), rkey),
        )
    ).fetchone()

    if existing:
        new_conf = round(min(0.99, max(float(existing["confidence"]), conf) + 0.06), 3)
        new_cnt = int(existing["evidence_count"] or 1) + 1
        await db.execute(
            """
            UPDATE user_persona_rules
            SET rule_text = ?,
                confidence = ?,
                evidence_count = ?,
                evidence_summary = CASE WHEN ? != '' THEN ? ELSE evidence_summary END,
                active = 1,
                last_reinforced_at = CURRENT_TIMESTAMP
            WHERE id = ? AND user_id = ?
            """,
            (clean_rule, new_conf, new_cnt, evidence_summary[:240], evidence_summary[:240], existing["id"], int(user_id)),
        )
        await db.commit()
        return int(existing["id"]), False

    cur = await db.execute(
        """
        INSERT INTO user_persona_rules
            (user_id, rule_key, rule_text, category, confidence, evidence_count, evidence_summary, source, active)
        VALUES (?, ?, ?, ?, ?, 1, ?, ?, 1)
        """,
        (int(user_id), rkey, clean_rule, cat, conf, evidence_summary[:240], source[:30]),
    )
    await db.commit()
    return int(cur.lastrowid), True


async def get_user_persona_rules(
    user_id: int,
    *,
    active_only: bool = True,
    limit: int = 15,
    min_confidence: float = 0.55,
) -> list[dict[str, Any]]:
    """Return learned behavioral rules for `user_id` sorted by confidence & reinforcement count."""
    if not user_id:
        return []
    try:
        await init_episodic_memory_tables()
        db = await get_db()
        if active_only:
            rows = await (
                await db.execute(
                    """
                    SELECT id, rule_key, rule_text, category, confidence, evidence_count,
                           evidence_summary, source, active, last_reinforced_at, created_at
                    FROM user_persona_rules
                    WHERE user_id = ? AND active = 1 AND confidence >= ?
                    ORDER BY confidence DESC, evidence_count DESC, id DESC
                    LIMIT ?
                    """,
                    (int(user_id), float(min_confidence), max(1, min(int(limit), 40))),
                )
            ).fetchall()
        else:
            rows = await (
                await db.execute(
                    """
                    SELECT id, rule_key, rule_text, category, confidence, evidence_count,
                           evidence_summary, source, active, last_reinforced_at, created_at
                    FROM user_persona_rules
                    WHERE user_id = ?
                    ORDER BY active DESC, confidence DESC, id DESC
                    LIMIT ?
                    """,
                    (int(user_id), max(1, min(int(limit), 40))),
                )
            ).fetchall()
        return [dict(r) for r in rows]
    except Exception:
        return []


async def delete_persona_rule(user_id: int, rule_id: int) -> bool:
    """Deactivate/remove a learned persona rule by ID for strict user control."""
    try:
        await init_episodic_memory_tables()
        db = await get_db()
        cur = await db.execute(
            "UPDATE user_persona_rules SET active = 0 WHERE id = ? AND user_id = ?",
            (int(rule_id), int(user_id)),
        )
        await db.commit()
        return cur.rowcount > 0
    except Exception:
        return False


async def build_persona_rules_prompt_section(user_id: int, limit: int = 12) -> str:
    """Format active `user_persona_rules` for automatic injection into Agent & LoRA System Prompts."""
    rules = await get_user_persona_rules(user_id, active_only=True, limit=limit, min_confidence=0.60)
    if not rules:
        return ""
    lines = [
        "USER BEHAVIORAL PERSONA RULES (Consolidated from user's past behavior — ALWAYS obey automatically without making the user explain themselves again):"
    ]
    for r in rules:
        cat_lbl = r.get("category") or "general"
        conf_pct = int(round(float(r.get("confidence") or 0.75) * 100))
        lines.append(f"- [#{r['id']}] ({cat_lbl}, {conf_pct}%) {r['rule_text']}")
    return "\n".join(lines)


async def format_persona_rules_for_student(user_id: int, limit: int = 8) -> str:
    """Compact Arabic behavioral rules block explicitly preserved inside Qwen2.5 Student LoRA context."""
    rules = await get_user_persona_rules(user_id, active_only=True, limit=limit, min_confidence=0.60)
    if not rules:
        return ""
    lines = ["قواعد شخصية وسلوك المستخدم (التزم بها تلقائياً دائماً):"]
    for r in rules:
        lines.append(f"- {r['rule_text']}")
    return "\n".join(lines)


async def collect_user_daily_episodes(user_id: int, lookback_hours: int = 36) -> dict[str, Any]:
    """Gather all unconsolidated daily interactions, confirmation edits/cancellations, and timing signals."""
    await init_episodic_memory_tables()
    db = await get_db()

    ep_rows = await (
        await db.execute(
            """
            SELECT id, event_type, content, hour_local, metadata_json, created_at
            FROM daily_episode_buffer
            WHERE user_id = ? AND consolidated = 0
            ORDER BY id ASC
            LIMIT 120
            """,
            (int(user_id),),
        )
    ).fetchall()
    episodes = [dict(r) for r in ep_rows]

    # Fallback: include recent rolling messages if buffer is empty
    recent_msgs: list[dict[str, Any]] = []
    if len(episodes) < 4:
        try:
            m_rows = await (
                await db.execute(
                    "SELECT role, content, created_at FROM messages WHERE user_id = ? ORDER BY id DESC LIMIT 20",
                    (int(user_id),),
                )
            ).fetchall()
            recent_msgs = [dict(r) for r in reversed(m_rows)]
        except Exception:
            pass

    # Recent confirmation outcomes (edits / cancellations / executions)
    conf_rows: list[dict[str, Any]] = []
    try:
        cutoff_ts = int(datetime.now().timestamp()) - int(lookback_hours * 3600)
        c_res = await (
            await db.execute(
                """
                SELECT action_type, status, preview_text, created_at
                FROM pending_action_confirmations
                WHERE user_id = ? AND created_at >= ?
                ORDER BY created_at DESC
                LIMIT 20
                """,
                (int(user_id), cutoff_ts),
            )
        ).fetchall()
        conf_rows = [dict(r) for r in c_res]
    except Exception:
        pass

    existing_rules = await get_user_persona_rules(user_id, active_only=True, limit=15, min_confidence=0.50)

    return {
        "episodes": episodes,
        "recent_messages": recent_msgs,
        "confirmations": conf_rows,
        "existing_rules": existing_rules,
    }


