"""Dynamic personalized hero suggestions (`GET /api/web/suggestions`) for A3MELY Web App.

Generates 4 crisp, single-line pill suggestions tailored to:
  1. Connected devices (PC / Android)
  2. Recent conversation topics (`web_user_threads`)
  3. Saved user memories/interests
  4. A rotating fresh pool for new users (never the same 4 static strings every time)
"""
from __future__ import annotations

import hashlib
import time
from typing import Any

from fastapi import APIRouter, Request

from core.web_security import require_authenticated_user

_SUGG_CACHE: dict[int, tuple[float, list[str]]] = {}
_SUGG_CACHE_TTL = 180.0

_TOPIC_SUGGESTIONS: tuple[tuple[tuple[str, ...], str], ...] = (
    (("pdf", "ملخص", "محاضر", "شابتر", "مذاكر", "امتحان", "كويز"), "لخّصلي محاضرة أو PDF"),
    (("sql", "python", "java", "react", "كود", "برمج", "uml", "diagram", "مخطط"), "اشرحلي مفهوم برمجي بمثال"),
    (("خطة", "جدول", "مهام", "تنظيم", "يومي", "وقت"), "خطة مذاكرة ليومي"),
    (("سعر", "دولار", "ذهب", "أخبار", "ai", "طقس", "بحث"), "أحدث أخبار الـ AI"),
    (("cv", "سيرة", "شغل", "فريلانس", "وظيف", "تقرير", "إيميل"), "اكتبلي إيميل احترافي"),
    (("إنجليزي", "english", "ترجم", "لغة"), "تمرين محادثة إنجليزي"),
)

_FRESH_POOL: tuple[str, ...] = (
    "لخّصلي محاضرة أو PDF",
    "خطة مذاكرة ليومي",
    "أحدث أخبار الـ AI",
    "اعملّي كويز سريع للمراجعة",
    "اكتبلي إيميل احترافي",
    "ارسملي مخطط توضيحي",
    "نضّملي مهام الأسبوع",
    "اشرحلي فكرة معقدة ببساطة",
    "قارن بين خيارين بجدول",
    "سعر الذهب والدولار اليوم",
)


def invalidate_suggestions_cache(user_id: int) -> None:
    _SUGG_CACHE.pop(int(user_id), None)


def _pick_fresh_items(user_id: int, existing: list[str], count: int = 4) -> list[str]:
    bucket = int(time.time() // 1800)  # rotates every 30 min
    seed = int(hashlib.sha256(f"{user_id}:{bucket}".encode()).hexdigest()[:8], 16)
    pool = list(_FRESH_POOL)
    out = list(existing)
    for i in range(len(pool)):
        if len(out) >= count:
            break
        cand = pool[(seed + i * 3) % len(pool)]
        if cand not in out:
            out.append(cand)
    return out[:count]


async def build_personalized_suggestions(user_id: int) -> list[str]:
    uid = int(user_id)
    now = time.monotonic()
    cached = _SUGG_CACHE.get(uid)
    if cached and (now - cached[0]) < _SUGG_CACHE_TTL:
        return list(cached[1])

    picks: list[str] = []
    # 1. Device-aware practical chip
    try:
        from pc.device_orchestrator import get_devices_availability

        av = await get_devices_availability(uid)
        if av.get("phone_online"):
            picks.append("افتح واتساب على الموبايل")
        elif av.get("pc_online"):
            picks.append("لقطة شاشة للكمبيوتر")
    except Exception:
        pass

    # 2. Recent thread topics + user memory hints
    corpus_parts: list[str] = []
    try:
        from core.web_threads import list_user_threads

        for t in list_user_threads(uid, limit=6):
            corpus_parts.append(str(t.get("title") or ""))
    except Exception:
        pass
    try:
        from core.db import get_memories

        mems = await get_memories(uid, limit=6)
        for m in mems or []:
            corpus_parts.append(str(m.get("content") or m if isinstance(m, dict) else m)[:80])
    except Exception:
        pass

    corpus = " ".join(corpus_parts).lower()
    if corpus.strip():
        for kws, label in _TOPIC_SUGGESTIONS:
            if len(picks) >= 3:
                break
            if any(k in corpus for k in kws) and label not in picks:
                picks.append(label)

    # 3. Fill remaining slots from rotating fresh pool
    result = _pick_fresh_items(uid, picks, count=4)
    _SUGG_CACHE[uid] = (now, result)
    return list(result)


def build_web_suggestions_router() -> APIRouter:
    router = APIRouter(prefix="/api/web", tags=["web-suggestions"])

    @router.get("/suggestions")
    async def get_web_suggestions(request: Request) -> dict[str, Any]:
        uid = require_authenticated_user(request)
        items = await build_personalized_suggestions(uid)
        return {"ok": True, "suggestions": items}

    return router


__all__ = [
    "build_personalized_suggestions",
    "build_web_suggestions_router",
    "invalidate_suggestions_cache",
]
