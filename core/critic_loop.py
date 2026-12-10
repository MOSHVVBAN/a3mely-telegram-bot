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


def _call_groq_critic_sync(
    task_type: str,
    draft_text: str,
    request_context: str,
    user_profile_text: str,
    persona_rules_text: str,
) -> dict[str, Any] | None:
    """Call fast Groq `openai/gpt-oss-20b` Critic Agent ($0) and parse structured rubric JSON."""
    sys_prompt = (
        "You are A3MELY's strict internal Quality Critic & Tree-of-Thoughts Evaluator. "
        "Evaluate the candidate draft objectively on a 0..10 scale BEFORE the user sees it. "
        "Check these 4 mandatory questions:\n"
        "1. Is the output generic boilerplate (عام ومكرر) instead of deeply tailored?\n"
        "2. Does it fabricate ANY skill, years of experience, client count, project, or URL NOT present in the Verified User Profile?\n"
        "3. Does it directly address at least one specific technical/business point mentioned by the client or request?\n"
        "4. Does it respect the User Behavioral Persona Rules (if provided) and avoid raw Markdown (** / ### / ```)?\n\n"
        "Also pick the best Tree-of-Thoughts strategic angle if revision is needed "
        "('technical_execution_plan', 'roi_and_proof', or 'concise_direct_value').\n"
        "Output ONLY a valid JSON object with exact keys:\n"
        '{"score": 0-10, "is_generic": bool, "has_fabrication": bool, '
        '"addresses_client_point": bool, "follows_persona_rules": bool, '
        '"issues": ["concise defect 1", ...], "fix_instructions": "concrete rewrite instructions in Arabic", '
        '"tot_recommended_angle": "technical_execution_plan|roi_and_proof|concise_direct_value"}'
    )
    user_prompt = (
        f"TASK_TYPE: {task_type}\n\n"
        f"REQUEST / CLIENT DESCRIPTION:\n{(request_context or '')[:2200]}\n\n"
        f"VERIFIED USER PROFILE (GROUND TRUTH — NOTHING ELSE MAY BE CLAIMED):\n"
        f"{(user_profile_text or 'No profile registered yet — forbid claiming specific years/clients/links.')[:1400]}\n\n"
        f"USER BEHAVIORAL PERSONA RULES:\n{(persona_rules_text or 'None')[:900]}\n\n"
        f"CANDIDATE DRAFT TO CRITIQUE:\n{(draft_text or '')[:2500]}\n\n"
        "Return ONLY the JSON object."
    )
    raw = groq_chat_sync(
        user_prompt=user_prompt,
        system_prompt=sys_prompt,
        model=CRITIC_GROQ_MODEL,
        temperature=0.1,
        max_tokens=700,
        record_trace=False,
    )
    parsed = _parse_json_object(raw or "")
    if not parsed or "score" not in parsed:
        return None
    try:
        sc = float(parsed.get("score", 0.0))
    except Exception:
        return None
    sc = round(max(0.0, min(10.0, sc)), 2)
    is_gen = bool(parsed.get("is_generic", False))
    has_fab = bool(parsed.get("has_fabrication", False))
    addr = bool(parsed.get("addresses_client_point", True))
    pers = bool(parsed.get("follows_persona_rules", True))
    if has_fab:
        sc = min(sc, 4.5)
    if is_gen:
        sc = min(sc, 6.5)
    if not addr:
        sc = min(sc, 6.8)
    raw_issues = parsed.get("issues")
    issues = [str(x).strip() for x in raw_issues if str(x).strip()][:5] if isinstance(raw_issues, list) else []
    fix_inst = str(parsed.get("fix_instructions") or "").strip()[:500]
    tot_angle = str(parsed.get("tot_recommended_angle") or "technical_execution_plan").strip()[:60]
    return {
        "score": sc,
        "passed": (sc >= CRITIC_PASS_THRESHOLD) and (not has_fab),
        "is_generic": is_gen,
        "has_fabrication": has_fab,
        "addresses_client_point": addr,
        "follows_persona_rules": pers,
        "issues": issues,
        "fix_instructions": fix_inst,
        "tot_recommended_angle": tot_angle,
        "used_llm": True,
    }


