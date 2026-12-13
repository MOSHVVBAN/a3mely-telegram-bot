"""Tree-of-Thoughts (ToT) + Lightweight Critic Loop for A3MELY.

Before presenting high-stakes outputs (job/freelance proposals, client negotiations,
formal emails, or deep comparative research) or sending them to a Confirmation Card:
1. A fast Critic Agent (`openai/gpt-oss-20b` on Groq at $0 + deterministic guards) scores
   the draft from 0..10 on:
   - Non-Genericity (rejects boilerplate/template proposals & vague fluff)
   - Strict Profile Grounding (blocks fabricated skills, years, links, or claims)
   - Client/Request Specificity (verifies concrete points from the client/query are addressed)
   - Persona Rule Alignment (checks active `user_persona_rules` from Episodic Consolidation)
2. If score < 8.0/10, silently runs a Tree-of-Thoughts guided revision in the background
   (exploring distinct strategic angles and selecting the highest-scoring grounded revision)
   before the user ever sees the message or approval card.
3. Successful `< 8 -> >= 8` refinements automatically feed the LoRA Regression Flywheel
   (`training_traces` q=4 + `dynamic_eval_cases`) so A3MELY's student model learns to nail
   high-stakes outputs on the first try.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
from typing import Any, Awaitable, Callable

from core.db import get_db
from core.groq_client import groq_chat_sync
from knowledge.text_utils import normalize_text

CRITIC_GROQ_MODEL = os.getenv("CRITIC_GROQ_MODEL", "openai/gpt-oss-20b").strip() or "openai/gpt-oss-20b"
REVISER_GROQ_MODEL = os.getenv("CRITIC_REVISER_MODEL", "openai/gpt-oss-120b").strip() or "openai/gpt-oss-120b"
CRITIC_PASS_THRESHOLD = 8.0

# Generic boilerplate clichés commonly produced in weak proposals / formal emails
_GENERIC_CLICHES: tuple[str, ...] = (
    "انا مطور محترف جاهز للعمل على مشروعك باعلى جودة",
    "أنا مطور محترف جاهز للعمل على مشروعك بأعلى جودة",
    "لدي خبرة واسعة في هذا المجال ويمكنني تنفيذه باحترافية",
    "يمكنني تنفيذ مشروعك بأعلى جودة وفي أسرع وقت ممكن",
    "قرأت تفاصيل مشروعك بعناية وأنا مستعد للبدء فوراً",
    "قرات تفاصيل مشروعك بعناية وانا مستعد للبدء فورا",
    "سأقوم بتنفيذ المطلوب بدقة واحترافية عالية",
    "تواصل معي لمناقشة التفاصيل والبدء فوراً",
    "i am a passionate developer ready to work on your project",
    "i have read your project description carefully and i can do it",
    "i will deliver high quality work on time",
    "dear sir/madam",
    "hope this email finds you well",
)

_JOB_PROPOSAL_CUES: tuple[str, ...] = (
    "اكتب عرض", "اكتبلي عرض", "جهز عرض", "جهزلي عرض", "بروبوزال", "تقديم على", "قدملي على",
    "رسالة تقديم", "خطاب تقديم", "cover letter", "proposal", "apply for", "bid on",
    "عرض لمشروع", "عرض على مستقل", "عرض على فايفر", "عرض على ابوورك",
)

_NEGOTIATION_CUES: tuple[str, ...] = (
    "تفاوض", "فاوض", "سعر مع العميل", "ارفع السعر", "العميل عايز يقلل", "العميل بيطلب خصم",
    "رد على العميل", "ارد عليه ازاي", "رد احترافي", "رسالة للعميل", "ايميل رسمي", "إيميل رسمي",
    "اكتب ايميل", "اكتبلي ايميل", "negotiate", "negotiation", "counter offer", "formal email",
    "client reply", "pitch", "رفض بأدب", "اعتذر للعميل",
)

_DEEP_RESEARCH_CUES: tuple[str, ...] = (
    "بحث معمق", "تقرير شامل", "قارن بالتفصيل", "مقارنة شاملة", "تحليل معمق", "دراسة جدوى",
    "قيم لي", "قيّم لي", "قارن بين", "مقارنه بين", "افضل خيار", "أفضل خيار", "استراتيجية",
    "deep research", "in-depth analysis", "comprehensive comparison", "market analysis",
    "evaluate these", "architecture comparison", "trade-offs",
)

_AR_STOPWORDS = frozenset({
    "في", "من", "على", "علي", "الى", "إلى", "عن", "مع", "هذا", "هذه", "ذلك", "التي", "الذي",
    "اللي", "كان", "تكون", "يكون", "جدا", "جداً", "فقط", "مثل", "قبل", "بعد", "عند", "بين",
    "كل", "أو", "او", "ثم", "لكن", "حتى", "حيث", "كما", "بشكل", "خلال", "عشان", "عايز",
    "محتاج", "مطلوب", "مشروع", "عمل", "شغل", "تنفيذ", "تطوير", "بناء", "the", "and", "for",
    "with", "that", "this", "from", "your", "have", "will", "are", "you", "our", "need",
})


async def init_critic_loop_tables() -> None:
    """Create lightweight SQLite telemetry table for Critic Loop & ToT evaluations."""
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS critic_eval_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL DEFAULT 0,
            task_type TEXT NOT NULL,
            initial_score REAL NOT NULL DEFAULT 0.0,
            final_score REAL NOT NULL DEFAULT 0.0,
            revisions INTEGER NOT NULL DEFAULT 0,
            passed INTEGER NOT NULL DEFAULT 0,
            issues_json TEXT NOT NULL DEFAULT '[]',
            tot_angle TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_critic_logs_user_time ON critic_eval_logs(user_id, created_at DESC)"
    )
    await db.commit()


def detect_critic_task_type(
    user_query: str,
    *,
    action_type: str = "",
    tool_calls: list[dict[str, Any]] | None = None,
) -> str | None:
    """Return `'job_proposal'`, `'negotiation'`, `'deep_research'`, or `None` for routine tasks."""
    if action_type == "web_interact":
        return "job_proposal"
    if action_type == "send_gmail":
        return "negotiation"

    raw = (user_query or "").strip()
    if not raw or len(raw) < 12:
        return None
    norm = normalize_text(raw)
    low = raw.lower()

    if any(normalize_text(c) in norm or c in low for c in _JOB_PROPOSAL_CUES):
        return "job_proposal"
    if any(normalize_text(c) in norm or c in low for c in _NEGOTIATION_CUES):
        return "negotiation"
    if any(normalize_text(c) in norm or c in low for c in _DEEP_RESEARCH_CUES):
        return "deep_research"

    called = {str(c.get("name") or "") for c in (tool_calls or []) if isinstance(c, dict)}
    if "evaluate_job_opportunity" in called:
        return "deep_research"
    return None


def _extract_salient_context_terms(context_text: str, limit: int = 16) -> list[str]:
    """Extract specific technical/domain/client terms from project description or user query."""
    if not context_text:
        return []
    tokens = re.findall(r"[A-Za-z][A-Za-z0-9.+#/-]{2,}|[\u0621-\u064a]{4,}", context_text)
    out: list[str] = []
    seen: set[str] = set()
    for tok in tokens:
        t_clean = tok.strip(".,;:!?()[]\"'«»")
        if len(t_clean) < 3:
            continue
        low = t_clean.lower()
        norm = normalize_text(low)
        if low in _AR_STOPWORDS or norm in _AR_STOPWORDS or norm in seen:
            continue
        seen.add(norm)
        out.append(t_clean)
        if len(out) >= limit:
            break
    return out


def _deterministic_critic_checks(
    task_type: str,
    draft_text: str,
    request_context: str,
    profile_dict: dict | None = None,
    persona_rules_text: str = "",
) -> dict[str, Any]:
    """Fast, zero-API deterministic rubric checks (runs alongside or as fallback to Groq Critic)."""
    draft = (draft_text or "").strip()
    draft_norm = normalize_text(draft)
    draft_low = draft.lower()

    issues: list[str] = []
    is_generic = False
    has_fabrication = False
    addresses_client = True
    follows_persona = True
    score = 9.0

    # 1. Generic boilerplate & insufficient substance check
    cliche_hits = sum(
        1 for cl in _GENERIC_CLICHES if normalize_text(cl) in draft_norm or cl in draft_low
    )
    if cliche_hits >= 1:
        is_generic = True
        score -= 2.5 * min(2, cliche_hits)
        issues.append("النص يحتوي على صياغة عامة ومكررة (Generic) بدون تخصيص حقيقي لتفاصيل الطلب.")

    min_len = 85 if task_type == "job_proposal" else (60 if task_type == "negotiation" else 110)
    if len(draft) < min_len:
        is_generic = True
        score -= 2.0
        issues.append("المحتوى قصير جداً ولا يوضح خطة عملية أو تفاصيل كافية.")

    # 2. Client/request specificity check (does it actually reference concrete points?)
    salient = _extract_salient_context_terms(request_context, limit=14)
    if len(salient) >= 4:
        matched_terms = sum(
            1 for term in salient if term.lower() in draft_low or normalize_text(term) in draft_norm
        )
        if matched_terms == 0:
            addresses_client = False
            score -= 2.5
            issues.append(
                f"المخرج لا يرد على أي نقطة محددة من وصف العميل/الطلب (مثل: {', '.join(salient[:4])})."
            )
        elif matched_terms == 1 and task_type in ("job_proposal", "deep_research") and len(salient) >= 6:
            addresses_client = False
            score -= 1.2
            issues.append("التخصيص ضعيف — يحتاج معالجة نقاط إضافية محددة من وصف العميل.")

    # 3. Anti-fabrication / profile grounding check (reuse Job Apply Engine validator!)
    if profile_dict and task_type in ("job_proposal", "negotiation"):
        try:
            from features.job_apply_engine import validate_proposal_against_profile

            val = validate_proposal_against_profile(
                proposal_text=draft,
                profile=profile_dict,
                project_text=request_context,
            )
            if not val.get("ok"):
                has_fabrication = True
                score = min(score, 4.0)
                for iss in (val.get("blocking_issues") or [])[:3]:
                    issues.append(str(iss))
        except Exception:
            pass

    # Placeholder check universally
    if re.search(r"\[[^\]]*(?:اسمك|رابط|بورتفوليو|your name|portfolio|company|link)[^\]]*\]", draft, re.IGNORECASE):
        has_fabrication = True
        score = min(score, 3.5)
        issues.append("يوجد Placeholder غير مستبدل داخل النص.")

    # 4. Persona rules quick checks (e.g., concise formal email rule vs verbose wall of text)
    pr_norm = normalize_text(persona_rules_text or "")
    if pr_norm:
        if task_type == "negotiation" and any(k in pr_norm for k in ("مختصر", "مباشر", "قصير", "concise", "brief")):
            word_cnt = len(draft.split())
            if word_cnt > 170:
                follows_persona = False
                score -= 1.5
                issues.append("النص طويل ومطوّل على عكس قاعدة المستخدم المفضلة (أسلوب مختصر ومباشر).")

    # 5. Clean Telegram formatting check (no ugly raw markdown leaks)
    if "**" in draft or "```" in draft or re.search(r"(?m)^\s*#{1,4}\s+", draft):
        score -= 0.8
        issues.append("يحتوي على رموز Markdown خام (** أو ### أو ```) تشوّه العرض على تليجرام.")

    score = round(max(0.0, min(10.0, score)), 2)
    passed = (score >= CRITIC_PASS_THRESHOLD) and (not has_fabrication)
    return {
        "score": score,
        "passed": passed,
        "is_generic": is_generic,
        "has_fabrication": has_fabrication,
        "addresses_client_point": addresses_client,
        "follows_persona_rules": follows_persona,
        "issues": issues,
        "fix_instructions": " | ".join(issues) if issues else "",
        "tot_recommended_angle": "",
        "used_llm": False,
    }


def _parse_json_object(raw: str) -> dict[str, Any] | None:
    if not raw:
        return None
    s = raw.strip()
    m = re.search(r"\{[\s\S]*\}", s)
    if not m:
        return None
    try:
        obj = json.loads(m.group(0))
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None

__all__ = ['annotations', 'asyncio', 'json', 'logging', 'os', 're', 'Any', 'Awaitable', 'Callable', 'get_db', 'groq_chat_sync', 'normalize_text', 'CRITIC_GROQ_MODEL', 'REVISER_GROQ_MODEL', 'CRITIC_PASS_THRESHOLD', '_GENERIC_CLICHES', '_JOB_PROPOSAL_CUES', '_NEGOTIATION_CUES', '_DEEP_RESEARCH_CUES', '_AR_STOPWORDS', 'init_critic_loop_tables', 'detect_critic_task_type', '_extract_salient_context_terms', '_deterministic_critic_checks', '_parse_json_object']
