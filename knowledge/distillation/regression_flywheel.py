"""Auto-Regression Flywheel: captures real-world user corrections into golden training traces + dynamic eval gates."""
from __future__ import annotations

import hashlib
import json
import logging
import re
import sqlite3
from pathlib import Path
from typing import Any

from core.db import get_db
from knowledge.distillation.quality_filter import is_clean_training_example, normalize_tool_calls
from knowledge.distillation.trace_store import _sanitize_text, record_training_trace
from knowledge.text_utils import normalize_text

_DYNAMIC_EVAL_TABLE_SQL = (
    """
    CREATE TABLE IF NOT EXISTS dynamic_eval_cases (
        id TEXT PRIMARY KEY,
        category TEXT NOT NULL DEFAULT 'grounding',
        system_context TEXT NOT NULL DEFAULT '',
        user_prompt TEXT NOT NULL,
        expected_tool TEXT DEFAULT NULL,
        required_all_json TEXT NOT NULL DEFAULT '[]',
        required_any_json TEXT NOT NULL DEFAULT '[]',
        forbidden_substrings_json TEXT NOT NULL DEFAULT '[]',
        wrong_reply_sample TEXT NOT NULL DEFAULT '',
        source_user_id INTEGER NOT NULL DEFAULT 0,
        created_at DATETIME DEFAULT CURRENT_TIMESTAMP
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_dyn_eval_created ON dynamic_eval_cases(created_at DESC)",
)

# High-precision correction patterns: matches real user corrections like:
# - "انا كان قصدي بروتفوليو فايفر مش vora"
# - "قصدي الساعة 7 مش بعد ساعتين"
# - "قرا النبذة غلط واخترع من نفسه"
# - "باقي ساعة و10 دقايق مش ساعتين"
# - "لا مش قصدي كدا المفروض ..."
_CONTRAST_RE = re.compile(
    r"(?:انا\s+(?:كان\s+)?)?(?:قصدي|قصدى|اقصد|أقصد|المفروض|عنيت|لا\s+انا\s+عايز)\s+(.{2,90}?)\s+(?:مش|بدل|موش|ليس)\s+([^\n،.!؟]{2,60})",
    re.IGNORECASE,
)
_REVERSE_CONTRAST_RE = re.compile(
    r"(?:لا\s+)?(?:مش|موش)\s+([^\n،.!؟]{2,60}?)\s*[,،]?\s*(?:انا\s+(?:كان\s+)?)?(?:قصدي|قصدى|عايز|المفروض)\s+(.{2,90})",
    re.IGNORECASE,
)
_GENERIC_MISTAKE_CUES = (
    "قرا النبذة غلط",
    "قرا النبذه غلط",
    "قريت غلط",
    "قراها غلط",
    "اخترع من نفسه",
    "اخترعت من نفسك",
    "بتألف",
    "بتالف",
    "بتخترع",
    "مفهمتش قصدي",
    "مفهمتش قصدى",
    "فهمت غلط",
    "فهمتني غلط",
    "ده غلط المفروض",
    "كدا غلط",
    "كذا غلط",
    "اتخدعت",
    "مش قصدي كدا",
    "مش قصدى كدا",
    "المفروض تفهم",
    "المفروض كنت",
)

_STOP_FORBID_TOKENS = {
    "كدا", "كذا", "غلط", "عادي", "تمام", "لا", "اه", "أه", "نعم", "ده", "دي", "دول",
    "اللي", "على", "علي", "عشان", "من", "في", "ف", "عن", "مع", "بس", "برضو", "تاني",
    "قصدي", "قصدى", "المفروض", "مفروض", "فاهم", "مفهمتش",
}

_URL_RE = re.compile(r"https?://[^\s<>\"'()]+")


def _resolve_db_path(explicit_path: str | Path | None = None) -> Path | None:
    if explicit_path is not None:
        return Path(explicit_path)
    try:
        import core.db as core_db

        raw = getattr(core_db, "DB_PATH", None)
        return Path(raw) if raw else None
    except Exception:
        return None


async def init_regression_flywheel_tables() -> None:
    db = await get_db()
    for ddl in _DYNAMIC_EVAL_TABLE_SQL:
        await db.execute(ddl)
    await db.commit()


def _clean_phrase(raw: str) -> str:
    s = re.sub(r"[\"'`()\[\]{}«».,!؟?]+", " ", (raw or "").strip())
    return re.sub(r"\s+", " ", s).strip()


def _extract_meaningful_tokens(text: str, min_len: int = 3) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    for tok in re.split(r"[\s:/_\-|.,،؛!?()\[\]]+", _clean_phrase(text)):
        t = tok.strip()
        if len(t) < min_len:
            continue
        low = t.lower()
        if normalize_text(low) in _STOP_FORBID_TOKENS or low in seen:
            continue
        seen.add(low)
        out.append(t)
    return out


def detect_correction_intent(user_message: str) -> dict[str, Any] | None:
    """Detect whether `user_message` is a real user correction of a prior assistant mistake."""
    raw = (user_message or "").strip()
    if not raw or raw.startswith("/") or len(raw) < 6 or len(raw) > 1200:
        return None

    m_contrast = _CONTRAST_RE.search(raw)
    if m_contrast:
        intended = _clean_phrase(m_contrast.group(1))
        wrong_target = _clean_phrase(m_contrast.group(2))
        if len(intended) >= 2 and len(wrong_target) >= 2:
            return {
                "is_correction": True,
                "intended": intended[:120],
                "wrong_target": wrong_target[:80],
                "cue": "contrast",
            }

    m_rev = _REVERSE_CONTRAST_RE.search(raw)
    if m_rev:
        wrong_target = _clean_phrase(m_rev.group(1))
        intended = _clean_phrase(m_rev.group(2))
        if len(intended) >= 2 and len(wrong_target) >= 2:
            return {
                "is_correction": True,
                "intended": intended[:120],
                "wrong_target": wrong_target[:80],
                "cue": "reverse_contrast",
            }

    norm = normalize_text(raw)
    for cue in _GENERIC_MISTAKE_CUES:
        if normalize_text(cue) in norm:
            # Also check inline "مش <wrong>" even if leading keyword wasn't "قصدي"
            wrong_target = ""
            m_tail = re.search(r"\bمش\s+([^\n،.!؟]{3,40})", raw)
            if m_tail:
                cand = _clean_phrase(m_tail.group(1))
                if cand and normalize_text(cand) not in _STOP_FORBID_TOKENS:
                    wrong_target = cand[:60]
            return {
                "is_correction": True,
                "intended": "",
                "wrong_target": wrong_target,
                "cue": cue,
            }

    return None


def _build_forbidden_list(
    wrong_target: str,
    wrong_reply: str,
    fixed_reply: str,
) -> list[str]:
    forbidden: list[str] = []
    seen: set[str] = set()

    def _add(tok: str) -> None:
        t = (tok or "").strip()
        low = t.lower()
        if len(t) < 3 or low in seen:
            return
        if normalize_text(low) in _STOP_FORBID_TOKENS:
            return
        # Never forbid something that legitimately belongs in the corrected reply
        if low in (fixed_reply or "").lower():
            return
        seen.add(low)
        forbidden.append(t)

    if wrong_target:
        # Add clean wrong_target and its distinctive tokens
        if len(wrong_target) <= 45:
            _add(wrong_target)
        for tok in _extract_meaningful_tokens(wrong_target, min_len=3):
            if len(tok) >= 4 or tok.isascii():
                _add(tok)

    # Also catch wrong external URLs emitted in the rejected turn that weren't in the corrected turn
    for u in _URL_RE.findall(wrong_reply or ""):
        clean_u = u.rstrip(".,;:!)")
        if clean_u.lower() not in (fixed_reply or "").lower():
            _add(clean_u)

    return forbidden[:6]


def _build_required_any(
    intended: str,
    fixed_tool_calls: list[dict[str, Any]],
    fixed_reply: str,
) -> list[str]:
    req_any: list[str] = []
    seen: set[str] = set()

    def _add(tok: str) -> None:
        t = (tok or "").strip()
        low = t.lower()
        if len(t) < 3 or low in seen:
            return
        seen.add(low)
        req_any.append(t)

    # Prefer domain/target URLs present in fixed tool calls (e.g. fiverr.com, mostaql.com)
    for tc in fixed_tool_calls:
        args_str = json.dumps(tc.get("arguments") or {}, ensure_ascii=False)
        for u in _URL_RE.findall(args_str):
            host_m = re.search(r"https?://(?:www\.)?([^/\s]+)", u, re.IGNORECASE)
            if host_m:
                _add(host_m.group(1))
        for tok in _extract_meaningful_tokens(intended, min_len=4):
            if tok.lower() in args_str.lower() or tok.lower() in (fixed_reply or "").lower():
                _add(tok)

    if not req_any and intended:
        for tok in _extract_meaningful_tokens(intended, min_len=4):
            if tok.lower() in (fixed_reply or "").lower():
                _add(tok)

    return req_any[:5]


async def capture_regression_from_correction(
    user_id: int,
    correction_msg: str,
    original_query: str = "",
    wrong_assistant_reply: str = "",
    fixed_assistant_reply: str = "",
    fixed_tool_calls: list | None = None,
    system_hint: str = "",
    model_name: str = "",
) -> dict[str, Any] | None:
    """Persist a real user correction into BOTH `training_traces` (q=4) and `dynamic_eval_cases`."""
    info = detect_correction_intent(correction_msg)
    if not info:
        return None

    norm_calls = normalize_tool_calls(fixed_tool_calls)
    eval_prompt = (original_query or "").strip() or (correction_msg or "").strip()
    ok, reason = is_clean_training_example(eval_prompt, fixed_assistant_reply, norm_calls)
    if not ok:
        logging.debug("Regression flywheel skipped unclean fixed reply (%s)", reason)
        return None

    wrong_target = info.get("wrong_target") or ""
    intended = info.get("intended") or ""

    # If user explicitly said "مش X" and the new reply STILL contains X, do not treat it as a golden fix!
    if wrong_target and len(wrong_target) >= 3 and wrong_target.lower() in (fixed_assistant_reply or "").lower():
        if wrong_target.lower() not in (intended or "").lower():
            return None

    forbidden = _build_forbidden_list(wrong_target, wrong_assistant_reply, fixed_assistant_reply)
    required_any = _build_required_any(intended, norm_calls, fixed_assistant_reply)
    expected_tool = norm_calls[0]["name"] if norm_calls else None
    category = "tool_calling" if expected_tool else "grounding"

    # Build deterministic regression ID so identical mistake patterns update idempotently
    sig = f"{eval_prompt[:140]}|{expected_tool or ''}|{','.join(forbidden[:3])}"
    case_id = "dyn_" + hashlib.sha1(sig.encode("utf-8")).hexdigest()[:12]

    hint_parts: list[str] = []
    if system_hint:
        hint_parts.append(_sanitize_text(system_hint, 360))
    if wrong_target:
        hint_parts.append(f"تجنب الافتراض الخاطئ: {_sanitize_text(wrong_target, 60)}")
    if intended:
        hint_parts.append(f"المقصود الصحيح: {_sanitize_text(intended, 80)}")
    clean_ctx = "\n".join(hint_parts)[:600]

    # 1) Save golden training trace (`source='regression_correction'`, `quality_score=4`)
    trace_saved = await record_training_trace(
        source="regression_correction",
        user_prompt=eval_prompt,
        assistant_reply=fixed_assistant_reply,
        tool_calls=norm_calls,
        model_name=model_name or "regression-flywheel",
        system_hint=f"ctx:{clean_ctx}" if clean_ctx else "",
        quality_score=4,
    )

    # 2) Save persistent eval regression gate in `dynamic_eval_cases` (only if testable constraint exists!)
    case_saved = False
    if expected_tool or forbidden or required_any:
        await init_regression_flywheel_tables()
        db = await get_db()
        await db.execute(
            """
            INSERT INTO dynamic_eval_cases
            (id, category, system_context, user_prompt, expected_tool, required_all_json, required_any_json, forbidden_substrings_json, wrong_reply_sample, source_user_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                category = excluded.category,
                system_context = excluded.system_context,
                user_prompt = excluded.user_prompt,
                expected_tool = excluded.expected_tool,
                required_all_json = excluded.required_all_json,
                required_any_json = excluded.required_any_json,
                forbidden_substrings_json = excluded.forbidden_substrings_json,
                wrong_reply_sample = excluded.wrong_reply_sample
            """,
            (
                case_id,
                category,
                _sanitize_text(clean_ctx, 700),
                _sanitize_text(eval_prompt, 500),
                expected_tool,
                "[]",
                json.dumps(required_any, ensure_ascii=False),
                json.dumps(forbidden, ensure_ascii=False),
                _sanitize_text(wrong_assistant_reply, 400),
                int(user_id or 0),
            ),
        )
        await db.commit()
        case_saved = True

    return {
        "case_id": case_id if case_saved else None,
        "trace_saved": trace_saved,
        "case_saved": case_saved,
        "expected_tool": expected_tool,
        "forbidden": forbidden,
        "required_any": required_any,
    }


async def capture_cascade_escalation(
    user_id: int,
    user_prompt: str,
    cloud_reply: str,
    cloud_tool_calls: list | None = None,
    student_confidence: float = 0.0,
    escalation_reason: str = "",
    student_raw_output: str = "",
    system_hint: str = "",
    model_name: str = "",
) -> dict[str, Any] | None:
    """Log a low-confidence Student LoRA escalation resolved by Cloud LLM into `training_traces` (q=4) and `dynamic_eval_cases`."""
    eval_prompt = (user_prompt or "").strip()
    if not eval_prompt or not (cloud_reply or "").strip():
        return None

    norm_calls = normalize_tool_calls(cloud_tool_calls)
    ok, reason = is_clean_training_example(eval_prompt, cloud_reply, norm_calls)
    if not ok:
        logging.debug("Cascade escalation flywheel skipped unclean cloud reply (%s)", reason)
        return None

    expected_tool = norm_calls[0]["name"] if norm_calls else None
    category = "cascade_tool" if expected_tool else "cascade_reasoning"
    sig = f"esc|{eval_prompt[:140]}|{expected_tool or ''}"
    case_id = "esc_" + hashlib.sha1(sig.encode("utf-8")).hexdigest()[:12]

    hint_parts = [f"cascade_escalation(conf={float(student_confidence):.2f}, reason={escalation_reason[:60]})"]
    if system_hint:
        hint_parts.append(_sanitize_text(system_hint, 320))
    clean_ctx = "\n".join(hint_parts)[:600]

    trace_saved = await record_training_trace(
        source="cascade_escalation",
        user_prompt=eval_prompt,
        assistant_reply=cloud_reply,
        tool_calls=norm_calls,
        model_name=model_name or "cloud-cascade-teacher",
        system_hint=f"ctx:{clean_ctx}",
        quality_score=4,
    )

    required_any = _build_required_any("", norm_calls, cloud_reply)
    if not required_any and cloud_reply:
        required_any = _extract_meaningful_tokens(cloud_reply, min_len=4)[:4]
    case_saved = False
    if expected_tool or required_any:
        await init_regression_flywheel_tables()
        db = await get_db()
        await db.execute(
            """
            INSERT INTO dynamic_eval_cases
            (id, category, system_context, user_prompt, expected_tool, required_all_json, required_any_json, forbidden_substrings_json, wrong_reply_sample, source_user_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                category = excluded.category,
                system_context = excluded.system_context,
                user_prompt = excluded.user_prompt,
                expected_tool = excluded.expected_tool,
                required_all_json = excluded.required_all_json,
                required_any_json = excluded.required_any_json,
                forbidden_substrings_json = excluded.forbidden_substrings_json,
                wrong_reply_sample = excluded.wrong_reply_sample
            """,
            (
                case_id,
                category,
                _sanitize_text(clean_ctx, 700),
                _sanitize_text(eval_prompt, 500),
                expected_tool,
                "[]",
                json.dumps(required_any, ensure_ascii=False),
                "[]",
                _sanitize_text(student_raw_output or escalation_reason, 400),
                int(user_id or 0),
            ),
        )
        await db.commit()
        case_saved = True

    return {
        "case_id": case_id if case_saved else None,
        "trace_saved": trace_saved,
        "case_saved": case_saved,
        "expected_tool": expected_tool,
    }


async def capture_critic_refinement(
    user_id: int,
    task_type: str,
    request_context: str,
    weak_draft: str,
    refined_output: str,
    initial_score: float = 0.0,
    final_score: float = 8.5,
    issues: list[str] | None = None,
    persona_rules_text: str = "",
) -> dict[str, Any] | None:
    """Persist a Critic-refined (<8 -> >=8) high-stakes output as a golden q=4 LoRA trace + dynamic eval gate."""
    eval_prompt = (request_context or "").strip()[:500]
    clean_out = (refined_output or "").strip()
    if not eval_prompt or len(clean_out) < 25:
        return None
    ok, reason = is_clean_training_example(eval_prompt, clean_out, [])
    if not ok:
        logging.debug("Critic refinement flywheel skipped unclean output (%s)", reason)
        return None

    sig = f"crt|{task_type}|{eval_prompt[:140]}"
    case_id = "crt_" + hashlib.sha1(sig.encode("utf-8")).hexdigest()[:12]
    hint_parts = [f"critic_refined(task={task_type}, {initial_score:.1f}->{final_score:.1f})"]
    if persona_rules_text:
        hint_parts.append(_sanitize_text(persona_rules_text, 280))
    if issues:
        hint_parts.append("عيوب تم إصلاحها: " + _sanitize_text("; ".join(issues[:3]), 200))
    clean_ctx = "\n".join(hint_parts)[:600]

    trace_saved = await record_training_trace(
        source="critic_refined",
        user_prompt=eval_prompt,
        assistant_reply=clean_out,
        tool_calls=[],
        model_name="tot-critic-loop",
        system_hint=f"ctx:{clean_ctx}",
        quality_score=4,
    )

    required_any = _extract_meaningful_tokens(clean_out, min_len=4)[:4]
    forbidden = [
        "أنا مطور محترف جاهز للعمل على مشروعك بأعلى جودة",
        "لدي خبرة واسعة في هذا المجال",
        "[رابط معرض أعمالك]",
        "**",
    ]
    forbidden = [f for f in forbidden if f.lower() not in clean_out.lower()]
    case_saved = False
    if required_any or forbidden:
        await init_regression_flywheel_tables()
        db = await get_db()
        await db.execute(
            """
            INSERT INTO dynamic_eval_cases
            (id, category, system_context, user_prompt, expected_tool, required_all_json, required_any_json, forbidden_substrings_json, wrong_reply_sample, source_user_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                category = excluded.category,
                system_context = excluded.system_context,
                user_prompt = excluded.user_prompt,
                required_any_json = excluded.required_any_json,
                forbidden_substrings_json = excluded.forbidden_substrings_json,
                wrong_reply_sample = excluded.wrong_reply_sample
            """,
            (
                case_id,
                f"critic_{task_type[:20]}",
                _sanitize_text(clean_ctx, 700),
                _sanitize_text(eval_prompt, 500),
                None,
                "[]",
                json.dumps(required_any, ensure_ascii=False),
                json.dumps(forbidden[:5], ensure_ascii=False),
                _sanitize_text(weak_draft, 400),
                int(user_id or 0),
            ),
        )
        await db.commit()
        case_saved = True

    return {"case_id": case_id if case_saved else None, "trace_saved": trace_saved, "case_saved": case_saved}


async def capture_persona_rule_trace(
    user_id: int,
    rule_text: str,
    category: str = "general",
) -> dict[str, Any] | None:
    """Create a golden persona-adherence training trace (`source='persona_consolidation'`, q=4) so LoRA learns to obey learned user rules."""
    clean_rule = (rule_text or "").strip()[:240]
    if len(clean_rule) < 8:
        return None

    cat = (category or "general").strip().lower()
    if cat == "work_preferences":
        u_prompt = "شوف المشروع الجديد ده مناسب لي ولا لأ، وهل أقدم عليه؟"
        a_reply = (
            f"بناءً على قاعدتك الشخصية ({clean_rule})، هراجع شروط المشروع وتفاصيله الأول قبل أي ترشيح أو تقديم، "
            "ولو بيخالف قاعدتك هستبعده فوراً وأرشحلك فرص أنسب لوقتك ومهاراتك."
        )
    elif cat == "communication_style":
        u_prompt = "اكتبلي إيميل رسمي سريع للعميل عشان نأكد ميعاد الاجتماع بكرة"
        a_reply = (
            "الموضوع: تأكيد موعد الاجتماع غداً\n\n"
            "مرحباً،\n"
            "أؤكد لحضرتك موعد اجتماعنا غداً لمراجعة تفاصيل المشروع والخطوات التالية. "
            "يرجى إبلاغي في حال الرغبة بتعديل الموعد.\n\n"
            "تحياتي."
        )
    elif cat == "study_habits":
        u_prompt = "رتبلي وقت مذاكرة المادة الجديدة النهاردة"
        a_reply = (
            f"رتبتلك جلسة المذاكرة بما يناسب عادتك ({clean_rule}) — "
            "نبدأ بجلسة تركيز مركّزة على أهم النقاط وبعدها مراجعة سريعة بـ 5 أسئلة للتثبيت."
        )
    else:
        u_prompt = "فكّرني بالقواعد والتفضيلات اللي ملتزم بيها معايا"
        a_reply = f"ملتزم تلقائياً بقاعدتك الشخصية: «{clean_rule}» في كل الاقتراحات والردود من غير ما تحتاج تعيدها كل مرة."

    clean_ctx = f"قواعد شخصية وسلوك المستخدم (التزم بها تلقائياً دائماً):\n- ({cat}) {_sanitize_text(clean_rule, 220)}"
    trace_saved = await record_training_trace(
        source="persona_consolidation",
        user_prompt=u_prompt,
        assistant_reply=a_reply,
        tool_calls=[],
        model_name="episodic-consolidation",
        system_hint=f"ctx:{clean_ctx}",
        quality_score=4,
    )
    return {"trace_saved": trace_saved, "category": cat}


async def capture_distilled_skill_trace(
    user_id: int,
    skill_id: int,
    skill_name: str,
    sample_query: str,
    steps: list[dict[str, Any]],
    final_reply: str,
) -> dict[str, Any] | None:
    """Record a golden multi-step distilled skill trace (`source='skill_distilled'`, q=4) + dynamic eval case (`skl_*`)."""
    clean_q = _sanitize_text(sample_query, 380)
    clean_rep = _sanitize_text(final_reply, 1200)
    if len(clean_q) < 10 or len(clean_rep) < 20 or not steps:
        return None

    tool_calls = [
        {"name": str(s.get("tool") or ""), "arguments": dict(s.get("args") or {})}
        for s in steps[:5]
        if isinstance(s, dict) and s.get("tool")
    ]
    if not tool_calls:
        return None

    trace_saved = await record_training_trace(
        source="skill_distilled",
        user_prompt=clean_q,
        assistant_reply=clean_rep,
        tool_calls=tool_calls,
        model_name="voyager-skill-distiller",
        system_hint=f"ctx:مهارة محفوظة قابلة لإعادة الاستخدام: {_sanitize_text(skill_name, 100)}",
        quality_score=4,
    )

    case_id = f"skl_{hashlib.sha1(f'{skill_id}|{clean_q[:80]}'.encode('utf-8')).hexdigest()[:12]}"
    await init_regression_flywheel_tables()
    db = await get_db()
    await db.execute(
        """
        INSERT INTO dynamic_eval_cases
            (id, category, system_context, user_prompt, expected_tool,
             required_all_json, required_any_json, forbidden_substrings_json, wrong_reply_sample, source_user_id)
        VALUES (?, 'skill_distilled', ?, ?, ?, '[]', '[]', ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET
            system_context = excluded.system_context,
            expected_tool = excluded.expected_tool,
            forbidden_substrings_json = excluded.forbidden_substrings_json
        """,
        (
            case_id,
            f"مهارة محفوظة: {_sanitize_text(skill_name, 120)}",
            clean_q,
            tool_calls[0]["name"],
            json.dumps(["**", "```"], ensure_ascii=False),
            f"skill:{skill_id}",
            int(user_id or 0),
        ),
    )
    await db.commit()
    return {"trace_saved": trace_saved, "case_id": case_id}


def load_dynamic_eval_cases(
    db_path: str | Path | None = None,
    limit: int = 100,
) -> list[dict[str, Any]]:
    """Synchronously load real-world regression eval cases from `dynamic_eval_cases`."""
    from core.db_pg import is_postgres_enabled
    from core.db_pg_sync import get_sync_db
    resolved = _resolve_db_path(db_path)
    if not is_postgres_enabled() and (resolved is None or not resolved.exists()):
        return []
    try:
        conn = get_sync_db(resolved, timeout=3.0)
        try:
            tbl = conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='dynamic_eval_cases'"
            ).fetchone()
            if not tbl:
                return []
            rows = conn.execute(
                """
                SELECT id, category, system_context, user_prompt, expected_tool,
                       required_all_json, required_any_json, forbidden_substrings_json
                FROM dynamic_eval_cases
                ORDER BY created_at DESC, rowid DESC
                LIMIT ?
                """,
                (int(limit),),
            ).fetchall()
        finally:
            conn.close()
    except Exception:
        logging.debug("Failed reading dynamic_eval_cases", exc_info=True)
        return []

    cases: list[dict[str, Any]] = []
    for r in rows:
        try:
            req_all = json.loads(r[5] or "[]")
            req_any = json.loads(r[6] or "[]")
            forbid = json.loads(r[7] or "[]")
        except Exception:
            req_all, req_any, forbid = [], [], []
        cases.append(
            {
                "id": str(r[0]),
                "category": str(r[1] or "grounding"),
                "system_context": str(r[2] or ""),
                "user_prompt": str(r[3] or ""),
                "expected_tool": r[4] if r[4] else None,
                "required_all": req_all if isinstance(req_all, list) else [],
                "required_any": req_any if isinstance(req_any, list) else [],
                "forbidden_substrings": forbid if isinstance(forbid, list) else [],
            }
        )
    return cases


async def get_dynamic_eval_stats() -> dict[str, int]:
    await init_regression_flywheel_tables()
    db = await get_db()
    cur = await db.execute("SELECT COUNT(*) FROM dynamic_eval_cases")
    row = await cur.fetchone()
    dyn_count = int(row[0]) if row else 0
    return {"dynamic_eval_cases": dyn_count}