def _call_groq_tot_rewrite_sync(
    task_type: str,
    draft_text: str,
    request_context: str,
    user_profile_text: str,
    persona_rules_text: str,
    critique: dict[str, Any],
    target_lang: str = "ar",
) -> str | None:
    """Tree-of-Thoughts silent background rewriter: explores 3 candidate angles, picks best, outputs ONLY final clean text."""
    lang_note = (
        "Write the final output in crisp, natural English matching the request."
        if target_lang in ("en", "en_deliverable")
        else "Write the final output in clean, natural Arabic (keeping technical terms like Next.js, FastAPI, Python intact)."
    )
    angle = critique.get("tot_recommended_angle") or "technical_execution_plan"
    issues_txt = "\n".join(f"- {iss}" for iss in (critique.get("issues") or [])) or "- Needs higher specificity and personalization."
    fix_txt = critique.get("fix_instructions") or "Make it deeply tailored to the client's exact requirements using ONLY verified profile skills."

    sys_prompt = (
        "You are A3MELY's senior Tree-of-Thoughts Editor. "
        "Internally consider 3 distinct strategic approaches:\n"
        "  Branch 1 (technical_execution_plan): Lead with a concrete 2-3 step plan addressing the client's exact technical requirement.\n"
        "  Branch 2 (roi_and_proof): Lead with measurable value and ONLY verified real projects/skills from the user's profile.\n"
        "  Branch 3 (concise_direct_value): Ultra-crisp, executive, direct communication tailored to the user's behavioral rules.\n"
        f"Prioritize the Critic's recommended branch (`{angle}`), eliminate EVERY critique defect, and produce ONE publication-ready final text.\n"
        "STRICT RULES:\n"
        "- NEVER fabricate skills, years of experience, fake client counts, fake URLs, or [placeholders].\n"
        "- NEVER mention scores, critics, branches, 'Tree of Thoughts', or meta-commentary.\n"
        "- NEVER use raw Markdown asterisks (**), backticks (`), or ### headers.\n"
        f"- {lang_note}\n"
        "- Output ONLY the final refined text ready for the user/client."
    )
    user_prompt = (
        f"TASK_TYPE: {task_type}\n\n"
        f"REQUEST / CLIENT CONTEXT:\n{(request_context or '')[:2200]}\n\n"
        f"VERIFIED USER PROFILE (USE ONLY THESE FACTS):\n{(user_profile_text or 'Keep claims strictly honest and grounded.')[:1400]}\n\n"
        f"USER BEHAVIORAL PERSONA RULES (MUST OBEY):\n{(persona_rules_text or 'None')[:900]}\n\n"
        f"PREVIOUS WEAK DRAFT (scored {critique.get('score', 0)}/10):\n{(draft_text or '')[:2200]}\n\n"
        f"CRITIC DEFECTS TO FIX:\n{issues_txt}\n"
        f"ACTIONABLE GUIDANCE: {fix_txt}\n\n"
        "Output ONLY the upgraded final text:"
    )
    out = groq_chat_sync(
        user_prompt=user_prompt,
        system_prompt=sys_prompt,
        model=REVISER_GROQ_MODEL,
        temperature=0.3,
        max_tokens=1600,
        record_trace=False,
    )
    if not out:
        out = groq_chat_sync(
            user_prompt=user_prompt,
            system_prompt=sys_prompt,
            model=CRITIC_GROQ_MODEL,
            temperature=0.3,
            max_tokens=1600,
            record_trace=False,
        )
    if not out:
        return None
    cleaned = out.strip().replace("**", "")
    cleaned = re.sub(r"```[a-zA-Z0-9_-]*\n?", "", cleaned)
    cleaned = re.sub(r"(?m)^\s{0,3}#{1,6}\s+", "", cleaned).strip()
    return cleaned or None


