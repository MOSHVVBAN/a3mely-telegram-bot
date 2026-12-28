"""Freefall-grade Zero-LLM Instant Command Matcher (Arabic + English, <40ms).

Ported from `freefall/src/freefall/instant.py` and extended for Egyptian Arabic + English:
Matches unambiguous single-action commands (scroll, back, forward, reload, new/close/next tab,
undo, copy, paste, save, find, zoom, enter, escape) BEFORE any LLM call so they execute in
~30-50ms with 0 tokens and 100% accuracy.

Complex or multi-step phrases ("انزل تحت وافتح أول فيديو", "copy this and send to Ahmed")
return None and go straight to the full Freefall autonomous brain.
"""
from __future__ import annotations

import re
from typing import Any

# Multi-step / tasky cues -> NEVER match as an instant command; let the LLM handle them
_TASKY_RE = re.compile(
    r"(?:\b(?:and|then|into|to|with|for|from|about|after|before|until)\b|"
    r"(?:^|\s)(?:و|وبعد|وبعدين|ثم|في|على|لـ|ل|إلى|عشان|علشان)(?:\s|$)|[,;!?])",
    re.IGNORECASE,
)

_POLITE_PREFIX_RE = re.compile(
    r"^(?:please\s+|can you\s+|could you\s+|ممكن\s+|لو سمحت\s+|اعملي\s+|يا اعملي\s+)+",
    re.IGNORECASE,
)

