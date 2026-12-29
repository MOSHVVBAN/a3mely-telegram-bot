"""Autonomous Multi-Step Mobile Goal Executor (Observe -> Plan -> Act -> Verify -> Recover).

Executes complex multi-step user goals inside ANY installed Android app (even obscure/unknown
apps) in a single tight server-side loop using live Accessibility UI trees + gesture fallbacks,
without forcing the user to micromanage individual clicks or waiting on multi-turn voice handshakes.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any, Awaitable, Callable

from core.autonomous_brain import (
    _is_ui_tree_sparse,
    _parse_mobile_screenshot,
    _translate_vision_steps,
    decide_next_ui_action_sync,
    extract_send_signature,
    plan_task_roadmap_sync,
)
from core.freefall_commands import OPEN_AGAIN_COOLDOWN_S, STILL_VERBS, check_destructive_step_guard
from core.freefall_instant import (
    is_open_only_goal,
    match_instant_command,
    open_android_app_smart as _open_app_smart,
    resolve_site_fallback_url as _resolve_site_fallback_url,
)

logger = logging.getLogger("a3mely.autonomous_exec")
_ABORT_EVENTS: dict[int, asyncio.Event] = {}
_PROGRESS_EMITTERS: dict[int, Callable[[str], Awaitable[None]]] = {}
_PC_LOCAL_RUNNERS: dict[int, Callable[[str, dict[str, Any], float], Awaitable[tuple[bool, str, dict[str, Any]]]]] = {}


def register_pc_local_runner(user_id: int, fn: Callable[[str, dict[str, Any], float], Awaitable[tuple[bool, str, dict[str, Any]]]]) -> None:
    _PC_LOCAL_RUNNERS[int(user_id)] = fn
def unregister_pc_local_runner(user_id: int) -> None: _PC_LOCAL_RUNNERS.pop(int(user_id), None)
def register_progress_emitter(user_id: int, fn: Callable[[str], Awaitable[None]]) -> None: _PROGRESS_EMITTERS[int(user_id)] = fn
def unregister_progress_emitter(user_id: int) -> None: _PROGRESS_EMITTERS.pop(int(user_id), None)
def request_abort_autonomous_task(user_id: int) -> None:
    ev = _ABORT_EVENTS.get(int(user_id))
    if ev is not None: ev.set()
def _fresh_abort_event(user_id: int) -> asyncio.Event:
    ev = asyncio.Event(); _ABORT_EVENTS[int(user_id)] = ev; return ev

async def _emit_progress(user_id: int, text: str) -> None:
    fn = _PROGRESS_EMITTERS.get(int(user_id))
    if fn and text:
        try: await fn(text[:54])
        except Exception: pass

async def _wait_until_settled(
    read_fn: Callable[[], Awaitable[tuple[bool, str]]], avoid_marker: str, abort_ev: asyncio.Event,
    max_wait_sec: float = 2.4, poll_interval_sec: float = 0.22,
) -> tuple[bool, str]:
    deadline, last_ok, last_txt = time.monotonic() + max_wait_sec, False, ""
    while time.monotonic() < deadline:
        if abort_ev.is_set(): return False, "تم إيقاف المهمة بناءً على طلبك."
        ok, txt = await read_fn()
        last_ok, last_txt = ok, txt
        if ok and txt and (not avoid_marker or avoid_marker not in txt): return True, txt
        await asyncio.sleep(poll_interval_sec)
    return last_ok, last_txt

def _extract_current_screen(raw_result: str) -> str:
    return raw_result.split("CURRENT_SCREEN:", 1)[1].strip() if "CURRENT_SCREEN:" in raw_result else raw_result.strip()


async def _run_replan(platform: str, goal: str, screen: str, history: list[str]) -> str:
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(plan_task_roadmap_sync, platform=platform, goal=goal, screen_text=screen, history=history, is_replan=True),
            timeout=6.0,
        )
    except Exception:
        return ""


async def _run_unified_ui_loop(
    *, user_id: int, platform: str, goal: str,
    read_fn: Callable[[], Awaitable[tuple[bool, str]]],
    automate_fn: Callable[[str], Awaitable[tuple[bool, str]]],
    capture_fn: Callable[[], Awaitable[tuple[bool, str, str, tuple[int, int]]]] | None,
    open_fn: Callable[[str], Awaitable[tuple[bool, str]]] | None = None,
    initial_screen: str, history: list[str], abort_ev: asyncio.Event,
    max_steps: int = 14, budget_sec: float = 75.0,
) -> tuple[bool, str]:
    deadline = time.monotonic() + max(15.0, min(budget_sec, 95.0))
    current_screen = _extract_current_screen(initial_screen)
    stagnant_count, replan_used, last_typed_text, send_completed, last_was_long_click = 0, False, "", False, False
    succeeded_step_sigs: set[str] = set()
    submitted_texts: set[str] = set()
    recent_opens: dict[str, float] = {}
    is_windows = "windows" in platform.lower()

    roadmap = ""
    for step_idx in range(1, max(1, min(max_steps, 16)) + 1):
        if abort_ev.is_set():
            return False, "تم إيقاف المهمة فوراً بناءً على طلبك."
        if time.monotonic() >= deadline:
            break

        if stagnant_count == 2 and not replan_used:
            replan_used = True
            await _emit_progress(user_id, "بغيّر المسار...")
            fresh_map = await _run_replan(platform, goal, current_screen, history)
            if fresh_map:
                roadmap = fresh_map
                history.append("Re-planned strategy after stuck screen.")

        # Smart Speed-First Visual Grounding:
        # - Windows: inline 0-hop GDI screenshot (<25ms) -> ALWAYS attach!
        # - Android (Firebase): skip heavy screenshot when UI tree is rich -> 5x faster steps (~1.2s)!
        #   Auto-attach screenshot ONLY when tree is sparse, after long_click (reaction bar), or on stagnation!
        img_b64, img_mime, screen_dims = "", "image/jpeg", (1000, 1000) if is_windows else (0, 0)
        want_vision = capture_fn is not None and (
            is_windows or last_was_long_click or _is_ui_tree_sparse(current_screen) or stagnant_count >= 1
        )
        if want_vision:
            try:
                cap_ok, cap_b64, cap_mime, cap_dims = await capture_fn()
                if cap_ok and cap_b64:
                    img_b64, img_mime, screen_dims = cap_b64, cap_mime or "image/jpeg", cap_dims
            except Exception as exc:
                logger.debug("hybrid vision capture failed: %s", exc)

        recovery_note = ""
        if stagnant_count >= 1:
            recovery_note = (
                "\nWARNING: The previous action did not change the screen or missed the target. "
                "Try a DIFFERENT approach (shortcut, click X Y on screenshot, scroll down, back, or open app)."
            )

        roadmap_block = f"ROADMAP:\n{roadmap}\n" if roadmap else ""
        decider_prompt = (
            f"PLATFORM: {platform}\n"
            f"GOAL: {goal}\n"
            f"{roadmap_block}"
            f"TURN: {step_idx}/{max_steps}\n"
            f"HISTORY:\n" + ("\n".join(history[-6:]) if history else "(none)") + "\n"
            f"{recovery_note}\n"
            f"CURRENT_SCREEN:\n{current_screen[:4500]}"
        )
        # Tier B — Freefall Ultra-Fast Line-Command Decider
        try:
            plan = await asyncio.wait_for(
                asyncio.to_thread(
                    decide_next_ui_action_sync,
                    decider_prompt,
                    image_b64=img_b64,
                    mime=img_mime,
                    platform=platform,
                    screen_dims=screen_dims,
                ),
                timeout=8.5 if img_b64 else 5.5,
            )
        except Exception:
            plan = {}

        if abort_ev.is_set():
            return False, "تم إيقاف المهمة فوراً بناءً على طلبك."

        status = str(plan.get("status") or "").strip().lower()
        reason = str(plan.get("reason") or "").strip()
        finish_after = bool(plan.get("finish_after"))

        if status == "replan" and not replan_used:
            replan_used = True
            fresh_map = await _run_replan(
                platform, goal, current_screen, history + ([f"Decider requested replan: {reason}"] if reason else [])
            )
            if fresh_map:
                roadmap = fresh_map
                history.append("Re-planned strategy on Decider request.")
                continue

        if status == "done":
            await _emit_progress(user_id, "تم التنفيذ ✅")
            return True, reason or f"تم تنفيذ المطلوب ({goal[:60]}) بنجاح ✅"
        if status == "blocked":
            return False, reason or "تعذر إكمال الخطوة الحالية على الشاشة."

        steps = plan.get("steps")
        if not isinstance(steps, list) or not steps:
            return False, reason or "لم أتمكن من تحديد الخطوة التالية على الشاشة الحالية."

        translated_steps = _translate_vision_steps(steps[:5], platform, screen_dims)
        safety_refusal = check_destructive_step_guard(translated_steps, current_screen, goal)
        if safety_refusal:
            history.append(f"Step {step_idx}: {safety_refusal}")
            stagnant_count += 1; continue

        # Freefall inline `open "AppName"` handling + 30s anti-reopen cooldown
        if (
            open_fn is not None
            and len(translated_steps) >= 1
            and isinstance(translated_steps[0], dict)
            and str(translated_steps[0].get("op") or "").lower() == "open"
        ):
            open_target = str(translated_steps[0].get("target") or "").strip()
            open_key = open_target.lower()
            now_t = time.monotonic()
            if open_key and (now_t - recent_opens.get(open_key, 0.0)) < OPEN_AGAIN_COOLDOWN_S:
                history.append(f"Skipped duplicate open({open_target}) — already opened recently.")
                translated_steps = translated_steps[1:]
                if not translated_steps:
                    continue
            elif open_target:
                recent_opens[open_key] = now_t
                await _emit_progress(user_id, f"بفتح {open_target[:26]}...")
                ok_op, msg_op = await open_fn(open_target)
                history.append(f"Step {step_idx}: open({open_target}) -> {'OK' if ok_op else 'FAILED'}: {msg_op[:80]}")
                ok_s, fresh_s = await _wait_until_settled(
                    read_fn,
                    "APP: ai.vora.a3mely" if not is_windows else "",
                    abort_ev,
                    max_wait_sec=2.0,
                    poll_interval_sec=0.18 if is_windows else 0.25,
                )
                if ok_s and fresh_s:
                    current_screen = _extract_current_screen(fresh_s)
                    stagnant_count = 0
                if finish_after and ok_op and len(translated_steps) == 1:
                    await _emit_progress(user_id, "تم التنفيذ ✅")
                    return True, reason or f"تم فتح {open_target} بنجاح ✅"
                translated_steps = translated_steps[1:]
                if not translated_steps:
                    continue

        step_sig = json.dumps(translated_steps, sort_keys=True, ensure_ascii=False)
        first_op = str((translated_steps[0] or {}).get("op") or "").lower() if isinstance(translated_steps[0], dict) else ""
        typed_now, is_send_now = extract_send_signature(translated_steps)
        if (
            (step_sig in succeeded_step_sigs and first_op in ("click", "long_click", "tap_xy", "type", "enter"))
            or (typed_now and typed_now in submitted_texts)
            or (send_completed and is_send_now)
        ):
            await _emit_progress(user_id, "تم التنفيذ ✅")
            return True, reason or f"تم تنفيذ المطلوب ({goal[:60]}) بنجاح ✅"

        await _emit_progress(user_id, f"بنفّذ خطوة {step_idx}...")
        safe_steps = json.dumps(translated_steps, ensure_ascii=False)
        ok_act, act_res = await automate_fn(safe_steps)
        if "USER_ABORTED" in act_res or "USER_YIELDED" in act_res:
            abort_ev.set()
            return False, act_res
        if "ACCESSIBILITY_REQUIRED" in act_res:
            return False, act_res

        if ok_act and ": OK" in act_res:
            succeeded_step_sigs.add(step_sig)
            if typed_now:
                last_typed_text = typed_now
            if is_send_now:
                if typed_now:
                    submitted_texts.add(typed_now)
                elif last_typed_text:
                    submitted_texts.add(last_typed_text)
                send_completed = True
            if finish_after:
                await _emit_progress(user_id, "تم التنفيذ ✅")
                return True, reason or f"تم تنفيذ المطلوب ({goal[:60]}) بنجاح ✅"

        changed = "SCREEN_CHANGED: true" in act_res
        acted_pointer = any(
            isinstance(st, dict) and str(st.get("op") or "").lower() in STILL_VERBS
            for st in translated_steps
        )
        last_was_long_click = any(
            isinstance(st, dict) and str(st.get("op") or "").lower() in ("long_click", "long_xy")
            for st in translated_steps
        )
        stagnant_count = 0 if (ok_act and (changed or not acted_pointer)) else (stagnant_count + 1)

        vis_tag = " [VISION]" if img_b64 else ""
        summary_line = act_res.split("CURRENT_SCREEN:", 1)[0].strip().replace("\n", " | ")[:220]
        history.append(f"Step {step_idx}{vis_tag}: {summary_line}")
        current_screen = _extract_current_screen(act_res)

        if stagnant_count >= 3:
            return False, "الشاشة لم تستجب بعد عدة محاولات — جرب تفتح الصفحة المطلوبة وسأكمل فوراً."

    return True, f"نفذت الخطوات المتاحة لـ «{goal[:60]}»."


async def run_autonomous_mobile_task(
    user_id: int,
    goal: str,
    *,
    app_name: str = "",
    max_steps: int = 14,
    budget_sec: float = 75.0,
) -> tuple[bool, str]:
    """Autonomously accomplish a multi-step goal inside ANY Android app via Accessibility."""
    clean_goal = (goal or "").strip()
    if not clean_goal:
        return False, "حدد المطلوب تنفيذه على الموبايل."

    from phone.android_bridge import send_command_to_phone

    abort_ev = _fresh_abort_event(user_id)
    history: list[str] = []

    if not (app_name or "").strip():
        instant = match_instant_command(clean_goal, "Android")
        if instant is not None:
            ok_i, res_i = await send_command_to_phone(
                user_id, "screen_automate", {"steps_json": json.dumps(instant[0], ensure_ascii=False)}, timeout_sec=10.0
            )
            if ok_i:
                return True, f"{instant[1]} ✅"
            if "ACCESSIBILITY_REQUIRED" in res_i:
                return False, res_i

    prefetched_screen = ""
    if (app_name or "").strip():
        target_app = app_name.strip()
        await _emit_progress(user_id, f"بفتح {target_app}...")
        want_open_only = is_open_only_goal(clean_goal, target_app)
        ok_open, open_msg = await _open_app_smart(user_id, target_app, also_read=(not want_open_only))
        if not ok_open:
            fallback_url = _resolve_site_fallback_url(target_app)
            if fallback_url:
                ok_u, msg_u = await send_command_to_phone(user_id, "open_url", {"url": fallback_url}, timeout_sec=10.0)
                if ok_u:
                    ok_open, open_msg = True, msg_u
                    history.append(f"Opened website on mobile: {fallback_url}")
                    await asyncio.sleep(0.9)
            if not ok_open:
                return False, open_msg or f"تعذر فتح {target_app} على الموبايل."
        else:
            history.append(f"Opened mobile app: {target_app}")
            if "ELEMENTS:" in (open_msg or ""):
                prefetched_screen = open_msg
        if want_open_only:
            await _emit_progress(user_id, "")
            return True, f"تم فتح {target_app} ✅"

    async def _read_mobile() -> tuple[bool, str]:
        return await send_command_to_phone(user_id, "screen_read", {}, timeout_sec=12.0)

    async def _auto_mobile(steps_json: str) -> tuple[bool, str]:
        return await send_command_to_phone(
            user_id, "screen_automate", {"steps_json": steps_json}, timeout_sec=16.0
        )

    async def _cap_mobile() -> tuple[bool, str, str, tuple[int, int]]:
        ok_c, msg_c = await send_command_to_phone(user_id, "screen_capture", {}, timeout_sec=8.0)
        if not ok_c:
            return False, "", "image/jpeg", (0, 0)
        return _parse_mobile_screenshot(msg_c)

    if prefetched_screen:
        ok_read, screen_text = True, prefetched_screen
    else:
        ok_read, screen_text = await _wait_until_settled(
            _read_mobile,
            "APP: ai.vora.a3mely" if (app_name or "").strip() else "",
            abort_ev,
            max_wait_sec=2.0,
        )
    if not ok_read:
        return False, screen_text or "تعذر قراءة شاشة الموبايل."
    if "ACCESSIBILITY_REQUIRED" in screen_text:
        return False, screen_text

    async def _open_mobile(target: str) -> tuple[bool, str]:
        if target.startswith(("http://", "https://")):
            return await send_command_to_phone(user_id, "open_url", {"url": target}, timeout_sec=10.0)
        return await _open_app_smart(user_id, target)

    return await _run_unified_ui_loop(
        user_id=user_id,
        platform="Android",
        goal=clean_goal,
        read_fn=_read_mobile,
        automate_fn=_auto_mobile,
        capture_fn=_cap_mobile,
        open_fn=_open_mobile,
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
    max_steps: int = 14,
    budget_sec: float = 75.0,
) -> tuple[bool, str]:
    """Autonomously accomplish a multi-step goal inside ANY Windows PC app via UI Automation."""
    clean_goal = (goal or "").strip()
    if not clean_goal:
        return False, "حدد المطلوب تنفيذه على الكمبيوتر."

    from pc.pc_bridge import send_command_to_pc

    local_pc = _PC_LOCAL_RUNNERS.get(int(user_id))

    async def _pc_exec(act_name: str, params: dict[str, Any], timeout_sec: float) -> tuple[bool, str, dict[str, Any]]:
        if local_pc is not None:
            return await local_pc(act_name, params, timeout_sec)
        ok_r, msg_r, pay_r = await send_command_to_pc(user_id, act_name, params, timeout_sec=timeout_sec)
        return ok_r, msg_r, pay_r if isinstance(pay_r, dict) else {}

    abort_ev = _fresh_abort_event(user_id)
    history: list[str] = []
    inline_frame: list[str] = ["", "image/jpeg"]

    if not (app_name or "").strip():
        instant = match_instant_command(clean_goal, "Windows Desktop (UIA)")
        if instant is not None:
            ok_i, _, _ = await _pc_exec("ui_automate", {"steps_json": json.dumps(instant[0], ensure_ascii=False)}, 8.0)
            if ok_i:
                return True, f"{instant[1]} ✅"

    if (app_name or "").strip():
        target_app = app_name.strip()
        await _emit_progress(user_id, f"بفتح {target_app}...")
        ok_open, open_msg, _ = await _pc_exec("app_launch", {"query": target_app, "app_name": target_app}, 10.0)
        if not ok_open:
            # Universal Website Fallback: Gemini, ChatGPT, Claude, YouTube, Gmail, GitHub, etc.
            fallback_url = _resolve_site_fallback_url(target_app)
            if fallback_url:
                ok_u, msg_u, _ = await _pc_exec("web_open", {"url": fallback_url}, 10.0)
                if ok_u:
                    ok_open, open_msg = True, msg_u
                    history.append(f"Opened website in browser: {fallback_url}")
                    await asyncio.sleep(1.3)
            if not ok_open:
                return False, open_msg or f"تعذر فتح {target_app} على الكمبيوتر."
        else:
            history.append(f"Opened Windows app: {target_app}")
        if is_open_only_goal(clean_goal, target_app):
            await _emit_progress(user_id, "")
            return True, f"تم فتح {target_app} ✅"

    def _stash_inline(pay: dict[str, Any]) -> None:
        b64 = str((pay or {}).get("image_b64") or "").strip()
        if b64:
            inline_frame[0], inline_frame[1] = b64, str((pay or {}).get("mime") or "image/jpeg")

    async def _read_pc() -> tuple[bool, str]:
        ok, msg, pay = await _pc_exec("ui_read", {}, 10.0)
        _stash_inline(pay)
        return ok, msg

    async def _auto_pc(steps_json: str) -> tuple[bool, str]:
        ok, msg, pay = await _pc_exec("ui_automate", {"steps_json": steps_json}, 16.0)
        _stash_inline(pay)
        return ok, msg

    async def _cap_pc() -> tuple[bool, str, str, tuple[int, int]]:
        if inline_frame[0]:
            b64, mime = inline_frame[0], inline_frame[1]
            inline_frame[0] = ""
            return True, b64, mime, (1000, 1000)
        ok_c, _, payload = await _pc_exec("capture_screen", {"quality": 62, "max_width": 1280}, 8.0)
        b64 = str((payload or {}).get("image_b64") or "").strip()
        return bool(ok_c and b64), b64, str((payload or {}).get("mime") or "image/jpeg"), (1000, 1000)

    async def _open_pc(target: str) -> tuple[bool, str]:
        if target.startswith(("http://", "https://")):
            ok_u, msg_u, _ = await _pc_exec("web_open", {"url": target}, 10.0)
            return ok_u, msg_u
        ok_a, msg_a, _ = await _pc_exec("app_launch", {"query": target, "app_name": target}, 10.0)
        if not ok_a:
            fb_url = _resolve_site_fallback_url(target)
            if fb_url:
                ok_u, msg_u, _ = await _pc_exec("web_open", {"url": fb_url}, 10.0)
                return ok_u, msg_u
        return ok_a, msg_a

    ok_read, screen_text = await _wait_until_settled(_read_pc, "", abort_ev, max_wait_sec=1.8, poll_interval_sec=0.18)
    if not ok_read:
        return False, screen_text or "تعذر قراءة عناصر النافذة على الكمبيوتر."

    return await _run_unified_ui_loop(
        user_id=user_id,
        platform="Windows Desktop (UIA)",
        goal=clean_goal,
        read_fn=_read_pc,
        automate_fn=_auto_pc,
        capture_fn=_cap_pc,
        open_fn=_open_pc,
        initial_screen=screen_text,
        history=history,
        abort_ev=abort_ev,
        max_steps=max_steps,
        budget_sec=budget_sec,
    )
