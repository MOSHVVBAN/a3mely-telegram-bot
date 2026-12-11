"""Sub-Second Direct Python Executor for Distilled Reusable Skills + `manage_synthesized_skills` Tool."""
from __future__ import annotations

import inspect
import logging
import re
import time
from typing import Any
from zoneinfo import ZoneInfo

from core.skills.store import (
    delete_synthesized_skill,
    find_matching_skill,
    get_skill_by_id,
    list_user_skills,
    record_skill_run,
)

# Regex matching numeric prices in Arabic/English outputs (e.g. "250 دولار", "15,500 جنيه", "$120", "350 EGP")
_PRICE_RE = re.compile(
    r"(?:(?:\$|usd|egp|sar|aed)\s*([0-9][0-9,]*(?:\.[0-9]+)?)|([0-9][0-9,]*(?:\.[0-9]+)?)\s*(?:\$|دولار|جنيه|ج\.م|ريال|درهم|usd|egp|sar|aed))",
    re.IGNORECASE,
)


def _extract_prices_from_texts(texts: list[str]) -> list[float]:
    prices: list[float] = []
    for txt in texts:
        for m in _PRICE_RE.finditer(txt or ""):
            raw_num = (m.group(1) or m.group(2) or "").replace(",", "").strip()
            try:
                val = float(raw_num)
                if 1.0 <= val <= 10_000_000.0:
                    prices.append(val)
            except ValueError:
                continue
    return prices


def _format_aggregated_output(
    skill_name: str,
    aggregator: str,
    step_outputs: list[tuple[str, str]],
) -> str:
    """Format direct Python execution outputs into a clean, natural Arabic summary ($0 LLM tokens)."""
    texts = [out for _, out in step_outputs if out]
    if not texts:
        return ""

    if aggregator == "average_price":
        prices = _extract_prices_from_texts(texts)
        if prices:
            avg_v = sum(prices) / len(prices)
            min_v = min(prices)
            max_v = max(prices)
            return (
                f"📊 ملخص سريع ({skill_name}):\n\n"
                f"• عدد الأسعار المستخرجة: {len(prices)}\n"
                f"• متوسط السعر: {avg_v:,.2f}\n"
                f"• أقل سعر: {min_v:,.2f} | أعلى سعر: {max_v:,.2f}\n\n"
                f"أبرز التفاصيل:\n{texts[-1][:650]}"
            )

    if aggregator == "min_max_price":
        prices = _extract_prices_from_texts(texts)
        if prices:
            return (
                f"💰 مقارنة الأسعار السريعة ({skill_name}):\n\n"
                f"• أقل سعر: {min(prices):,.2f}\n"
                f"• أعلى سعر: {max(prices):,.2f}\n"
                f"• المتوسط: {(sum(prices) / len(prices)):,.2f}\n\n"
                f"{texts[-1][:650]}"
            )

    if aggregator == "count_items":
        bullet_lines = [ln for ln in texts[-1].splitlines() if ln.strip().startswith(("•", "-", "*", "1.", "2."))]
        cnt = len(bullet_lines) if bullet_lines else len([ln for ln in texts[-1].splitlines() if ln.strip()])
        return f"🔢 النتيجة السريعة ({skill_name}):\n• الإجمالي المستخرج: {cnt} عنصر\n\n{texts[-1][:700]}"

    # Default clean summary combining distinct step results
    blocks: list[str] = []
    for idx, (_tname, out) in enumerate(step_outputs, 1):
        clean_out = out.strip()
        if not clean_out:
            continue
        blocks.append(clean_out[:700] if len(step_outputs) > 1 else clean_out[:1400])
    return "\n\n".join(blocks).strip()


def _resolve_step_args(
    step_args: dict[str, Any],
    user_query: str,
    selectors: dict[str, Any],
) -> dict[str, Any]:
    """Safely substitute dynamic placeholders (`{url}`, `{query}`) without ever executing arbitrary code."""
    q_urls = re.findall(r"https?://[^\s<>\"']+", user_query or "")
    target_url = q_urls[0] if q_urls else str(selectors.get("default_url") or "")

    resolved: dict[str, Any] = {}
    for k, v in (step_args or {}).items():
        if isinstance(v, str):
            val = v.replace("{url}", target_url).replace("{query}", (user_query or "").strip()[:220])
            resolved[k] = val
        else:
            resolved[k] = v
    return resolved


