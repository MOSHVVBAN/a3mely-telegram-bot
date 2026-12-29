"""Streaming Incremental UI Execution Loop (Tier 1 Direct + Tier 2 Streaming + Recovery).

Separated cleanly from platform adapters (`core/autonomous_device_executor.py`) so the
streaming engine, adaptive visual gating, stale-plan cancellation, done verification,
and Freefall recovery tracker stay modular (<400 lines) and independently testable.
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from typing import Any, Awaitable, Callable

from core.autonomous_brain import (
    _translate_vision_steps,
    extract_send_signature,
    plan_task_roadmap_sync,
)
from core.control_telemetry import ControlTrace
from core.fast_decision_layer import (
    compute_screen_diff,
    needs_visual_grounding,
    resolve_direct_ui_action,
    verify_done_claim,
)
from core.freefall_commands import OPEN_AGAIN_COOLDOWN_S, check_destructive_step_guard
from core.freefall_recovery import (
    SCREEN_CHANGING_OPS,
    IncrementalLineParser,
    RecoveryTracker,
    TurnOutcome,
    step_action_key,
)
from core.som_annotator import annotate_screenshot_with_som

logger = logging.getLogger("a3mely.streaming_loop")


def extract_current_screen(raw_result: str) -> str:
    return raw_result.split("CURRENT_SCREEN:", 1)[1].strip() if "CURRENT_SCREEN:" in raw_result else raw_result.strip()


async def wait_until_settled(
    read_fn: Callable[[], Awaitable[tuple[bool, str]]],
    avoid_marker: str,
    abort_ev: asyncio.Event,
    max_wait_sec: float = 2.0,
    poll_interval_sec: float = 0.16,
) -> tuple[bool, str]:
    deadline, last_ok, last_txt = time.monotonic() + max_wait_sec, False, ""
    while time.monotonic() < deadline:
        if abort_ev.is_set():
            return False, "تم إيقاف المهمة بناءً على طلبك."
        ok, txt = await read_fn()
        last_ok, last_txt = ok, txt
        if ok and txt and (not avoid_marker or avoid_marker not in txt):
            return True, txt
        await asyncio.sleep(poll_interval_sec)
    return last_ok, last_txt


async def _run_replan(platform: str, goal: str, screen: str, history: list[str]) -> str:
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(
                plan_task_roadmap_sync,
                platform=platform,
                goal=goal,
                screen_text=screen,
                history=history,
                is_replan=True,
            ),
            timeout=6.0,
        )
    except Exception:
        return ""


async def _iter_stream_chunks(
    stream_fn: Callable[..., Any],
    prompt: str,
    *,
    image_b64: str,
    mime: str,
    platform: str,
    abort_ev: asyncio.Event,
    timeout_sec: float,
):
    """Bridge synchronous streaming generator into an async iterator with immediate cancellation."""
    loop = asyncio.get_running_loop()
    q: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
    stop_flag = threading.Event()

    def _worker() -> None:
        try:
            for chunk in stream_fn(prompt, image_b64=image_b64, mime=mime, platform=platform):
                if stop_flag.is_set():
                    break
                loop.call_soon_threadsafe(q.put_nowait, ("chunk", chunk))
        except Exception as exc:
            loop.call_soon_threadsafe(q.put_nowait, ("err", exc))
        finally:
            loop.call_soon_threadsafe(q.put_nowait, ("done", None))

    threading.Thread(target=_worker, daemon=True).start()
    deadline = time.monotonic() + timeout_sec
    try:
        while True:
            if abort_ev.is_set():
                stop_flag.set()
                break
            rem = deadline - time.monotonic()
            if rem <= 0:
                stop_flag.set()
                break
            try:
                kind, val = await asyncio.wait_for(q.get(), timeout=min(rem, 0.25))
            except asyncio.TimeoutError:
                continue
            if kind == "chunk":
                yield str(val)
            elif kind in ("done", "err"):
                break
    finally:
        stop_flag.set()


async def run_streaming_ui_loop(
    *,
    platform: str,
    goal: str,
    read_fn: Callable[[], Awaitable[tuple[bool, str]]],
    automate_fn: Callable[[str], Awaitable[tuple[bool, str]]],
    capture_fn: Callable[[], Awaitable[tuple[bool, str, str, tuple[int, int]]]] | None,
    open_fn: Callable[[str], Awaitable[tuple[bool, str]]] | None,
    emit_progress: Callable[[str], Awaitable[None]],
    decide_sync_fn: Callable[..., dict[str, Any]],
    stream_chunks_fn: Callable[..., Any],
    use_sync_decider: bool,
    initial_screen: str,
    history: list[str],
    abort_ev: asyncio.Event,
    trace: ControlTrace | None = None,
    max_steps: int = 14,
    budget_sec: float = 75.0,
) -> tuple[bool, str]:
    deadline = time.monotonic() + max(15.0, min(budget_sec, 95.0))
    current_screen = extract_current_screen(initial_screen)
    stagnant_count, replan_used, last_typed_text, send_completed = 0, False, "", False
    done_rechecks, last_turn_ok = 0, True
    submitted_texts: set[str] = set()
    recent_opens: dict[str, float] = {}
    recovery = RecoveryTracker()
    is_windows = "windows" in platform.lower()
    roadmap = ""
    pending_feedback: list[str] = []

    # Tier 1: Deterministic Direct UI Target Resolution (0 LLM, 0 screenshots, <2ms)
    direct = resolve_direct_ui_action(goal, current_screen)
    if direct is not None:
        d_steps, d_reason = direct
        if trace:
            trace.fast_path_tier = "direct_ui"
            trace.mark_first_action()
        ok_d, res_d = await automate_fn(json.dumps(d_steps, ensure_ascii=False))
        if "USER_ABORTED" in res_d or "USER_YIELDED" in res_d:
            abort_ev.set()
            return False, res_d
        if ok_d and ": OK" in res_d:
            await emit_progress("تم التنفيذ ✅")
            return True, d_reason
        current_screen = extract_current_screen(res_d) or current_screen
        history.append(f"Direct UI attempt failed: {res_d.split('CURRENT_SCREEN:', 1)[0].strip()[:120]}")
        stagnant_count = 1

    for step_idx in range(1, max(1, min(max_steps, 16)) + 1):
        if abort_ev.is_set():
            return False, "تم إيقاف المهمة فوراً بناءً على طلبك."
        if time.monotonic() >= deadline:
            break

        # Tier 1 re-check after a screen transition (e.g. popup dismissed -> target now visible!)
        if step_idx > 1 and stagnant_count == 0 and not pending_feedback:
            direct_after = resolve_direct_ui_action(goal, current_screen)
            if direct_after is not None:
                d_steps, d_reason = direct_after
                if trace:
                    trace.mark_first_action()
                ok_d, res_d = await automate_fn(json.dumps(d_steps, ensure_ascii=False))
                if "USER_ABORTED" in res_d or "USER_YIELDED" in res_d:
                    abort_ev.set()
                    return False, res_d
                if ok_d and ": OK" in res_d:
                    await emit_progress("تم التنفيذ ✅")
                    return True, d_reason
                current_screen = extract_current_screen(res_d) or current_screen

        if stagnant_count == 2 and not replan_used:
            replan_used = True
            await emit_progress("بغيّر المسار...")
            fresh_map = await _run_replan(platform, goal, current_screen, history)
            if fresh_map:
                roadmap = fresh_map
                history.append("Re-planned strategy after stuck screen.")

        # Adaptive Visual Gating: capture screenshot + SoM ONLY when actually needed
        img_b64, img_mime, screen_dims = "", "image/jpeg", (1000, 1000) if is_windows else (0, 0)
        want_vision = capture_fn is not None and needs_visual_grounding(
            current_screen, goal, stagnant_count=stagnant_count, turn_idx=step_idx
        )
        if want_vision and capture_fn is not None:
            t_cap = time.perf_counter()
            try:
                cap_ok, cap_b64, cap_mime, cap_dims = await capture_fn()
                if trace:
                    trace.capture_calls += 1
                    trace.capture_ms += (time.perf_counter() - t_cap) * 1000.0
                if cap_ok and cap_b64:
                    img_b64, img_mime, screen_dims = cap_b64, cap_mime or "image/jpeg", cap_dims
                    if current_screen:
                        t_som = time.perf_counter()
                        img_b64, _ = annotate_screenshot_with_som(
                            img_b64, current_screen, platform=platform, screen_dims=screen_dims
                        )
                        if trace:
                            trace.som_ms += (time.perf_counter() - t_som) * 1000.0
            except Exception as exc:
                logger.debug("Adaptive visual capture failed: %s", exc)

        fb_block = ("\n" + "\n".join(pending_feedback) + "\n") if pending_feedback else ""
        pending_feedback.clear()
        roadmap_block = f"ROADMAP:\n{roadmap}\n" if roadmap else ""
        decider_prompt = (
            f"PLATFORM: {platform}\nGOAL: {goal}\n{roadmap_block}TURN: {step_idx}/{max_steps}\n"
            f"HISTORY:\n" + ("\n".join(history[-6:]) if history else "(none)") + f"\n{fb_block}"
            f"CURRENT_SCREEN:\n{current_screen[:4500]}"
        )

        turn_acts: list[str] = []
        turn_verbs: list[str] = []
        turn_not_run: set[str] = set()
        turn_refused: dict[str, str] = {}
        skipped_here = 0
        any_ok = False
        any_changed = False
        before_turn_screen = current_screen
        status, reason, finish_after = "", "", False

        async def _dispatch_single(st: dict[str, Any]) -> tuple[bool, str | None]:
            nonlocal current_screen, any_ok, any_changed, skipped_here, last_typed_text, send_completed
            tr_list = _translate_vision_steps([st], platform, screen_dims)
            if not tr_list or not isinstance(tr_list[0], dict):
                return False, None
            step = tr_list[0]
            op = str(step.get("op") or "").lower()
            akey = step_action_key(step)
            turn_acts.append(akey)
            turn_verbs.append(op)

            safety_refusal = check_destructive_step_guard([step], current_screen, goal)
            if safety_refusal:
                turn_refused[akey] = safety_refusal
                turn_not_run.add(akey)
                history.append(f"Step {step_idx}: {safety_refusal}")
                return False, None

            if recovery.blocks(op, akey):
                skipped_here += 1
                turn_not_run.add(akey)
                if trace:
                    trace.blocked_repeats += 1
                return False, None

            typed_now, is_send_now = extract_send_signature([step])
            if (typed_now and typed_now in submitted_texts) or (send_completed and is_send_now):
                return True, "DONE_ALREADY_SENT"

            if op == "open" and open_fn is not None:
                open_target = str(step.get("target") or "").strip()
                open_key = open_target.lower()
                now_t = time.monotonic()
                if open_key and (now_t - recent_opens.get(open_key, 0.0)) < OPEN_AGAIN_COOLDOWN_S:
                    turn_not_run.add(akey)
                    return False, None
                if open_target:
                    recent_opens[open_key] = now_t
                    if trace:
                        trace.mark_first_action()
                    await emit_progress(f"بفتح {open_target[:26]}...")
                    ok_op, msg_op = await open_fn(open_target)
                    history.append(f"Step {step_idx}: open({open_target}) -> {'OK' if ok_op else 'FAILED'}: {msg_op[:80]}")
                    ok_s, fresh_s = await wait_until_settled(
                        read_fn, "APP: ai.vora.a3mely" if not is_windows else "", abort_ev,
                        max_wait_sec=1.8, poll_interval_sec=0.16 if is_windows else 0.20,
                    )
                    if ok_s and fresh_s:
                        nxt = extract_current_screen(fresh_s)
                        if compute_screen_diff(current_screen, nxt)["changed"]:
                            any_changed = True
                        current_screen = nxt
                    if ok_op:
                        any_ok = True
                    return True, "STOP_STALE"

            if trace:
                trace.mark_first_action()
            await emit_progress(f"بنفّذ خطوة {step_idx}...")
            ok_act, act_res = await automate_fn(json.dumps([step], ensure_ascii=False))
            if "USER_ABORTED" in act_res or "USER_YIELDED" in act_res:
                abort_ev.set()
                return False, f"ABORT:{act_res}"
            if "ACCESSIBILITY_REQUIRED" in act_res:
                return False, f"ABORT:{act_res}"

            after_scr = extract_current_screen(act_res) or current_screen
            diff = compute_screen_diff(current_screen, after_scr)
            step_changed = diff["changed"] or ("SCREEN_CHANGED: true" in act_res)
            if ok_act and ": OK" in act_res:
                any_ok = True
                if typed_now:
                    last_typed_text = typed_now
                if is_send_now:
                    if typed_now or last_typed_text:
                        submitted_texts.add(typed_now or last_typed_text)
                    send_completed = True
            if step_changed:
                any_changed = True
            vis_tag = " [VISION]" if img_b64 else ""
            summary_line = act_res.split("CURRENT_SCREEN:", 1)[0].strip().replace("\n", " | ")[:220]
            history.append(f"Step {step_idx}{vis_tag}: {summary_line}")
            current_screen = after_scr
            if step_changed and op in SCREEN_CHANGING_OPS:
                return True, "STOP_STALE"
            return ok_act, None

        t_llm = time.perf_counter()
        if use_sync_decider:
            if trace:
                trace.llm_calls += 1
            try:
                plan = await asyncio.wait_for(
                    asyncio.to_thread(
                        decide_sync_fn, decider_prompt,
                        image_b64=img_b64, mime=img_mime, platform=platform, screen_dims=screen_dims,
                    ),
                    timeout=14.0 if img_b64 else 8.0,
                )
            except Exception:
                plan = {}
            if trace:
                trace.llm_total_ms += (time.perf_counter() - t_llm) * 1000.0
            status = str(plan.get("status") or "").strip().lower()
            reason = str(plan.get("reason") or "").strip()
            finish_after = bool(plan.get("finish_after"))
            raw_steps = plan.get("steps") if isinstance(plan.get("steps"), list) else []
            for st in raw_steps[:5]:
                if abort_ev.is_set():
                    return False, "تم إيقاف المهمة فوراً بناءً على طلبك."
                _, sig = await _dispatch_single(st)
                if sig and sig.startswith("ABORT:"):
                    return False, sig[6:]
                if sig == "DONE_ALREADY_SENT":
                    await emit_progress("تم التنفيذ ✅")
                    return True, reason or f"تم تنفيذ المطلوب ({goal[:60]}) بنجاح ✅"
                if sig == "STOP_STALE":
                    break
        else:
            if trace:
                trace.llm_calls += 1
                trace.llm_stream_calls += 1
            parser = IncrementalLineParser(platform=platform, screen_dims=screen_dims)
            first_chunk, dispatched, stale_stopped = True, 0, False
            async for chunk in _iter_stream_chunks(
                stream_chunks_fn, decider_prompt, image_b64=img_b64, mime=img_mime,
                platform=platform, abort_ev=abort_ev, timeout_sec=14.0 if img_b64 else 8.0,
            ):
                if first_chunk:
                    first_chunk = False
                    if trace:
                        trace.llm_ttft_ms.append(round((time.perf_counter() - t_llm) * 1000.0, 2))
                new_steps = parser.feed(chunk)
                # After a screen-changing op, ignore any remaining stale action steps,
                # but still drain trailing `done`/`say` metadata from this turn.
                if stale_stopped:
                    if parser.status in ("done", "blocked", "replan"):
                        break
                    continue
                for st in new_steps:
                    if dispatched >= 5:
                        break
                    dispatched += 1
                    _, sig = await _dispatch_single(st)
                    if sig and sig.startswith("ABORT:"):
                        return False, sig[6:]
                    if sig == "DONE_ALREADY_SENT":
                        await emit_progress("تم التنفيذ ✅")
                        return True, parser.reason or f"تم تنفيذ المطلوب ({goal[:60]}) بنجاح ✅"
                    if sig == "STOP_STALE":
                        stale_stopped = True
                        break
            flushed = parser.flush()
            if not stale_stopped:
                for st in flushed:
                    if dispatched >= 5:
                        break
                    dispatched += 1
                    _, sig = await _dispatch_single(st)
                    if sig and sig.startswith("ABORT:"):
                        return False, sig[6:]
                    if sig == "STOP_STALE":
                        break
            if trace:
                trace.llm_total_ms += (time.perf_counter() - t_llm) * 1000.0
            status = parser.status or ("continue" if dispatched > 0 else ("done" if parser.say else ""))
            reason = parser.reason or parser.say
            finish_after = bool(parser.status == "done" and dispatched > 0)

        if abort_ev.is_set():
            return False, "تم إيقاف المهمة فوراً بناءً على طلبك."
        if status == "replan" and not replan_used:
            replan_used = True
            fresh_map = await _run_replan(platform, goal, current_screen, history + ([f"Replan: {reason}"] if reason else []))
            if fresh_map:
                roadmap = fresh_map
                history.append("Re-planned strategy on Decider request.")
                continue
        if status == "blocked":
            return False, reason or "تعذر إكمال الخطوة الحالية على الشاشة."

        if status == "done" or (finish_after and any_ok):
            check_ok = last_turn_ok if (status == "done" and not turn_acts) else any_ok
            recheck_msg = verify_done_claim(goal, reason, last_turn_succeeded=check_ok, rechecks_used=done_rechecks)
            if recheck_msg:
                done_rechecks += 1
                if trace:
                    trace.done_rechecks += 1
                pending_feedback.append(recheck_msg)
                history.append(f"Step {step_idx}: Done rejected — {recheck_msg[:100]}")
                continue
            await emit_progress("تم التنفيذ ✅")
            return True, reason or f"تم تنفيذ المطلوب ({goal[:60]}) بنجاح ✅"

        if not turn_acts:
            stagnant_count += 1
            if stagnant_count < 2:
                history.append(f"Step {step_idx}: Empty decider reply — retrying with fresh screen.")
                continue
            return False, reason or "لم أتمكن من تحديد الخطوة التالية على الشاشة الحالية."

        last_turn_ok = any_ok
        diff_turn = compute_screen_diff(before_turn_screen, current_screen)
        turn_changed = any_changed or diff_turn["changed"]
        stagnant_count = 0 if (any_ok and turn_changed) else (stagnant_count + 1)
        verdict = recovery.end_turn(
            TurnOutcome(
                acts=turn_acts, verbs=turn_verbs, changed=turn_changed,
                not_run=turn_not_run, refused=turn_refused,
                skipped_here=skipped_here, front=diff_turn["front_app"],
            )
        )
        if verdict.stuck:
            return False, verdict.stuck
        if verdict.feedback:
            if trace:
                trace.recovery_events += 1
            pending_feedback.extend(verdict.feedback)
        if stagnant_count >= 3:
            return False, "الشاشة لم تستجب بعد عدة محاولات — جرب تفتح الصفحة المطلوبة وسأكمل فوراً."

    return True, f"نفذت الخطوات المتاحة لـ «{goal[:60]}»."
