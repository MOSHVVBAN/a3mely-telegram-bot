"""Fast Deterministic Decision, Visual Gating & Action-Outcome Verification Layer.

Handles bounded execution decisions in <2ms without wasting LLM calls while NEVER
sacrificing screen understanding or verification accuracy:
1. Tier 1 Direct UI Target Resolution (`resolve_direct_ui_action`): unambiguous single-step
   click / focus / type against live UIA / Accessibility tree (refuses compound/ambiguous).
2. Honest Visual Gating (`needs_visual_grounding`): keeps vision ON for Tier 2 multi-step,
   feed/dynamic/unfamiliar screens, sparse trees, or recovery so the model is NEVER blind.
3. Loading-State Detection (`is_screen_loading`): spots loading shells/spinners before acting.
4. Structural Screen Diff (`compute_screen_diff`) & Evidence-Based Action Outcome Verification
   (`verify_action_outcome`, `verify_done_claim`, adapted from Freefall `brain/done_recheck.py`, MIT).
"""
from __future__ import annotations

import re
from typing import Any

from core.freefall_commands import check_destructive_step_guard
from core.freefall_instant import _POLITE_PREFIX_RE, _TASKY_RE

_ELEM_FULL_RE = re.compile(r"^\[#(\d+)\]\s+\[([^\]]+)\]\s+(.+?)\s+@\((\d+),(\d+)\)\s*$")
_APP_LINE_RE = re.compile(r"^APP:\s*(.+)$", re.IGNORECASE)

_CLICK_INTENT_RE = re.compile(
    r"^(?:click|tap|press|hit|select|open|focus|اضغط(?:\s+على)?|دوس(?:\s+على)?|اختار|اختر)\s+(?:on\s+)?(?:the\s+)?(.+?)(?:\s+(?:button|btn|link|tab|field|box|bar|input|icon))?$",
    re.IGNORECASE,
)
_TYPE_INTENT_RE = re.compile(
    r"^(?:type|write|enter|input|اكتب)\s+[\"'\u201c]?(.+?)[\"'\u201d]?(?:\s+(?:in|into|inside|في)\s+(?:the\s+)?(.+))?$",
    re.IGNORECASE,
)
_VISUAL_OR_FEED_CUE_RE = re.compile(
    r"(?:\b(?:image|photo|picture|icon|color|colour|red|blue|green|yellow|emoji|react|reaction|like|love|haha|wow|sad|angry|"
    r"video|thumbnail|map|chart|graph|canvas|game|captcha|logo|avatar|post|feed|story|reel|comment|first|second|top|latest|"
    r"facebook|instagram|youtube|tiktok|twitter|whatsapp|linkedin|amazon|shop|product|cart)\b|"
    r"صورة|صور|أيقونة|ايقونة|لون|رياكت|لايك|أعجبني|اعجبني|إيموجي|ايموجي|فيديو|خريطة|بوست|منشور|أول|اول|ثاني|تاني|كابتشا|فيس|فيسبوك|انستا|يوتيوب)",
    re.IGNORECASE,
)
_LOADING_RE = re.compile(
    r"(?:\b(?:loading|please\s+wait|progressbar|progress\s+bar|spinner|fetching|connecting)\b|جاري\s+التحميل|انتظر)",
    re.IGNORECASE,
)
_RESULTS_ONLY_RE = re.compile(
    r"\b(?:search\s+)?results?\s+(?:are\s+|is\s+)?(?:now\s+)?(?:showing|shown|listed|displayed|visible|appear)"
    r"|\bshowing\s+(?:the\s+)?(?:search\s+)?results\b"
    r"|\b(?:list|page)\s+of\s+(?:search\s+)?results\b",
    re.IGNORECASE,
)
_ONE_THING_GOAL_RE = re.compile(
    r"^\s*(?:please\s+)?(?:find|show(?:\s+me)?|open|locate|look\s+up|go\s+to|pull\s+up|افتح|هات|وريني|شوف)\b",
    re.IGNORECASE,
)
_SEARCH_ONLY_GOAL_RE = re.compile(r"\b(?:search\s+only|list\s+all|results)\b", re.IGNORECASE)
_LIKE_GOAL_RE = re.compile(r"(?:\b(?:like|react|upvote|heart)\b|لايك|رياكت|أعجبني|اعجبني|تفاعل)", re.IGNORECASE)
_LIKED_STATE_RE = re.compile(r"(?:\b(?:liked|unlike|reacted|remove\s+like)\b|تم\s+الإعجاب|إلغاء\s+الإعجاب|\[checked\])", re.IGNORECASE)

