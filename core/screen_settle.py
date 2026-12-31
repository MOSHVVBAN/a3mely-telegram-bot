"""Smart post-`open` settle wait for the autonomous UI loop.

After launching an app or a deep link (`open_uri`), the first accessibility snapshot is
usually a half-loaded/blank screen. Sending it to the Vision LLM wastes a whole turn that
only answers `wait 2000`. This helper polls the device until the accessibility tree shows
NEW content and stays STABLE for two consecutive reads (or a hard cap is reached).
"""
from __future__ import annotations

import asyncio
import time
from typing import Awaitable, Callable

from core.fast_decision_layer import is_screen_loading, parse_structured_screen

MIN_SETTLE_SEC = 0.45
MAX_SETTLE_SEC = 2.6
POLL_SEC = 0.22
MIN_ELEMENTS = 3


def _body(raw: str) -> str:
    return raw.split("CURRENT_SCREEN:", 1)[1].strip() if "CURRENT_SCREEN:" in raw else (raw or "").strip()


def _is_ready(screen: str, avoid_marker: str) -> bool:
    if not screen or (avoid_marker and avoid_marker in screen):
        return False
    if is_screen_loading(screen):
        return False
    _, els = parse_structured_screen(screen)
    return len(els) >= MIN_ELEMENTS


async def settle_after_open(
    read_fn: Callable[[], Awaitable[tuple[bool, str]]],
    avoid_marker: str,
    abort_ev: asyncio.Event,
    before_screen: str = "",
    max_wait_sec: float = MAX_SETTLE_SEC,
    poll_sec: float = POLL_SEC,
) -> tuple[bool, str]:
    """Return (ok, raw_screen) once the new screen is loaded AND stable across 2 reads."""
    start = time.monotonic()
    deadline = start + max(MIN_SETTLE_SEC, max_wait_sec)
    last_ok, last_raw, prev_sig = False, "", None
    while time.monotonic() < deadline:
        if abort_ev.is_set():
            return False, "تم إيقاف المهمة بناءً على طلبك."
        ok, raw = await read_fn()
        if ok and raw:
            last_ok, last_raw = ok, raw
            scr = _body(raw)
            sig = scr
            new_content = not before_screen or scr != _body(before_screen)
            elapsed = time.monotonic() - start
            if _is_ready(scr, avoid_marker) and new_content and sig == prev_sig and elapsed >= MIN_SETTLE_SEC:
                return True, raw
            prev_sig = sig
        await asyncio.sleep(poll_sec)
    return last_ok, last_raw
