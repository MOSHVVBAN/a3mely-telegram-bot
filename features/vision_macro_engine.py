"""Adaptive Vision UI Macro Automation Engine (وكيل التنقل وتنفيذ الماكرو التكيفي على الموبايل).

Dynamically plans, executes, verifies, and self-recovers multi-step cross-app Tap & Type
workflows on ANY Android app (even apps without official APIs), without hardcoded scripts:
1. Synthesizes an adaptive step plan from natural-language goals + latest Vision UI screen map.
2. Chains native Android bridge capabilities (`contacts_search`, `files_search`, `share_file`,
   `open_app`, `intent_action`, `ui_macro` tap/type/swipe, `clipboard`, `sms_send`) with
   runtime variable substitution (`{{contact_phone}}`, `{{file_path}}`, `{{last_output}}`).
3. Never stalls on failure: automatically falls back to step-level fallbacks or invokes an
   LLM Recovery Replanner to pick an alternative route (e.g., native share / guided tap
   overlay / mobile web browser) and persists full telemetry in SQLite (`vision_macro_runs`).
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

from core.db import get_db
from core.groq_client import groq_chat_sync

_SUPPORTED_STEP_ACTIONS = frozenset({
    "open_app",
    "lookup_contact",
    "find_file",
    "share_file",
    "tap",
    "type",
    "swipe",
    "clipboard",
    "intent_action",
    "sms_send",
    "sms_read",
    "web_read",
    "wait",
    "overlay_guide",
    "back",
    "notify",
})

_SENSITIVE_MACRO_ACTIONS = frozenset({"sms_send"})


async def init_vision_macro_tables() -> None:
    """Create persistent SQLite table tracking adaptive Vision UI Macro runs."""
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS vision_macro_runs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            goal_text TEXT NOT NULL,
            app_name TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'planned',
            plan_json TEXT NOT NULL DEFAULT '[]',
            execution_log_json TEXT NOT NULL DEFAULT '[]',
            current_step INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_vision_macro_user ON vision_macro_runs(user_id, id DESC)"
    )
    await db.commit()


def _extract_json_value(raw: str) -> Any:
    txt = (raw or "").strip()
    if not txt:
        return None
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", txt, flags=re.IGNORECASE)
    if fence:
        txt = fence.group(1).strip()
    for cand in (txt,):
        try:
            return json.loads(cand)
        except Exception:
            pass
    for pat in (r"\{[\s\S]*\}", r"\[[\s\S]*\]"):
        m = re.search(pat, txt)
        if m:
            try:
                return json.loads(m.group(0))
            except Exception:
                pass
    return None


def _normalize_macro_steps(raw_steps: Any) -> list[dict[str, Any]]:
    """Validate and sanitize macro steps into a safe bounded list (max 12 steps)."""
    if isinstance(raw_steps, dict) and isinstance(raw_steps.get("steps"), list):
        raw_steps = raw_steps["steps"]
    if not isinstance(raw_steps, list):
        return []
    cleaned: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_steps[:12], start=1):
        if not isinstance(item, dict):
            continue
        act = str(item.get("action") or "").strip().lower()
        if act not in _SUPPORTED_STEP_ACTIONS:
            continue
        step: dict[str, Any] = {
            "step": idx,
            "action": act,
            "label": str(item.get("label") or act).strip()[:120],
            "params": dict(item.get("params") or {}) if isinstance(item.get("params"), dict) else {},
            "expected_outcome": str(item.get("expected_outcome") or "").strip()[:160],
        }
        # Support flat shorthand keys (x, y, text, app, package, query, path, phone, url)
        for k in (
            "x", "y", "x2", "y2", "text", "app", "package", "query", "path",
            "phone", "url", "seconds", "type", "target", "target_app",
        ):
            if k in item and k not in step["params"]:
                step["params"][k] = item[k]
        if act in ("tap", "swipe"):
            step["params"]["x"] = max(0, min(1000, int(float(step["params"].get("x", 500)))))
            step["params"]["y"] = max(0, min(1000, int(float(step["params"].get("y", 500)))))
        if isinstance(item.get("fallback"), dict) and item["fallback"].get("action") in _SUPPORTED_STEP_ACTIONS:
            step["fallback"] = {
                "action": str(item["fallback"]["action"]).strip().lower(),
                "label": str(item["fallback"].get("label") or "بديل تلقائي").strip()[:100],
                "params": dict(item["fallback"].get("params") or {}),
            }
        cleaned.append(step)
    return cleaned


def _substitute_vars(obj: Any, ctx_vars: dict[str, str]) -> Any:
    """Resolve `{{var_name}}` placeholders recursively from runtime step outputs."""
    if isinstance(obj, str):
        out = obj
        for k, v in ctx_vars.items():
            out = out.replace("{{" + k + "}}", str(v or ""))
        return out
    if isinstance(obj, dict):
        return {k: _substitute_vars(v, ctx_vars) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_substitute_vars(x, ctx_vars) for x in obj]
    return obj


def _plan_macro_llm_sync(
    goal_text: str,
    app_name: str,
    screen_session: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Ask LLM to synthesize an adaptive cross-app step graph (ZERO hardcoded scenario limits)."""
    screen_ctx = "No active screenshot."
    if screen_session:
        els = [
            f"- {e.get('label')} ({e.get('type')}) @ ({e.get('center_xy', [500, 500])[0]},{e.get('center_xy', [500, 500])[1]})"
            for e in (screen_session.get("ui_elements") or [])[:12]
        ]
        screen_ctx = (
            f"Current Screen App: {screen_session.get('app_name')}\n"
            f"Summary: {screen_session.get('context_summary', '')[:300]}\n"
            "Visible UI Elements (0..1000 coords):\n" + ("\n".join(els) if els else "None")
        )
    prompt = (
        "You are A3MELY's Adaptive Android UI Macro Planner.\n"
        "Break the user's mobile task into a short, resilient JSON array of executable steps.\n"
        "Allowed actions:\n"
        "- lookup_contact: {query} -> sets {{contact_phone}} & {{contact_name}}\n"
        "- find_file: {query} -> sets {{file_path}}\n"
        "- share_file: {path, target_app, package, phone, text} -> shares local file directly to any app\n"
        "- open_app: {app, package}\n"
        "- intent_action: {type, target, text, package} (whatsapp|sms|app_search|email|maps|youtube|dial|url)\n"
        "- tap: {x (0..1000), y (0..1000), label}\n"
        "- type: {text, x?, y?}\n"
        "- swipe: {x, y, x2, y2}\n"
        "- clipboard: {text}\n"
        "- sms_read: {query, limit}\n"
        "- sms_send: {phone, text}\n"
        "- web_read: {url}\n"
        "- wait: {seconds}\n"
        "- overlay_guide: {x, y, label, text}\n"
        "Include a `fallback` object `{action, params}` on steps that might fail so execution NEVER stalls.\n"
        "Return ONLY valid JSON: {\"steps\": [...]}\n\n"
        f"USER GOAL: {goal_text}\n"
        f"TARGET APP HINT: {app_name or 'auto-detect'}\n"
        f"SCREEN CONTEXT:\n{screen_ctx}"
    )
    raw = groq_chat_sync(
        prompt,
        system_prompt="Return ONLY clean JSON matching {\"steps\": [...]} with valid Android macro steps.",
        temperature=0.15,
        max_tokens=950,
        record_trace=False,
    )
    parsed = _extract_json_value(raw or "")
    return _normalize_macro_steps(parsed)


