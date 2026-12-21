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


from knowledge.episodic.store import _make_rule_key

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


