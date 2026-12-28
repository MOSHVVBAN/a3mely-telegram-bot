"""Dual-Model Brain (Strategic Planner + Ultra-Fast Decider) for A3MELY Autonomous UI Execution.

Freefall-inspired split:
- Strategic Planner (smart model, runs ONCE at task start or ONLY when stuck/replan):
  Analyzes the goal + live screen and outputs a crisp 2-5 step roadmap.
  Skipped automatically for obvious single-step goals to save a round-trip!
- Ultra-Fast Decider (lightweight flash-lite / Groq model, runs on every UI step in <600ms):
  Executes the roadmap step-by-step against the live UI tree (or Hybrid Vision screenshot).
"""
from __future__ import annotations

import logging
import os
import re
from typing import Any

logger = logging.getLogger("a3mely.autonomous_brain")

_MULTI_STEP_CUE_RE = re.compile(
    r"(?:\b(?:و|وبعد|وبعدين|بعدين|ثم|ابحث|دور|اكتب|ابعت|أرسل|اعمل|سجل|احفظ|اختار|افتح)\b|\b(?:and|then|search|find|type|send|post|react|like|comment|login|save|select)\b)",
    re.IGNORECASE,
)

_PLANNER_ROADMAP_SYSTEM = (
    "You are the Strategic UI Planner for an autonomous device agent (Android & Windows). "
    "Given a user GOAL and CURRENT_SCREEN (plus optional failure HISTORY if re-planning), "
    "output ONLY a compact JSON object with a short, concrete 2-5 step roadmap:\n"
    '{"roadmap": ["1. ...", "2. ...", "3. ..."]}\n'
    "Rules:\n"
    "- Keep each step under 12 words, referencing actual visible UI areas when present.\n"
    "- Include bilingual Arabic<->English search fallback if the goal involves searching a contact/name/item.\n"
    "- If re-planning after a stuck step, propose a DIFFERENT navigation path (scroll, back, icon/vision_tap, menu).\n"
    "- Never repeat a completed toggle/final action.\n"
    "- Raw JSON ONLY."
)

DECIDER_SYSTEM = (
    "You are the Ultra-Fast UI Decider for an autonomous device agent (Android & Windows). "
    "Follow the ROADMAP (if provided) and pick the exact next 1-3 atomic actions from CURRENT_SCREEN "
    "(`[#N] [ROLE] label @(x,y)`).\n"
    "Output ONLY valid JSON:\n"
    "{\n"
    '  "status": "continue" | "done" | "replan" | "blocked",\n'
    '  "reason": "short Arabic summary if done/blocked/replan",\n'
    '  "steps": [ ... 1 to 3 atomic steps when status=="continue" ... ]\n'
    "}\n"
    "Allowed step ops:\n"
    '- {"op":"click","target":"#N or exact label"}\n'
    '- {"op":"long_click","target":"#N or exact label"} (reactions/context menus)\n'
    '- {"op":"type","target":"#N or hint","text":"...","submit":true|false}\n'
    '- {"op":"enter"}\n'
    '- {"op":"tap_xy","x":123,"y":456} (exact @(x,y) from CURRENT_SCREEN)\n'
    '- {"op":"vision_tap","nx":500,"ny":320} (ONLY when a live screenshot image is attached: 0..1000 center of ANY visual element)\n'
    '- {"op":"scroll_down"} | {"op":"scroll_up"} | {"op":"swipe","x1":540,"y1":1500,"x2":540,"y2":500,"ms":300}\n'
    '- {"op":"back"} | {"op":"wait","ms":800}\n'
    "CRITICAL RULES:\n"
    "1. BILINGUAL AR<->EN SEARCH: If a search shows no match in CURRENT_SCREEN, immediately re-type the transliterated spelling in the other language (or first name only).\n"
    "2. BATCH SMARTLY: Combine 1-2 obvious steps (e.g. click Search -> wait 400ms, OR type with submit:true).\n"
    "3. ADAPT & REPLAN: Prefer `#N` from CURRENT_SCREEN. If previous step failed or SCREEN_CHANGED:false, try tap_xy/vision_tap/scroll_down/back, or return status='replan' if the roadmap no longer matches the screen.\n"
    "4. SINGLE-SHOT & MESSAGE SEND GUARD: Once a toggle/final action (like, love, react, send, إرسال, add, follow, submit, save) OR typing+submitting the target message returns `OK` in HISTORY, NEVER type or click Send a second time! Immediately return `status: \"done\"`.\n"
    "5. Output raw JSON ONLY — zero markdown, zero prose."
)


