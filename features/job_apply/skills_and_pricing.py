from features.job_apply.constants import *  # noqa: F401,F403
from features.job_apply.storage import *  # noqa: F401,F403

# ---------------------------------------------------------------------------

def _alias_in_text(alias: str, raw_low: str, norm_txt: str) -> bool:
    if alias in _SHORT_ASCII_ALIASES:
        # Require strict token boundary for short ASCII tokens like "ai", "js", "go"
        escaped = re.escape(alias)
        return bool(re.search(rf"(?<![a-z0-9_]){escaped}(?![a-z0-9_])", raw_low))
    if alias.isascii():
        escaped = re.escape(alias)
        return bool(re.search(rf"(?<![a-z0-9]){escaped}(?![a-z0-9])", raw_low))
    return normalize_text(alias) in norm_txt


def extract_skills_from_text(text: str) -> set[str]:
    """Extract canonical skill tags from any Arabic/English text."""
    if not text:
        return set()
    raw_low = text.lower()
    norm_txt = normalize_text(text)
    found: set[str] = set()
    for skill_name, aliases in _SKILL_CATALOG.items():
        if any(_alias_in_text(al, raw_low, norm_txt) for al in aliases):
            found.add(skill_name)
    return found


def _extract_max_years(text: str) -> int | None:
    vals: list[int] = []
    for m in _YEARS_CLAIM_RE.finditer(text or ""):
        num_str = m.group(1) or m.group(2)
        if num_str and num_str.isdigit():
            vals.append(int(num_str))
    return max(vals) if vals else None


async def load_user_skills_profile(user_id: int) -> dict:
    """Aggregate the user's real verified profile from Smart Profile, Migrated Memory, and DB Memories."""
    from core.db import get_memories
    from features.smart_profile import get_smart_profile

    parts: list[str] = []
    try:
        smart = await get_smart_profile(user_id)
    except Exception:
        smart = None
    if smart:
        for k in ("full_name", "role_title", "skills", "portfolio_url", "bio_summary"):
            if smart.get(k):
                parts.append(smart[k])

    # Migrated memory (core_digest + professional/technical/projects sections)
    try:
        db = await get_db()
        row = await (
            await db.execute(
                "SELECT core_digest, sections_json FROM user_migrated_memories WHERE user_id = ?",
                (user_id,),
            )
        ).fetchone()
        if row:
            if row["core_digest"]:
                parts.append(str(row["core_digest"]))
            try:
                secs = json.loads(row["sections_json"] or "{}")
                if isinstance(secs, dict):
                    for title, body in secs.items():
                        tl = normalize_text(title)
                        if any(
                            h in tl
                            for h in (
                                "professional", "skill", "tech", "project", "education", "work", "career",
                                "مهني", "مهار", "تقني", "مشاريع", "تعليم", "خبره", "عمل",
                            )
                        ):
                            parts.append(str(body))
            except Exception:
                pass
    except Exception:
        pass

    # Long-term saved memories
    try:
        mems = await get_memories(user_id)
        for m in mems:
            if m.get("fact"):
                parts.append(str(m["fact"]))
    except Exception:
        pass

    raw_combined = "\n".join(p for p in parts if p).strip()
    known_skills = extract_skills_from_text(raw_combined)
    # Also include raw skill comma-separated tokens from Smart Profile
    explicit_tokens: set[str] = set()
    if smart and smart.get("skills"):
        for tok in re.split(r"[,،/|•\n]+", smart["skills"]):
            t = normalize_text(tok)
            if len(t) >= 2:
                explicit_tokens.add(t)

    portfolio_urls = [u.rstrip(".,;:!)").lower() for u in _URL_RE.findall(raw_combined)]
    max_years = _extract_max_years(raw_combined)
    is_student = any(
        cue in normalize_text(raw_combined)
        for cue in ("طالب", "كليه", "جامعه", "student", "undergraduate", "fresh grad")
    )

    return {
        "has_profile": bool(raw_combined and (known_skills or explicit_tokens or (smart and (smart.get("role_title") or smart.get("bio_summary"))))),
        "smart_profile": smart or {},
        "raw_text": raw_combined,
        "known_skills": known_skills,
        "explicit_tokens": explicit_tokens,
        "portfolio_urls": portfolio_urls,
        "max_years": max_years,
        "is_student": is_student,
    }