async def evaluate_output_with_critic(
    task_type: str,
    draft_text: str,
    request_context: str,
    *,
    user_profile_text: str = "",
    profile_dict: dict | None = None,
    persona_rules_text: str = "",
) -> dict[str, Any]:
    """Evaluate a candidate output combining deterministic hard guards + Groq `gpt-oss-20b` Critic."""
    det = _deterministic_critic_checks(
        task_type=task_type,
        draft_text=draft_text,
        request_context=request_context,
        profile_dict=profile_dict,
        persona_rules_text=persona_rules_text,
    )
    llm_res = await asyncio.to_thread(
        _call_groq_critic_sync,
        task_type,
        draft_text,
        request_context,
        user_profile_text,
        persona_rules_text,
    )
    if not llm_res:
        return det

    # Fuse deterministically: hard anti-fabrication or deterministic clichés can NEVER be overridden upward!
    combined_issues: list[str] = []
    for iss in det["issues"] + llm_res["issues"]:
        if iss and iss not in combined_issues:
            combined_issues.append(iss)

    has_fab = bool(det["has_fabrication"] or llm_res.get("has_fabrication"))
    is_gen = bool(det["is_generic"] or llm_res.get("is_generic"))
    addr = bool(det["addresses_client_point"] and llm_res.get("addresses_client_point", True))
    pers = bool(det["follows_persona_rules"] and llm_res.get("follows_persona_rules", True))

    score = min(float(det["score"]), float(llm_res["score"])) if (has_fab or det["is_generic"]) else float(llm_res["score"])
    if has_fab:
        score = min(score, 4.0)
    if not det["follows_persona_rules"]:
        score = min(score, 7.2)
    score = round(max(0.0, min(10.0, score)), 2)

    return {
        "score": score,
        "passed": (score >= CRITIC_PASS_THRESHOLD) and (not has_fab),
        "is_generic": is_gen,
        "has_fabrication": has_fab,
        "addresses_client_point": addr,
        "follows_persona_rules": pers,
        "issues": combined_issues[:5],
        "fix_instructions": llm_res.get("fix_instructions") or det.get("fix_instructions") or "",
        "tot_recommended_angle": llm_res.get("tot_recommended_angle") or "technical_execution_plan",
        "used_llm": True,
    }