def _get_planner_model_chain() -> list[str]:
    try:
        from core.agent_runtime.helpers import get_agent_model_chain

        pref = (
            os.getenv("GEMINI_PLANNER_MODEL", "").strip()
            or os.getenv("GEMINI_COMPLEX_MODEL", "gemini-4-hydrogen").strip()
            or "gemini-2.5-flash"
        )
        chain = get_agent_model_chain(pref)
        if chain:
            return list(chain[:3])
    except Exception:
        pass
    return ["gemini-2.5-flash", "gemini-2.5-flash-lite"]


def _get_fast_decider_model_chain() -> list[str]:
    try:
        from core.agent_runtime.helpers import get_agent_model_chain

        pref = (
            os.getenv("GEMINI_FAST_DECIDER_MODEL", "").strip()
            or os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()
            or "gemini-2.5-flash-lite"
        )
        chain = get_agent_model_chain(pref)
        if chain:
            return list(chain[:3])
    except Exception:
        pass
    return ["gemini-2.5-flash-lite", "gemini-2.5-flash"]


_SEND_TARGET_RE = re.compile(r"(?:send|إرسال|ارسال|ابعت|أرسل|بعت|post|نشر|تأكيد|submit)", re.IGNORECASE)


def extract_send_signature(steps: list[Any]) -> tuple[str, bool]:
    """Return `(normalized_typed_text, is_send_or_submit)` for semantic anti-repeat protection."""
    typed = ""
    is_send = False
    for st in steps:
        if not isinstance(st, dict):
            continue
        op = str(st.get("op") or "").strip().lower()
        if op == "type":
            t = str(st.get("text") or "").strip().lower()
            if len(t) >= 2:
                typed = t
            if st.get("submit") or st.get("press_enter"):
                is_send = True
        elif op in ("enter", "submit"):
            is_send = True
        elif op in ("click", "tap_xy") and _SEND_TARGET_RE.search(str(st.get("target") or "")):
            is_send = True
    return typed, is_send


def _is_ui_tree_sparse(screen_text: str) -> bool:
    """True when Accessibility/UIA tree has <3 indexed elements (games, Canvas, Electron, icon-only)."""
    return (not screen_text) or len(re.findall(r"\[#\d+\]", screen_text)) < 3


def _translate_vision_steps(steps: list[Any], platform: str, screen_dims: tuple[int, int]) -> list[Any]:
    """Convert normalized 0..1000 `vision_tap` into platform-native `tap_xy` coordinates."""
    is_android = "android" in platform.lower()
    w, h = screen_dims
    out: list[Any] = []
    for st in steps:
        if isinstance(st, dict) and str(st.get("op") or "").lower() == "vision_tap":
            nx = max(0, min(1000, int(round(float(st.get("nx", st.get("x", 500)))))))
            ny = max(0, min(1000, int(round(float(st.get("ny", st.get("y", 500)))))))
            tx, ty = (int(round(nx * w / 1000.0)), int(round(ny * h / 1000.0))) if (is_android and w > 0 and h > 0) else (nx, ny)
            out.append({"op": "tap_xy", "x": tx, "y": ty})
        else:
            out.append(st)
    return out


def _parse_mobile_screenshot(raw_msg: str) -> tuple[bool, str, str, tuple[int, int]]:
    prefix = "SCREENSHOT_B64:"
    if not raw_msg or not raw_msg.startswith(prefix):
        return False, "", "image/jpeg", (0, 0)
    parts = raw_msg[len(prefix) :].split(":", 1)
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


def should_run_strategic_planner(goal: str, initial_screen: str) -> bool:
    """Fast-First Architecture: start immediately with Ultra-Fast Decider (<600ms) to avoid upfront hesitation;
    invoke Strategic Planner ONLY on recovery/re-plan when stuck!"""
    return False