# ---------------------------------------------------------------------------
# 3. Project Matcher
# ---------------------------------------------------------------------------

def match_project_to_skills(project_text: str, profile: dict) -> dict:
    """Evaluate how well a job/project fits the user's real Skills Profile."""
    req_skills = extract_skills_from_text(project_text)
    if not profile.get("has_profile"):
        return {
            "score": None,
            "verdict": "profile_missing",
            "label_ar": "⚠️ ملف مهاراتك غير مكتمل بعد (أضف مهاراتك عبر /profile لتقييم أدق)",
            "required_skills": sorted(req_skills),
            "matched_skills": [],
            "missing_skills": sorted(req_skills),
        }

    user_skills: set[str] = set(profile.get("known_skills") or set())
    matched = sorted(req_skills & user_skills)
    missing = sorted(req_skills - user_skills)

    if req_skills:
        base_ratio = len(matched) / len(req_skills)
        # Small boost if user's role title or explicit custom skills appear in project text
        proj_norm = normalize_text(project_text)
        extra_hits = sum(1 for tok in (profile.get("explicit_tokens") or set()) if tok in proj_norm)
        score = min(100, int(round(base_ratio * 100)) + min(15, extra_hits * 5))
        if not matched and extra_hits == 0:
            score = min(score, 20)
    else:
        # General non-technical project: compare token overlap with user's role + bio + explicit skills
        proj_norm = normalize_text(project_text)
        role_bio = normalize_text(
            f"{profile.get('smart_profile', {}).get('role_title', '')} "
            f"{profile.get('smart_profile', {}).get('skills', '')}"
        )
        role_tokens = [w for w in re.findall(r"\w{3,}", role_bio) if len(w) >= 3]
        hits = sum(1 for w in set(role_tokens) if w in proj_norm)
        score = min(90, 40 + hits * 15) if hits else 35

    if score >= 75:
        verdict = "strong_match"
        badge = "🟢 مناسب جداً"
    elif score >= 45:
        verdict = "partial_match"
        badge = "🟡 مناسب جزئياً"
    else:
        verdict = "weak_match"
        badge = "🔴 غير مناسب لمهاراتك الحالية"

    return {
        "score": score,
        "verdict": verdict,
        "label_ar": f"{score}% ({badge})",
        "required_skills": sorted(req_skills),
        "matched_skills": matched,
        "missing_skills": missing,
    }


# ---------------------------------------------------------------------------
# 4. Budget/Duration Parser & Estimator
# ---------------------------------------------------------------------------

def parse_stated_budget_and_duration(project_text: str) -> tuple[dict | None, dict | None]:
    """Extract stated client budget range (min/max/currency) and duration (days) from project text."""
    txt = project_text or ""
    budget: dict | None = None

    # Patterns: "$50 - $100", "25 - 50 دولار", "50$ - 100$", "5000 - 10000 جنيه", "الميزانية 100 دولار"
    m_range_usd = re.search(
        r"(?:\$\s*(\d{1,6})\s*[-–إلىالى]+\s*\$?\s*(\d{1,6}))"
        r"|(?:(\d{1,6})\s*\$?\s*[-–إلىالى]+\s*(\d{1,6})\s*(?:\$|دولار|usd))",
        txt,
        re.IGNORECASE,
    )
    if m_range_usd:
        a = int(m_range_usd.group(1) or m_range_usd.group(3))
        b = int(m_range_usd.group(2) or m_range_usd.group(4))
        budget = {"min": min(a, b), "max": max(a, b), "currency": "USD"}
    else:
        m_range_egp = re.search(
            r"(\d{2,7})\s*[-–إلىالى]+\s*(\d{2,7})\s*(?:جنيه|ج\.م|egp|ريال|sar|درهم|aed)",
            txt,
            re.IGNORECASE,
        )
        if m_range_egp:
            a, b = int(m_range_egp.group(1)), int(m_range_egp.group(2))
            cur = "SAR" if any(k in m_range_egp.group(0).lower() for k in ("ريال", "sar")) else (
                "AED" if any(k in m_range_egp.group(0).lower() for k in ("درهم", "aed")) else "EGP"
            )
            budget = {"min": min(a, b), "max": max(a, b), "currency": cur}
        else:
            m_single_usd = re.search(
                r"(?:الميزاني[هة]|السعر|budget|price)\s*[:\-]?\s*\$?\s*(\d{1,6})\s*(?:\$|دولار|usd)?",
                txt,
                re.IGNORECASE,
            )
            if m_single_usd:
                val = int(m_single_usd.group(1))
                budget = {"min": val, "max": val, "currency": "USD"}

    duration: dict | None = None
    m_days = re.search(
        r"(?:مد[هة]\s+التنفيذ|المد[هة]|التسليم|duration|deadline)?\s*[:\-]?\s*(\d{1,3})\s*(?:يوم|أيام|ايام|يوما|يوماً|days?)",
        txt,
        re.IGNORECASE,
    )
    if m_days:
        d = int(m_days.group(1))
        if 1 <= d <= 365:
            duration = {"days": d}
    elif re.search(r"أسبوعين|اسبوعين|2\s*weeks?", txt, re.IGNORECASE):
        duration = {"days": 14}
    elif re.search(r"أسبوع|اسبوع|1\s*week", txt, re.IGNORECASE):
        duration = {"days": 7}
    elif re.search(r"شهر|1\s*month", txt, re.IGNORECASE):
        duration = {"days": 30}

    return budget, duration


