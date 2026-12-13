from core.student.inference import ask_student_model_structured, ask_student_model, _has_ml_packages
from core.student.config_and_store import *  # noqa: F401,F403
from core.student.inference import *  # noqa: F401,F403
from core.student.confidence_and_tools import *  # noqa: F401,F403


async def execute_student_agent_turn(
    user_prompt: str,
    system_prompt: str,
    tools: list,
    history_messages: list[dict[str, str]] | None = None,
    max_steps: int = 3,
    min_confidence: float = DEFAULT_CONFIDENCE_THRESHOLD,
    require_confidence: bool = True,
    persona_rules: str = "",
) -> dict[str, Any]:
    """Run Student Model multi-step tool loop with pre-execution Confidence & `<tool_call>` gating."""
    if not should_run_student_runtime():
        return {
            "ok": False,
            "reply": "",
            "tool_calls": [],
            "raw": "",
            "confidence": 0.0,
            "escalated": False,
            "reason": "runtime_unavailable",
        }

    tool_map = {getattr(fn, "__name__", ""): fn for fn in tools if getattr(fn, "__name__", "")}
    manifest = format_tools_manifest_for_student(tools)
    persona_sec = (persona_rules or "").strip() or _extract_persona_block(system_prompt)
    sys_parts = [SYSTEM_PROMPT]
    if persona_sec:
        sys_parts.append(persona_sec)
    if system_prompt:
        sys_parts.append(system_prompt[:4000])
    if manifest:
        sys_parts.append(manifest)
    compact_sys = "\n\n".join(p for p in sys_parts if p).strip()

    conv_messages: list[dict[str, str]] = []
    for hm in (history_messages or [])[-6:]:
        role = "assistant" if hm.get("role") in ("assistant", "model") else "user"
        content = str(hm.get("content") or "").strip()[:500]
        if content:
            conv_messages.append({"role": role, "content": content})
    conv_messages.append({"role": "user", "content": user_prompt.strip()})

    executed_calls: list[dict[str, Any]] = []
    final_reply = ""
    last_raw = ""
    last_non_empty_step_reply = ""
    min_step_confidence = 1.0

    try:
        for step in range(max_steps):
            res = await ask_student_model_structured(
                user_prompt="",
                system_prompt=compact_sys,
                max_new_tokens=650,
                messages=conv_messages,
            )
            calls = res.get("tool_calls") or []
            reply = (res.get("reply") or "").strip()
            last_raw = (res.get("raw") or "").strip()
            tok_conf = res.get("token_confidence")
            if tok_conf is None and "confidence" in res:
                tok_conf = res.get("confidence")

            conf = compute_student_turn_confidence(
                user_prompt=user_prompt,
                raw_text=last_raw,
                parsed_calls=calls,
                reply=reply,
                tool_map=tool_map,
                token_confidence=tok_conf,
                threshold=min_confidence,
            )
            min_step_confidence = min(min_step_confidence, conf["score"])

            if require_confidence and not conf["passed"] and step == 0 and not executed_calls:
                return {
                    "ok": False,
                    "reply": "",
                    "tool_calls": [],
                    "raw": last_raw,
                    "confidence": conf["score"],
                    "escalated": True,
                    "reason": f"low_confidence:{conf['score']:.2f}:{'|'.join(conf['reasons'][:3])}",
                }

            if reply:
                last_non_empty_step_reply = reply

            if not calls:
                final_reply = reply
                break

            tool_outputs: list[str] = []
            for call in calls:
                cname = str(call.get("name") or "").strip()
                cargs = call.get("arguments") or {}
                fn = tool_map.get(cname)
                if fn is None:
                    if step == 0 and not executed_calls:
                        return {
                            "ok": False,
                            "reply": "",
                            "tool_calls": [],
                            "raw": last_raw,
                            "confidence": min(min_step_confidence, 0.35),
                            "escalated": True,
                            "reason": f"unknown_tool:{cname}",
                        }
                    tool_outputs.append(f"{cname} -> Error: tool not available")
                    continue

                kwargs = _coerce_tool_args(fn, cargs)
                try:
                    if inspect.iscoroutinefunction(fn):
                        out = await fn(**kwargs)
                    else:
                        out = fn(**kwargs)
                except Exception as tool_exc:
                    if step == 0 and not executed_calls:
                        return {
                            "ok": False,
                            "reply": "",
                            "tool_calls": [],
                            "raw": last_raw,
                            "confidence": min(min_step_confidence, 0.4),
                            "escalated": True,
                            "reason": f"tool_exec_error:{type(tool_exc).__name__}",
                        }
                    out = f"Error: {tool_exc}"
                executed_calls.append({"name": cname, "arguments": kwargs, "args": kwargs})
                tool_outputs.append(f"{cname} -> {str(out)[:900]}")

            conv_messages.append({"role": "assistant", "content": last_raw or json.dumps(calls, ensure_ascii=False)})
            conv_messages.append(
                {
                    "role": "user",
                    "content": (
                        "[Tool Results]:\n"
                        + "\n".join(tool_outputs)
                        + "\n\nRespond to the user concisely in their language using ONLY these verified tool results."
                    ),
                }
            )
        else:
            final_reply = last_non_empty_step_reply

    except Exception as exc:
        logging.warning("Student agent turn failed safely (%s): %s", type(exc).__name__, str(exc)[:180])
        if not executed_calls:
            return {
                "ok": False,
                "reply": "",
                "tool_calls": [],
                "raw": last_raw,
                "confidence": 0.0,
                "escalated": True,
                "reason": f"exception:{type(exc).__name__}",
            }
        final_reply = last_non_empty_step_reply

    if not final_reply and executed_calls:
        called_names = {c["name"] for c in executed_calls}
        if "generate_ats_cv_pdf" in called_names:
            final_reply = "__SILENT__"
        else:
            final_reply = "✅ نفّذتلك المطلوب بنجاح — قولي لو تحب نكمّل أو نعدّل أي تفصيلة!"

    if not final_reply:
        return {
            "ok": False,
            "reply": "",
            "tool_calls": executed_calls,
            "raw": last_raw,
            "confidence": min(min_step_confidence, 0.3),
            "escalated": True,
            "reason": "empty_reply",
        }

    if final_reply != "__SILENT__":
        clean_ok, reason = is_clean_training_example(user_prompt, final_reply, executed_calls)
        if not clean_ok and not executed_calls:
            return {
                "ok": False,
                "reply": "",
                "tool_calls": [],
                "raw": last_raw,
                "confidence": min(min_step_confidence, 0.45),
                "escalated": True,
                "reason": f"quality_gate:{reason}",
            }

    return {
        "ok": True,
        "reply": final_reply,
        "tool_calls": executed_calls,
        "raw": last_raw,
        "confidence": round(min_step_confidence, 4),
        "escalated": False,
        "reason": "ok",
    }


