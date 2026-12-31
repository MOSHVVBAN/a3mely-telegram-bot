"""Observe -> Understand -> Act -> Verify Streaming Execution Loop.

Implements an explicit `TaskState` state machine, loading-state settling, multimodal
observation (UIA/Accessibility + SoM screenshot), incremental streaming line execution
with stale-plan stop, evidence-based post-action verification (`verify_action_outcome`),
Freefall-derived recovery (`RecoveryTracker`), and zero false-success reporting.
"""
from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from typing import Any, Awaitable, Callable

from core.autonomous_brain import _translate_vision_steps, extract_send_signature, plan_task_roadmap_sync
from core.control_telemetry import ControlTrace, StepTrace, TaskState
from core.fast_decision_layer import (
    compute_screen_diff, infer_expected_transition, is_screen_loading,
    needs_visual_grounding, parse_structured_screen, resolve_direct_ui_action,
    verify_action_outcome, verify_done_claim,
)
from core.freefall_commands import OPEN_AGAIN_COOLDOWN_S, check_destructive_step_guard
from core.freefall_recovery import (
    SCREEN_CHANGING_OPS, IncrementalLineParser, RecoveryTracker, TurnOutcome, step_action_key,
)
from core.som_annotator import annotate_screenshot_with_som

logger = logging.getLogger("a3mely.streaming_loop")


def extract_current_screen(raw_result: str) -> str:
    return raw_result.split("CURRENT_SCREEN:", 1)[1].strip() if "CURRENT_SCREEN:" in raw_result else raw_result.strip()


async def wait_until_settled(
    read_fn: Callable[[], Awaitable[tuple[bool, str]]], avoid_marker: str, abort_ev: asyncio.Event,
    max_wait_sec: float = 2.0, poll_interval_sec: float = 0.16,
) -> tuple[bool, str]:
    deadline, last_ok, last_txt = time.monotonic() + max_wait_sec, False, ""
    while time.monotonic() < deadline:
        if abort_ev.is_set(): return False, "تم إيقاف المهمة بناءً على طلبك."
        ok, txt = await read_fn()
        last_ok, last_txt = ok, txt
        if ok and txt and (not avoid_marker or avoid_marker not in txt): return True, txt
        await asyncio.sleep(poll_interval_sec)
    return last_ok, last_txt


async def _run_replan(platform: str, goal: str, screen: str, history: list[str]) -> str:
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(plan_task_roadmap_sync, platform=platform, goal=goal, screen_text=screen, history=history, is_replan=True),
            timeout=6.0,
        )
    except Exception:
        return ""


async def _iter_stream_chunks(
    stream_fn: Callable[..., Any], prompt: str, *, image_b64: str, mime: str, platform: str, abort_ev: asyncio.Event, timeout_sec: float
):
    loop = asyncio.get_running_loop()
    q: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
    stop_flag = threading.Event()

    def _safe_put(item: tuple[str, Any]) -> None:
        if not loop.is_closed():
            try:
                loop.call_soon_threadsafe(q.put_nowait, item)
            except RuntimeError:
                pass

    def _worker() -> None:
        try:
            for chunk in stream_fn(prompt, image_b64=image_b64, mime=mime, platform=platform):
                if stop_flag.is_set(): break
                _safe_put(("chunk", chunk))
        except Exception as exc:
            _safe_put(("err", exc))
        finally:
            _safe_put(("done", None))

    threading.Thread(target=_worker, daemon=True).start()
    deadline = time.monotonic() + timeout_sec
    try:
        while not abort_ev.is_set():
            rem = deadline - time.monotonic()
            if rem <= 0:
                logger.warning("[AUTO-LLM-TIMEOUT] stream decider exceeded %.1fs without finishing", timeout_sec)
                break
            try:
                kind, val = await asyncio.wait_for(q.get(), timeout=min(rem, 0.25))
            except asyncio.TimeoutError:
                continue
            if kind == "chunk": yield str(val)
            elif kind in ("done", "err"): break
    finally:
        stop_flag.set()


