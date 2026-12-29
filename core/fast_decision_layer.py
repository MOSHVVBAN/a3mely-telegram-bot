"""Fast Deterministic Decision Layer (Tier 1) for A3MELY Computer & Phone Control.

Answers bounded execution decisions in <2ms with ZERO LLM calls and ZERO screenshots:
1. Direct UI target resolution (`resolve_direct_ui_action`): resolves unambiguous
   click / focus / type instructions directly against the live UIA / Accessibility tree.
2. Adaptive visual gating (`needs_visual_grounding`): decides whether a turn genuinely
   requires a screenshot + SoM or if the live Accessibility/UIA tree is sufficient.
3. Structural screen-change detection (`compute_screen_diff`): compares parsed UI trees
   (ignoring cosmetic noise) to verify whether an action actually changed state.
4. Done-claim verification (`verify_done_claim`, adapted from Freefall `brain/done_recheck.py`,
   MIT License): rejects premature `done` on search-results lists or failed actions.
"""
from __future__ import annotations

import re
from typing import Any

from core.freefall_commands import check_destructive_step_guard
from core.freefall_instant import _POLITE_PREFIX_RE, _TASKY_RE

_ELEM_FULL_RE = re.compile(
    r"^\[#(\d+)\]\s+\[([^\]]+)\]\s+(.+?)\s+@\((\d+),(\d+)\)\s*$"
)
_APP_LINE_RE = re.compile(r"^APP:\s*(.+)$", re.IGNORECASE)

_CLICK_INTENT_RE = re.compile(
    r"^(?:click|tap|press|hit|select|open|focus|اضغط(?:\s+على)?|دوس(?:\s+على)?|اختار|اختر)\s+(?:on\s+)?(?:the\s+)?(.+?)(?:\s+(?:button|btn|link|tab|field|box|bar|input|icon))?$",
    re.IGNORECASE,
)
_TYPE_INTENT_RE = re.compile(
    r"^(?:type|write|enter|input|اكتب)\s+[\"'\u201c]?(.+?)[\"'\u201d]?(?:\s+(?:in|into|inside|في)\s+(?:the\s+)?(.+))?$",
    re.IGNORECASE,
)
_VISUAL_CUE_RE = re.compile(
    r"(?:\b(?:image|photo|picture|icon|color|colour|red|blue|green|yellow|emoji|react|reaction|love|haha|wow|sad|angry|"
    r"video|thumbnail|map|chart|graph|canvas|game|captcha|logo|avatar|profile\s+pic|first\s+post|second\s+post)\b|"
    r"صورة|صور|أيقونة|ايقونة|لون|رياكت|إيموجي|ايموجي|فيديو|خريطة|بوست|منشور|كابتشا)",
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
            for key, syns in _ROLE_SYNONYMS.items():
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
    """Resolve an unambiguous single-step click/focus/type goal directly against the live UI tree.

    Returns `(steps, reason)` with ZERO LLM calls when a single unambiguous match scores >= 0.88,
    otherwise returns `None` so the Streaming LLM Brain handles it.
    """
    clean = _POLITE_PREFIX_RE.sub("", (goal or "").strip()).strip().rstrip(".!?؟")
    if not clean or len(clean) > 90:
        return None
    # Never shortcut multi-step / compound goals (unless pure "type X in Y")
    _, elements = parse_structured_screen(screen_text)
    if not elements:
        return None
    # If an unexpected dialog is blocking the screen, let the full brain decide unless user explicitly asks to dismiss/close
    has_dialog = any(e["in_dialog"] for e in elements)
    if has_dialog and not any(k in clean.lower() for k in ("close", "dismiss", "cancel", "allow", "ok", "إغلاق", "إلغاء", "موافق")):
        return None

    # 1. Direct TYPE intent: `type Hello from A3MELY in the note` / `اكتب ...`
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

    # 2. Direct CLICK / FOCUS intent (must NOT be compound/tasky)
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
    # Require clear winner (margin >= 0.08 over runner-up) to avoid misclicks!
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
    """Decide deterministically whether this turn needs a screenshot + SoM.

    Skips expensive screenshot capture/upload/SoM when the live Accessibility/UIA tree
    is already rich and structured, and turns vision ON automatically for sparse trees,
    visual goals, or recovery turns.
    """
    if stagnant_count >= 1:
        return True
    _, elements = parse_structured_screen(screen_text)
    interactive = [e for e in elements if e["role"] in _INTERACTIVE_ROLES]
    if len(interactive) < 2:
        return True
    if _VISUAL_CUE_RE.search(goal or ""):
        return True
    # Periodic visual sanity check on long multi-step runs (every 4th turn)
    if turn_idx >= 4 and turn_idx % 4 == 0:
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
    }


def verify_done_claim(
    goal: str,
    reason: str,
    *,
    last_turn_succeeded: bool,
    rechecks_used: int = 0,
) -> str | None:
    """Reject premature `done` claims (adapted from Freefall `brain/done_recheck.py`, MIT License).

    Returns a diagnostic feedback string if `done` should be sent back to the planner,
    or `None` if the done claim is acceptable.
    """
    if not last_turn_succeeded:
        return "You wrote done, but the previous action did NOT succeed on the device. Verify the screen and complete the task."
    if rechecks_used >= 1:
        return None
    if _ONE_THING_GOAL_RE.search(goal or "") and not _SEARCH_ONLY_GOAL_RE.search(goal or ""):
        if _RESULTS_ONLY_RE.search(reason or ""):
            return (
                "You wrote done, but only search results are showing. "
                "The user asked to open/show the item itself: click the matching result, verify it opened, then write done."
            )
    return None
