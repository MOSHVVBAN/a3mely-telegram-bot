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

# Multi-step / tasky cues (including Arabic attached `و` + verb like `واعمل`, `وافتح`, `وابعت`, `واطلب`)
_TASKY_RE = re.compile(
    r"(?:\b(?:and|then|into|to|with|for|from|about|after|before|until)\b|"
    r"(?:^|\s)(?:و|وبعد|وبعدين|ثم|في|على|لـ|ل|إلى|عشان|علشان)(?:\s|$)|"
    r"(?:^|\s)و(?:اعمل|ابحث|ابعت|أرسل|ارسل|اكتب|اطلب|اضغط|دوس|افتح|شغل|شغّل|دور|دوّر|اختار|اختر|اقفل|امسح|احذف|سجل|احفظ|شارك|علق|علّق|انشر|رد|تفاعل|انزل|اطلع|هات|جيب|شوف)|"
    r"[,;!?])",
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


_WEB_APP_URLS: dict[str, str] = {
    "gemini": "https://gemini.google.com",
    "جيميناي": "https://gemini.google.com",
    "جيميني": "https://gemini.google.com",
    "جيمي ناي": "https://gemini.google.com",
    "google gemini": "https://gemini.google.com",
    "chatgpt": "https://chatgpt.com",
    "شات جي بي تي": "https://chatgpt.com",
    "تشات جي بي تي": "https://chatgpt.com",
    "claude": "https://claude.ai",
    "كلود": "https://claude.ai",
    "perplexity": "https://www.perplexity.ai",
    "youtube": "https://www.youtube.com",
    "يوتيوب": "https://www.youtube.com",
    "gmail": "https://mail.google.com",
    "جيميل": "https://mail.google.com",
    "google drive": "https://drive.google.com",
    "درايف": "https://drive.google.com",
    "github": "https://github.com",
    "جيت هاب": "https://github.com",
    "جيتهب": "https://github.com",
    "facebook": "https://www.facebook.com",
    "فيسبوك": "https://www.facebook.com",
    "فيس بوك": "https://www.facebook.com",
    "instagram": "https://www.instagram.com",
    "انستجرام": "https://www.instagram.com",
    "انستا": "https://www.instagram.com",
    "whatsapp web": "https://web.whatsapp.com",
    "واتساب ويب": "https://web.whatsapp.com",
    "notion": "https://www.notion.so",
    "نوشن": "https://www.notion.so",
    "canva": "https://www.canva.com",
    "كانفا": "https://www.canva.com",
    "linkedin": "https://www.linkedin.com",
    "لينكد ان": "https://www.linkedin.com",
    "twitter": "https://x.com",
    "تويتر": "https://x.com",
    "google": "https://www.google.com",
    "جوجل": "https://www.google.com",
}


def is_open_only_goal(goal: str, app_name: str) -> bool:
    """True ONLY when the user strictly asked to open the app/site with ZERO follow-up actions."""
    g = _POLITE_PREFIX_RE.sub("", (goal or "").strip()).strip().rstrip(".!?؟")
    app = (app_name or "").strip().lower()
    if not g or not app or _TASKY_RE.search(g):
        return False
    m = re.match(r"^(?:open|launch|start|افتح(?:لي)?|شغّل(?:لي)?|شغل(?:لي)?)\s+(.+)$", g, re.I)
    if not m:
        return False
    rest = m.group(1).strip().lower()
    # Must ONLY be the app name (at most 2 words, no extra action words)
    return len(rest.split()) <= 2 and (rest in app or app in rest or rest.replace("ال", "", 1) in app)


def resolve_site_fallback_url(target_name: str) -> str:
    """Resolve a web app / website name (Arabic or English) to its URL when not installed as a native app."""
    raw = (target_name or "").strip()
    if not raw:
        return ""
    if raw.startswith(("http://", "https://")):
        return raw
    low = raw.lower()
    if low in _WEB_APP_URLS:
        return _WEB_APP_URLS[low]
    for k, url in _WEB_APP_URLS.items():
        if k in low:
            return url
    try:
        from core.voice_call_executors import resolve_call_url

        url, _ = resolve_call_url(raw)
        if url and url.startswith(("http://", "https://")):
            return url
    except Exception:
        pass
    return ""


async def open_android_app_smart(user_id: int, app_name: str, *, also_read: bool = False) -> tuple[bool, str]:
    """Open an Android app by package hint or InstalledAppsHelper fuzzy discovery.
    When `also_read=True`, uses 1-hop `open_and_read` (eliminates 2-3 Firebase settle polls!).
    """
    from phone.android_bridge import send_command_to_phone

    pkg_hint = ""
    try:
        from phone.tools.apps_and_sites import resolve_app_package
        pkg_hint = (await resolve_app_package(app_name) or "").strip()
    except Exception:
        pass

    cmd = "open_and_read" if also_read else "open_app"
    params = {"label": app_name, "app_name": app_name, "query": app_name}
    if pkg_hint:
        params["package"] = pkg_hint
    ok, msg = await send_command_to_phone(user_id, cmd, params, timeout_sec=12.0)
    if ok:
        return True, msg
    if also_read and "غير معروف" in (msg or ""):
        # Backward compatibility with older APK < v79
        ok_fb, msg_fb = await send_command_to_phone(user_id, "open_app", params, timeout_sec=12.0)
        if ok_fb:
            return True, msg_fb
    ok_f, found = await send_command_to_phone(user_id, "find_apps", {"query": app_name}, timeout_sec=12.0)
    if ok_f and found:
        q_low, best_pkg = app_name.strip().lower(), ""
        for line in found.splitlines():
            m = re.search(r"\b([a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*){1,})\b", line)
            if not m:
                continue
            best_pkg = best_pkg or m.group(1)
            if q_low and q_low in line.lower() and "business" not in line.lower():
                best_pkg = m.group(1)
                break
        if best_pkg:
            ok2, msg2 = await send_command_to_phone(user_id, cmd, {"package": best_pkg, "label": app_name}, timeout_sec=12.0)
            if ok2:
                return True, msg2
    return False, msg


