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


def _extract_deterministic_behavioral_rules(bundle: dict[str, Any]) -> list[dict[str, Any]]:
    """Zero-API behavioral pattern detector ensuring reliable consolidation even offline."""
    extracted: list[dict[str, Any]] = []
    episodes = bundle.get("episodes") or []
    recent_msgs = bundle.get("recent_messages") or []
    confirmations = bundle.get("confirmations") or []

    user_texts: list[tuple[str, int]] = []
    for ep in episodes:
        if ep.get("event_type") == "chat_user":
            user_texts.append((str(ep.get("content") or ""), int(ep.get("hour_local", -1))))
    if not user_texts:
        for m in recent_msgs:
            if m.get("role") == "user":
                hr = -1
                try:
                    ts = str(m.get("created_at") or "")
                    if len(ts) >= 13 and ts[11:13].isdigit():
                        hr = int(ts[11:13])
                except Exception:
                    pass
                user_texts.append((str(m.get("content") or ""), hr))

    # 1. Late-night study habit detector (hours 23, 0, 1, 2, 3)
    late_study_hits = 0
    for txt, hr in user_texts:
        norm = normalize_text(txt)
        is_study = any(normalize_text(c) in norm for c in _STUDY_CUES)
        mentions_late = any(k in norm for k in ("بعد 11", "بعد الساعة 11", "بعد الساعه 11", "بعد ١١", "بالليل", "بليل", "الفجر"))
        if is_study and (hr in (23, 0, 1, 2, 3) or mentions_late):
            late_study_hits += 1
    if late_study_hits >= 2:
        extracted.append(
            {
                "rule_text": "يفضل المذاكرة والتركيز بعد الساعة 11 بالليل",
                "category": "study_habits",
                "confidence": 0.84,
                "evidence": f"{late_study_hits} late-night study interactions",
            }
        )

    # 2. Explicit user-stated behavioral preferences / rejections
    for txt, _ in user_texts:
        for pat, default_cat in _EXPLICIT_RULE_PATTERNS:
            m = pat.search(txt)
            if not m:
                continue
            clause = re.sub(r"\s+", " ", m.group(0)).strip(" .،,!?؟")
            if len(clause) < 12 or len(clause) > 150:
                continue
            norm_cl = normalize_text(clause)
            cat = default_cat
            if any(k in norm_cl for k in ("ايميل", "بريد", "ردود", "رسائل", "مختصر", "مباشر", "رسمي")):
                cat = "communication_style"
            elif any(k in norm_cl for k in ("مذاكر", "امتحان", "كويز", "دراسه")):
                cat = "study_habits"
            elif any(k in norm_cl for k in ("مشروع", "مشاريع", "وظيف", "شغل", "فريلانس", "ميزاني", "ايام", "دولار")):
                cat = "work_preferences"
            elif any(k in norm_cl for k in ("سعر", "تفاوض", "عميل", "خصم")):
                cat = "negotiation_style"
            # Normalize first-person Arabic ("انا برفض..." -> "المستخدم يرفض...")
            rule_clean = clause
            rule_clean = re.sub(r"^(?:أنا|انا)\s+", "", rule_clean)
            if not rule_clean.startswith("المستخدم"):
                rule_clean = f"المستخدم: {rule_clean}"
            extracted.append(
                {
                    "rule_text": rule_clean,
                    "category": cat,
                    "confidence": 0.86,
                    "evidence": "explicit user behavioral statement",
                }
            )
            break

    # 3. Repeated cancellation of short-duration (<3 days) job proposals
    short_proj_cancels = 0
    for ep in episodes:
        if ep.get("event_type") == "confirm_cancel":
            c_txt = str(ep.get("content") or "")
            m_days = re.search(r"(\d+)\s*(?:يوم|أيام|ايام|days?)", c_txt, re.IGNORECASE)
            if m_days and int(m_days.group(1)) < 3:
                short_proj_cancels += 1
    for cf in confirmations:
        if cf.get("status") == "cancelled" and cf.get("action_type") == "web_interact":
            p_txt = str(cf.get("preview_text") or "")
            m_days = re.search(r"(?:مدة التنفيذ|المدة)[^0-9]{0,15}(\d+)", p_txt)
            if m_days and int(m_days.group(1)) < 3:
                short_proj_cancels += 1
    if short_proj_cancels >= 2:
        extracted.append(
            {
                "rule_text": "المستخدم يرفض دائماً المشاريع التي تقل مدتها عن 3 أيام",
                "category": "work_preferences",
                "confidence": 0.88,
                "evidence": f"cancelled {short_proj_cancels} short-duration (<3d) proposals",
            }
        )

    # 4. Repeated edits shortening formal Gmail bodies
    shortened_emails = 0
    for ep in episodes:
        if ep.get("event_type") == "confirm_edit":
            try:
                meta = json.loads(str(ep.get("metadata_json") or "{}"))
            except Exception:
                meta = {}
            if meta.get("action_type") == "send_gmail" and meta.get("field_key") == "body":
                old_len = int(meta.get("old_len") or 0)
                new_len = int(meta.get("new_len") or 0)
                if old_len >= 120 and 15 <= new_len <= int(old_len * 0.65):
                    shortened_emails += 1
    if shortened_emails >= 2:
        extracted.append(
            {
                "rule_text": "أسلوبه في الإيميلات الرسمية مختصر ومباشر بدون إطالة",
                "category": "communication_style",
                "confidence": 0.87,
                "evidence": f"shortened {shortened_emails} drafted emails",
            }
        )

    return extracted


