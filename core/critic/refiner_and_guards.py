from core.critic.checks import *  # noqa: F401,F403
from core.critic.llm_eval import *  # noqa: F401,F403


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

__all__ = ['critique_and_refine_output', 'critique_and_refine_confirmation_payload', 'get_critic_stats', '_GOALS_STATUS_QUERY_CUES', '_WEB_SITE_DUMP_LEAK_CUES', '_GOAL_ANSWER_EVIDENCE_CUES', '_CONDITIONAL_GOAL_INTENT_CUES', 'detect_reply_intent_mismatch']