def plan_task_roadmap_sync(
    *,
    platform: str,
    goal: str,
    screen_text: str,
    history: list[str] | None = None,
    is_replan: bool = False,
) -> str:
    """Strategic Planner (smart model): returns a compact numbered roadmap string or ''."""
    from core.voice_call_vision import _extract_json_dict

    prompt = (
        f"PLATFORM: {platform}\n"
        f"MODE: {'REPLAN_RECOVERY' if is_replan else 'INITIAL_PLAN'}\n"
        f"GOAL: {goal}\n"
        f"HISTORY:\n" + ("\n".join((history or [])[-5:]) if history else "(none)") + "\n"
        f"CURRENT_SCREEN:\n{(screen_text or '')[:3200]}"
    )

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if api_key:
        try:
            from google import genai
            from google.genai import types

            client = genai.Client(api_key=api_key)
            for model_name in _get_planner_model_chain():
                try:
                    resp = client.models.generate_content(
                        model=model_name,
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            system_instruction=_PLANNER_ROADMAP_SYSTEM,
                            temperature=0.1,
                            max_output_tokens=220,
                            response_mime_type="application/json",
                        ),
                    )
                    parsed = _extract_json_dict(getattr(resp, "text", "") or "")
                    steps = parsed.get("roadmap")
                    if isinstance(steps, list) and steps:
                        lines = [str(s).strip() for s in steps[:5] if str(s).strip()]
                        if lines:
                            return "\n".join(lines)
                except Exception as exc:
                    logger.debug("strategic planner %s failed: %s", model_name, exc)
        except Exception as exc:
            logger.debug("strategic planner genai init failed: %s", exc)

    try:
        from core.groq_client import groq_chat_sync

        raw = groq_chat_sync(
            system_prompt=_PLANNER_ROADMAP_SYSTEM,
            user_prompt=prompt,
            max_tokens=220,
            temperature=0.1,
        )
        parsed = _extract_json_dict(raw or "")
        steps = parsed.get("roadmap")
        if isinstance(steps, list) and steps:
            lines = [str(s).strip() for s in steps[:5] if str(s).strip()]
            if lines:
                return "\n".join(lines)
    except Exception as exc:
        logger.debug("strategic planner groq fallback failed: %s", exc)
    return ""


def decide_next_ui_action_sync(
    prompt: str,
    *,
    image_b64: str = "",
    mime: str = "image/jpeg",
) -> dict[str, Any]:
    """Ultra-Fast Decider: executes 1-3 atomic UI actions (text-only fast path or Hybrid Vision)."""
    from core.voice_call_vision import _extract_json_dict, plan_multimodal_ui_step_sync

    if image_b64:
        vis_plan = plan_multimodal_ui_step_sync(
            prompt,
            image_b64,
            system_instruction=DECIDER_SYSTEM,
            mime=mime or "image/jpeg",
            max_output_tokens=360,
        )
        if vis_plan.get("status"):
            return vis_plan

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if api_key:
        try:
            from google import genai
            from google.genai import types

            client = genai.Client(api_key=api_key)
            for model_name in _get_fast_decider_model_chain():
                try:
                    resp = client.models.generate_content(
                        model=model_name,
                        contents=prompt,
                        config=types.GenerateContentConfig(
                            system_instruction=DECIDER_SYSTEM,
                            temperature=0.1,
                            max_output_tokens=320,
                            response_mime_type="application/json",
                        ),
                    )
                    parsed = _extract_json_dict(getattr(resp, "text", "") or "")
                    if parsed.get("status"):
                        return parsed
                except Exception as exc:
                    logger.debug("fast decider %s failed: %s", model_name, exc)
        except Exception as exc:
            logger.debug("fast decider genai init failed: %s", exc)

    try:
        from core.groq_client import groq_chat_sync

        raw = groq_chat_sync(
            system_prompt=DECIDER_SYSTEM,
            user_prompt=prompt,
            max_tokens=320,
            temperature=0.1,
        )
        parsed = _extract_json_dict(raw or "")
        if parsed.get("status"):
            return parsed
    except Exception as exc:
        logger.debug("fast decider groq fallback failed: %s", exc)
    return {}
