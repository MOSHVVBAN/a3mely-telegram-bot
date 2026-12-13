from core.student.config_and_store import *  # noqa: F401,F403
from core.student.inference import *  # noqa: F401,F403


def format_tools_manifest_for_student(tools: list, max_tools: int = 24) -> str:
    """Render a compact tool schema manifest for Qwen2.5 `<tool_call>` execution."""
    lines: list[str] = []
    for fn in tools[:max_tools]:
        name = getattr(fn, "__name__", "")
        if not name:
            continue
        try:
            sig = inspect.signature(fn)
            params: list[str] = []
            for p_name, param in sig.parameters.items():
                if param.default is inspect.Parameter.empty:
                    params.append(p_name)
                else:
                    default_repr = repr(param.default)
                    if len(default_repr) > 18:
                        default_repr = "..."
                    params.append(f"{p_name}={default_repr}")
            sig_str = f"({', '.join(params)})"
        except Exception:
            sig_str = "()"
        doc = (inspect.getdoc(fn) or "").strip().splitlines()[0][:120] if inspect.getdoc(fn) else ""
        lines.append(f"- {name}{sig_str}" + (f": {doc}" if doc else ""))
    if not lines:
        return ""
    return (
        "Available Python Tools (invoke ONLY using <tool_call>{\"name\": ..., \"arguments\": {...}}</tool_call>):\n"
        + "\n".join(lines)
    )


def _coerce_tool_args(fn, raw_args: dict[str, Any]) -> dict[str, Any]:
    """Filter unknown keys and coerce primitive types safely before invoking an async Python tool."""
    if not isinstance(raw_args, dict):
        return {}
    try:
        sig = inspect.signature(fn)
    except Exception:
        return dict(raw_args)

    accepts_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    cleaned: dict[str, Any] = {}
    for k, v in raw_args.items():
        if k not in sig.parameters and not accepts_varkw:
            continue
        param = sig.parameters.get(k)
        ann = param.annotation if param is not None else inspect.Parameter.empty
        if isinstance(v, str):
            if ann is int or (isinstance(param.default, int) and not isinstance(param.default, bool) if param else False):
                try:
                    v = int(float(v.strip()))
                except Exception:
                    pass
            elif ann is float or (isinstance(param.default, float) if param else False):
                try:
                    v = float(v.strip())
                except Exception:
                    pass
            elif ann is bool or (isinstance(param.default, bool) if param else False):
                low = v.strip().lower()
                if low in ("true", "1", "yes"):
                    v = True
                elif low in ("false", "0", "no"):
                    v = False
        cleaned[k] = v
    return cleaned


def is_student_hybrid_eligible(user_message: str, has_media: bool = False, active_web: bool = False) -> bool:
    """Return True for routine daily intents (reminders/tasks/expenses/chat/study) safe for Hybrid routing."""
    msg = (user_message or "").strip().lower()
    if not msg or has_media or active_web:
        return False
    if "http://" in msg or "https://" in msg:
        return False
    from features.live_search_engines import needs_live_web_grounding

    if needs_live_web_grounding(user_message):
        return False
    return not any(cue in msg for cue in _HYBRID_INELIGIBLE_CUES)


