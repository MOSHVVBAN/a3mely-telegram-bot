"""Autonomous Multi-Step Mobile Goal Executor (Observe -> Plan -> Act -> Verify -> Recover).

Executes complex multi-step user goals inside ANY installed Android app (even obscure/unknown
apps) in a single tight server-side loop using live Accessibility UI trees + gesture fallbacks,
without forcing the user to micromanage individual clicks or waiting on multi-turn voice handshakes.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from typing import Any

logger = logging.getLogger("a3mely.autonomous_exec")

_PLANNER_MODELS = ("gemini-2.5-flash", "gemini-2.5-flash-lite")

_PLANNER_SYSTEM = (
    "You are an autonomous Android UI execution planner. Given a user GOAL, the live CURRENT_SCREEN "
    "elements (`[#N] [BTN|EDIT|TXT] label @(x,y)`), and prior step history, output ONLY valid JSON:\n"
    "{\n"
    '  "status": "continue" | "done" | "blocked",\n'
    '  "reason": "short Arabic summary if done or blocked",\n'
    '  "steps": [ ... 1 to 3 atomic steps when status=="continue" ... ]\n'
    "}\n"
    "Allowed step ops:\n"
    '- {"op":"click","target":"#N or exact label"}\n'
    '- {"op":"long_click","target":"#N or exact label"} (for reactions/context menus)\n'
    '- {"op":"type","target":"#N or hint","text":"...","submit":true|false}\n'
    '- {"op":"enter"}\n'
    '- {"op":"tap_xy","x":123,"y":456} (when element is icon-only or click failed)\n'
    '- {"op":"scroll_down"} | {"op":"scroll_up"} | {"op":"swipe","x1":540,"y1":1500,"x2":540,"y2":500,"ms":300}\n'
    '- {"op":"back"} | {"op":"wait","ms":800}\n'
    "Rules:\n"
    "1. Batch 1-3 deterministic consecutive steps (e.g. click search -> type with submit:true) to minimize latency.\n"
    "2. Prefer `#N` from CURRENT_SCREEN when available. If previous attempt had NOT_FOUND or SCREEN_CHANGED:false, "
    "NEVER repeat the exact same failing step — adapt with tap_xy @(x,y), scroll_down, long_click, or back.\n"
    "3. Mark status='done' ONLY when the CURRENT_SCREEN or step log confirms the user's goal is actually achieved.\n"
    "4. Output raw JSON ONLY — no markdown fences, no commentary."
)


def _extract_json_obj(raw: str) -> dict[str, Any]:
    txt = (raw or "").strip()
    txt = re.sub(r"^```(?:json)?\s*|\s*```$", "", txt, flags=re.I | re.S).strip()
    start = txt.find("{")
    end = txt.rfind("}")
    if start >= 0 and end > start:
        txt = txt[start : end + 1]
    try:
        obj = json.loads(txt)
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def _plan_next_step_sync(prompt: str) -> dict[str, Any]:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if api_key:
        try:
            from google import genai
            from google.genai import types

            client = genai.Client(api_key=api_key)
            for model_name in _PLANNER_MODELS:
                try:
                    resp = client.models.generate_content(
                        model=model_name,
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            system_instruction=_PLANNER_SYSTEM,
                            temperature=0.1,
                            max_output_tokens=360,
                            response_mime_type="application/json",
                        ),
                    )
                    parsed = _extract_json_obj(getattr(resp, "text", "") or "")
                    if parsed.get("status"):
                        return parsed
                except Exception as exc:
                    logger.debug("autonomous planner %s failed: %s", model_name, exc)
        except Exception as exc:
            logger.debug("autonomous planner genai init failed: %s", exc)

    # Fast Groq fallback if Gemini is unavailable
    try:
        from core.groq_client import groq_chat_sync

        raw = groq_chat_sync(
            system_prompt=_PLANNER_SYSTEM,
            user_prompt=prompt,
            max_tokens=360,
            temperature=0.1,
        )
        parsed = _extract_json_obj(raw or "")
        if parsed.get("status"):
            return parsed
    except Exception as exc:
        logger.debug("autonomous planner groq fallback failed: %s", exc)
    return {}


def _extract_current_screen(raw_result: str) -> str:
    marker = "CURRENT_SCREEN:"
    if marker in raw_result:
        return raw_result.split(marker, 1)[1].strip()
    return raw_result.strip()


async def _open_app_smart(user_id: int, app_name: str) -> tuple[bool, str]:
    from phone.android_bridge import send_command_to_phone

    ok, msg = await send_command_to_phone(
        user_id, "open_app", {"app_name": app_name, "query": app_name}, timeout_sec=12.0
    )
    if ok:
        return True, msg
    # Auto-discover obscure/unknown installed apps via InstalledAppsHelper
    ok_f, found = await send_command_to_phone(
        user_id, "find_apps", {"query": app_name}, timeout_sec=12.0
    )
    if ok_f and found:
        m = re.search(r"\b([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*){1,})\b", found)
        if m:
            pkg = m.group(1)
            ok2, msg2 = await send_command_to_phone(
                user_id, "open_app", {"package": pkg, "app_name": app_name}, timeout_sec=12.0
            )
            if ok2:
                return True, msg2
    return False, msg


async def run_autonomous_mobile_task(
    user_id: int,
    goal: str,
    *,
    app_name: str = "",
    max_steps: int = 7,
    budget_sec: float = 34.0,
) -> tuple[bool, str]:
    """Autonomously accomplish a multi-step goal inside ANY Android app via Accessibility."""
    clean_goal = (goal or "").strip()
    if not clean_goal:
        return False, "حدد المطلوب تنفيذه على الموبايل."

    from phone.android_bridge import send_command_to_phone

    deadline = time.monotonic() + max(12.0, min(budget_sec, 48.0))
    history: list[str] = []

    if (app_name or "").strip():
        ok_open, open_msg = await _open_app_smart(user_id, app_name.strip())
        if not ok_open:
            return False, open_msg or f"تعذر فتح تطبيق {app_name} على الموبايل."
        history.append(f"Opened app: {app_name.strip()}")
        await asyncio.sleep(1.3)

    ok_read, screen_text = await send_command_to_phone(user_id, "screen_read", {}, timeout_sec=12.0)
    if not ok_read:
        return False, screen_text or "تعذر قراءة شاشة الموبايل."
    if "ACCESSIBILITY_REQUIRED" in screen_text:
        return False, screen_text

    current_screen = _extract_current_screen(screen_text)
    stagnant_count = 0

    for step_idx in range(1, max(1, min(max_steps, 10)) + 1):
        if time.monotonic() >= deadline:
            break

        recovery_note = ""
        if stagnant_count >= 1:
            recovery_note = (
                "\nWARNING: The previous action did not change the screen or missed the target. "
                "Try an alternative (tap_xy using @(x,y), scroll_down, long_click, or back)."
            )

        planner_prompt = (
            f"GOAL: {clean_goal}\n"
            f"ITERATION: {step_idx}/{max_steps}\n"
            f"HISTORY:\n" + ("\n".join(history[-6:]) if history else "(none)") + "\n"
            f"{recovery_note}\n"
            f"CURRENT_SCREEN:\n{current_screen[:4500]}"
        )
        try:
            plan = await asyncio.wait_for(
                asyncio.to_thread(_plan_next_step_sync, planner_prompt),
                timeout=7.5,
            )
        except Exception:
            plan = {}

        status = str(plan.get("status") or "").strip().lower()
        reason = str(plan.get("reason") or "").strip()

        if status == "done":
            return True, reason or f"تم تنفيذ المطلوب ({clean_goal[:60]}) بنجاح ✅"
        if status == "blocked":
            return False, reason or "تعذر إكمال الخطوة الحالية على الشاشة."

        steps = plan.get("steps")
        if not isinstance(steps, list) or not steps:
            return False, reason or "لم أتمكن من تحديد الخطوة التالية على الشاشة الحالية."

        safe_steps = json.dumps(steps[:4], ensure_ascii=False)
        ok_act, act_res = await send_command_to_phone(
            user_id, "screen_automate", {"steps_json": safe_steps}, timeout_sec=16.0
        )
        if "ACCESSIBILITY_REQUIRED" in act_res:
            return False, act_res

        changed = "SCREEN_CHANGED: true" in act_res
        if not ok_act or not changed:
            stagnant_count += 1
        else:
            stagnant_count = 0

        summary_line = act_res.split("CURRENT_SCREEN:", 1)[0].strip().replace("\n", " | ")[:220]
        history.append(f"Step {step_idx}: {summary_line}")
        current_screen = _extract_current_screen(act_res)

        if stagnant_count >= 3:
            return False, "الشاشة لم تستجب بعد عدة محاولات — جرب تفتح الصفحة المطلوبة وسأكمل فوراً."

    return True, f"نفذت الخطوات المتاحة لـ «{clean_goal[:60]}» على الموبايل."
