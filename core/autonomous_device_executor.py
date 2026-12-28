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
from typing import Any, Awaitable, Callable

logger = logging.getLogger("a3mely.autonomous_exec")

_PLANNER_MODELS = ("gemini-2.5-flash", "gemini-2.5-flash-lite")
_ABORT_EVENTS: dict[int, asyncio.Event] = {}


def request_abort_autonomous_task(user_id: int) -> None:
    """Immediately abort any running autonomous PC/Mobile loop for this user (<200ms)."""
    ev = _ABORT_EVENTS.get(int(user_id))
    if ev is not None:
        ev.set()


def _fresh_abort_event(user_id: int) -> asyncio.Event:
    ev = asyncio.Event()
    _ABORT_EVENTS[int(user_id)] = ev
    return ev


async def _wait_until_settled(
    read_fn: Callable[[], Awaitable[tuple[bool, str]]],
    avoid_marker: str,
    abort_ev: asyncio.Event,
    max_wait_sec: float = 2.4,
) -> tuple[bool, str]:
    """Freefall-inspired Adaptive Screen Settle: poll until target app renders instead of fixed sleep."""
    deadline = time.monotonic() + max_wait_sec
    last_ok, last_txt = False, ""
    while time.monotonic() < deadline:
        if abort_ev.is_set():
            return False, "تم إيقاف المهمة بناءً على طلبك."
        ok, txt = await read_fn()
        last_ok, last_txt = ok, txt
        if ok and txt and (not avoid_marker or avoid_marker not in txt):
            return True, txt
        await asyncio.sleep(0.32)
    return last_ok, last_txt