async def run_streaming_ui_loop(
    *, platform: str, goal: str, read_fn: Callable[[], Awaitable[tuple[bool, str]]],
    automate_fn: Callable[[str], Awaitable[tuple[bool, str]]],
    capture_fn: Callable[[], Awaitable[tuple[bool, str, str, tuple[int, int]]]] | None,
    open_fn: Callable[[str], Awaitable[tuple[bool, str]]] | None,
    emit_progress: Callable[[str], Awaitable[None]], decide_sync_fn: Callable[..., dict[str, Any]],
    stream_chunks_fn: Callable[..., Any], use_sync_decider: bool, initial_screen: str,
    history: list[str], abort_ev: asyncio.Event, trace: ControlTrace | None = None,
    max_steps: int = 12, budget_sec: float = 65.0,
    drain_steering_fn: Callable[[], list[str]] | None = None,
) -> tuple[bool, str, TaskState]:
    deadline = time.monotonic() + max(15.0, min(budget_sec, 85.0))
    current_screen = extract_current_screen(initial_screen)
    stagnant_count, replan_used, last_typed_text, send_completed = 0, False, "", False
    done_rechecks, last_turn_ok, last_turn_verified, ever_verified = 0, True, False, False
    submitted_texts: set[str] = set()
    recent_opens: dict[str, float] = {}
    recovery = RecoveryTracker()
    is_windows = "windows" in platform.lower()
    roadmap = ""
    pending_feedback: list[str] = []
    live_steering_notes: list[str] = []

    def _set_state(st: TaskState) -> None:
        if trace: trace.set_state(st)

    async def _try_direct_tier1(idx_tag: int) -> tuple[bool, str] | None:
        nonlocal current_screen, stagnant_count
        direct = resolve_direct_ui_action(goal, current_screen)
        if direct is None: return None
        d_steps, d_reason = direct
        _set_state(TaskState.EXECUTING)
        if trace:
            trace.fast_path_tier = "direct_ui"
            trace.mark_first_action()
        t_ex = time.perf_counter()
        ok_d, res_d = await automate_fn(json.dumps(d_steps, ensure_ascii=False))
        exec_ms = (time.perf_counter() - t_ex) * 1000.0
        if "USER_ABORTED" in res_d or "USER_YIELDED" in res_d:
            abort_ev.set(); return False, res_d
        _set_state(TaskState.VERIFYING)
        after_d = extract_current_screen(res_d) or current_screen
        verified, ver_msg = verify_action_outcome(
            d_steps[0], goal, exec_ok=ok_d, before_screen=current_screen, after_screen=after_d, raw_exec_result=res_d
        )
        app_nm, els = parse_structured_screen(after_d)
        if trace:
            trace.add_step(StepTrace(
                step_idx=idx_tag, state=TaskState.VERIFYING.value, app=app_nm,
                observation_source="uia_only" if is_windows else "a11y_only",
                elements_count=len(els), selected_target=str(d_steps[0].get("target") or ""),
                selection_reason="Tier 1 deterministic UI match", action=step_action_key(d_steps[0]),
                exec_ok=ok_d, exec_summary=ver_msg, expected_transition=infer_expected_transition(d_steps[0], goal),
                actual_transition=ver_msg, verified=verified, execute_ms=round(exec_ms, 2),
            ))
        if verified:
            await emit_progress("تم التنفيذ ✅"); return True, d_reason
        current_screen = after_d
        history.append(f"Direct UI attempt unverified: {ver_msg}")
        stagnant_count = 1
        return None

    direct_res = await _try_direct_tier1(0)
    if direct_res is not None:
        return direct_res[0], direct_res[1], (TaskState.COMPLETED if direct_res[0] else TaskState.CANCELLED)

    for step_idx in range(1, max(1, min(max_steps, 14)) + 1):
        if abort_ev.is_set():
            return False, "تم إيقاف المهمة فوراً بناءً على طلبك.", TaskState.CANCELLED
        if time.monotonic() >= deadline:
            return False, f"انتهت مهلة تنفيذ «{goal[:60]}» قبل التحقق من إتمام المطلوب.", TaskState.FAILED

        if step_idx > 1 and stagnant_count == 0 and not pending_feedback:
            direct_after = await _try_direct_tier1(step_idx)
            if direct_after is not None:
                return direct_after[0], direct_after[1], (TaskState.COMPLETED if direct_after[0] else TaskState.CANCELLED)

        _set_state(TaskState.OBSERVING)
        t_obs = time.perf_counter()
        loading = is_screen_loading(current_screen)
        if loading and not abort_ev.is_set():
            await asyncio.sleep(0.30)
            ok_r, fresh_r = await read_fn()
            if ok_r and fresh_r:
                current_screen = extract_current_screen(fresh_r)
                loading = is_screen_loading(current_screen)

        if stagnant_count == 2 and not replan_used:
            _set_state(TaskState.RECOVERING)
            replan_used = True
            await emit_progress("بغيّر المسار...")
            fresh_map = await _run_replan(platform, goal, current_screen, history)
            if fresh_map:
                roadmap = fresh_map
                history.append("Re-planned strategy after stuck screen.")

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
                logger.debug("Visual capture failed: %s", exc)
        obs_ms = (time.perf_counter() - t_obs) * 1000.0
        obs_src = ("uia+vision" if img_b64 else "uia_only") if is_windows else ("a11y+vision" if img_b64 else "a11y_only")
        app_now, els_now = parse_structured_screen(current_screen)
        scr_preview = " | ".join(line.strip() for line in (current_screen or "").splitlines()[:8] if line.strip())[:260]
        logger.warning("[AUTO-TURN %d/%d] platform=%s src=%s app=%s els=%d goal=%r screen=%s", step_idx, max_steps, platform, obs_src, app_now, len(els_now), goal[:80], scr_preview)

        if drain_steering_fn is not None:
            new_notes = drain_steering_fn()
            if new_notes:
                live_steering_notes.extend(new_notes)
                history.extend(f"LIVE USER UPDATE: {n}" for n in new_notes)
                stagnant_count = 0
                await emit_progress("بطبّق تعديلك...")
        fb_block = ("\n" + "\n".join(pending_feedback) + "\n") if pending_feedback else ""
        pending_feedback.clear()
        steer_block = ("LIVE_USER_UPDATE (HIGHEST PRIORITY — adjust/use immediately):\n" + "\n".join(f"- {n}" for n in live_steering_notes[-4:]) + "\n") if live_steering_notes else ""
        roadmap_block = f"ROADMAP:\n{roadmap}\n" if roadmap else ""
        decider_prompt = (
            f"PLATFORM: {platform}\nGOAL: {goal}\n{steer_block}{roadmap_block}TURN: {step_idx}/{max_steps}\n"
            f"HISTORY:\n" + ("\n".join(history[-6:]) if history else "(none)") + f"\n{fb_block}"
            f"CURRENT_SCREEN:\n{current_screen[:3800]}"
        )

        turn_acts: list[str] = []
        turn_verbs: list[str] = []
        turn_not_run: set[str] = set()
        turn_refused: dict[str, str] = {}
        skipped_here = 0
        any_ok, any_changed, any_verified = False, False, False
        before_turn_screen = current_screen
        status, reason, say_msg, finish_after = "", "", "", False

        async def _dispatch_single(st: dict[str, Any]) -> tuple[bool, str | None]:
            nonlocal current_screen, any_ok, any_changed, any_verified, skipped_here, last_typed_text, send_completed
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
                any_ok, any_verified = True, True
                return True, "DONE_ALREADY_SENT"

            expected_tr = infer_expected_transition(step, goal)
            _set_state(TaskState.EXECUTING)
            t_ex = time.perf_counter()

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
                        max_wait_sec=2.0, poll_interval_sec=0.16 if is_windows else 0.20,
                    )
                    if ok_s and fresh_s:
                        nxt = extract_current_screen(fresh_s)
                        if compute_screen_diff(current_screen, nxt)["changed"]:
                            any_changed = True
                        current_screen = nxt
                    if ok_op:
                        any_ok, any_verified = True, True
                    return True, "STOP_STALE"

            if trace:
                trace.mark_first_action()
            await emit_progress(f"بنفّذ خطوة {step_idx}...")
            ok_act, act_res = await automate_fn(json.dumps([step], ensure_ascii=False))
            exec_ms = (time.perf_counter() - t_ex) * 1000.0
            if "USER_ABORTED" in act_res or "USER_YIELDED" in act_res:
                abort_ev.set()
                return False, f"ABORT:{act_res}"
            if "ACCESSIBILITY_REQUIRED" in act_res:
                return False, f"ABORT:{act_res}"

            _set_state(TaskState.VERIFYING)
            t_ver = time.perf_counter()
            after_scr = extract_current_screen(act_res) or current_screen
            step_verified, ver_detail = verify_action_outcome(
                step, goal, exec_ok=ok_act, before_screen=current_screen, after_screen=after_scr, raw_exec_result=act_res
            )
            ver_ms = (time.perf_counter() - t_ver) * 1000.0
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
            if step_verified:
                any_verified = True
            elif trace:
                trace.verification_failures += 1
            if step_changed:
                any_changed = True

            if trace:
                trace.add_step(StepTrace(
                    step_idx=step_idx, state=TaskState.VERIFYING.value, app=app_now,
                    observation_source=obs_src, elements_count=len(els_now), loading_detected=loading,
                    selected_target=str(step.get("target") or f"({step.get('x')},{step.get('y')})"),
                    action=akey, exec_ok=ok_act, exec_summary=act_res.split("CURRENT_SCREEN:", 1)[0].strip()[:120],
                    expected_transition=expected_tr, actual_transition=ver_detail, verified=step_verified,
                    observe_ms=round(obs_ms, 2), execute_ms=round(exec_ms, 2), verify_ms=round(ver_ms, 2),
                ))

            vis_tag = " [VISION]" if img_b64 else ""
            summary_line = act_res.split("CURRENT_SCREEN:", 1)[0].strip().replace("\n", " | ")[:220]
            logger.warning("[AUTO-EXEC %d] step=%s -> ok=%s changed=%s verified=%s res=%s", step_idx, akey, ok_act, step_changed, step_verified, summary_line)
            history.append(f"Step {step_idx}{vis_tag}: {summary_line} | VERIFY={ver_detail}")
            current_screen = after_scr
            if step_changed and op in SCREEN_CHANGING_OPS:
                return True, "STOP_STALE"
            return ok_act, None

        _set_state(TaskState.PLANNING)
        await emit_progress(f"بخطط الخطوة {step_idx}...")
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
                    timeout=16.0 if img_b64 else 12.0,
                )
            except Exception:
                plan = {}
            if trace:
                trace.llm_total_ms += (time.perf_counter() - t_llm) * 1000.0
            status = str(plan.get("status") or "").strip().lower()
            reason = str(plan.get("reason") or "").strip()
            say_msg = str(plan.get("say") or "").strip()
            finish_after = bool(plan.get("finish_after"))
            for st in (plan.get("steps") or [])[:5]:
                if abort_ev.is_set():
                    return False, "تم إيقاف المهمة فوراً بناءً على طلبك.", TaskState.CANCELLED
                _, sig = await _dispatch_single(st)
                if sig and sig.startswith("ABORT:"):
                    return False, sig[6:], TaskState.CANCELLED
                if sig == "DONE_ALREADY_SENT":
                    await emit_progress("تم التنفيذ ✅")
                    return True, reason or f"تم تنفيذ المطلوب ({goal[:60]}) بنجاح ✅", TaskState.COMPLETED
                if sig == "STOP_STALE":
                    break
        else:
            if trace:
                trace.llm_calls += 1
                trace.llm_stream_calls += 1
            parser = IncrementalLineParser(platform=platform, screen_dims=screen_dims)
            first_chunk, dispatched, stale_stopped, stale_at = True, 0, False, 0.0
            raw_chunks: list[str] = []
            async for chunk in _iter_stream_chunks(
                stream_chunks_fn, decider_prompt, image_b64=img_b64, mime=img_mime,
                platform=platform, abort_ev=abort_ev, timeout_sec=16.0 if img_b64 else 12.0,
            ):
                raw_chunks.append(chunk)
                if first_chunk:
                    first_chunk = False
                    if trace:
                        trace.llm_ttft_ms.append(round((time.perf_counter() - t_llm) * 1000.0, 2))
                new_steps = parser.feed(chunk)
                if stale_stopped:
                    if parser.status in ("done", "blocked", "replan") or (time.monotonic() - stale_at) >= 0.45:
                        break
                    continue
                for st_i, st in enumerate(new_steps):
                    if dispatched >= 5:
                        break
                    dispatched += 1
                    _, sig = await _dispatch_single(st)
                    if sig and sig.startswith("ABORT:"):
                        return False, sig[6:], TaskState.CANCELLED
                    if sig == "DONE_ALREADY_SENT":
                        await emit_progress("تم التنفيذ ✅")
                        return True, parser.reason or f"تم تنفيذ المطلوب ({goal[:60]}) بنجاح ✅", TaskState.COMPLETED
                    if sig == "STOP_STALE":
                        # Smart Action Chaining: allow click/tap -> type/clear_and_type in the same turn!
                        nxt = new_steps[st_i + 1] if (st_i + 1) < len(new_steps) else None
                        if str(st.get("op") or "") in ("click", "tap_xy") and isinstance(nxt, dict) and str(nxt.get("op") or "") in ("type", "clear_and_type"):
                            await asyncio.sleep(0.25)
                            continue
                        stale_stopped = True
                        stale_at = time.monotonic()
                        break
            flushed = parser.flush()
            if stale_stopped and flushed and str(flushed[0].get("op") or "") in ("type", "clear_and_type") and dispatched == 1:
                await asyncio.sleep(0.25)
                dispatched += 1
                _, sig = await _dispatch_single(flushed[0])
                if sig and sig.startswith("ABORT:"):
                    return False, sig[6:], TaskState.CANCELLED
            elif not stale_stopped:
                for st_i, st in enumerate(flushed):
                    if dispatched >= 5:
                        break
                    dispatched += 1
                    _, sig = await _dispatch_single(st)
                    if sig and sig.startswith("ABORT:"):
                        return False, sig[6:], TaskState.CANCELLED
                    if sig == "STOP_STALE":
                        nxt = flushed[st_i + 1] if (st_i + 1) < len(flushed) else None
                        if str(st.get("op") or "") in ("click", "tap_xy") and isinstance(nxt, dict) and str(nxt.get("op") or "") in ("type", "clear_and_type"):
                            await asyncio.sleep(0.25)
                            continue
                        break
            if trace:
                trace.llm_total_ms += (time.perf_counter() - t_llm) * 1000.0
            logger.warning("[AUTO-LLM %d] raw=%r status=%s dispatched=%d", step_idx, "".join(raw_chunks).strip()[:260], parser.status, dispatched)
            status = parser.status or ("continue" if dispatched > 0 else ("clarify" if parser.say else ""))
            reason = parser.reason or parser.say
            say_msg = parser.say
            finish_after = bool(parser.status == "done" and dispatched > 0)

        if abort_ev.is_set():
            return False, "تم إيقاف المهمة فوراً بناءً على طلبك.", TaskState.CANCELLED
        if status == "replan" and not replan_used:
            _set_state(TaskState.RECOVERING)
            replan_used = True
            fresh_map = await _run_replan(platform, goal, current_screen, history + ([f"Replan: {reason}"] if reason else []))
            if fresh_map:
                roadmap = fresh_map
                history.append("Re-planned strategy on Decider request.")
                continue
        if status == "clarify" or (say_msg and not turn_acts and status != "done"):
            return False, say_msg or reason, TaskState.NEEDS_CLARIFICATION
        if status == "blocked":
            return False, reason or "تعذر إكمال الخطوة الحالية على الشاشة.", TaskState.FAILED

        # Strict Verification Gate: NEVER enter COMPLETED without verified evidence!
        if status == "done" or (finish_after and any_ok):
            visually_confirmed_after_work = bool(status == "done" and not turn_acts and img_b64 and ever_verified)
            check_ok = (last_turn_ok or visually_confirmed_after_work) if (status == "done" and not turn_acts) else any_ok
            check_ver = (last_turn_verified or visually_confirmed_after_work) if (status == "done" and not turn_acts) else any_verified
            recheck_msg = verify_done_claim(
                goal, reason, last_turn_succeeded=check_ok, last_turn_verified=check_ver, rechecks_used=done_rechecks
            )
            if recheck_msg:
                _set_state(TaskState.RECOVERING)
                done_rechecks += 1
                stagnant_count += 1
                if trace:
                    trace.done_rechecks += 1
                pending_feedback.append(recheck_msg)
                history.append(f"Step {step_idx}: Done rejected — {recheck_msg[:110]}")
                continue
            await emit_progress("تم التنفيذ ✅")
            return True, reason or f"تم تنفيذ المطلوب ({goal[:60]}) بنجاح ✅", TaskState.COMPLETED

        if not turn_acts:
            stagnant_count += 1
            if stagnant_count < 2:
                history.append(f"Step {step_idx}: Empty decider reply — retrying with fresh observation.")
                continue
            return False, reason or "لم أتمكن من تحديد الخطوة التالية على الشاشة الحالية.", TaskState.FAILED

        last_turn_ok, last_turn_verified = any_ok, any_verified
        if any_ok and any_verified:
            ever_verified = True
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
            return False, verdict.stuck, TaskState.FAILED
        if verdict.feedback:
            _set_state(TaskState.RECOVERING)
            if trace:
                trace.recovery_events += 1
            pending_feedback.extend(verdict.feedback)
        if stagnant_count >= 3:
            return False, "الشاشة لم تستجب بعد عدة محاولات — تعذر التحقق من إتمام المطلوب.", TaskState.FAILED

    # NEVER falsely report success when max_steps is exhausted!
    return False, f"لم تكتمل المهمة «{goal[:60]}» خلال {max_steps} خطوات — يرجى المراجعة.", TaskState.FAILED