def _replan_failed_step_sync(
    goal_text: str,
    failed_step: dict[str, Any],
    error_msg: str,
    completed_summary: str,
) -> dict[str, Any] | None:
    """Dynamically synthesize a recovery step when an unexpected error happens at runtime."""
    prompt = (
        "An Android UI macro step failed at runtime. Propose ONE adaptive recovery step so the task does NOT stall.\n"
        "Allowed actions: open_app, lookup_contact, find_file, share_file, tap, type, clipboard, intent_action, web_read, overlay_guide, notify.\n"
        "Return ONLY JSON: {\"action\": \"...\", \"label\": \"...\", \"params\": {...}}\n\n"
        f"GOAL: {goal_text}\n"
        f"COMPLETED SO FAR: {completed_summary[:400]}\n"
        f"FAILED STEP: {json.dumps(failed_step, ensure_ascii=False)}\n"
        f"ERROR OUTPUT: {error_msg[:300]}"
    )
    raw = groq_chat_sync(
        prompt,
        system_prompt="Return ONLY one valid JSON recovery step object.",
        temperature=0.2,
        max_tokens=300,
        record_trace=False,
    )
    parsed = _extract_json_value(raw or "")
    steps = _normalize_macro_steps([parsed] if isinstance(parsed, dict) else [])
    return steps[0] if steps else None


