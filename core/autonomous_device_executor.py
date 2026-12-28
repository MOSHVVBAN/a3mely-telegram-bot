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
    decide_next_ui_action_sync,
    plan_task_roadmap_sync,
    should_run_strategic_planner,
)

logger = logging.getLogger("a3mely.autonomous_exec")
_ABORT_EVENTS: dict[int, asyncio.Event] = {}
_PROGRESS_EMITTERS: dict[int, Callable[[str], Awaitable[None]]] = {}


def register_progress_emitter(user_id: int, fn: Callable[[str], Awaitable[None]]) -> None:
    _PROGRESS_EMITTERS[int(user_id)] = fn


def unregister_progress_emitter(user_id: int) -> None:
    _PROGRESS_EMITTERS.pop(int(user_id), None)


async def _emit_progress(user_id: int, text: str) -> None:
    fn = _PROGRESS_EMITTERS.get(int(user_id))
    if fn and text:
        try:
            await fn(text[:54])
        except Exception:
            pass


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


def _is_ui_tree_sparse(screen_text: str) -> bool:
    """True when Accessibility/UIA tree has <3 indexed elements (games, Canvas, Electron, icon-only)."""
    if not screen_text:
        return True
    return len(re.findall(r"\[#\d+\]", screen_text)) < 3


def _translate_vision_steps(
    steps: list[Any],
    platform: str,
    screen_dims: tuple[int, int],
) -> list[Any]:
    """Convert normalized 0..1000 `vision_tap` into platform-native `tap_xy` coordinates."""
    is_android = "android" in platform.lower()
    w, h = screen_dims
    out: list[Any] = []
    for st in steps:
        if isinstance(st, dict) and str(st.get("op") or "").lower() == "vision_tap":
            nx = max(0, min(1000, int(round(float(st.get("nx", st.get("x", 500)))))))
            ny = max(0, min(1000, int(round(float(st.get("ny", st.get("y", 500)))))))
            if is_android and w > 0 and h > 0:
                tx, ty = int(round(nx * w / 1000.0)), int(round(ny * h / 1000.0))
            else:
                tx, ty = nx, ny
            out.append({"op": "tap_xy", "x": tx, "y": ty})
        else:
            out.append(st)
    return out


def _parse_mobile_screenshot(raw_msg: str) -> tuple[bool, str, str, tuple[int, int]]:
    prefix = "SCREENSHOT_B64:"
    if not raw_msg or not raw_msg.startswith(prefix):
        return False, "", "image/jpeg", (0, 0)
    rest = raw_msg[len(prefix) :]
    parts = rest.split(":", 1)
    if len(parts) != 2 or not parts[1]:
        return False, "", "image/jpeg", (0, 0)
    dims = (0, 0)
    if "x" in parts[0]:
        try:
            ws, hs = parts[0].split("x", 1)
            dims = (int(ws), int(hs))
        except Exception:
            dims = (0, 0)
    return True, parts[1].strip(), "image/jpeg", dims


