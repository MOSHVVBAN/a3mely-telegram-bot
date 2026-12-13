from core.critic.checks import *  # noqa: F401,F403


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

__all__ = ['_call_groq_critic_sync', '_call_groq_tot_rewrite_sync', 'evaluate_output_with_critic', '_log_critic_eval']