def classify_project_scope(project_text: str) -> str:
    """Classify project size into `small`, `medium`, `large`, or `enterprise`."""
    norm = normalize_text(project_text)
    if any(normalize_text(c) in norm for c in _ENTERPRISE_SCOPE_CUES):
        return "enterprise"
    large_hits = sum(1 for c in _LARGE_SCOPE_CUES if normalize_text(c) in norm)
    if large_hits >= 2 or (large_hits >= 1 and len(norm) > 650):
        return "large"
    if large_hits == 1 or any(normalize_text(c) in norm for c in _MEDIUM_SCOPE_CUES) or len(norm) > 400:
        return "medium"
    return "small"


def estimate_project_price_and_duration(
    project_text: str,
    scope_size: str,
    stated_budget: dict | None,
    stated_duration: dict | None,
) -> dict:
    """Compute realistic price & duration estimates, reconciled with any stated client range."""
    # Baseline USD ranges by scope size
    baselines = {
        "small": (35, 100, 2, 5),
        "medium": (100, 350, 5, 14),
        "large": (350, 1000, 14, 30),
        "enterprise": (900, 2500, 30, 60),
    }
    est_min, est_max, days_min, days_max = baselines.get(scope_size, baselines["medium"])
    currency = "USD"
    budget_note = ""

    if stated_budget:
        currency = stated_budget.get("currency") or "USD"
        s_min = int(stated_budget["min"])
        s_max = int(stated_budget["max"])
        if currency == "USD":
            # Check if client's max budget is severely below fair scope minimum
            if s_max < int(est_min * 0.65):
                budget_note = f"الميزانية المعلنة (${s_min}–${s_max}) أقل من القيمة العادلة لحجم المشروع (${est_min}–${est_max})"
                rec_cost = s_max
            else:
                # Target sweet spot inside client's stated range (~65% of range)
                rec_cost = max(s_min, min(s_max, int(round(s_min + (s_max - s_min) * 0.65))))
                est_min, est_max = s_min, s_max
        else:
            rec_cost = max(s_min, min(s_max, int(round(s_min + (s_max - s_min) * 0.65))))
            est_min, est_max = s_min, s_max
    else:
        rec_cost = int(round((est_min + est_max) / 2))

    if stated_duration and stated_duration.get("days"):
        s_days = int(stated_duration["days"])
        rec_days = max(1, s_days)
        if s_days < days_min and scope_size in ("large", "enterprise"):
            days_note = f"المدة المطلوبة ({s_days} يوم) ضيقة جداً مقارنة بحجم المشروع (المتوقع {days_min}–{days_max} يوم)"
        else:
            days_note = ""
            days_min, days_max = max(1, s_days - 2), s_days + 2
    else:
        rec_days = int(round((days_min + days_max) / 2))
        days_note = ""

    scope_ar = {
        "small": "صغير",
        "medium": "متوسط",
        "large": "كبير",
        "enterprise": "ضخم / متكامل",
    }.get(scope_size, "متوسط")

    sym = "$" if currency == "USD" else f" {currency}"
    return {
        "scope_size": scope_size,
        "scope_ar": scope_ar,
        "currency": currency,
        "est_cost_min": est_min,
        "est_cost_max": est_max,
        "recommended_cost": rec_cost,
        "est_days_min": days_min,
        "est_days_max": days_max,
        "recommended_days": rec_days,
        "stated_budget": stated_budget,
        "stated_duration": stated_duration,
        "budget_note": budget_note,
        "days_note": days_note,
        "summary_ar": f"{est_min}–{est_max}{sym} • {days_min}–{days_max} يوم",
    }