async def _run_unified_ui_loop(
    *,
    user_id: int,
    platform: str,
    goal: str,
    read_fn: Callable[[], Awaitable[tuple[bool, str]]],
    automate_fn: Callable[[str], Awaitable[tuple[bool, str]]],
    capture_fn: Callable[[], Awaitable[tuple[bool, str, str, tuple[int, int]]]] | None,
    initial_screen: str,
    history: list[str],
    abort_ev: asyncio.Event,
    max_steps: int = 7,
    budget_sec: float = 34.0,
) -> tuple[bool, str]:
    deadline = time.monotonic() + max(12.0, min(budget_sec, 48.0))
    current_screen = _extract_current_screen(initial_screen)
    stagnant_count = 0
    replan_used = False
    succeeded_step_sigs: set[str] = set()

    # Tier A — Strategic Planner (runs ONCE upfront for multi-step/ambiguous goals; skipped for trivial 1-step goals)
    roadmap = ""
    if should_run_strategic_planner(goal, current_screen) and not abort_ev.is_set():
        await _emit_progress(user_id, "بخطّط الخطوات...")
        try:
            roadmap = await asyncio.wait_for(
                asyncio.to_thread(
                    plan_task_roadmap_sync,
                    platform=platform,
                    goal=goal,
                    screen_text=current_screen,
                    history=history,
                    is_replan=False,
                ),
                timeout=6.0,
            )
        except Exception:
            roadmap = ""

    for step_idx in range(1, max(1, min(max_steps, 10)) + 1):
        if abort_ev.is_set():
            return False, "تم إيقاف المهمة فوراً بناءً على طلبك."
        if time.monotonic() >= deadline:
            break

        # Automatic Strategic Re-Plan if stuck twice (once per task)
        if stagnant_count == 2 and not replan_used:
            replan_used = True
            await _emit_progress(user_id, "بغيّر المسار...")
            try:
                fresh_map = await asyncio.wait_for(
                    asyncio.to_thread(
                        plan_task_roadmap_sync,
                        platform=platform,
                        goal=goal,
                        screen_text=current_screen,
                        history=history,
                        is_replan=True,
                    ),
                    timeout=6.0,
                )
                if fresh_map:
                    roadmap = fresh_map
                    history.append("Re-planned strategy after stuck screen.")
            except Exception:
                pass

        # Hybrid UI Tree + Automatic Vision Fallback:
        # Fast text-only UI tree by default; auto-capture live screenshot when tree is sparse OR step stagnated!
        img_b64, img_mime, screen_dims = "", "image/jpeg", (0, 0)
        want_vision = capture_fn is not None and (_is_ui_tree_sparse(current_screen) or stagnant_count >= 1)
        if want_vision:
            await _emit_progress(user_id, "بفحص الشاشة بصرياً...")
            try:
                cap_ok, cap_b64, cap_mime, cap_dims = await capture_fn()
                if cap_ok and cap_b64:
                    img_b64, img_mime, screen_dims = cap_b64, cap_mime or "image/jpeg", cap_dims
            except Exception as exc:
                logger.debug("hybrid vision capture failed: %s", exc)

        recovery_note = ""
        if img_b64:
            recovery_note = (
                "\nHYBRID VISION ACTIVE: A live screenshot is attached! Visually inspect the image AND CURRENT_SCREEN. "
                'If the target is an icon, canvas, or missing/unresponsive in CURRENT_SCREEN, use {"op":"vision_tap","nx":<0..1000>,"ny":<0..1000>}!'
            )
        elif stagnant_count >= 1:
            recovery_note = (
                "\nWARNING: The previous action did not change the screen or missed the target. "
                "Try an alternative (tap_xy using @(x,y), scroll_down, long_click, or back)."
            )

        roadmap_block = f"ROADMAP:\n{roadmap}\n" if roadmap else ""
        decider_prompt = (
            f"PLATFORM: {platform}\n"
            f"GOAL: {goal}\n"
            f"{roadmap_block}"
            f"ITERATION: {step_idx}/{max_steps}\n"
            f"HISTORY:\n" + ("\n".join(history[-6:]) if history else "(none)") + "\n"
            f"{recovery_note}\n"
            f"CURRENT_SCREEN:\n{current_screen[:4500]}"
        )
        # Tier B — Ultra-Fast Decider (executes each UI step in <600ms, or Hybrid Vision when attached)
        try:
            plan = await asyncio.wait_for(
                asyncio.to_thread(
                    decide_next_ui_action_sync,
                    decider_prompt,
                    image_b64=img_b64,
                    mime=img_mime,
                ),
                timeout=9.0 if img_b64 else 6.0,
            )
        except Exception:
            plan = {}

        if abort_ev.is_set():
            return False, "تم إيقاف المهمة فوراً بناءً على طلبك."

        status = str(plan.get("status") or "").strip().lower()
        reason = str(plan.get("reason") or "").strip()

        if status == "replan" and not replan_used:
            replan_used = True
            try:
                fresh_map = await asyncio.wait_for(
                    asyncio.to_thread(
                        plan_task_roadmap_sync,
                        platform=platform,
                        goal=goal,
                        screen_text=current_screen,
                        history=history + ([f"Decider requested replan: {reason}"] if reason else []),
                        is_replan=True,
                    ),
                    timeout=6.0,
                )
                if fresh_map:
                    roadmap = fresh_map
                    history.append("Re-planned strategy on Decider request.")
                    continue
            except Exception:
                pass

        if status == "done":
            await _emit_progress(user_id, "تم التنفيذ ✅")
            return True, reason or f"تم تنفيذ المطلوب ({goal[:60]}) بنجاح ✅"
        if status == "blocked":
            return False, reason or "تعذر إكمال الخطوة الحالية على الشاشة."

        steps = plan.get("steps")
        if not isinstance(steps, list) or not steps:
            return False, reason or "لم أتمكن من تحديد الخطوة التالية على الشاشة الحالية."

        translated_steps = _translate_vision_steps(steps[:4], platform, screen_dims)
        step_sig = json.dumps(translated_steps, sort_keys=True, ensure_ascii=False)
        first_op = str((translated_steps[0] or {}).get("op") or "").lower() if isinstance(translated_steps[0], dict) else ""
        if step_sig in succeeded_step_sigs and first_op in ("click", "long_click", "tap_xy"):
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

        changed = "SCREEN_CHANGED: true" in act_res
        stagnant_count = 0 if (ok_act and changed) else (stagnant_count + 1)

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
        await _emit_progress(user_id, f"بفتح {app_name.strip()}...")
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

    async def _cap_mobile() -> tuple[bool, str, str, tuple[int, int]]:
        ok_c, msg_c = await send_command_to_phone(user_id, "screen_capture", {}, timeout_sec=8.0)
        if not ok_c:
            return False, "", "image/jpeg", (0, 0)
        return _parse_mobile_screenshot(msg_c)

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
        capture_fn=_cap_mobile,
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
        await _emit_progress(user_id, f"بفتح {app_name.strip()}...")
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

    async def _cap_pc() -> tuple[bool, str, str, tuple[int, int]]:
        ok_c, _, payload = await send_command_to_pc(
            user_id, "capture_screen", {"quality": 65, "max_width": 1280}, timeout_sec=8.0
        )
        if not ok_c or not isinstance(payload, dict):
            return False, "", "image/jpeg", (0, 0)
        b64 = str(payload.get("image_b64") or "").strip()
        mime = str(payload.get("mime") or "image/jpeg")
        return bool(b64), b64, mime, (1000, 1000)

    ok_read, screen_text = await _wait_until_settled(_read_pc, "", abort_ev, max_wait_sec=2.0)
    if not ok_read:
        return False, screen_text or "تعذر قراءة عناصر النافذة على الكمبيوتر."

    return await _run_unified_ui_loop(
        user_id=user_id,
        platform="Windows Desktop (UIA)",
        goal=clean_goal,
        read_fn=_read_pc,
        automate_fn=_auto_pc,
        capture_fn=_cap_pc,
        initial_screen=screen_text,
        history=history,
        abort_ev=abort_ev,
        max_steps=max_steps,
        budget_sec=budget_sec,
    )