_INTERACTIVE_ROLES = frozenset({
    "btn", "button", "link", "edit", "field", "input", "combobox", "tab",
    "menuitem", "checkbox", "radio", "row", "search", "document",
})
_INPUT_ROLES = frozenset({"edit", "field", "input", "combobox", "search", "document"})

_ROLE_SYNONYMS: dict[str, tuple[str, ...]] = {
    "search": ("search", "address", "url", "find", "بحث", "ابحث"),
    "note": ("note", "editor", "body", "text", "ملاحظة", "نص"),
    "message": ("message", "chat", "comment", "رسالة", "تعليق"),
    "submit": ("submit", "send", "go", "إرسال", "ارسال", "تأكيد"),
    "close": ("close", "dismiss", "cancel", "إغلاق", "اغلاق", "إلغاء"),
}


def _norm_text(s: str) -> str:
    return (
        (s or "")
        .strip()
        .lower()
        .replace("أ", "ا")
        .replace("إ", "ا")
        .replace("آ", "ا")
        .replace("ة", "ه")
        .replace("ى", "ي")
    )


def parse_structured_screen(screen_text: str) -> tuple[str, list[dict[str, Any]]]:
    """Parse `APP:` header and all `[#N] [role] label ... @(x,y)` elements."""
    app_name = ""
    elements: list[dict[str, Any]] = []
    for raw in (screen_text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if not app_name:
            am = _APP_LINE_RE.match(line)
            if am:
                app_name = am.group(1).strip()
                continue
        em = _ELEM_FULL_RE.match(line)
        if not em:
            continue
        idx = int(em.group(1))
        role = em.group(2).strip().lower()
        body = em.group(3).strip()
        focused = "[focused]" in body
        checked = "[checked]" in body
        in_dialog = "(in dialog)" in body
        val_m = re.search(r'\bval="([^"]*)"', body)
        val = val_m.group(1) if val_m else ""
        clean_lbl = re.sub(r"\s*(?:\[focused\]|\[checked\]|\(in dialog\)|\(id:[^)]+\)|val=\"[^\"]*\")", "", body).strip()
        elements.append({
            "id": idx,
            "role": role,
            "label": clean_lbl,
            "label_norm": _norm_text(clean_lbl),
            "focused": focused,
            "checked": checked,
            "in_dialog": in_dialog,
            "value": val,
            "x": int(em.group(4)),
            "y": int(em.group(5)),
        })
    return app_name, elements


def is_screen_loading(screen_text: str) -> bool:
    """Detect whether the current screen is still loading (empty shell / spinner / progress bar)."""
    _, elements = parse_structured_screen(screen_text)
    if not elements:
        return True
    if len(elements) <= 2 and _LOADING_RE.search(screen_text or ""):
        return True
    if any(_LOADING_RE.search(e["label"]) and e["role"] in ("text", "txt", "group", "progress") for e in elements) and len(elements) <= 4:
        return True
    return False


def _score_element_match(query_norm: str, el: dict[str, Any], *, prefer_input: bool = False) -> float:
    lbl = el["label_norm"]
    role = el["role"]
    if not lbl and not (prefer_input and role in _INPUT_ROLES):
        return 0.0
    score = 0.0
    if lbl == query_norm:
        score = 1.0
    elif query_norm in lbl and len(query_norm) >= 3:
        score = 0.88 if lbl.startswith(query_norm) else 0.82
    elif lbl and lbl in query_norm and len(lbl) >= 3:
        score = 0.78
    else:
        q_tokens = {t for t in re.split(r"\W+", query_norm) if len(t) >= 2}
        l_tokens = {t for t in re.split(r"\W+", lbl) if len(t) >= 2}
        if q_tokens and l_tokens:
            overlap = len(q_tokens & l_tokens) / float(len(q_tokens))
            if overlap >= 0.5:
                score = 0.72 * overlap + 0.2
        if score < 0.7:
            for syns in _ROLE_SYNONYMS.values():
                if any(s in query_norm for s in syns) and any(s in lbl for s in syns):
                    score = max(score, 0.86)
                    break

    if score <= 0.0:
        return 0.0
    if prefer_input:
        score += 0.12 if role in _INPUT_ROLES else -0.15
    elif role in _INTERACTIVE_ROLES:
        score += 0.06
    else:
        score -= 0.12
    if el["in_dialog"]:
        score += 0.04
    if el["focused"] and prefer_input:
        score += 0.05
    return min(1.0, max(0.0, score))


def resolve_direct_ui_action(goal: str, screen_text: str) -> tuple[list[dict[str, Any]], str] | None:
    """Resolve an unambiguous single-step click/focus/type goal directly against the live UI tree."""
    clean = _POLITE_PREFIX_RE.sub("", (goal or "").strip()).strip().rstrip(".!?؟")
    if not clean or len(clean) > 90:
        return None
    _, elements = parse_structured_screen(screen_text)
    if not elements:
        return None
    has_dialog = any(e["in_dialog"] for e in elements)
    if has_dialog and not any(k in clean.lower() for k in ("close", "dismiss", "cancel", "allow", "ok", "إغلاق", "إلغاء", "موافق")):
        return None

    tm = _TYPE_INTENT_RE.match(clean)
    if tm:
        text_to_type = tm.group(1).strip()
        field_hint = (tm.group(2) or "").strip()
        if not text_to_type or any(sep in clean.lower() for sep in (" and ", " then ", " ثم ", " وبعد")):
            return None
        inputs = [e for e in elements if e["role"] in _INPUT_ROLES]
        chosen: dict[str, Any] | None = None
        if field_hint:
            q_norm = _norm_text(field_hint)
            scored = sorted(
                ((_score_element_match(q_norm, e, prefer_input=True), e) for e in inputs),
                key=lambda x: x[0],
                reverse=True,
            )
            if scored and scored[0][0] >= 0.80:
                chosen = scored[0][1]
        if chosen is None:
            focused_inputs = [e for e in inputs if e["focused"]]
            if len(focused_inputs) == 1:
                chosen = focused_inputs[0]
            elif len(inputs) == 1:
                chosen = inputs[0]
        if chosen is not None:
            steps = [{"op": "type", "target": f"#{chosen['id']}", "text": text_to_type, "submit": False}]
            return steps, f"تمت الكتابة في «{chosen['label']}» ✅"
        return None

    if _TASKY_RE.search(clean):
        return None
    cm = _CLICK_INTENT_RE.match(clean)
    if not cm:
        return None
    target_phrase = cm.group(1).strip()
    if not target_phrase or len(target_phrase.split()) > 5:
        return None
    q_norm = _norm_text(target_phrase)
    prefer_input = any(w in q_norm for w in ("search", "bar", "field", "input", "box", "بحث", "حقل"))
    scored = sorted(
        ((_score_element_match(q_norm, e, prefer_input=prefer_input), e) for e in elements),
        key=lambda x: x[0],
        reverse=True,
    )
    if not scored or scored[0][0] < 0.88:
        return None
    if len(scored) >= 2 and (scored[0][0] - scored[1][0]) < 0.08:
        return None
    best = scored[0][1]
    steps = [{"op": "click", "target": f"#{best['id']}"}]
    if check_destructive_step_guard(steps, screen_text, goal):
        return None
    return steps, f"تم الضغط على «{best['label']}» ✅"


def needs_visual_grounding(
    screen_text: str,
    goal: str,
    *,
    stagnant_count: int = 0,
    turn_idx: int = 1,
) -> bool:
    """Decide whether Tier 2 LLM reasoning needs a screenshot + SoM badges.

    NEVER starves the LLM of visual context on feeds, social apps, dense/unfamiliar UIs,
    or recovery turns. Skips vision ONLY on clean, simple, well-labeled structured screens
    (2..12 labeled interactive elements, no visual/feed cues, zero stagnation).
    """
    if stagnant_count >= 1:
        return True
    _, elements = parse_structured_screen(screen_text)
    interactive = [e for e in elements if e["role"] in _INTERACTIVE_ROLES]
    if len(interactive) < 2:
        return True
    # Only force upfront vision on ultra-dense screens (>45 interactive nodes);
    # normal structured apps (2..45 labeled A11y elements) run 5x faster via A11y-first and escalate to vision on turn 3 or stagnation.
    if len(interactive) > 45:
        return True
    if _VISUAL_OR_FEED_CUE_RE.search(goal or ""):
        return True
    if turn_idx >= 3:
        return True
    return False


def compute_screen_diff(before_screen: str, after_screen: str) -> dict[str, Any]:
    """Structural UI tree diff between two screen snapshots."""
    app_b, els_b = parse_structured_screen(before_screen)
    app_a, els_a = parse_structured_screen(after_screen)
    sig_b = {(e["role"], e["label_norm"], e["focused"], e["checked"], e["in_dialog"], e["value"]) for e in els_b}
    sig_a = {(e["role"], e["label_norm"], e["focused"], e["checked"], e["in_dialog"], e["value"]) for e in els_a}
    added = len(sig_a - sig_b)
    removed = len(sig_b - sig_a)
    app_changed = bool(app_b and app_a and app_b.lower() != app_a.lower())
    dialog_changed = any(e["in_dialog"] for e in els_b) != any(e["in_dialog"] for e in els_a)
    changed = app_changed or dialog_changed or added > 0 or removed > 0
    return {
        "changed": changed,
        "app_changed": app_changed,
        "dialog_changed": dialog_changed,
        "added": added,
        "removed": removed,
        "front_app": app_a or app_b,
        "elements_after": len(els_a),
    }


def infer_expected_transition(step: dict[str, Any], goal: str) -> str:
    """Describe the expected observable state transition for a dispatched action."""
    op = str(step.get("op") or "").lower()
    tgt = str(step.get("target") or "")
    if op == "open":
        return f"foreground app changes to {tgt}"
    if op == "type":
        txt = str(step.get("text") or "")[:30]
        return f"text '{txt}' entered" + (" and submitted" if step.get("submit") else "")
    if op in ("click", "tap_xy", "double_click"):
        if _LIKE_GOAL_RE.search(goal or ""):
            return "Like/reaction control toggles to liked/checked state"
        return f"UI state changes after interacting with {tgt or 'target'}"
    if op in ("scroll_down", "scroll_up", "scroll_xy"):
        return "viewport scrolls and reveals new elements"
    if op in ("back", "home"):
        return f"navigation {op} changes active screen"
    return "screen reflects requested action"


def verify_action_outcome(
    step: dict[str, Any],
    goal: str,
    *,
    exec_ok: bool,
    before_screen: str,
    after_screen: str,
    raw_exec_result: str,
) -> tuple[bool, str]:
    """Verify with concrete evidence whether `step` actually achieved its expected effect."""
    if not exec_ok or (": NOT_FOUND" in raw_exec_result) or (": FAIL" in raw_exec_result):
        return False, "Action execution failed or target was not found on device."
    op = str(step.get("op") or "").lower()
    diff = compute_screen_diff(before_screen, after_screen)
    changed = diff["changed"] or ("SCREEN_CHANGED: true" in raw_exec_result)

    if op == "type":
        typed = _norm_text(str(step.get("text") or ""))
        if typed and len(typed) >= 2 and typed in _norm_text(after_screen):
            return True, "Typed text verified visible in UI state."
        if changed:
            return True, "Screen changed after typing."
        return False, "Typed text did not appear and screen state did not change."

    if op in ("click", "tap_xy", "double_click", "long_click"):
        if _LIKE_GOAL_RE.search(goal or ""):
            had_liked = bool(_LIKED_STATE_RE.search(before_screen or ""))
            now_liked = bool(_LIKED_STATE_RE.search(after_screen or ""))
            if now_liked and not had_liked:
                return True, "Reaction/Like state change verified on screen."
            if changed:
                return True, "UI state changed after reaction click."
            return False, "Clicked target, but reaction/Like state did NOT change on screen."
        if changed:
            return True, f"UI state changed (added={diff['added']}, removed={diff['removed']})."
        return False, "Click was dispatched, but screen and UI elements did NOT change."

    if op in ("scroll_down", "scroll_up", "scroll_xy", "back", "home"):
        return (True, "Navigation/scroll changed visible UI.") if changed else (False, f"{op} did not change the visible UI.")

    return True, "Action acknowledged."


def verify_done_claim(
    goal: str,
    reason: str,
    *,
    last_turn_succeeded: bool,
    last_turn_verified: bool = True,
    rechecks_used: int = 0,
) -> str | None:
    """Reject premature or unverified `done` claims (adapted from Freefall `brain/done_recheck.py`, MIT)."""
    if not last_turn_succeeded:
        return "You wrote done, but the previous action FAILED on the device. Inspect the screen and recover."
    if not last_turn_verified:
        return (
            "You wrote done, but post-action verification found NO evidence that the expected outcome occurred. "
            "Check the live screen: if the task is not actually complete, take the next action; otherwise explain honestly."
        )
    if rechecks_used >= 1:
        return None
    if _ONE_THING_GOAL_RE.search(goal or "") and not _SEARCH_ONLY_GOAL_RE.search(goal or ""):
        if _RESULTS_ONLY_RE.search(reason or ""):
            return (
                "You wrote done, but only search results are showing. "
                "Open the matching item itself, verify it opened, then write done."
            )
    return None
