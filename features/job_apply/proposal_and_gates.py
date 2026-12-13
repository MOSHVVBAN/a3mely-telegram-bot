from features.job_apply.constants import *  # noqa: F401,F403
from features.job_apply.storage import *  # noqa: F401,F403
from features.job_apply.skills_and_pricing import *  # noqa: F401,F403


def extract_proposal_fields(fields_json: str) -> dict:
    """Extract proposal text, proposed cost, and proposed days from `fields_json`."""
    proposal_text = ""
    proposed_cost = ""
    proposed_days = ""
    try:
        parsed = json.loads(fields_json or "[]")
        if isinstance(parsed, list):
            for item in parsed:
                if not isinstance(item, dict):
                    continue
                target = str(item.get("label") or item.get("target") or item.get("name") or "").lower()
                val = str(item.get("value") or "").strip()
                if not val:
                    continue
                if any(k in target for k in ("cost", "price", "budget", "amount", "salary")):
                    proposed_cost = val
                elif any(k in target for k in ("period", "duration", "days", "deadline")):
                    proposed_days = val
                elif any(k in target for k in ("detail", "desc", "proposal", "cover", "message", "body", "content", "textarea", "contenteditable")) or len(val) > len(proposal_text):
                    if len(val) > len(proposal_text):
                        proposal_text = val
    except Exception:
        pass
    return {
        "proposal_text": proposal_text,
        "proposed_cost": proposed_cost,
        "proposed_days": proposed_days,
    }