def score_shadow_comparison(
    user_prompt: str,
    teacher_tools: list[dict[str, Any]],
    student_calls: list[dict[str, Any]],
    student_reply: str,
    target_lang: str = "ar",
) -> dict[str, Any]:
    """Compare Student prediction against Teacher execution on tool choice, language policy, & cleanliness."""
    t_names = [str(c.get("name") or c.get("tool") or "").strip() for c in (teacher_tools or []) if c.get("name") or c.get("tool")]
    s_names = [str(c.get("name") or c.get("tool") or "").strip() for c in (student_calls or []) if c.get("name") or c.get("tool")]

    if not t_names and not s_names:
        tool_match = 1
    elif bool(t_names) and bool(s_names) and (set(t_names) == set(s_names) or t_names[0] == s_names[0]):
        tool_match = 1
    else:
        tool_match = 0

    lang_decision = resolve_target_language(user_prompt, has_image=False)
    if target_lang in ("ar", "en", "en_deliverable", "context_auto"):
        lang_decision["target"] = target_lang
    lang_match = 0 if (student_reply and is_unexpected_english_drift(student_reply, lang_decision)) else 1

    clean_probe_reply = student_reply or ("تم التنفيذ المطلوب" if s_names else "")
    is_clean, reason = is_clean_training_example(user_prompt, clean_probe_reply, student_calls)
    clean_ok = 1 if (is_clean and not clean_probe_reply.startswith("⚠️")) else 0

    score = round(0.5 * tool_match + 0.25 * lang_match + 0.25 * clean_ok, 4)
    return {
        "score": score,
        "tool_match": tool_match,
        "lang_match": lang_match,
        "clean_ok": clean_ok,
        "reason": reason,
        "teacher_tools": t_names,
        "student_tools": s_names,
    }


