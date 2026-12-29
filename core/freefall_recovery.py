"""Freefall-derived Streaming Guard, Incremental Line Parser & Stuck-Run Recovery.

Ported and adapted from Freefall (https://github.com/walidboulanouar/freefall),
MIT License, Copyright (c) 2026 Freefall contributors.
Adapted for A3MELY's dual-platform (Windows COM UIA + Android Accessibility) loop.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from core.freefall_commands import parse_freefall_lines

MAX_PENDING_CHUNKS = 256
NO_PROGRESS_TURNS = 2
REPEAT_TURNS = 3
SKIPPED_TURNS_LIMIT = 2

SILENT_KEYS = frozenset({"press ctrl+s", "press ctrl+c", "press cmd+s", "press cmd+c"})
NEVER_SKIPPED = frozenset({"type"})
POINTER_VERBS = frozenset({"click", "double_click", "right_click", "long_click", "tap_xy", "double_xy", "right_xy", "long_xy", "drag", "scroll_down", "scroll_up", "scroll_xy"})
SCREEN_CHANGING_OPS = frozenset({"open", "click", "double_click", "tap_xy", "double_xy", "enter", "back", "home"})


class StreamGuard:
    """Guarantees each streamed text delta is emitted once and in order.

    Adapted from Freefall `brain/stream_guard.py` (MIT License).
    """

    def __init__(self) -> None:
        self.text = ""
        self.attempt = 0
        self._got = ""
        self._pending: dict[int, str] = {}
        self.repeats = 0
        self.reordered = 0
        self.restarts = 0
        self.diverged: str | None = None

    def feed(self, chunk: str, *, offset: int | None = None, attempt: int | None = None) -> str:
        if self.diverged is not None or not chunk:
            return ""
        if offset is None or attempt is None:
            self._got += chunk
            return self._emit()
        if attempt < self.attempt:
            self.repeats += 1
            return ""
        if attempt > self.attempt:
            self.attempt = attempt
            self.restarts += 1
            self._got = ""
            self._pending.clear()
        if offset < 0:
            return self._stop("negative chunk offset")
        end = offset + len(chunk)
        have = len(self._got)
        if end <= have:
            if self._got[offset:end] != chunk:
                return self._stop("conflicting duplicate chunk")
            self.repeats += 1
            return ""
        if offset > have:
            if self._pending.get(offset, chunk) != chunk:
                return self._stop("conflicting out-of-order chunk")
            if offset in self._pending:
                self.repeats += 1
                return ""
            if len(self._pending) >= MAX_PENDING_CHUNKS:
                return self._stop("too many out-of-order chunks")
            self._pending[offset] = chunk
            self.reordered += 1
            return ""
        if self._got[offset:] != chunk[: have - offset]:
            return self._stop("conflicting overlapping chunk")
        self._got += chunk[have - offset :]
        self._drain()
        return self._emit()

    def _drain(self) -> None:
        while self._pending:
            have = len(self._got)
            ready = [o for o in self._pending if o <= have]
            if not ready:
                return
            for o in sorted(ready):
                s = self._pending.pop(o)
                if o + len(s) <= len(self._got):
                    if self._got[o : o + len(s)] != s:
                        self._stop("conflicting buffered chunk")
                        return
                    continue
                if self._got[o:] != s[: len(self._got) - o]:
                    self._stop("conflicting buffered overlap")
                    return
                self._got += s[len(self._got) - o :]

    def _emit(self) -> str:
        if self.diverged is not None:
            return ""
        n = len(self.text)
        if len(self._got) <= n:
            if self.text[: len(self._got)] != self._got:
                return self._stop("retry diverged from already-executed lines")
            return ""
        if self._got[:n] != self.text:
            return self._stop("retry diverged from already-executed lines")
        new = self._got[n:]
        self.text = self._got
        return new

    def _stop(self, why: str) -> str:
        self.diverged = why
        self._pending.clear()
        return ""


class IncrementalLineParser:
    """Parses streamed Freefall command lines incrementally as soon as each newline arrives."""

    def __init__(self, *, platform: str, screen_dims: tuple[int, int], guide_only: bool = False) -> None:
        self.platform = platform
        self.screen_dims = screen_dims
        self.guide_only = guide_only
        self._guard = StreamGuard()
        self._buf = ""
        self._in_think = False
        self.status = ""
        self.reason = ""
        self.say = ""

    def feed(self, chunk: str) -> list[dict[str, Any]]:
        new_txt = self._guard.feed(chunk)
        if not new_txt:
            return []
        self._buf += new_txt
        out: list[dict[str, Any]] = []
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            out.extend(self._parse_line(line))
        return out

    def flush(self) -> list[dict[str, Any]]:
        if not self._buf.strip():
            self._buf = ""
            return []
        rem = self._buf
        self._buf = ""
        return self._parse_line(rem)

    def _parse_line(self, raw_line: str) -> list[dict[str, Any]]:
        line = raw_line.strip()
        if not line:
            return []
        low = line.lower()
        if "<think>" in low:
            self._in_think = True
        if self._in_think:
            if "</think>" in low:
                self._in_think = False
                line = line.split("</think>", 1)[-1].strip()
                if not line:
                    return []
            else:
                return []
        parsed = parse_freefall_lines(
            line, platform=self.platform, screen_dims=self.screen_dims, guide_only=self.guide_only
        )
        if not parsed:
            return []
        st = str(parsed.get("status") or "")
        if st in ("done", "blocked", "replan"):
            self.status = st
            self.reason = str(parsed.get("reason") or self.reason)
        if parsed.get("say"):
            self.say = str(parsed["say"])
        return list(parsed.get("steps") or [])


def step_action_key(step: dict[str, Any]) -> str:
    """Canonical key for a single action step (used for dead-action & repeat tracking)."""
    op = str(step.get("op") or "").strip().lower()
    if op == "press_keys":
        parts = [p.strip().lower() for p in str(step.get("keys") or "").split("+") if p.strip()]
        if len(parts) > 1:
            parts = sorted(parts[:-1]) + [parts[-1]]
        return f"press {'+'.join(parts)}"
    if op in ("click", "double_click", "right_click", "long_click", "open"):
        return f"{op} {str(step.get('target') or '').strip().lower()}"
    if op in ("tap_xy", "double_xy", "right_xy", "long_xy"):
        return f"{op} {step.get('x')},{step.get('y')}"
    if op == "type":
        return f"type {str(step.get('target') or '').strip().lower()} {str(step.get('text') or '').strip().lower()[:40]}"
    return op


@dataclass
class TurnOutcome:
    acts: list[str]
    verbs: list[str]
    changed: bool
    not_run: set[str] = field(default_factory=set)
    refused: dict[str, str] = field(default_factory=dict)
    skipped_here: int = 0
    front: str = ""


@dataclass
class RecoveryVerdict:
    feedback: list[str]
    stuck: str | None = None


class RecoveryTracker:
    """Tracks no-progress streaks, dead actions, oscillations, and generates diagnostic feedback.

    Adapted from Freefall `brain/recover.py` (MIT License).
    """

    def __init__(self) -> None:
        self.history: list[TurnOutcome] = []
        self.dead: set[str] = set()
        self._np_streak = 0
        self._skipped_turns = 0
        self._told_at = -10

    def _counted(self, o: TurnOutcome) -> list[str]:
        out: list[str] = []
        for key, verb in zip(o.acts, o.verbs):
            if key in o.not_run or key.lower() in SILENT_KEYS or verb in NEVER_SKIPPED:
                continue
            out.append(key)
        return out

    def _maybe_progress(self, o: TurnOutcome) -> bool:
        ran = [k for k in o.acts if k not in o.not_run]
        return len(self._counted(o)) < len(ran)

    def _no_progress(self, o: TurnOutcome) -> bool:
        acts = self._counted(o)
        if (not acts and not o.refused) or self._maybe_progress(o):
            return False
        return not o.changed

    def blocks(self, verb: str, key: str) -> bool:
        return verb not in NEVER_SKIPPED and key in self.dead

    def end_turn(self, o: TurnOutcome) -> RecoveryVerdict:
        self.history.append(o)
        n = len(self.history)
        fb: list[str] = []
        acts = self._counted(o)
        if o.skipped_here > 0 and o.skipped_here >= max(1, len(o.acts)):
            self._skipped_turns += 1
            if self._skipped_turns >= SKIPPED_TURNS_LIMIT:
                return RecoveryVerdict([], "توقفت المهمة لتجنب التكرار اللانهائي — الإجراء لم يغيّر الشاشة.")
        else:
            self._skipped_turns = 0

        if o.skipped_here:
            skipped = [k for k in o.acts if k in self.dead]
            fb.append(
                f"SKIPPED DEAD ACTIONS: {'; '.join(dict.fromkeys(skipped))}. "
                "These already changed nothing on previous turns. Choose a DIFFERENT element, scroll, or shortcut."
            )

        if self._no_progress(o):
            self._np_streak += 1
        else:
            self._np_streak = 0
            if o.changed or self._maybe_progress(o):
                self.dead.clear()

        why = None
        if self._np_streak >= NO_PROGRESS_TURNS:
            why = "np"
        elif self._refused_twice():
            why = "refused"
        elif self._repeats_no_progress():
            why = "repeat_np"
        elif self._same_actions():
            why = "repeat"
        if why is None:
            return RecoveryVerdict(fb)

        failed = self._recent_acts()
        if why != "repeat":
            for t in self.history[-NO_PROGRESS_TURNS:]:
                if self._no_progress(t):
                    self.dead.update(self._counted(t))
        if n - self._told_at > 1:
            self._told_at = n
            fb.append(self._why_text(failed, self._recent_refused(), o.front))
        return RecoveryVerdict(fb)

    def _recent_acts(self) -> list[str]:
        out: list[str] = []
        for t in self.history[-NO_PROGRESS_TURNS:]:
            for k in [*self._counted(t), *t.refused]:
                if k not in out:
                    out.append(k)
        return out

    def _recent_refused(self) -> dict[str, str]:
        out: dict[str, str] = {}
        for t in self.history[-NO_PROGRESS_TURNS:]:
            out.update(t.refused)
        return out

    def _refused_twice(self) -> bool:
        return len(self.history) >= 2 and bool(set(self.history[-1].refused) & set(self.history[-2].refused))

    def _same_actions(self) -> bool:
        h = [self._counted(t) for t in self.history[-4:]]
        if len(h) >= REPEAT_TURNS and h[-1] and all(x == h[-1] for x in h[-REPEAT_TURNS:]):
            return True
        return len(h) == 4 and bool(h[0] and h[1]) and h[0] != h[1] and h[0] == h[2] and h[1] == h[3]

    def _repeats_no_progress(self) -> bool:
        if len(self.history) < 2:
            return False
        core = lambda t: [k for k in self._counted(t) if not k.startswith("open ")]
        last = core(self.history[-1])
        return bool(last) and any(self._no_progress(t) and core(t) == last for t in self.history[-4:-1])

    @staticmethod
    def _why_text(failed: list[str], refused: dict[str, str], front: str) -> str:
        shown = "; ".join(failed[:4]) or "previous actions"
        reasons: list[str] = []
        if any(k.startswith("press ") for k in failed):
            reasons.append(f"shortcut had no effect in {front or 'current app'} (wrong focus or unsupported)")
        if any(k.split(" ", 1)[0] in ("click", "tap_xy", "double_click") for k in failed):
            reasons.append("target did not react (may be obscured by a dialog, disabled, or shifted)")
        for line, r in list(refused.items())[:2]:
            reasons.append(f"{line} refused ({r})")
        if not reasons:
            reasons.append("no visible UI state change occurred")
        return (
            f"RECOVERY REQUIRED: {shown} produced no progress ({'; '.join(reasons)}). "
            "Try a DIFFERENT path: dismiss any dialog first, scroll to reveal the target, focus the right field, "
            "or use visual click X Y."
        )