def _extract_persona_rules_groq_sync(bundle: dict[str, Any]) -> list[dict[str, Any]]:
    """Run fast Groq (`openai/gpt-oss-20b`, $0) nightly dream consolidation to extract stable behavioral rules."""
    episodes = bundle.get("episodes") or []
    recent_msgs = bundle.get("recent_messages") or []
    confirmations = bundle.get("confirmations") or []
    existing = bundle.get("existing_rules") or []

    log_lines: list[str] = []
    for ep in episodes[:70]:
        hr = ep.get("hour_local")
        hr_str = f"[{int(hr):02d}:00]" if hr is not None and int(hr) >= 0 else ""
        log_lines.append(f"- ({ep.get('event_type')}) {hr_str} {str(ep.get('content') or '')[:240]}")
    if not log_lines:
        for m in recent_msgs[:20]:
            log_lines.append(f"- ({m.get('role')}) {str(m.get('content') or '')[:240]}")
    for cf in confirmations[:10]:
        log_lines.append(
            f"- (confirmation:{cf.get('action_type')}:{cf.get('status')}) {str(cf.get('preview_text') or '')[:180]}"
        )
    if not log_lines:
        return []

    existing_txt = "\n".join(f"- ({r['category']}) {r['rule_text']}" for r in existing[:12]) or "None yet"

    sys_prompt = (
        "You are A3MELY's Nightly Episodic Memory Consolidation Engine ('Bot Dreams'). "
        "Your job is to distill a user's daily interactions, rejections, edits, and timing patterns into "
        "concise, reusable, long-term Behavioral Persona Rules (User Behavioral Graph).\n"
        "Examples of GREAT rules:\n"
        '- "المستخدم يرفض دائماً المشاريع التي تقل مدتها عن 3 أيام" (work_preferences)\n'
        '- "أسلوبه في الإيميلات الرسمية مختصر ومباشر" (communication_style)\n'
        '- "يفضل المذاكرة بعد الساعة 11 بالليل" (study_habits)\n'
        "STRICT EXCLUSIONS:\n"
        "- NEVER include one-off events ('اشترى قهوة النهاردة'), passwords, tokens, or random guesses.\n"
        "- Only output rules clearly supported by the logs.\n"
        "- Valid categories: work_preferences, communication_style, study_habits, schedule_habits, negotiation_style, general.\n"
        "Output ONLY a valid JSON array (or [] if no stable new/reinforced rules exist): "
        '[{"rule_text": "clean Arabic rule", "category": "...", "confidence": 0.70-0.95, "evidence": "brief reason"}]'
    )
    user_prompt = (
        f"EXISTING PERSONA RULES:\n{existing_txt}\n\n"
        f"TODAY'S EPISODES & BEHAVIORAL SIGNALS:\n" + "\n".join(log_lines)[:4200] + "\n\n"
        "Return ONLY the JSON array of durable behavioral rules:"
    )
    raw = groq_chat_sync(
        user_prompt=user_prompt,
        system_prompt=sys_prompt,
        model=CONSOLIDATION_GROQ_MODEL,
        temperature=0.15,
        max_tokens=900,
        record_trace=False,
    )
    if not raw:
        return []
    m = re.search(r"\[[\s\S]*\]", raw)
    if not m:
        return []
    try:
        arr = json.loads(m.group(0))
    except Exception:
        return []
    if not isinstance(arr, list):
        return []
    out: list[dict[str, Any]] = []
    for item in arr[:8]:
        if not isinstance(item, dict):
            continue
        rtxt = str(item.get("rule_text") or "").strip()
        if len(rtxt) < 8:
            continue
        cat = str(item.get("category") or "general").strip().lower()
        if cat not in VALID_RULE_CATEGORIES:
            cat = "general"
        try:
            conf = float(item.get("confidence", 0.78))
        except Exception:
            conf = 0.78
        if conf < 0.60:
            continue
        out.append(
            {
                "rule_text": rtxt[:260],
                "category": cat,
                "confidence": round(min(0.96, conf), 3),
                "evidence": str(item.get("evidence") or "")[:200],
            }
        )
    return out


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