async def _invoke_tool_safely(fn, kwargs: dict[str, Any]) -> str:
    """Filter kwargs against the tool's real signature and execute async or sync tool safely."""
    sig = inspect.signature(fn)
    params = sig.parameters
    accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    filtered = kwargs if accepts_var_kw else {k: v for k, v in kwargs.items() if k in params}
    if inspect.iscoroutinefunction(fn):
        res = await fn(**filtered)
    else:
        res = fn(**filtered)
    return str(res or "").strip()


_RAW_INTERNAL_TOOL_MARKERS: tuple[str, ...] = (
    "LIVE WEB SEARCH RESULTS",
    "LIVE_SEARCH_EMPTY",
    "WEB_READ_OK:",
    "DEEP_RESEARCH_DOSSIER",
    "STRICT ANTI-HALLUCINATION RULE",
)

_LLM_SYNTHESIS_ONLY_TOOLS: frozenset[str] = frozenset({
    "web_search",
    "deep_research_web",
    "read_webpage",
    "recall_semantic_memory",
    "analyze_mobile_screen_ui",
    "execute_mobile_ui_macro",
})


def _is_raw_dump_or_llm_required_skill(skill: dict[str, Any]) -> bool:
    """Return True if a stored skill is a legacy blind raw-dump (e.g. web_search->web_search) that MUST use the LLM."""
    steps = skill.get("steps") or []
    tool_names = [str(s.get("tool") or "").strip() for s in steps if isinstance(s, dict) and s.get("tool")]
    distinct = set(tool_names)
    if len(distinct) < 2:
        return True
    if distinct & _LLM_SYNTHESIS_ONLY_TOOLS:
        return True
    agg = str(skill.get("aggregator") or "summary").strip().lower()
    if agg == "summary" and "browse_website_via_phone" in distinct:
        return True
    return False


async def execute_synthesized_skill(
    skill: dict[str, Any],
    user_id: int,
    user_query: str,
    tools_list: list,
) -> dict[str, Any]:
    """Execute a saved multi-step synthesized skill directly in Python (~1s, $0 LLM tokens)."""
    t0 = time.monotonic()
    tool_map = {getattr(fn, "__name__", ""): fn for fn in (tools_list or []) if callable(fn)}
    steps = skill.get("steps") or []
    selectors = skill.get("selectors") or {}
    if not steps or _is_raw_dump_or_llm_required_skill(skill):
        return {"ok": False, "reply": "", "reason": "requires_llm_synthesis"}

    # Verify ALL tools in the skill blueprint exist before starting execution
    for s in steps:
        tname = str(s.get("tool") or "")
        if tname not in tool_map:
            return {"ok": False, "reply": "", "reason": f"missing_tool:{tname}"}

    step_outputs: list[tuple[str, str]] = []
    executed_calls: list[dict[str, Any]] = []
    try:
        for s in steps:
            tname = str(s.get("tool") or "")
            fn = tool_map[tname]
            resolved_args = _resolve_step_args(s.get("args") or {}, user_query, selectors)
            out = await _invoke_tool_safely(fn, resolved_args)
            if (
                not out
                or out.startswith("❌")
                or "ERROR:" in out[:40]
                or any(marker in out for marker in _RAW_INTERNAL_TOOL_MARKERS)
            ):
                latency_ms = (time.monotonic() - t0) * 1000.0
                await record_skill_run(skill["id"], user_id, user_query, succeeded=False, latency_ms=latency_ms, tokens_saved_est=0)
                return {"ok": False, "reply": "", "reason": f"requires_llm_or_failed:{tname}"}
            step_outputs.append((tname, out))
            executed_calls.append({"name": tname, "arguments": resolved_args})
    except Exception as exc:
        latency_ms = (time.monotonic() - t0) * 1000.0
        logging.debug("Synthesized skill #%s execution fallback: %s", skill.get("id"), exc)
        await record_skill_run(skill["id"], user_id, user_query, succeeded=False, latency_ms=latency_ms, tokens_saved_est=0)
        return {"ok": False, "reply": "", "reason": str(exc)}

    final_text = _format_aggregated_output(
        skill_name=str(skill.get("name") or "مهارة محفوظة"),
        aggregator=str(skill.get("aggregator") or "summary"),
        step_outputs=step_outputs,
    )
    latency_ms = (time.monotonic() - t0) * 1000.0
    if not final_text or any(marker in final_text for marker in _RAW_INTERNAL_TOOL_MARKERS):
        await record_skill_run(skill["id"], user_id, user_query, succeeded=False, latency_ms=latency_ms, tokens_saved_est=0)
        return {"ok": False, "reply": "", "reason": "empty_or_raw_output"}

    est_tokens_saved = 1200 + (len(steps) * 650)
    await record_skill_run(
        skill["id"],
        user_id,
        user_query,
        succeeded=True,
        latency_ms=latency_ms,
        tokens_saved_est=est_tokens_saved,
    )
    return {
        "ok": True,
        "reply": final_text,
        "skill_id": skill["id"],
        "skill_name": skill.get("name"),
        "tool_calls": executed_calls,
        "latency_ms": round(latency_ms, 1),
        "tokens_saved_est": est_tokens_saved,
    }