def validate_student_tool_calls_strict(
    raw_text: str,
    parsed_calls: list[dict[str, Any]],
    tool_map: dict[str, Any],
) -> tuple[bool, list[str]]:
    """Strict pre-execution verification of `<tool_call>` syntax, tool existence, and required parameters."""
    issues: list[str] = []
    raw = raw_text or ""
    low = raw.lower()

    open_tc = low.count("<tool_call>")
    close_tc = low.count("</tool_call>")
    open_tcs = low.count("<tool_calls>")
    close_tcs = low.count("</tool_calls>")
    if open_tc != close_tc or open_tcs != close_tcs:
        issues.append("unbalanced_tool_call_tags")

    raw_blocks = list(_TOOL_CALL_RE.finditer(raw)) + list(_LEGACY_CALLS_RE.finditer(raw))
    if raw_blocks and not parsed_calls:
        issues.append("malformed_tool_call_json")
    elif open_tc > len(parsed_calls) and open_tcs == 0:
        issues.append("partial_malformed_tool_json")

    for call in parsed_calls:
        cname = str(call.get("name") or "").strip()
        cargs = call.get("arguments")
        if not cname or cname not in tool_map:
            issues.append(f"unknown_tool:{cname or 'empty'}")
            continue
        if not isinstance(cargs, dict):
            issues.append(f"invalid_args_type:{cname}")
            continue
        fn = tool_map[cname]
        try:
            sig = inspect.signature(fn)
            for p_name, param in sig.parameters.items():
                if param.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
                    continue
                if param.default is inspect.Parameter.empty:
                    if p_name not in cargs or (isinstance(cargs[p_name], str) and not cargs[p_name].strip()):
                        issues.append(f"missing_required_arg:{cname}.{p_name}")
        except Exception:
            pass
        for k, v in cargs.items():
            if isinstance(v, str) and re.search(r"^\s*(?:\[[^\]]+\]|<[^>]+>)\s*$", v):
                issues.append(f"placeholder_arg:{cname}.{k}")

    return len(issues) == 0, issues


_CONDITIONAL_NEGATION_GUARD_CUES = (
    "لو ",
    "لو\n",
    "إذا",
    "اذا",
    "ملقتش",
    "ملقيتش",
    "محصلش",
    "ماتحصلش",
    "غير كده",
    "غير كدة",
    "إلا لو",
    "الا لو",
    "بلاش",
    "متبعتش",
    "ماتبعتش",
    "متعملش",
    "ماتعملش",
    "لو مجاش",
    "لو مفيش",
    "لو مافيش",
    "unless",
    "otherwise",
    "if not",
    "don't send",
)

_SCHEDULING_GUARD_TOOLS = frozenset(
    {
        "create_reminder",
        "create_daily_reminder",
        "set_phone_native_alarm",
        "set_phone_native_timer",
        "configure_exam_lead_reminders",
    }
)


def has_conditional_or_negation_guard_cue(user_prompt: str) -> bool:
    """Return True when the user prompt contains Egyptian/Arabic/English conditional, negation,
    or exception logic that the 7B Student LoRA must NOT blindly auto-execute in cascade mode."""
    raw = (user_prompt or "").strip()
    if not raw:
        return False
    low = raw.lower()
    if any(cue in low for cue in _CONDITIONAL_NEGATION_GUARD_CUES):
        return True
    try:
        from knowledge.distillation.hard_negative_miner import (
            is_complex_egyptian_conditional_or_double_negation,
        )

        if is_complex_egyptian_conditional_or_double_negation(raw):
            return True
    except Exception:
        pass
    return False