_PLANNER_SYSTEM = (
    "You are a brilliant, autonomous Android UI execution agent. You can operate ANY installed app — "
    "even apps you have never seen before — by reading the live CURRENT_SCREEN elements (`[#N] [BTN|EDIT|TXT] label @(x,y)`).\n"
    "Output ONLY valid JSON:\n"
    "{\n"
    '  "status": "continue" | "done" | "blocked",\n'
    '  "reason": "short Arabic summary if done or blocked",\n'
    '  "steps": [ ... 1 to 3 atomic steps when status=="continue" ... ]\n'
    "}\n"
    "Allowed step ops:\n"
    '- {"op":"click","target":"#N or exact label"}\n'
    '- {"op":"long_click","target":"#N or exact label"} (for reactions/secondary menus)\n'
    '- {"op":"type","target":"#N or hint","text":"...","submit":true|false}\n'
    '- {"op":"enter"}\n'
    '- {"op":"tap_xy","x":123,"y":456} (when element is icon-only or click failed)\n'
    '- {"op":"scroll_down"} | {"op":"scroll_up"} | {"op":"swipe","x1":540,"y1":1500,"x2":540,"y2":500,"ms":300}\n'
    '- {"op":"back"} | {"op":"wait","ms":800}\n'
    "CRITICAL INTELLIGENCE RULES:\n"
    "1. BILINGUAL ARABIC<->ENGLISH SEARCH: Users frequently speak Arabic while contacts, chats, items, or settings "
    "on their phone are saved in English (or vice versa). When searching for ANY name/contact/item: if your first search "
    "spelling shows no matching result in CURRENT_SCREEN, IMMEDIATELY re-type the transliterated spelling in the other "
    "language (and if still empty, try just the first name!) before ever giving up!\n"
    "2. BATCH SMARTLY: Combine 1-2 consecutive steps when obvious (e.g. click Search icon -> wait 400ms, OR type query with submit:true).\n"
    "3. ADAPT & RECOVER: Prefer `#N` from CURRENT_SCREEN. If a previous step had NOT_FOUND or SCREEN_CHANGED:false, "
    "NEVER repeat it — use tap_xy @(x,y), scroll_down, long_click, or back to find an alternate path.\n"
    "4. SINGLE-SHOT GUARD: Once a toggle/final action (like, love, react, send, add friend, follow, submit, save) "
    "returns `OK` in HISTORY, NEVER click it a second time! Immediately return `status: \"done\"`.\n"
    "5. Output raw JSON ONLY — zero markdown, zero prose."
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


def _get_planner_models() -> list[str]:
    try:
        from core.agent_runtime.helpers import get_agent_model_chain

        chain = get_agent_model_chain(os.getenv("GEMINI_VISION_MODEL", "gemini-3.5-flash-lite"))
        if chain:
            return list(chain[:4])
    except Exception:
        pass
    return list(_PLANNER_MODELS)


def _plan_next_step_sync(prompt: str) -> dict[str, Any]:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if api_key:
        try:
            from google import genai
            from google.genai import types

            client = genai.Client(api_key=api_key)
            for model_name in _get_planner_models():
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

    pkg_hint = ""
    try:
        from phone.tools.apps_and_sites import resolve_app_package

        pkg_hint = (await resolve_app_package(app_name) or "").strip()
    except Exception:
        pass

    params = {"label": app_name, "app_name": app_name, "query": app_name}
    if pkg_hint:
        params["package"] = pkg_hint
    ok, msg = await send_command_to_phone(user_id, "open_app", params, timeout_sec=12.0)
    if ok:
        return True, msg
    # Auto-discover obscure/unknown installed apps via InstalledAppsHelper
    ok_f, found = await send_command_to_phone(
        user_id, "find_apps", {"query": app_name}, timeout_sec=12.0
    )
    if ok_f and found:
        # Pick the first line whose app name best matches rather than a random first package
        q_low = app_name.strip().lower()
        best_pkg = ""
        for line in found.splitlines():
            m = re.search(r"\b([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*){1,})\b", line)
            if not m:
                continue
            cand_pkg = m.group(1)
            if not best_pkg:
                best_pkg = cand_pkg
            if q_low and q_low in line.lower() and "business" not in line.lower():
                best_pkg = cand_pkg
                break
        if best_pkg:
            ok2, msg2 = await send_command_to_phone(
                user_id, "open_app", {"package": best_pkg, "label": app_name}, timeout_sec=12.0
            )
            if ok2:
                return True, msg2
    return False, msg


async def _run_unified_ui_loop(
    *,
    user_id: int,
    platform: str,
    goal: str,
    read_fn: Callable[[], Awaitable[tuple[bool, str]]],
    automate_fn: Callable[[str], Awaitable[tuple[bool, str]]],
    initial_screen: str,
    history: list[str],
    abort_ev: asyncio.Event,
    max_steps: int = 7,
    budget_sec: float = 34.0,
) -> tuple[bool, str]:
    deadline = time.monotonic() + max(12.0, min(budget_sec, 48.0))
    current_screen = _extract_current_screen(initial_screen)
    stagnant_count = 0
    succeeded_step_sigs: set[str] = set()

    for step_idx in range(1, max(1, min(max_steps, 10)) + 1):
        if abort_ev.is_set():
            return False, "تم إيقاف المهمة فوراً بناءً على طلبك."
        if time.monotonic() >= deadline:
            break

        recovery_note = ""
        if stagnant_count >= 1:
            recovery_note = (
                "\nWARNING: The previous action did not change the screen or missed the target. "
                "Try an alternative (tap_xy using @(x,y), scroll_down, long_click, or back)."
            )

        planner_prompt = (
            f"PLATFORM: {platform}\n"
            f"GOAL: {goal}\n"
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

        if abort_ev.is_set():
            return False, "تم إيقاف المهمة فوراً بناءً على طلبك."

        status = str(plan.get("status") or "").strip().lower()
        reason = str(plan.get("reason") or "").strip()

        if status == "done":
            return True, reason or f"تم تنفيذ المطلوب ({goal[:60]}) بنجاح ✅"
        if status == "blocked":
            return False, reason or "تعذر إكمال الخطوة الحالية على الشاشة."

        steps = plan.get("steps")
        if not isinstance(steps, list) or not steps:
            return False, reason or "لم أتمكن من تحديد الخطوة التالية على الشاشة الحالية."

        step_sig = json.dumps(steps[:4], sort_keys=True, ensure_ascii=False)
        first_op = str((steps[0] or {}).get("op") or "").lower() if isinstance(steps[0], dict) else ""
        if step_sig in succeeded_step_sigs and first_op in ("click", "long_click", "tap_xy"):
            return True, reason or f"تم تنفيذ المطلوب ({goal[:60]}) بنجاح ✅"

        safe_steps = json.dumps(steps[:4], ensure_ascii=False)
        ok_act, act_res = await automate_fn(safe_steps)
        if "ACCESSIBILITY_REQUIRED" in act_res:
            return False, act_res

        if ok_act and ": OK" in act_res:
            succeeded_step_sigs.add(step_sig)

        changed = "SCREEN_CHANGED: true" in act_res
        stagnant_count = 0 if (ok_act and changed) else (stagnant_count + 1)

        summary_line = act_res.split("CURRENT_SCREEN:", 1)[0].strip().replace("\n", " | ")[:220]
        history.append(f"Step {step_idx}: {summary_line}")
        current_screen = _extract_current_screen(act_res)

        if stagnant_count >= 3:
            return False, "الشاشة لم تستجب بعد عدة محاولات — جرب تفتح الصفحة المطلوبة وسأكمل فوراً."

    return True, f"نفذت الخطوات المتاحة لـ «{goal[:60]}»."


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

    abort_ev = _fresh_abort_event(user_id)
    history: list[str] = []

    if (app_name or "").strip():
        ok_open, open_msg = await _open_app_smart(user_id, app_name.strip())
        if not ok_open:
            return False, open_msg or f"تعذر فتح تطبيق {app_name} على الموبايل."
        history.append(f"Opened mobile app: {app_name.strip()}")

    async def _read_mobile() -> tuple[bool, str]:
        return await send_command_to_phone(user_id, "screen_read", {}, timeout_sec=12.0)

    async def _auto_mobile(steps_json: str) -> tuple[bool, str]:
        return await send_command_to_phone(
            user_id, "screen_automate", {"steps_json": steps_json}, timeout_sec=16.0
        )

    ok_read, screen_text = await _wait_until_settled(
        _read_mobile,
        "APP: ai.vora.a3mely" if (app_name or "").strip() else "",
        abort_ev,
        max_wait_sec=2.4,
    )
    if not ok_read:
        return False, screen_text or "تعذر قراءة شاشة الموبايل."
    if "ACCESSIBILITY_REQUIRED" in screen_text:
        return False, screen_text

    return await _run_unified_ui_loop(
        user_id=user_id,
        platform="Android",
        goal=clean_goal,
        read_fn=_read_mobile,
        automate_fn=_auto_mobile,
        initial_screen=screen_text,
        history=history,
        abort_ev=abort_ev,
        max_steps=max_steps,
        budget_sec=budget_sec,
    )


async def run_autonomous_pc_task(
    user_id: int,
    goal: str,
    *,
    app_name: str = "",
    max_steps: int = 7,
    budget_sec: float = 34.0,
) -> tuple[bool, str]:
    """Autonomously accomplish a multi-step goal inside ANY Windows PC app via UI Automation."""
    clean_goal = (goal or "").strip()
    if not clean_goal:
        return False, "حدد المطلوب تنفيذه على الكمبيوتر."

    from pc.pc_bridge import send_command_to_pc

    abort_ev = _fresh_abort_event(user_id)
    history: list[str] = []

    if (app_name or "").strip():
        ok_open, open_msg, _ = await send_command_to_pc(
            user_id, "app_launch", {"query": app_name.strip(), "app_name": app_name.strip()}, timeout_sec=12.0
        )
        if not ok_open:
            return False, open_msg or f"تعذر فتح برنامج {app_name} على الكمبيوتر."
        history.append(f"Opened Windows app: {app_name.strip()}")

    async def _read_pc() -> tuple[bool, str]:
        ok, msg, _ = await send_command_to_pc(user_id, "ui_read", {}, timeout_sec=12.0)
        return ok, msg

    async def _auto_pc(steps_json: str) -> tuple[bool, str]:
        ok, msg, _ = await send_command_to_pc(user_id, "ui_automate", {"steps_json": steps_json}, timeout_sec=18.0)
        return ok, msg

    ok_read, screen_text = await _wait_until_settled(_read_pc, "", abort_ev, max_wait_sec=2.0)
    if not ok_read:
        return False, screen_text or "تعذر قراءة عناصر النافذة على الكمبيوتر."

    return await _run_unified_ui_loop(
        user_id=user_id,
        platform="Windows Desktop (UIA)",
        goal=clean_goal,
        read_fn=_read_pc,
        automate_fn=_auto_pc,
        initial_screen=screen_text,
        history=history,
        abort_ev=abort_ev,
        max_steps=max_steps,
        budget_sec=budget_sec,
    )