def _build_heuristic_fallback_plan(
    goal_text: str,
    app_name: str,
    screen_session: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Deterministic adaptive fallback planner when cloud LLM planner is unreachable."""
    g = (goal_text or "").strip()
    low = g.lower()
    steps: list[dict[str, Any]] = []

    # If a screenshot with interactive elements exists and goal mentions tapping/typing/replying
    elements = (screen_session or {}).get("ui_elements") or []
    replies = (screen_session or {}).get("suggested_replies") or []

    # Contact lookup hint
    m_person = re.search(r"(?:لـ?|ل|إلى|الى|to)\s+([^\s،,]+(?:\s+[^\s،,]+)?)", g)
    wants_file = any(k in low for k in ("ملف", "صوره", "صورة", "pdf", "file", "document", "عقد", "cv", "سيرة"))
    wants_wa = any(k in low for k in ("واتس", "whatsapp"))
    target_app = app_name.strip() or ("واتساب" if wants_wa else str((screen_session or {}).get("app_name") or ""))

    if m_person and any(k in low for k in ("ابعت", "ارسل", "راسل", "كلم", "sms", "رساله", "رسالة", "send")):
        person = m_person.group(1).strip()
        if len(person) >= 2 and person not in ("الموبايل", "الشاشة", "التطبيق"):
            steps.append({
                "action": "lookup_contact",
                "label": f"البحث عن رقم {person}",
                "params": {"query": person},
            })

    if wants_file:
        m_file = re.search(r"(?:ملف|صورة|صوره|file)\s+([^\s،,]+(?:\s+[^\s،,]+)?)", g, flags=re.IGNORECASE)
        f_query = m_file.group(1).strip() if m_file else ""
        steps.append({
            "action": "find_file",
            "label": f"البحث عن الملف محلياً ({f_query or 'الأحدث'})",
            "params": {"query": f_query},
        })
        steps.append({
            "action": "share_file",
            "label": f"مشاركة الملف عبر {target_app or 'التطبيق'}",
            "params": {
                "path": "{{file_path}}",
                "target_app": target_app or "واتساب",
                "phone": "{{contact_phone}}",
                "text": replies[0]["text"] if replies else "",
            },
            "fallback": {
                "action": "open_app",
                "label": f"فتح {target_app or 'التطبيق'} مباشرة",
                "params": {"app": target_app or "واتساب"},
            },
        })
    elif elements:
        if target_app and target_app != "شاشة تطبيق":
            steps.append({"action": "open_app", "label": f"فتح {target_app}", "params": {"app": target_app}})
        # Pick input + submit button from analyzed screen
        input_el = next((e for e in elements if e.get("type") == "input"), None)
        btn_el = next((e for e in elements if e.get("type") in ("button", "link")), elements[0])
        if input_el and replies:
            cx, cy = input_el.get("center_xy", [500, 850])
            steps.append({"action": "tap", "label": f"الضغط على {input_el['label']}", "params": {"x": cx, "y": cy}})
            steps.append({"action": "type", "label": "كتابة الرد المقترح", "params": {"text": replies[0]["text"], "x": cx, "y": cy}})
        if btn_el:
            bx, by = btn_el.get("center_xy", [500, 500])
            steps.append({
                "action": "tap",
                "label": f"الضغط على {btn_el['label']}",
                "params": {"x": bx, "y": by},
                "fallback": {"action": "overlay_guide", "label": f"توجيه بصري نحو {btn_el['label']}", "params": {"x": bx, "y": by, "label": btn_el["label"]}},
            })
    elif target_app:
        steps.append({"action": "open_app", "label": f"فتح {target_app}", "params": {"app": target_app}})

    return _normalize_macro_steps(steps)


async def plan_dynamic_ui_macro(
    user_id: int,
    goal_text: str,
    *,
    app_name: str = "",
    explicit_steps_json: str = "",
) -> list[dict[str, Any]]:
    """Produce a validated adaptive step plan from explicit JSON or dynamic LLM + Vision screen context."""
    if explicit_steps_json.strip():
        parsed = _extract_json_value(explicit_steps_json)
        steps = _normalize_macro_steps(parsed)
        if steps:
            return steps

    from features.vision_screen_agent import get_latest_vision_screen_session

    sess = await get_latest_vision_screen_session(user_id)
    steps = await asyncio.to_thread(_plan_macro_llm_sync, goal_text, app_name, sess)
    if not steps:
        steps = _build_heuristic_fallback_plan(goal_text, app_name, sess)
    return steps


async def _dispatch_single_macro_step(
    user_id: int,
    step: dict[str, Any],
    ctx_vars: dict[str, str],
    *,
    bot=None,
    chat_id: int = 0,
) -> tuple[bool, str, dict[str, str]]:
    """Execute one step against the Android bridge and return `(ok, message, new_vars)`."""
    import phone.android_tools as _at

    act = step["action"]
    p = _substitute_vars(step.get("params") or {}, ctx_vars)
    new_vars: dict[str, str] = {}

    if act == "wait":
        secs = max(0.2, min(float(p.get("seconds", 1.0) or 1.0), 8.0))
        await asyncio.sleep(secs)
        return True, f"انتظار {secs:g} ثانية", new_vars

    if act == "notify":
        return True, str(p.get("text") or step.get("label") or "تم تسجيل الملاحظة"), new_vars

    if act == "lookup_contact":
        q = str(p.get("query") or "").strip()
        ok, msg = await _at.send_command_to_phone(user_id, "contacts_search", {"query": q}, timeout_sec=14.0)
        m_ph = re.search(r"(\+?\d[\d\s\-]{7,16}\d)", msg or "")
        if ok and m_ph:
            clean_ph = re.sub(r"[\s\-]+", "", m_ph.group(1))
            new_vars["contact_phone"] = clean_ph
            new_vars["contact_name"] = q
        else:
            # Fallback to saved memories contact lookup
            from phone.tools.apps_and_sites import _find_saved_contact_phone

            saved_ph = await _find_saved_contact_phone(user_id, q)
            if saved_ph:
                new_vars["contact_phone"] = saved_ph
                new_vars["contact_name"] = q
                return True, f"تم إيجاد رقم {q} من الذاكرة المحفوظة: {saved_ph}", new_vars
        return ok, msg, new_vars

    if act == "find_file":
        q = str(p.get("query") or "").strip()
        ok, msg = await _at.send_command_to_phone(user_id, "files_search", {"query": q, "limit": 8}, timeout_sec=15.0)
        m_path = re.search(r"PATH:([^\s\n|]+)|(/storage/[^\s\n|]+)", msg or "")
        if ok and m_path:
            fp = (m_path.group(1) or m_path.group(2) or "").strip()
            new_vars["file_path"] = fp
        return ok, msg, new_vars

    if act == "share_file":
        target_app = str(p.get("target_app") or p.get("app") or "").strip()
        pkg = str(p.get("package") or "").strip()
        if not pkg and target_app:
            pkg = (await _at.resolve_app_package(target_app)) or ""
        ok, msg = await _at.send_command_to_phone(
            user_id,
            "files_manage",
            {
                "op": "share",
                "path": str(p.get("path") or ""),
                "package": pkg,
                "target_app": target_app,
                "phone": str(p.get("phone") or ""),
                "text": str(p.get("text") or ""),
            },
            timeout_sec=18.0,
        )
        return ok, msg, new_vars

    if act == "open_app":
        app_lbl = str(p.get("app") or p.get("label") or "").strip()
        pkg = str(p.get("package") or "").strip()
        if not pkg and app_lbl:
            pkg = (await _at.resolve_app_package(app_lbl)) or ""
        ok, msg = await _at.send_command_to_phone(
            user_id, "open_app", {"package": pkg, "label": app_lbl}, timeout_sec=14.0
        )
        return ok, msg, new_vars

    if act == "intent_action":
        ok, msg = await _at.send_command_to_phone(
            user_id,
            "intent_action",
            {
                "type": str(p.get("type") or "url"),
                "target": str(p.get("target") or ""),
                "text": str(p.get("text") or ""),
                "package": str(p.get("package") or ""),
            },
            timeout_sec=14.0,
        )
        return ok, msg, new_vars

    if act == "clipboard":
        ok, msg = await _at.send_command_to_phone(
            user_id, "clipboard", {"text": str(p.get("text") or "")}, timeout_sec=12.0
        )
        return ok, msg, new_vars

    if act == "sms_read":
        ok, msg = await _at.send_command_to_phone(
            user_id,
            "sms_read",
            {"query": str(p.get("query") or ""), "limit": int(p.get("limit", 10) or 10)},
            timeout_sec=15.0,
        )
        return ok, msg, new_vars

    if act == "sms_send":
        phone = str(p.get("phone") or "").strip()
        text = str(p.get("text") or "").strip()
        if bot is not None:
            from core.action_confirm import create_pending_confirmation, render_confirmation_preview

            payload = {"phone": phone, "text": text, "contact_name": ctx_vars.get("contact_name", "")}
            preview = render_confirmation_preview("send_sms", payload)
            _, status_msg = await create_pending_confirmation(
                bot, user_id, chat_id or user_id, action_type="send_sms", payload=payload, preview_text=preview
            )
            return True, status_msg, new_vars
        ok, msg = await _at.send_command_to_phone(
            user_id, "sms_send", {"phone": phone, "text": text}, timeout_sec=15.0
        )
        return ok, msg, new_vars

    if act == "web_read":
        ok, msg = await _at.send_command_to_phone(
            user_id, "web_read", {"url": str(p.get("url") or "")}, timeout_sec=22.0
        )
        return ok, msg, new_vars

    # UI gesture / tap / type / swipe / overlay_guide / back -> dispatched to UiMacroExecutor.java!
    ui_step_payload = {"action": act, "label": step.get("label", act), **p}
    ok, msg = await _at.send_command_to_phone(
        user_id,
        "ui_macro",
        {"steps_json": json.dumps([ui_step_payload], ensure_ascii=False)},
        timeout_sec=20.0,
    )
    return ok, msg, new_vars


async def execute_adaptive_ui_macro(
    user_id: int,
    goal_text: str,
    *,
    app_name: str = "",
    explicit_steps_json: str = "",
    auto_adapt: bool = True,
    bot=None,
    chat_id: int = 0,
) -> dict[str, Any]:
    """Plan, execute, observe, and dynamically recover a multi-step mobile UI macro."""
    await init_vision_macro_tables()
    steps = await plan_dynamic_ui_macro(
        user_id, goal_text, app_name=app_name, explicit_steps_json=explicit_steps_json
    )
    if not steps:
        return {
            "ok": False,
            "run_id": 0,
            "steps_executed": 0,
            "adaptations": 0,
            "summary": "⚠️ مقدرتش أجهز خطوات تنفيذ للطلب ده حالياً — جرب توضّح اسم التطبيق أو تبعت سكرين شوت للشاشة.",
            "log": [],
        }

    db = await get_db()
    cur = await db.execute(
        """
        INSERT INTO vision_macro_runs (user_id, goal_text, app_name, status, plan_json, execution_log_json, current_step)
        VALUES (?, ?, ?, 'running', ?, '[]', 0)
        """,
        (int(user_id), goal_text[:500], app_name[:80], json.dumps(steps, ensure_ascii=False)),
    )
    run_id = int(cur.lastrowid or 0)
    await db.commit()

    ctx_vars: dict[str, str] = {}
    exec_log: list[dict[str, Any]] = []
    adaptations = 0
    succeeded = 0

    for idx, step in enumerate(steps, start=1):
        ok, msg, new_vars = await _dispatch_single_macro_step(
            user_id, step, ctx_vars, bot=bot, chat_id=chat_id
        )
        if new_vars:
            ctx_vars.update(new_vars)
        if msg:
            ctx_vars["last_output"] = msg[:500]

        entry: dict[str, Any] = {
            "step": idx,
            "action": step["action"],
            "label": step["label"],
            "ok": ok,
            "message": msg[:350],
            "recovered": False,
        }

        # Dynamic Self-Recovery (NEVER stall on unexpected failure!)
        if not ok and auto_adapt:
            recovery_step = step.get("fallback")
            if not recovery_step:
                done_txt = "; ".join(f"{e['label']}:{'ok' if e['ok'] else 'fail'}" for e in exec_log)
                recovery_step = await asyncio.to_thread(
                    _replan_failed_step_sync, goal_text, step, msg, done_txt
                )
            if recovery_step:
                adaptations += 1
                r_ok, r_msg, r_vars = await _dispatch_single_macro_step(
                    user_id, recovery_step, ctx_vars, bot=bot, chat_id=chat_id
                )
                if r_vars:
                    ctx_vars.update(r_vars)
                entry["recovery_action"] = recovery_step["action"]
                entry["recovery_message"] = r_msg[:300]
                if r_ok:
                    ok = True
                    entry["ok"] = True
                    entry["recovered"] = True
                    entry["message"] = f"تم التكيّف التلقائي ({recovery_step['action']}): {r_msg[:260]}"

        if ok:
            succeeded += 1
        exec_log.append(entry)

    final_status = "completed" if succeeded == len(steps) else ("partial_adapted" if succeeded > 0 else "failed")
    await db.execute(
        """
        UPDATE vision_macro_runs
        SET status = ?, execution_log_json = ?, current_step = ?, updated_at = CURRENT_TIMESTAMP
        WHERE id = ?
        """,
        (final_status, json.dumps(exec_log, ensure_ascii=False), len(steps), run_id),
    )
    await db.commit()

    lines = [f"⚡ تقرير تنفيذ الوكيل البصري التكيفي (مهمة #{run_id}):"]
    for e in exec_log:
        icon = "🔄" if e.get("recovered") else ("✅" if e["ok"] else "⚠️")
        lines.append(f"{icon} خطوة {e['step']} ({e['label']}): {e['message'][:200]}")
    if adaptations:
        lines.append(f"\n🧠 تم تطبيق {adaptations} تكيّف تلقائي أثناء التنفيذ بدون توقف.")
    return {
        "ok": succeeded > 0,
        "run_id": run_id,
        "status": final_status,
        "steps_executed": len(exec_log),
        "steps_succeeded": succeeded,
        "adaptations": adaptations,
        "vars": ctx_vars,
        "log": exec_log,
        "summary": "\n".join(lines),
    }
