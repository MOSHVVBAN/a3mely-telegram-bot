"""Freefall-grade Line-Command Grammar & Lenient Parser for A3MELY Autonomous UI Control.

Ported from Freefall's battle-tested line-command protocol:
- One command per line (zero verbose JSON syntax overhead, ~65% fewer output tokens).
- Lenient cleanup: strips `<think>...</think>`, markdown fences, bullets/numbering, smart quotes.
- Unified across Windows Desktop (0..1000 norm coords + UIA #N) and Android (0..1000 -> px + Accessibility #N).
- Enforces Guide Mode allowlist (`GUIDE_ONLY_OPS`) at the parser level.
"""
from __future__ import annotations

import re
from typing import Any

# Commands that mutate device state (blocked in Guide mode)
MUTATING_OPS = frozenset({
    "click", "double_click", "right_click", "long_click",
    "tap_xy", "double_xy", "right_xy", "long_xy",
    "drag", "scroll_down", "scroll_up", "scroll_xy",
    "type", "enter", "press_keys", "back", "home", "open",
})
STILL_VERBS = frozenset({"click", "double_click", "right_click", "long_click", "tap_xy", "drag", "scroll_down", "scroll_up", "scroll_xy"})
OPEN_AGAIN_COOLDOWN_S = 30.0
MAX_LINES_PER_TURN = 6

_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_PREFIX_RE = re.compile(r"^\s*(?:[-*•]+|\d+[.)])\s*")
_QUOTED_RE = re.compile(r'"((?:\\.|[^"\\])*)"|\'((?:\\.|[^\'\\])*)\'')
_ELEM_RE = re.compile(r"^#(\d{1,5})\b\s*(.*)$")
_XY_RE = re.compile(r"^(-?\d+(?:\.\d+)?)[,\s]+(-?\d+(?:\.\d+)?)(?:\s+(.*))?$")
_DRAG_RE = re.compile(
    r"^(-?\d+(?:\.\d+)?)[,\s]+(-?\d+(?:\.\d+)?)[,\s]+(-?\d+(?:\.\d+)?)[,\s]+(-?\d+(?:\.\d+)?)"
)
_SCROLL_XY_RE = re.compile(
    r"^(-?\d+(?:\.\d+)?)[,\s]+(-?\d+(?:\.\d+)?)[,\s]+(-?\d+(?:\.\d+)?)(?:[,\s]+(-?\d+(?:\.\d+)?))?"
)

_VERB_ALIASES: dict[str, str] = {
    "tap": "click",
    "press_el": "press",
    "doubleclick": "double",
    "double_click": "double",
    "dblclick": "double",
    "rightclick": "right",
    "right_click": "right",
    "longclick": "long",
    "long_click": "long",
    "longpress": "long",
    "long_press": "long",
    "write": "type",
    "input": "type",
    "hotkey": "key",
    "keypress": "key",
    "shortcut": "key",
    "sleep": "wait",
    "finish": "done",
    "complete": "done",
    "launch": "open",
    "swipe": "drag",
}


def _unescape_quoted(raw: str) -> str:
    return (
        raw.replace("\\n", "\n")
        .replace("\\t", "\t")
        .replace('\\"', '"')
        .replace("\\'", "'")
        .replace("\\\\", "\\")
    )


def _extract_quoted_or_rest(text: str) -> str:
    s = (text or "").strip()
    if not s:
        return ""
    # Normalize smart quotes
    s = s.replace("\u201c", '"').replace("\u201d", '"').replace("\u2018", "'").replace("\u2019", "'")
    m = _QUOTED_RE.search(s)
    if m:
        raw = m.group(1) if m.group(1) is not None else (m.group(2) or "")
        return _unescape_quoted(raw)
    return s.strip().strip('"').strip("'")


def _clamp1000(v: float) -> int:
    return max(0, min(1000, int(round(v))))


def _scale_coord(nx: int, ny: int, platform: str, screen_dims: tuple[int, int]) -> tuple[int, int]:
    is_android = "android" in (platform or "").lower()
    w, h = screen_dims
    if is_android and w > 0 and h > 0:
        return int(round(nx * w / 1000.0)), int(round(ny * h / 1000.0))
    return nx, ny