async def _log_critic_eval(
    user_id: int,
    task_type: str,
    initial_score: float,
    final_score: float,
    revisions: int,
    passed: bool,
    issues: list[str],
    tot_angle: str,
) -> None:
    try:
        await init_critic_loop_tables()
        db = await get_db()
        await db.execute(
            """
            INSERT INTO critic_eval_logs
                (user_id, task_type, initial_score, final_score, revisions, passed, issues_json, tot_angle)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(user_id or 0),
                task_type[:40],
                round(float(initial_score), 2),
                round(float(final_score), 2),
                int(revisions),
                1 if passed else 0,
                json.dumps(issues[:5], ensure_ascii=False),
                (tot_angle or "")[:60],
            ),
        )
        await db.commit()
    except Exception:
        logging.debug("Failed logging critic eval telemetry", exc_info=True)


async def critique_and_refine_output(
    user_id: int,
    task_type: str,
    draft_text: str,
    request_context: str,
    *,
    user_profile_text: str = "",
    profile_dict: dict | None = None,
    persona_rules_text: str = "",
    target_lang: str = "ar",
    rewrite_fn: Callable[[str, dict[str, Any]], Awaitable[str | None]] | None = None,
    max_revisions: int = 2,
    record_training: bool = True,
) -> dict[str, Any]:
    """Run Critic evaluation + silent Tree-of-Thoughts background rewrite loop until score >= 8/10."""
    original = (draft_text or "").strip()
    if not original:
        return {
            "final_text": original,
            "initial_score": 0.0,
            "final_score": 0.0,
            "revisions": 0,
            "revised": False,
            "passed": False,
            "critique": {},
        }

    # Auto-load profile & persona rules if caller didn't pass them
    if not user_profile_text and profile_dict is None and user_id:
        try:
            from features.job_apply_engine import load_user_skills_profile

            profile_dict = await load_user_skills_profile(user_id)
            user_profile_text = str(profile_dict.get("raw_text") or "")[:1400]
        except Exception:
            profile_dict = None
    if not persona_rules_text and user_id:
        try:
            from knowledge.episodic_consolidation import build_persona_rules_prompt_section

            persona_rules_text = await build_persona_rules_prompt_section(user_id)
        except Exception:
            persona_rules_text = ""

    crit = await evaluate_output_with_critic(
        task_type=task_type,
        draft_text=original,
        request_context=request_context,
        user_profile_text=user_profile_text,
        profile_dict=profile_dict,
        persona_rules_text=persona_rules_text,
    )
    initial_score = float(crit["score"])
    best_text = original
    best_crit = crit
    revisions_done = 0

    for _ in range(max(0, int(max_revisions))):
        if best_crit["passed"] and float(best_crit["score"]) >= CRITIC_PASS_THRESHOLD:
            break
        if rewrite_fn is not None:
            candidate = await rewrite_fn(best_text, best_crit)
        else:
            candidate = await asyncio.to_thread(
                _call_groq_tot_rewrite_sync,
                task_type,
                best_text,
                request_context,
                user_profile_text,
                persona_rules_text,
                best_crit,
                target_lang,
            )
        if not candidate or not candidate.strip() or candidate.strip() == best_text:
            break
        revisions_done += 1
        new_crit = await evaluate_output_with_critic(
            task_type=task_type,
            draft_text=candidate,
            request_context=request_context,
            user_profile_text=user_profile_text,
            profile_dict=profile_dict,
            persona_rules_text=persona_rules_text,
        )
        # Accept candidate only if it genuinely improves score (or fixes fabrication)
        improved = (
            (best_crit.get("has_fabrication") and not new_crit.get("has_fabrication"))
            or (
                not new_crit.get("has_fabrication")
                and float(new_crit["score"]) > float(best_crit["score"])
            )
        )
        if improved:
            best_text = candidate.strip()
            best_crit = new_crit

    revised = best_text != original
    await _log_critic_eval(
        user_id=user_id,
        task_type=task_type,
        initial_score=initial_score,
        final_score=float(best_crit["score"]),
        revisions=revisions_done,
        passed=bool(best_crit["passed"]),
        issues=list(best_crit.get("issues") or []),
        tot_angle=str(best_crit.get("tot_recommended_angle") or ""),
    )

    # Feed successful refinements (<8 -> >=8) into LoRA Distillation Flywheel so the Student Model learns!
    if record_training and revised and float(best_crit["score"]) >= CRITIC_PASS_THRESHOLD and best_crit.get("passed"):
        try:
            from knowledge.distillation.regression_flywheel import capture_critic_refinement

            await capture_critic_refinement(
                user_id=user_id,
                task_type=task_type,
                request_context=request_context,
                weak_draft=original,
                refined_output=best_text,
                initial_score=initial_score,
                final_score=float(best_crit["score"]),
                issues=list(crit.get("issues") or []),
                persona_rules_text=persona_rules_text,
            )
        except Exception:
            logging.debug("Critic refinement flywheel capture skipped", exc_info=True)

    return {
        "final_text": best_text,
        "initial_score": initial_score,
        "final_score": float(best_crit["score"]),
        "revisions": revisions_done,
        "revised": revised,
        "passed": bool(best_crit["passed"]),
        "critique": best_crit,
    }


async def critique_and_refine_confirmation_payload(
    user_id: int,
    action_type: str,
    payload: dict[str, Any],
    *,
    request_context: str = "",
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Silently critique & refine sensitive Confirmation Card payloads (`web_interact` job proposals & `send_gmail`) BEFORE showing the card."""
    if action_type == "web_interact" and payload.get("job_apply"):
        fields_raw = str(payload.get("fields_json") or "[]")
        try:
            parsed = json.loads(fields_raw)
        except Exception:
            return payload, None
        if not isinstance(parsed, list):
            return payload, None

        # Locate the main proposal text field
        prop_idx = -1
        prop_val = ""
        for idx, item in enumerate(parsed):
            if not isinstance(item, dict):
                continue
            target = str(item.get("label") or item.get("target") or item.get("name") or "").lower()
            val = str(item.get("value") or "").strip()
            if not val:
                continue
            if any(k in target for k in ("cost", "price", "budget", "amount", "period", "duration", "days")):
                continue
            if len(val) > len(prop_val):
                prop_val = val
                prop_idx = idx

        if prop_idx < 0 or not prop_val:
            return payload, None

        proj_ctx = (request_context or "").strip()
        if not proj_ctx and payload.get("url"):
            try:
                from core.web_session_memory import get_read_page_snapshot

                snap = get_read_page_snapshot(user_id, str(payload.get("url") or ""))
                if snap:
                    proj_ctx = f"{snap.get('title') or ''}\n{snap.get('text') or ''}".strip()
            except Exception:
                pass

        from features.job_apply_engine import load_user_skills_profile, validate_proposal_against_profile

        profile = await load_user_skills_profile(user_id)
        has_ar = any("\u0600" <= ch <= "\u06ff" for ch in prop_val)
        res = await critique_and_refine_output(
            user_id=user_id,
            task_type="job_proposal",
            draft_text=prop_val,
            request_context=proj_ctx or str(payload.get("url") or ""),
            user_profile_text=str(profile.get("raw_text") or "")[:1400],
            profile_dict=profile,
            target_lang="ar" if has_ar else "en_deliverable",
            max_revisions=2,
            record_training=True,
        )
        refined_prop = res["final_text"]
        if res["revised"] and refined_prop:
            # Final hard anti-fabrication verification before mutating payload
            val_check = validate_proposal_against_profile(
                proposal_text=refined_prop,
                profile=profile,
                project_text=proj_ctx,
            )
            if val_check.get("ok"):
                new_payload = dict(payload)
                parsed[prop_idx]["value"] = refined_prop
                new_payload["fields_json"] = json.dumps(parsed, ensure_ascii=False)
                return new_payload, res
        return payload, res

    if action_type == "send_gmail":
        body = str(payload.get("body") or "").strip()
        subject = str(payload.get("subject") or "").strip()
        if len(body) < 20:
            return payload, None
        ctx = request_context or f"Email to {payload.get('to_email') or ''}\nSubject: {subject}"
        has_ar = any("\u0600" <= ch <= "\u06ff" for ch in body)
        res = await critique_and_refine_output(
            user_id=user_id,
            task_type="negotiation",
            draft_text=body,
            request_context=ctx,
            target_lang="ar" if has_ar else "en_deliverable",
            max_revisions=1,
            record_training=True,
        )
        if res["revised"] and res["final_text"]:
            new_payload = dict(payload)
            new_payload["body"] = res["final_text"]
            return new_payload, res
        return payload, res

    return payload, None


async def get_critic_stats() -> dict[str, Any]:
    """Return aggregate Critic Loop telemetry for owner/test diagnostics."""
    try:
        await init_critic_loop_tables()
        db = await get_db()
        row = await (
            await db.execute(
                """
                SELECT COUNT(*) AS total,
                       SUM(CASE WHEN revisions > 0 THEN 1 ELSE 0 END) AS refined,
                       SUM(CASE WHEN passed = 1 THEN 1 ELSE 0 END) AS passed,
                       AVG(initial_score) AS avg_init,
                       AVG(final_score) AS avg_final
                FROM critic_eval_logs
                """
            )
        ).fetchone()
        if not row or not row["total"]:
            return {"total": 0, "refined": 0, "passed": 0, "avg_initial": 0.0, "avg_final": 0.0}
        return {
            "total": int(row["total"]),
            "refined": int(row["refined"] or 0),
            "passed": int(row["passed"] or 0),
            "avg_initial": round(float(row["avg_init"] or 0.0), 2),
            "avg_final": round(float(row["avg_final"] or 0.0), 2),
        }
    except Exception:
        return {"total": 0, "refined": 0, "passed": 0, "avg_initial": 0.0, "avg_final": 0.0}


_GOALS_STATUS_QUERY_CUES: tuple[str, ...] = (
    "الاهداف الشغال",
    "الأهداف الشغالة",
    "الاهداف النشط",
    "الأهداف النشطة",
    "اهدافي",
    "أهدافي",
    "وريني الاهداف",
    "وريني الأهداف",
    "اعرض الاهداف",
    "اعرض الأهداف",
    "ايه الاهداف",
    "إيه الأهداف",
    "المهام الشغال",
    "مهامي الشغال",
    "الرادار الشغال",
    "المراقبات الشغال",
)

_WEB_SITE_DUMP_LEAK_CUES: tuple[str, ...] = (
    "الموقع الشخصي لمستخدم",
    "mostaql.com/projects/business",
    "mostaql.com/projects/development",
    "mostaql.com/projects/ai-machine-learning",
    "mostaql.com/projects/engineering-architecture",
    "هندسة وعمارة",
    "الرابط العام للمشاريع",
    "الرابط الخاص بالأعمال",
    "الرابط الخاص بالاعمال",
    "الرابط للمشاريع البرمجية",
    "البروفايل الشخصي:",
)

_GOAL_ANSWER_EVIDENCE_CUES: tuple[str, ...] = (
    "هدف #",
    "أهدافك الخلفية",
    "اهدافك الخلفيه",
    "مفيش أهداف",
    "مفيش اهداف",
    "لا توجد أهداف",
    "لا توجد اهداف",
    "رادار الفرص",
    "autonomous",
)

_CONDITIONAL_GOAL_INTENT_CUES: tuple[str, ...] = (
    "ميزاني",
    "تقييم",
    "كارت الموافق",
    "بطاقه التاكيد",
    "ملخص السوق",
    "لحد بكر",
    "لحد النهار",
    "بلاش تبعتلي",
    "تنبيهات فاضي",
)


def detect_reply_intent_mismatch(
    user_query: str,
    reply_text: str,
    tool_calls: list[dict[str, Any]] | None = None,
) -> tuple[str | None, str]:
    """Fast deterministic Semantic Intent-Coherence & Context-Drift Detector.

    Returns `(mismatch_code, corrective_reason)` when the draft reply clearly drifted
    off-topic (e.g., dumping Mostaql site sections on a goals-list query, or returning a
    canned radar blurb when the user asked for a multi-constraint autonomous goal).
    """
    q_raw = (user_query or "").strip()
    r_raw = (reply_text or "").strip()
    if not q_raw or not r_raw:
        return None, ""

    q_norm = normalize_text(q_raw)
    r_norm = normalize_text(r_raw)
    r_low = r_raw.lower()
    called_names = {str(c.get("name") or "") for c in (tool_calls or []) if isinstance(c, dict)}

    # 1) Web-session context leak on a goals/tasks/radar status query
    asks_goals_status = any(normalize_text(c) in q_norm for c in _GOALS_STATUS_QUERY_CUES)
    mentions_site_explicitly = any(
        w in q_norm for w in ("مستقل", "موقع", "صفحه", "صفحة", "بروفايل", "النبذه", "النبذة", "اقسام", "أقسام", "mostaql")
    )
    if asks_goals_status and not mentions_site_explicitly:
        leak_hits = sum(1 for c in _WEB_SITE_DUMP_LEAK_CUES if c.lower() in r_low or normalize_text(c) in r_norm)
        has_goal_evidence = any(normalize_text(c) in r_norm or c.lower() in r_low for c in _GOAL_ANSWER_EVIDENCE_CUES)
        if leak_hits >= 1 and not has_goal_evidence:
            return (
                "web_context_leak_on_goals_query",
                "You described unrelated website sections/profile links from Mostaql instead of listing the user's active goals/radar from SQLite!",
            )

    # 2) Rich conditional/filtered/deadline/summary monitoring request downgraded to generic radar
    is_monitor_req = any(w in q_norm for w in ("راقب", "تابع", "مشاريع", "فرص"))
    cond_hits = sum(1 for c in _CONDITIONAL_GOAL_INTENT_CUES if normalize_text(c) in q_norm)
    if is_monitor_req and cond_hits >= 2:
        if "manage_autonomous_goal" not in called_names and "manage_freelance_radar" in called_names:
            return (
                "radar_instead_of_conditional_goal",
                "User specified concrete goal constraints (budget/rating/approval-card/deadline/market summary) which require `manage_autonomous_goal(action='create', ...)`, NOT simple `manage_freelance_radar`!",
            )
        if (
            "manage_autonomous_goal" not in called_names
            and "فعلتلك رادار الفرص" in r_raw
            and "ملخص" not in r_norm
        ):
            return (
                "canned_generic_radar_reply",
                "Draft returned a generic radar template ignoring the user's budget/rating/deadline/market-summary constraints.",
            )

    return None, ""