async def try_execute_matching_skill(
    user_id: int,
    user_query: str,
    tools_list: list,
    *,
    min_score: float = 0.62,
) -> dict[str, Any] | None:
    """Fast-path check before Cloud LLM: if a proven deterministic skill matches strongly, replay it directly."""
    skill, score = await find_matching_skill(user_id, user_query, min_score=min_score)
    if not skill:
        return None
    if _is_raw_dump_or_llm_required_skill(skill):
        # Self-heal legacy production skills (e.g. web_search->web_search) so they never hijack future turns!
        try:
            await delete_synthesized_skill(user_id, int(skill["id"]))
            logging.info("Auto-retired legacy raw-dump skill #%s (%s)", skill.get("id"), skill.get("name"))
        except Exception:
            pass
        return None
    res = await execute_synthesized_skill(skill, user_id, user_query, tools_list)
    if res.get("ok"):
        res["match_score"] = score
        return res
    return None


def build_synthesized_skills_agent_tools(user_id: int, tz: ZoneInfo, _mark) -> list:
    """Expose `manage_synthesized_skills` tool so the user can view, run, or delete distilled skills."""

    async def manage_synthesized_skills(
        action: str = "list",
        skill_id: int = 0,
    ) -> str:
        """Manage the user's saved reusable multi-step skills (`synthesized_skills`).
        - action='list': show all distilled skills the assistant has learned from previous multi-step tasks.
        - action='delete': deactivate/delete a learned skill by `skill_id`.
        - action='inspect': view the exact step pipeline of a specific `skill_id`."""
        _mark("manage_synthesized_skills", action=action, skill_id=skill_id)
        act = (action or "list").strip().lower()

        if act in ("delete", "remove"):
            if not skill_id:
                return "حدد رقم المهارة (skill_id) اللي عايز تحذفها."
            ok = await delete_synthesized_skill(user_id, int(skill_id))
            return f"OK: تم حذف المهارة الجاهزة [#{skill_id}]." if ok else f"لم أجد مهارة نشطة برقم [#{skill_id}]."

        if act == "inspect" and skill_id:
            sk = await get_skill_by_id(user_id, int(skill_id))
            if not sk:
                return f"لم أجد مهارة نشطة برقم [#{skill_id}]."
            chain = " ← ".join(str(s.get("tool") or "") for s in (sk.get("steps") or []))
            return (
                f"⚡ مهارة [#{sk['id']}]: {sk['name']}\n"
                f"• الوصف: {sk['description']}\n"
                f"• الخطوات: {chain}\n"
                f"• مرات التنفيذ الناجحة: {sk['success_count']}"
            )

        skills = await list_user_skills(user_id, active_only=True, limit=20)
        if not skills:
            return "لسه مفيش مهارات متعددة الخطوات متسجلة حالياً — أول ما ننفذ مهمة معقدة من كذا خطوة، هحفظها تلقائياً كمهارة جاهزة تشتغل في ثانية المرة الجاية!"
        lines = [f"⚡ المهارات الجاهزة اللي اتعلمتها عشان أنفذها فوراً ({len(skills)}):\n"]
        for sk in skills:
            lines.append(f"• [#{sk['id']}] {sk['name']} (نجحت {sk['success_count']} مرة)")
        return "\n".join(lines)

    return [manage_synthesized_skills]