_PATTERNS: list[tuple[re.Pattern[str], str, list[dict[str, Any]], list[dict[str, Any]]]] = [
    # (regex, label_ar, windows_steps, android_steps)
    (
        re.compile(r"^(?:scroll\s+down(?:\s+a\s+(?:bit|little|page))?|page\s+down|انزل(?:\s+تحت|\s+لتحت|\s+شوية)?|نزل(?:\s+تحت|\s+لتحت)?|اسكرول\s+تحت)$", re.I),
        "تم النزول لأسفل",
        [{"op": "scroll_down"}],
        [{"op": "scroll_down"}],
    ),
    (
        re.compile(r"^(?:scroll\s+up(?:\s+a\s+(?:bit|little|page))?|page\s+up|اطلع(?:\s+فوق|\s+لفوق|\s+شوية)?|طلع(?:\s+فوق|\s+لفوق)?|اسكرول\s+فوق)$", re.I),
        "تم الصعود لأعلى",
        [{"op": "scroll_up"}],
        [{"op": "scroll_up"}],
    ),
    (
        re.compile(r"^(?:go\s+back|back|ارجع(?:\s+ورا|\s+لورا|\s+خطوة)?|رجوع)$", re.I),
        "تم الرجوع للخلف",
        [{"op": "back"}],
        [{"op": "back"}],
    ),
    (
        re.compile(r"^(?:go\s+forward|forward|اطلع\s+قدام|تقدم\s+للأمام)$", re.I),
        "تم التقدم للأمام",
        [{"op": "press_keys", "keys": "alt+right"}],
        [],
    ),
    (
        re.compile(r"^(?:reload|refresh(?:\s+(?:the\s+|this\s+)?page)?|اعمل\s+ريفرش|ريفرش|حدّث\s+الصفحة|حدث\s+الصفحة)$", re.I),
        "تم تحديث الصفحة",
        [{"op": "press_keys", "keys": "ctrl+r"}],
        [],
    ),
    (
        re.compile(r"^(?:(?:open\s+)?(?:a\s+)?new\s+tab|افتح\s+تاب\s+جديد|تاب\s+جديد|تبويب\s+جديد)$", re.I),
        "تم فتح تبويب جديد",
        [{"op": "press_keys", "keys": "ctrl+t"}],
        [],
    ),
    (
        re.compile(r"^(?:close\s+(?:this\s+|the\s+)?tab|اقفل\s+التاب|قفل\s+التاب|اقفل\s+التبويب)$", re.I),
        "تم إغلاق التبويب",
        [{"op": "press_keys", "keys": "ctrl+w"}],
        [],
    ),
    (
        re.compile(r"^(?:(?:go\s+to\s+|switch\s+to\s+)?(?:the\s+)?next\s+tab|التاب\s+اللي\s+بعده|التبويب\s+التالي)$", re.I),
        "تم الانتقال للتبويب التالي",
        [{"op": "press_keys", "keys": "ctrl+tab"}],
        [],
    ),
    (
        re.compile(r"^(?:(?:go\s+to\s+|switch\s+to\s+)?(?:the\s+)?(?:previous|prev)\s+tab|التاب\s+اللي\s+قبله|التبويب\s+السابق)$", re.I),
        "تم الانتقال للتبويب السابق",
        [{"op": "press_keys", "keys": "ctrl+shift+tab"}],
        [],
    ),
    (
        re.compile(r"^(?:undo(?:\s+(?:that|it))?|تراجع|اعمل\s+تراجع)$", re.I),
        "تم التراجع",
        [{"op": "press_keys", "keys": "ctrl+z"}],
        [],
    ),
    (
        re.compile(r"^(?:redo|إعادة|اعادة)$", re.I),
        "تمت الإعادة",
        [{"op": "press_keys", "keys": "ctrl+y"}],
        [],
    ),
    (
        re.compile(r"^(?:copy(?:\s+(?:this|that|it))?|انسخ|نسخ|اعمل\s+كوبي)$", re.I),
        "تم النسخ",
        [{"op": "press_keys", "keys": "ctrl+c"}],
        [],
    ),
    (
        re.compile(r"^(?:paste(?:\s+(?:this|that|it))?|الصق|لصق|اعمل\s+بيست)$", re.I),
        "تم اللصق",
        [{"op": "press_keys", "keys": "ctrl+v"}],
        [],
    ),
    (
        re.compile(r"^(?:select\s+all|حدد\s+الكل|تحديد\s+الكل)$", re.I),
        "تم تحديد الكل",
        [{"op": "press_keys", "keys": "ctrl+a"}],
        [],
    ),
    (
        re.compile(r"^(?:save(?:\s+(?:this|the\s+file))?|احفظ|حفظ|سيف)$", re.I),
        "تم الحفظ",
        [{"op": "press_keys", "keys": "ctrl+s"}],
        [],
    ),
    (
        re.compile(r"^(?:find(?:\s+on\s+(?:this\s+|the\s+)?page)?|open\s+find|ابحث\s+في\s+الصفحة)$", re.I),
        "تم فتح البحث في الصفحة",
        [{"op": "press_keys", "keys": "ctrl+f"}],
        [],
    ),
    (
        re.compile(r"^(?:zoom\s+in|كبّر(?:\s+الشاشة|\s+الصفحة)?|كبر(?:\s+الشاشة|\s+الصفحة)?)$", re.I),
        "تم التكبير",
        [{"op": "press_keys", "keys": "ctrl+="}],
        [],
    ),
    (
        re.compile(r"^(?:zoom\s+out|صغّر(?:\s+الشاشة|\s+الصفحة)?|صغر(?:\s+الشاشة|\s+الصفحة)?)$", re.I),
        "تم التصغير",
        [{"op": "press_keys", "keys": "ctrl+-"}],
        [],
    ),
    (
        re.compile(r"^(?:press\s+(?:enter|return)|enter|اضغط\s+انتر|دوس\s+انتر|انتر)$", re.I),
        "تم الضغط على Enter",
        [{"op": "enter"}],
        [{"op": "enter"}],
    ),
    (
        re.compile(r"^(?:press\s+escape|escape|esc|اضغط\s+اسكيب)$", re.I),
        "تم الضغط على Escape",
        [{"op": "press_keys", "keys": "escape"}],
        [{"op": "back"}],
    ),
    (
        re.compile(r"^(?:go\s+home|home\s+screen|روح\s+الهوم|الشاشة\s+الرئيسية)$", re.I),
        "تم الرجوع للشاشة الرئيسية",
        [{"op": "press_keys", "keys": "win+d"}],
        [{"op": "home"}],
    ),
]


def match_instant_command(goal: str, platform: str) -> tuple[list[dict[str, Any]], str] | None:
    """Return `(steps, arabic_summary)` for a 0-LLM instant command, or `None` if LLM is needed."""
    text = _POLITE_PREFIX_RE.sub("", (goal or "").strip()).strip().rstrip(".!?؟")
    if not text or len(text) > 48:
        return None
    if _TASKY_RE.search(text):
        return None

    is_android = "android" in (platform or "").lower()
    for rx, label_ar, win_steps, and_steps in _PATTERNS:
        if rx.match(text):
            chosen = and_steps if is_android else win_steps
            if chosen:
                return list(chosen), label_ar
            return None
    return None