def compute_student_turn_confidence(
    user_prompt: str,
    raw_text: str,
    parsed_calls: list[dict[str, Any]],
    reply: str,
    tool_map: dict[str, Any],
    *,
    token_confidence: float | None = None,
    threshold: float = DEFAULT_CONFIDENCE_THRESHOLD,
) -> dict[str, Any]:
    """Compute calibrated Cascade Routing confidence combining GPU logprobs + `<tool_call>` schema + dialect/ambiguity checks."""
    reasons: list[str] = []
    if not (raw_text or "").strip() and not parsed_calls and not (reply or "").strip():
        return {
            "score": 0.0,
            "passed": False,
            "threshold": threshold,
            "tool_schema_ok": False,
            "reasons": ["empty_output"],
        }

    score = float(token_confidence) if token_confidence is not None else 0.94
    score = max(0.0, min(1.0, score))

    schema_ok, schema_issues = validate_student_tool_calls_strict(raw_text, parsed_calls, tool_map)
    if not schema_ok:
        score = min(score, 0.35)
        reasons.extend(schema_issues)

    clean_reply = (reply or "").strip()
    low_reply = clean_reply.lower()
    if "<tool_call" in low_reply or "</tool_call" in low_reply or '"arguments":' in low_reply:
        score = min(score, 0.40)
        reasons.append("leaked_tool_markup")

    if clean_reply and any(cue in low_reply for cue in _HEDGING_CUES):
        score = max(0.0, score - 0.25)
        reasons.append("hedging")

    if clean_reply and clean_reply != "__SILENT__":
        lang_dec = resolve_target_language(user_prompt, has_image=False)
        if is_unexpected_english_drift(clean_reply, lang_dec):
            score = max(0.0, score - 0.25)
            reasons.append("language_drift")

    # Safety lock: Egyptian conditional / double-negation / exception prompts MUST drop confidence (-0.35)
    # and force-escalate to Cloud LLM (especially before scheduling tools) so the 7B model never creates
    # blind recurring reminders and instead logs a hard-negative trace for nightly LoRA training!
    force_escalate = False
    if has_conditional_or_negation_guard_cue(user_prompt):
        score = max(0.0, score - 0.35)
        reasons.append("conditional_negation_penalty")
        called_names = {str(c.get("name") or "").strip() for c in (parsed_calls or [])}
        if called_names & _SCHEDULING_GUARD_TOOLS:
            score = min(score, 0.45)
            reasons.append("conditional_scheduling_blocked")
        force_escalate = True

    prompt_low = (user_prompt or "").strip().lower()
    _db_lookup_cues = (
        "وريني", "ورينى", "اعرض", "اعرضلي", "شوفلي", "إيه الأهداف", "ايه الاهداف",
        "الأهداف الشغالة", "الاهداف الشغاله", "الأهداف النشطة", "الاهداف النشطه", "أهدافي", "اهدافي",
        "المهام الشغالة", "المهام الشغاله", "المهام الموجودة", "إيه المهام", "ايه المهام", "مهامي",
        "تذكيراتي", "امتحاناتي", "كويزاتي", "تقديماتي", "مصاريف", "عاداتي",
        "show my goals", "list goals", "my tasks", "active goals",
    )
    if not parsed_calls and prompt_low and any(cue in prompt_low for cue in _db_lookup_cues):
        score = max(0.0, score - 0.40)
        reasons.append("db_lookup_without_tool")
        force_escalate = True

    if not parsed_calls and prompt_low:
        complex_hits = sum(1 for cue in _COMPLEX_ACTION_CUES if cue in prompt_low)
        has_url = "http://" in prompt_low or "https://" in prompt_low
        if complex_hits >= 2 or (has_url and complex_hits >= 1):
            score = max(0.0, score - 0.22)
            reasons.append("complex_no_tool")

    score = round(max(0.0, min(1.0, score)), 4)
    passed = (score >= float(threshold)) and schema_ok and (not force_escalate)
    if not passed and not reasons:
        reasons.append(f"below_threshold:{score:.2f}<{threshold:.2f}")

    return {
        "score": score,
        "passed": passed,
        "threshold": float(threshold),
        "tool_schema_ok": schema_ok,
        "reasons": reasons,
    }


def _extract_persona_block(system_prompt: str) -> str:
    """Preserve `USER BEHAVIORAL PERSONA RULES` block intact even when truncating long base system prompts."""
    if not system_prompt:
        return ""
    marker = "USER BEHAVIORAL PERSONA RULES"
    idx = system_prompt.find(marker)
    if idx == -1:
        return ""
    tail = system_prompt[idx:]
    lines = [tail.splitlines()[0]]
    for ln in tail.splitlines()[1:]:
        if ln.startswith("- [#") or ln.startswith("- "):
            lines.append(ln)
        else:
            break
    return "\n".join(lines)[:900]

__all__ = ['format_tools_manifest_for_student', '_coerce_tool_args', 'is_student_hybrid_eligible', 'validate_student_tool_calls_strict', '_CONDITIONAL_NEGATION_GUARD_CUES', '_SCHEDULING_GUARD_TOOLS', 'has_conditional_or_negation_guard_cue', 'compute_student_turn_confidence', '_extract_persona_block']