# ---------------------------------------------------------------------------
# 5. Risk Analyzer
# ---------------------------------------------------------------------------

def analyze_project_risks(
    project_text: str,
    scope_size: str,
    stated_budget: dict | None,
    stated_duration: dict | None,
    estimate: dict,
) -> dict:
    """Detect concrete scope, budget, deadline, vagueness, and scam red flags."""
    norm = normalize_text(project_text)
    risks: list[str] = []
    severity_points = 0

    # 1. Explicit red flags / scams / off-platform / unpaid samples
    for cue, desc in _SCAM_OR_RED_FLAG_CUES:
        if normalize_text(cue) in norm:
            if desc not in risks:
                risks.append(desc)
                severity_points += 3

    # 2. Unrealistic budget vs scope
    if estimate.get("budget_note"):
        risks.append(estimate["budget_note"])
        severity_points += 3

    # 3. Tight / unrealistic deadline
    if estimate.get("days_note"):
        risks.append(estimate["days_note"])
        severity_points += 2
    elif scope_size in ("medium", "large", "enterprise") and any(
        normalize_text(c) in norm for c in _TIGHT_DEADLINE_CUES
    ):
        risks.append("العميل يطلب تسليماً عاجلاً جداً قد يسبب ضغطاً عالياً على الجودة")
        severity_points += 2

    # 4. Vague / under-specified requirements
    clean_body = re.sub(r"\s+", " ", project_text or "").strip()
    if len(clean_body) < 110:
        risks.append("وصف المشروع قصير أو غامض — يُفضّل تثبيت المتطلبات والمخرجات كتابياً قبل البدء")
        severity_points += 1
    elif any(k in norm for k in ("تفاصيل علي الخاص", "التفاصيل علي الخاص", "اشرحلك علي الخاص", "details in dm")):
        risks.append("تفاصيل المشروع غير مذكورة بالكامل ومؤجلة للمراسلة الخاصة")
        severity_points += 1

    # 5. Enterprise/large scope warning
    if scope_size == "enterprise":
        risks.append("حجم المشروع ضخم جداً — يُنصح بتقسيمه إلى مراحل (Milestones) واضحة")
        severity_points += 2
    elif scope_size == "large":
        risks.append("المشروع كبير نسبياً — تأكد من تحديد نطاق التسليم وحدود التعديلات")
        severity_points += 1

    # 6. High competition cue
    m_bids = re.search(r"(\d{2,3})\s*(?:عرض|عروض|proposals?|bids?)", project_text or "", re.IGNORECASE)
    if m_bids and int(m_bids.group(1)) >= 25:
        risks.append(f"منافسة مرتفعة ({m_bids.group(1)} عرض حتى الآن)")
        severity_points += 1

    if severity_points >= 4:
        level, label_ar = "high", "🔴 عالية"
    elif severity_points >= 2:
        level, label_ar = "medium", "🟡 متوسطة"
    else:
        level, label_ar = "low", "🟢 منخفضة"

    return {
        "level": level,
        "label_ar": label_ar,
        "risks": risks[:4],
    }


# ---------------------------------------------------------------------------
# 6. Skills Profile + Anti-Fabrication Validator
# ---------------------------------------------------------------------------

__all__ = ['_alias_in_text', 'extract_skills_from_text', '_extract_max_years', 'load_user_skills_profile', 'match_project_to_skills', 'parse_stated_budget_and_duration', 'classify_project_scope', 'estimate_project_price_and_duration', 'analyze_project_risks']