async def log_student_eval(
    mode: str,
    user_prompt: str,
    teacher_model: str,
    teacher_tools: list[dict[str, Any]],
    student_tools: list[dict[str, Any]],
    student_reply: str,
    score_dict: dict[str, Any],
    latency_ms: int,
    confidence: float = 1.0,
    escalated: bool = False,
) -> None:
    """Persist student shadow, cascade, or live rollout metrics into `student_eval_logs`."""
    try:
        await init_student_model_tables()
        db = await get_db()
        await db.execute(
            """
            INSERT INTO student_eval_logs (
                mode, user_prompt, teacher_model, teacher_tools, student_tools,
                student_reply, score, tool_match, lang_match, clean_ok, confidence, escalated, latency_ms, reason
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                mode,
                user_prompt[:500],
                teacher_model[:80],
                json.dumps([c.get("name") for c in teacher_tools], ensure_ascii=False),
                json.dumps([c.get("name") for c in student_tools], ensure_ascii=False),
                (student_reply or "")[:500],
                float(score_dict.get("score", 0.0)),
                int(score_dict.get("tool_match", 0)),
                int(score_dict.get("lang_match", 1)),
                int(score_dict.get("clean_ok", 0)),
                round(max(0.0, min(1.0, float(confidence))), 4),
                1 if escalated else 0,
                int(max(0, latency_ms)),
                str(score_dict.get("reason") or "")[:120],
            ),
        )
        await db.commit()
    except Exception:
        logging.debug("Failed to log student eval telemetry", exc_info=True)


async def evaluate_student_shadow_turn(
    user_prompt: str,
    system_prompt: str,
    tools: list,
    teacher_model: str,
    teacher_tools: list[dict[str, Any]],
    history_messages: list[dict[str, str]] | None = None,
    target_lang: str = "ar",
    persona_rules: str = "",
    teacher_reply: str = "",
    user_id: int = 0,
) -> dict[str, Any] | None:
    """Non-blocking Shadow Mode benchmark + Active-Learning Hard-Negative Harvester.
    Never mutates real DB/phone tools or reaches the user; automatically records any shadow
    disagreement against Gemini as a q=4 Hard-Negative trace + dynamic eval case for daily Kaggle training."""
    if not should_run_student_runtime():
        return None
    t0 = time.perf_counter()
    manifest = format_tools_manifest_for_student(tools)
    persona_sec = (persona_rules or "").strip() or _extract_persona_block(system_prompt)
    sys_parts = [SYSTEM_PROMPT]
    if persona_sec:
        sys_parts.append(persona_sec)
    if system_prompt:
        sys_parts.append(system_prompt[:3200])
    if manifest:
        sys_parts.append(manifest)
    compact_sys = "\n\n".join(p for p in sys_parts if p).strip()
    conv: list[dict[str, str]] = []
    for hm in (history_messages or [])[-4:]:
        role = "assistant" if hm.get("role") in ("assistant", "model") else "user"
        c = str(hm.get("content") or "").strip()[:400]
        if c:
            conv.append({"role": role, "content": c})
    conv.append({"role": "user", "content": user_prompt.strip()})

    try:
        res = await ask_student_model_structured(
            user_prompt="",
            system_prompt=compact_sys,
            max_new_tokens=500,
            messages=conv,
        )
    except Exception as exc:
        logging.debug("Shadow student turn skipped (%s)", type(exc).__name__)
        return None

    latency_ms = int((time.perf_counter() - t0) * 1000)
    calls = res.get("tool_calls") or []
    reply = (res.get("reply") or "").strip()
    score_dict = score_shadow_comparison(
        user_prompt=user_prompt,
        teacher_tools=teacher_tools,
        student_calls=calls,
        student_reply=reply,
        target_lang=target_lang,
    )
    await log_student_eval(
        mode="shadow",
        user_prompt=user_prompt,
        teacher_model=teacher_model,
        teacher_tools=teacher_tools,
        student_tools=calls,
        student_reply=reply,
        score_dict=score_dict,
        latency_ms=latency_ms,
    )

    # Auto-harvest shadow mistakes into Hard-Negative (q=4) training traces + dynamic evals
    # so the daily Kaggle LoRA run actively fixes real weaknesses without affecting live users!
    is_shadow_mismatch = (
        float(score_dict.get("score", 1.0)) < 0.85
        or int(score_dict.get("tool_match", 1)) == 0
        or int(score_dict.get("lang_match", 1)) == 0
        or int(score_dict.get("clean_ok", 1)) == 0
    )
    if is_shadow_mismatch and teacher_reply and not teacher_reply.startswith("⚠️"):
        try:
            from knowledge.distillation import capture_cascade_escalation

            await capture_cascade_escalation(
                user_id=int(user_id or 0),
                user_prompt=user_prompt,
                cloud_reply=teacher_reply,
                cloud_tool_calls=teacher_tools,
                student_confidence=float(score_dict.get("score", 0.0)),
                escalation_reason=f"shadow_mismatch:{score_dict.get('reason', 'low_score')}",
                student_raw_output=reply[:400],
                system_hint=persona_sec[:240],
                model_name=teacher_model,
            )
        except Exception:
            logging.debug("Shadow mismatch hard-negative capture skipped", exc_info=True)
    return score_dict


async def get_student_eval_summary(limit: int = 100) -> dict[str, Any]:
    """Return aggregate rollout telemetry, cascade autonomy rate, and promotion readiness flags."""
    mode = await get_effective_student_routing_mode()
    try:
        await init_student_model_tables()
        db = await get_db()
        rows = await (
            await db.execute(
                """
                SELECT mode, score, tool_match, lang_match, clean_ok, confidence, escalated, latency_ms
                FROM student_eval_logs
                ORDER BY id DESC LIMIT ?
                """,
                (max(1, limit),),
            )
        ).fetchall()
    except Exception:
        rows = []

    total = len(rows)
    if total == 0:
        return {
            "mode": mode,
            "total": 0,
            "shadow_count": 0,
            "cascade_handled": 0,
            "cascade_escalated": 0,
            "local_autonomy_rate": 0.0,
            "avg_confidence": 0.0,
            "avg_score": 0.0,
            "pass_rate": 0.0,
            "tool_match_rate": 0.0,
            "lang_match_rate": 0.0,
            "clean_rate": 0.0,
            "avg_latency_ms": 0,
            "ready_for_hybrid": False,
            "ready_for_primary": False,
        }

    shadow_count = sum(1 for r in rows if r["mode"] == "shadow")
    cascade_escalated = sum(1 for r in rows if int(r["escalated"] or 0) == 1 or r["mode"] == "cascade_escalated")
    cascade_handled = sum(
        1 for r in rows if r["mode"] in ("cascade", "hybrid", "primary") and int(r["escalated"] or 0) == 0
    )
    live_total = cascade_handled + cascade_escalated
    local_autonomy_rate = round(cascade_handled / live_total, 4) if live_total > 0 else 0.0
    avg_confidence = round(sum(float(r["confidence"] if r["confidence"] is not None else 1.0) for r in rows) / total, 4)

    passed = sum(1 for r in rows if float(r["score"]) >= 0.75)
    avg_score = round(sum(float(r["score"]) for r in rows) / total, 4)
    pass_rate = round(passed / total, 4)
    tool_rate = round(sum(int(r["tool_match"]) for r in rows) / total, 4)
    lang_rate = round(sum(int(r["lang_match"]) for r in rows) / total, 4)
    clean_rate = round(sum(int(r["clean_ok"]) for r in rows) / total, 4)
    avg_lat = int(sum(int(r["latency_ms"]) for r in rows) / total)

    return {
        "mode": mode,
        "total": total,
        "shadow_count": shadow_count,
        "cascade_handled": cascade_handled,
        "cascade_escalated": cascade_escalated,
        "local_autonomy_rate": local_autonomy_rate,
        "avg_confidence": avg_confidence,
        "avg_score": avg_score,
        "pass_rate": pass_rate,
        "tool_match_rate": tool_rate,
        "lang_match_rate": lang_rate,
        "clean_rate": clean_rate,
        "avg_latency_ms": avg_lat,
        "ready_for_hybrid": total >= 20 and avg_score >= 0.85 and clean_rate >= 0.9,
        "ready_for_primary": total >= 50 and avg_score >= 0.92 and tool_rate >= 0.9,
    }

__all__ = ['execute_student_agent_turn', 'score_shadow_comparison', 'log_student_eval', 'evaluate_student_shadow_turn', 'get_student_eval_summary']