def validate_proposal_against_profile(
    proposal_text: str,
    profile: dict,
    project_text: str = "",
    proposed_cost: str = "",
    proposed_days: str = "",
    estimate: dict | None = None,
) -> dict:
    """Strict anti-fabrication & quality validator for drafted job proposals.

    Blocks:
    - Unreplaced placeholders (`[رابط معرض أعمالك]`, `[Your Name]`, `example.com`)
    - Fabricated portfolio/external URLs not present in the user's real profile
    - Fabricated skills claimed as personal expertise when missing from the user's verified profile
    - Exaggerated/unverified years of experience or fake massive project counts
    - Empty/spammy proposals (< 45 chars)
    """
    blocking: list[str] = []
    warnings: list[str] = []
    prop = (proposal_text or "").strip()

    if prop and len(prop) < 45:
        blocking.append("نص العرض قصير جداً وعام — يجب كتابة عرض مخصص يوضح فهمك لتفاصيل المشروع وخطة التنفيذ.")

    # 1. Unreplaced placeholders
    for pat in _PLACEHOLDER_PATTERNS:
        m = pat.search(prop)
        if m:
            blocking.append(f"العرض يحتوي على نص تجريبي غير مستبدل ({m.group(0)}) — احذفه أو استبدله ببيانات المستخدم الحقيقية.")
            break

    # 2. Fabricated external URLs not in user's profile or project page
    profile_urls = set(profile.get("portfolio_urls") or [])
    project_urls = {u.rstrip(".,;:!)").lower() for u in _URL_RE.findall(project_text or "")}
    allowed_hosts = {
        (urlparse(u).netloc or "").lower().removeprefix("www.")
        for u in (profile_urls | project_urls)
        if urlparse(u).netloc
    }
    for found_u in _URL_RE.findall(prop):
        clean_u = found_u.rstrip(".,;:!)").lower()
        found_host = (urlparse(clean_u).netloc or "").lower().removeprefix("www.")
        if clean_u not in profile_urls and clean_u not in project_urls and found_host not in allowed_hosts:
            blocking.append(f"رابط خارجي غير موثّق في ملف المستخدم ({found_u}) — ممنوع اختلاق روابط بورتفوليو أو أعمال غير حقيقية.")
            break

    if profile.get("has_profile"):
        known_skills: set[str] = set(profile.get("known_skills") or set())
        # 3. Check for fabricated skills claimed in first-person sentences
        fabricated_skills: list[str] = []
        sentences = re.split(r"[\n.!؟?،,]+", prop)
        for sent in sentences:
            s_norm = normalize_text(sent)
            if not s_norm:
                continue
            has_claim_verb = any(normalize_text(c) in s_norm for c in _EXPERIENCE_CLAIM_CUES)
            if not has_claim_verb:
                continue
            sent_skills = extract_skills_from_text(sent)
            for sk in sorted(sent_skills):
                if sk not in known_skills and sk not in fabricated_skills:
                    fabricated_skills.append(sk)
        if fabricated_skills:
            blocking.append(
                f"ادّعاء مهارات غير موجودة في ملفك الحقيقي ({', '.join(fabricated_skills[:4])}) — ممنوع اختلاق خبرات غير حقيقية."
            )

        # 4. Exaggerated years of experience
        claimed_years = _extract_max_years(prop)
        prof_years = profile.get("max_years")
        if claimed_years is not None:
            if prof_years is not None and claimed_years > prof_years + 1:
                blocking.append(
                    f"العرض يدّعي {claimed_years} سنوات خبرة بينما المسجل في ملفك {prof_years} سنوات فقط."
                )
            elif prof_years is None and (claimed_years >= 3 or profile.get("is_student")):
                blocking.append(
                    f"العرض يدّعي {claimed_years} سنوات خبرة غير موثّقة في ملفك — احذف هذا الادّعاء واذكر مهاراتك الفعلية فقط."
                )

        # 5. Fabricated massive past-project counts (e.g. "نفذت أكثر من 50 مشروع")
        m_cnt = _HUGE_COUNT_CLAIM_RE.search(prop)
        if m_cnt:
            cnt_val = int(m_cnt.group(1))
            if cnt_val >= 10 and str(cnt_val) not in (profile.get("raw_text") or ""):
                blocking.append(
                    f"العرض يدّعي تنفيذ {cnt_val}+ مشروع/عميل غير موثّق في ملفك — ممنوع اختلاق أرقام أو خبرات سابقة."
                )
    else:
        warnings.append("ملفك الذكي (/profile) غير مكتمل بعد — يُنصح بإضافة مهاراتك الحقيقية لتفعيل المطابقة الدقيقة.")

    # 6. Validate proposed cost & days against stated budget / sanity bounds
    if proposed_cost:
        num_c = re.search(r"\d+(?:\.\d+)?", proposed_cost)
        if num_c:
            c_val = float(num_c.group(0))
            if c_val <= 0:
                blocking.append("قيمة العرض غير صالحة (يجب أن تكون أكبر من صفر).")
            elif estimate and estimate.get("stated_budget"):
                sb = estimate["stated_budget"]
                if c_val < float(sb["min"]) * 0.8:
                    warnings.append(f"السعر المقترح ({proposed_cost}) أقل من الحد الأدنى المعلن ({sb['min']}) وقد يرفضه الموقع.")
                elif c_val > float(sb["max"]) * 1.5:
                    warnings.append(f"السعر المقترح ({proposed_cost}) أعلى بكثير من ميزانية العميل المعلنة ({sb['max']}).")

    if proposed_days:
        num_d = re.search(r"\d+", proposed_days)
        if num_d:
            d_val = int(num_d.group(0))
            if d_val <= 0:
                blocking.append("مدة التنفيذ غير صالحة (يجب أن تكون يوماً واحداً على الأقل).")
            elif estimate and estimate.get("scope_size") in ("large", "enterprise") and d_val <= 2:
                warnings.append(f"مدة التنفيذ المقترحة ({d_val} يوم) قصيرة جداً لحجم المشروع ({estimate['scope_ar']}).")

    return {
        "ok": len(blocking) == 0,
        "blocking_issues": blocking,
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# 7. Unified Evaluation Pipeline (Read-Time + Pre-Confirm Gate)
# ---------------------------------------------------------------------------

async def evaluate_project_for_user(
    user_id: int,
    url: str,
    project_text: str,
    project_title: str = "",
) -> dict:
    """Run Matcher + Risk Analyzer + Estimator + Duplicate Check for a job/project."""
    profile = await load_user_skills_profile(user_id)
    dup = await check_duplicate_application(user_id, url) if url else None
    full_text = f"{project_title}\n{project_text}".strip()
    scope_size = classify_project_scope(full_text)
    stated_budget, stated_duration = parse_stated_budget_and_duration(full_text)
    estimate = estimate_project_price_and_duration(full_text, scope_size, stated_budget, stated_duration)
    match = match_project_to_skills(full_text, profile)
    risk = analyze_project_risks(full_text, scope_size, stated_budget, stated_duration, estimate)

    return {
        "url": url,
        "canonical_key": canonicalize_project_key(url, user_id=user_id) if url else "",
        "project_title": project_title,
        "duplicate": dup,
        "profile": profile,
        "match": match,
        "risk": risk,
        "estimate": estimate,
    }


def format_evaluation_for_agent(ev: dict) -> str:
    """Compact deterministic assessment injected into tool output when reading a job page."""
    lines = ["--- JOB_APPLICATION_ANALYSIS (MANDATORY RULES) ---"]
    dup = ev.get("duplicate")
    if dup:
        lines.append(
            f"DUPLICATE_WARNING: ALREADY APPLIED to this project on {dup.get('applied_at', '')} "
            f"(cost={dup.get('proposed_cost', '-')}, days={dup.get('proposed_days', '-')}). "
            "DO NOT apply again — tell the user they already applied!"
        )
    m = ev["match"]
    r = ev["risk"]
    est = ev["estimate"]
    prof = ev["profile"]

    lines.append(f"PROJECT_MATCH: {m['label_ar']}")
    if m["matched_skills"]:
        lines.append(f"- Matched real skills: {', '.join(m['matched_skills'])}")
    if m["missing_skills"]:
        lines.append(f"- Missing skills (NEVER claim these!): {', '.join(m['missing_skills'])}")
    lines.append(f"SCOPE_AND_RISK: Size={est['scope_ar']} | Risk={r['label_ar']}")
    if r["risks"]:
        for rk in r["risks"]:
            lines.append(f"- Risk flag: {rk}")
    lines.append(
        f"PRICE_AND_TIME_ESTIMATE: {est['summary_ar']} "
        f"(Recommended: {est['recommended_cost']} {est['currency']}, {est['recommended_days']} days)"
    )
    if prof.get("has_profile"):
        known = ", ".join(sorted(prof["known_skills"])) or prof.get("smart_profile", {}).get("skills", "")
        lines.append(f"VERIFIED_USER_SKILLS_ONLY: {known}")
        if prof.get("portfolio_urls"):
            lines.append(f"VERIFIED_PORTFOLIO_URLS: {', '.join(prof['portfolio_urls'][:3])}")
    else:
        lines.append("VERIFIED_USER_SKILLS_ONLY: (Profile empty — do NOT invent years of experience, fake clients, or fake portfolio links!)")
    lines.append(
        "STRICT RULE: Only apply if suitable (or warn the user clearly if match is weak / risk is high). "
        "NEVER fabricate skills, years of experience, or portfolio links not in VERIFIED_USER_SKILLS_ONLY. "
        "Present your evaluation to the user in ARABIC whenever the user wrote in Arabic (never switch to English just because tool metadata is in English)."
    )
    return "\n".join(lines)


def render_job_assessment_html(assessment: dict) -> str:
    """Render a clean, scannable HTML summary block inside the Telegram Confirmation Card."""
    if not assessment:
        return ""
    lines = ["📊 <b>تقييم المشروع قبل التقديم:</b>"]
    match_lbl = str(assessment.get("match_label") or "").strip()
    if match_lbl:
        matched = assessment.get("matched_skills") or []
        missing = assessment.get("missing_skills") or []
        m_extra = f" ({', '.join(matched[:4])})" if matched else ""
        lines.append(f"• التوافق مع مهاراتك: <b>{_html.escape(match_lbl)}</b>{_html.escape(m_extra)}")
        if missing:
            lines.append(f"• مهارات غير مسجلة بملفك: {_html.escape(', '.join(missing[:4]))}")
    scope_ar = str(assessment.get("scope_ar") or "").strip()
    risk_lbl = str(assessment.get("risk_label") or "").strip()
    if scope_ar or risk_lbl:
        lines.append(f"• الحجم والمخاطر: <b>{_html.escape(scope_ar)}</b> • مخاطرة <b>{_html.escape(risk_lbl)}</b>")
    for rk in (assessment.get("risks") or [])[:2]:
        lines.append(f"  ⚠️ {_html.escape(str(rk))}")
    est_sum = str(assessment.get("estimate_summary") or "").strip()
    if est_sum:
        lines.append(f"• التقدير العادل: {_html.escape(est_sum)}")
    for w in (assessment.get("warnings") or [])[:2]:
        lines.append(f"  ℹ️ {_html.escape(str(w))}")
    if assessment.get("honesty_verified"):
        lines.append("• التحقق من الصدق: ✅ متوافق مع مهاراتك الحقيقية بدون خبرات مختلقة")
    return "\n".join(lines)


async def run_pre_apply_gates(
    user_id: int,
    url: str,
    fields_json: str,
    click_text: str,
) -> tuple[bool, str, dict]:
    """Enforce ALL pre-submission gates for freelance/job applications.

    Returns `(allowed, block_message_if_blocked, job_metadata_for_payload)`.
    Gates enforced in strict order:
    1. Duplicate Prevention Gate (SQLite `job_applications`)
    2. Workflow Gate (must have read the project page first!)
    3. Project Matcher + Risk Analyzer + Estimator (on the real read project content)
    4. Skills Profile + Anti-Fabrication Validation (blocks invented skills/years/links/placeholders)
    """
    if not is_job_listing_url(url, fields_json=fields_json, click_text=click_text):
        return True, "", {}

    clean_url = sanitize_and_repair_url(url, user_id=user_id)
    short_u = format_short_display_url(clean_url)

    # Gate 1: Duplicate Prevention (persistent across ALL chats & restarts!)
    dup = await check_duplicate_application(user_id, clean_url)
    if dup:
        applied_at = str(dup.get("applied_at") or "")[:16]
        prev_cost = str(dup.get("proposed_cost") or "").strip()
        cost_part = f" بقيمة {prev_cost}" if prev_cost else ""
        return (
            False,
            f"DUPLICATE_APPLICATION_BLOCKED: You ALREADY submitted an application to this exact project "
            f"({short_u}) on {applied_at}{cost_part}. Duplicate applications are permanently blocked. "
            "Inform the user clearly in Arabic that they already applied to this project and offer to find another suitable project.",
            {},
        )

    # Gate 2: Workflow Gate — MUST read full project details BEFORE applying!
    snapshot = get_read_page_snapshot(user_id, clean_url)
    if not snapshot or len((snapshot.get("text") or "").strip()) < 25:
        return (
            False,
            f"WORKFLOW_GATE_BLOCKED: You MUST read the full project/job page details FIRST via "
            f"`browse_website_via_phone(url='{clean_url}', mode='read')` BEFORE drafting or submitting an application! "
            "Read the full description, budget, duration, and requirements now so Project Matcher, Risk Analyzer, "
            "and Estimator can verify fit, then call `mode='edit'`.",
            {},
        )

    project_text = str(snapshot.get("text") or "")
    project_title = str(snapshot.get("title") or "")

    # Gate 3: Evaluate Project (Matcher + Risk Analyzer + Estimator)
    ev = await evaluate_project_for_user(user_id, clean_url, project_text, project_title=project_title)

    # Gate 4: Validate Proposal against Real Skills Profile (Anti-Fabrication!)
    extracted = extract_proposal_fields(fields_json)
    val = validate_proposal_against_profile(
        proposal_text=extracted["proposal_text"],
        profile=ev["profile"],
        project_text=project_text,
        proposed_cost=extracted["proposed_cost"],
        proposed_days=extracted["proposed_days"],
        estimate=ev["estimate"],
    )
    if not val["ok"]:
        issues_str = "\n".join(f"- {iss}" for iss in val["blocking_issues"])
        known = ", ".join(sorted(ev["profile"].get("known_skills") or set())) or "none listed yet"
        return (
            False,
            "PROPOSAL_VALIDATION_FAILED: The drafted proposal violated the Anti-Fabrication / Quality Guard:\n"
            f"{issues_str}\n"
            f"User's ONLY verified skills: {known}.\n"
            "Rewrite the proposal honestly using ONLY the user's real skills/profile (no fabricated years, skills, links, or placeholders), "
            "and call `browse_website_via_phone(mode='edit', ...)` again.",
            {},
        )

    assessment = {
        "project_title": project_title,
        "canonical_key": ev["canonical_key"],
        "match_score": ev["match"]["score"] if ev["match"]["score"] is not None else 0,
        "match_label": ev["match"]["label_ar"],
        "matched_skills": ev["match"]["matched_skills"],
        "missing_skills": ev["match"]["missing_skills"],
        "scope_ar": ev["estimate"]["scope_ar"],
        "risk_level": ev["risk"]["level"],
        "risk_label": ev["risk"]["label_ar"],
        "risks": ev["risk"]["risks"],
        "estimate_summary": ev["estimate"]["summary_ar"],
        "proposed_cost": extracted["proposed_cost"],
        "proposed_days": extracted["proposed_days"],
        "warnings": val["warnings"],
        "honesty_verified": bool(ev["profile"].get("has_profile")),
    }
    return True, "", {"job_apply": True, "job_assessment": assessment}


# ---------------------------------------------------------------------------
# 8. Agent Tools (`evaluate_job_opportunity` + `list_applied_jobs`)
# ---------------------------------------------------------------------------

def build_job_apply_agent_tools(user_id: int, _mark) -> list:
    async def evaluate_job_opportunity(url: str = "", project_description: str = "") -> str:
        """Analyze any freelance project or job opportunity BEFORE applying:
        checks Duplicate Prevention history, Project Matcher score against the user's real skills profile,
        Risk Analyzer (scope size + red flags), and Fair Price & Duration Estimator."""
        _mark("evaluate_job_opportunity", url=url[:100])
        clean_url = sanitize_and_repair_url(url, user_id=user_id) if url.strip() else ""
        text_to_eval = (project_description or "").strip()
        title = ""
        if clean_url:
            snap = get_read_page_snapshot(user_id, clean_url)
            if snap:
                title = str(snap.get("title") or "")
                if not text_to_eval:
                    text_to_eval = str(snap.get("text") or "")
        if not text_to_eval and clean_url:
            return (
                f"WORKFLOW_GATE_BLOCKED: Read the full job page first via "
                f"`browse_website_via_phone(url='{clean_url}', mode='read')` or `read_webpage(url='{clean_url}')` "
                "so I can analyze its exact requirements, risks, and budget."
            )
        ev = await evaluate_project_for_user(user_id, clean_url, text_to_eval, project_title=title)
        return format_evaluation_for_agent(ev)

    async def list_applied_jobs(limit: int = 15) -> str:
        """Show the user's persistent history of jobs/projects they already applied to (across all chats)."""
        _mark("list_applied_jobs", limit=limit)
        apps = await get_user_applied_jobs(user_id, limit=limit)
        if not apps:
            return "لا توجد تقديمات مسجلة في سجل التقديمات حتى الآن."
        lines = [f"📋 سجل تقديماتك المسجلة ({len(apps)}):"]
        for idx, a in enumerate(apps, 1):
            short_u = format_short_display_url(a.get("url") or "")
            title = a.get("project_title") or short_u
            cost = f" • {a['proposed_cost']}" if a.get("proposed_cost") else ""
            days = f" • {a['proposed_days']} يوم" if a.get("proposed_days") else ""
            dt = str(a.get("applied_at") or "")[:10]
            ref_part = f" ({short_u})" if short_u and short_u != title else ""
            lines.append(f"{idx}. {title}{ref_part}{cost}{days} — {dt}")
        return "\n".join(lines)

    return [evaluate_job_opportunity, list_applied_jobs]

__all__ = ['extract_proposal_fields', 'validate_proposal_against_profile', 'evaluate_project_for_user', 'format_evaluation_for_agent', 'render_job_assessment_html', 'run_pre_apply_gates', 'build_job_apply_agent_tools']