def parse_freefall_lines(
    raw_text: str,
    *,
    platform: str = "Windows",
    screen_dims: tuple[int, int] = (1000, 1000),
    guide_only: bool = False,
) -> dict[str, Any]:
    """Parse Freefall line commands into A3MELY's unified plan dict.

    Returns:
      {
        "status": "continue" | "done" | "blocked" | "replan",
        "reason": str,
        "steps": [ { "op": ..., ... } ],
        "say": str,
      }
    """
    cleaned = _THINK_RE.sub("", raw_text or "").strip()
    if not cleaned:
        return {}

    steps: list[dict[str, Any]] = []
    status = ""
    reason = ""
    say_msg = ""

    for raw_line in cleaned.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("```") or line.startswith("#"):
            continue
        line = _PREFIX_RE.sub("", line).strip()
        if line.startswith("`") and line.endswith("`") and len(line) >= 2:
            line = line[1:-1].strip()
        if not line:
            continue

        # Accept `click(500, 320)` function-like style
        fn_match = re.match(r"^([a-zA-Z_]+)\((.*)\)$", line)
        if fn_match:
            verb_raw = fn_match.group(1).lower()
            rest = fn_match.group(2).strip()
        else:
            parts = line.split(None, 1)
            verb_raw = parts[0].lower().rstrip(":")
            rest = parts[1].strip() if len(parts) > 1 else ""

        verb = _VERB_ALIASES.get(verb_raw, verb_raw)

        if verb == "done":
            status = "done"
            reason = _extract_quoted_or_rest(rest) or reason
            continue
        if verb == "blocked":
            status = "blocked"
            reason = _extract_quoted_or_rest(rest) or reason
            continue
        if verb == "replan":
            status = "replan"
            reason = _extract_quoted_or_rest(rest) or reason
            continue
        if verb == "say":
            say_msg = _extract_quoted_or_rest(rest)
            continue

        if len(steps) >= MAX_LINES_PER_TURN:
            continue

        step: dict[str, Any] | None = None

        if verb in ("press", "click", "double", "right", "long"):
            el_m = _ELEM_RE.match(rest)
            if el_m:
                target = f"#{el_m.group(1)}"
                op_map = {
                    "press": "click",
                    "click": "click",
                    "double": "double_click",
                    "right": "right_click",
                    "long": "long_click",
                }
                step = {"op": op_map[verb], "target": target}
            elif verb == "press" and rest and not _XY_RE.match(rest):
                # `press ctrl+l`, `press return`, `press escape`, `press win`
                k = rest.strip().lower()
                if k in ("return", "enter"):
                    step = {"op": "enter"}
                else:
                    step = {"op": "press_keys", "keys": k}
            else:
                xy_m = _XY_RE.match(rest)
                if xy_m:
                    nx, ny = _clamp1000(float(xy_m.group(1))), _clamp1000(float(xy_m.group(2)))
                    tx, ty = _scale_coord(nx, ny, platform, screen_dims)
                    tail = (xy_m.group(3) or "").strip().lower()
                    if verb == "double" or "x2" in tail:
                        step = {"op": "double_xy", "x": tx, "y": ty}
                    elif verb == "right" or "right" in tail:
                        step = {"op": "right_xy", "x": tx, "y": ty}
                    elif verb == "long":
                        step = {"op": "long_xy", "x": tx, "y": ty}
                    else:
                        step = {"op": "tap_xy", "x": tx, "y": ty}
                elif rest:
                    # Target by label (`click "Send"`)
                    lbl = _extract_quoted_or_rest(rest)
                    if lbl:
                        op_map = {
                            "press": "click",
                            "click": "click",
                            "double": "double_click",
                            "right": "right_click",
                            "long": "long_click",
                        }
                        step = {"op": op_map[verb], "target": lbl}

        elif verb in ("type", "clear_and_type"):
            clear_first = verb == "clear_and_type"
            el_m = _ELEM_RE.match(rest)
            if el_m:
                target = f"#{el_m.group(1)}"
                txt = _extract_quoted_or_rest(el_m.group(2))
                if txt:
                    submit = txt.endswith("\n")
                    step = {"op": "type", "target": target, "text": txt.rstrip("\n"), "submit": submit, **({"clear_first": True} if clear_first else {})}
            else:
                txt = _extract_quoted_or_rest(rest)
                if txt:
                    submit = txt.endswith("\n")
                    step = {"op": "type", "target": "", "text": txt.rstrip("\n"), "submit": submit, **({"clear_first": True} if clear_first else {})}

        elif verb == "key":
            k = _extract_quoted_or_rest(rest).strip().lower()
            if k in ("return", "enter"):
                step = {"op": "enter"}
            elif k:
                step = {"op": "press_keys", "keys": k}

        elif verb == "back":
            step = {"op": "back"}

        elif verb == "home":
            step = {"op": "home"}

        elif verb == "open":
            target = _extract_quoted_or_rest(rest)
            if target:
                step = {"op": "open", "target": target}

        elif verb == "scroll":
            low = rest.lower()
            if low.startswith("up"):
                step = {"op": "scroll_up"}
            elif low.startswith("down") or not low:
                step = {"op": "scroll_down"}
            else:
                sm = _SCROLL_XY_RE.match(rest)
                if sm:
                    nx, ny = _clamp1000(float(sm.group(1))), _clamp1000(float(sm.group(2)))
                    tx, ty = _scale_coord(nx, ny, platform, screen_dims)
                    # Support both `scroll X Y DY` and `scroll X Y DX DY`
                    dy_val = float(sm.group(4)) if sm.group(4) is not None else float(sm.group(3))
                    step = {"op": "scroll_xy", "x": tx, "y": ty, "dy": int(round(dy_val))}

        elif verb == "drag":
            dm = _DRAG_RE.match(rest)
            if dm:
                x1, y1 = _scale_coord(_clamp1000(float(dm.group(1))), _clamp1000(float(dm.group(2))), platform, screen_dims)
                x2, y2 = _scale_coord(_clamp1000(float(dm.group(3))), _clamp1000(float(dm.group(4))), platform, screen_dims)
                step = {"op": "drag", "x1": x1, "y1": y1, "x2": x2, "y2": y2, "ms": 320}

        elif verb == "wait":
            m_ms = re.search(r"(\d+)", rest)
            ms = max(100, min(5000, int(m_ms.group(1)))) if m_ms else 600
            step = {"op": "wait", "ms": ms}

        if step is not None:
            if guide_only and step["op"] in MUTATING_OPS:
                continue
            steps.append(step)

    if not status:
        if steps:
            status = "continue"
        elif say_msg:
            status = "done"
            reason = say_msg
        else:
            return {}

    # If the model emitted steps AND `done` on the same turn, execute the steps first if any
    if status == "done" and steps:
        return {"status": "continue", "steps": steps, "finish_after": True, "reason": reason, "say": say_msg}

    return {"status": status, "reason": reason, "steps": steps, "say": say_msg}


_DESTRUCTIVE_LABEL_RE = re.compile(
    r"(?:غير مهتم|not interested|إخفاء|اخفاء|hide post|hide ad|حذف|delete|remove|إبلاغ|ابلاغ|report|حظر|block|إلغاء المتابعة|unfollow|buy now|place order|تأكيد الشراء|ادفع الآن|pay now)",
    re.IGNORECASE,
)


def check_destructive_step_guard(steps: list[dict[str, Any]], current_screen: str, goal: str) -> str:
    """Freefall SafetyGate: refuse clicking destructive/negative controls unless explicitly requested in `goal`."""
    if not steps or not current_screen:
        return ""
    goal_low = (goal or "").lower()
    for st in steps:
        if not isinstance(st, dict):
            continue
        op = str(st.get("op") or "").lower()
        if op not in ("click", "double_click", "long_click"):
            continue
        target = str(st.get("target") or "").strip()
        if not target:
            continue
        label_to_check = target
        if target.startswith("#") and target[1:].isdigit():
            m = re.search(rf"\[{re.escape(target)}\]\s+\[[^\]]+\]\s+([^\n@]+)", current_screen)
            if m:
                label_to_check = m.group(1).strip()
        dm = _DESTRUCTIVE_LABEL_RE.search(label_to_check)
        if dm and dm.group(0).lower() not in goal_low:
            return f"REFUSED_SAFETY: الزر «{label_to_check[:40]}» ({target}) يطابق إجراء سلبي/حساس لم يطلبه المستخدم."
    return ""

