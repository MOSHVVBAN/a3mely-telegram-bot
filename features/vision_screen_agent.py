"""Vision-Guided UI & Screen Reasoning Agent (وكيل الرؤية والتنقل البصري على الموبايل).

Analyzes mobile app / website screenshots using Gemini Vision to extract:
- App & screen classification (e.g., WhatsApp client chat, freelance dashboard, settings, error dialog)
- Interactive UI elements with normalized (0..1000) bounding boxes & tap center coordinates `(x, y)`
- Actionable visual navigation / resolution steps
- Style-matched & profile-grounded suggested replies (for client work conversations on WhatsApp, Fiverr, etc.)

Persists the structured screen map in SQLite (`vision_screen_sessions`) so follow-up commands
("انسخ الرد الأول للموبايل", "افتح التطبيق", "إيه الزرار اللي فوق يمين؟") work reliably across turns & restarts.
"""
from __future__ import annotations

import asyncio
from collections import OrderedDict
import json
import logging
import os
import re
from typing import Any
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from core.db import get_db
from features.smart_profile import format_profile_for_agent
from features.memory_migration import build_migrated_memory_context
from knowledge import get_user_style
from knowledge.semantic_memory_graph import build_semantic_proactive_context
from phone.android_bridge import send_command_to_phone

# Bounded in-memory LRU cache of the user's most recent uploaded screenshot bytes (never stored in SQLite BLOBs)
_LAST_SCREEN_IMAGES: OrderedDict[int, tuple[bytes, str]] = OrderedDict()
_MAX_CACHED_USERS = 40

_VISION_FOLLOWUP_CUES = (
    "سكرين", "اسكرين", "الشاشه", "الشاشة", "الصوره", "الصورة",
    "الرد", "رد عليه", "ارد عليه", "الزرار", "الزر", "احداثيات", "إحداثيات",
    "اضغط", "الخطوه", "الخطوة", "انسخ الرد", "ابعتله", "واتساب", "المحادثه", "المحادثة",
    "screen", "screenshot", "button", "tap", "reply", "ui",
)


def remember_last_screen_image(user_id: int, img_bytes: bytes, mime_type: str = "image/jpeg") -> None:
    """Keep a bounded in-memory copy of the latest screenshot bytes for on-demand Vision UI analysis."""
    if not user_id or not img_bytes:
        return
    _LAST_SCREEN_IMAGES[int(user_id)] = (bytes(img_bytes), mime_type or "image/jpeg")
    _LAST_SCREEN_IMAGES.move_to_end(int(user_id))
    while len(_LAST_SCREEN_IMAGES) > _MAX_CACHED_USERS:
        _LAST_SCREEN_IMAGES.popitem(last=False)


def get_last_screen_image(user_id: int) -> tuple[bytes, str] | None:
    return _LAST_SCREEN_IMAGES.get(int(user_id))


async def init_vision_screen_tables() -> None:
    """Create persistent SQLite table storing structured screen UI analyses per user."""
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS vision_screen_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            app_name TEXT NOT NULL DEFAULT '',
            screen_type TEXT NOT NULL DEFAULT 'general_ui',
            context_summary TEXT NOT NULL DEFAULT '',
            elements_json TEXT NOT NULL DEFAULT '[]',
            steps_json TEXT NOT NULL DEFAULT '[]',
            replies_json TEXT NOT NULL DEFAULT '[]',
            extracted_text TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_vision_sessions_user ON vision_screen_sessions(user_id, id DESC)"
    )
    await db.commit()


def _clamp_1000(val: Any, default: int = 500) -> int:
    try:
        n = int(round(float(val)))
        return max(0, min(1000, n))
    except Exception:
        return default


def normalize_ui_elements(raw_elements: Any) -> list[dict[str, Any]]:
    """Validate and normalize interactive visual elements with 0..1000 boxes & tap center coordinates."""
    if not isinstance(raw_elements, list):
        return []
    cleaned: list[dict[str, Any]] = []
    for item in raw_elements[:20]:
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or item.get("text") or "").strip()[:120]
        if not label:
            continue
        el_type = str(item.get("type") or "button").strip().lower()[:30]
        action_hint = str(item.get("action_hint") or "").strip()[:140]

        bbox = item.get("bbox_1000") or item.get("box_2d")
        if isinstance(bbox, list) and len(bbox) == 4:
            ymin = _clamp_1000(bbox[0], 0)
            xmin = _clamp_1000(bbox[1], 0)
            ymax = _clamp_1000(bbox[2], min(1000, ymin + 60))
            xmax = _clamp_1000(bbox[3], min(1000, xmin + 120))
            if ymax < ymin:
                ymin, ymax = ymax, ymin
            if xmax < xmin:
                xmin, xmax = xmax, xmin
            cx = (xmin + xmax) // 2
            cy = (ymin + ymax) // 2
        else:
            center = item.get("center_xy")
            if isinstance(center, list) and len(center) == 2:
                cx = _clamp_1000(center[0], 500)
                cy = _clamp_1000(center[1], 500)
            else:
                cx = _clamp_1000(item.get("x"), 500)
                cy = _clamp_1000(item.get("y"), 500)
            ymin, xmin = max(0, cy - 25), max(0, cx - 60)
            ymax, xmax = min(1000, cy + 25), min(1000, cx + 60)

        cleaned.append(
            {
                "label": label,
                "type": el_type,
                "bbox_1000": [ymin, xmin, ymax, xmax],
                "center_xy": [cx, cy],
                "position_ar": _describe_position_ar(cx, cy),
                "action_hint": action_hint,
            }
        )
    return cleaned


def _describe_position_ar(cx: int, cy: int) -> str:
    """Turn normalized (x, y) coordinates into human-friendly Arabic screen orientation."""
    v = "أعلى" if cy < 330 else ("أسفل" if cy > 670 else "منتصف")
    h = "اليسار" if cx < 330 else ("اليمين" if cx > 670 else "الوسط")
    return f"{v} {h}"


def _extract_json_object(raw_text: str) -> dict[str, Any]:
    """Robustly parse a JSON object from Gemini Vision response (even if wrapped in markdown fences)."""
    txt = (raw_text or "").strip()
    if not txt:
        return {}
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", txt, flags=re.IGNORECASE)
    if fence:
        txt = fence.group(1).strip()
    try:
        obj = json.loads(txt)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    m = re.search(r"\{[\s\S]*\}", txt)
    if m:
        try:
            obj = json.loads(m.group(0))
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    return {}


def _build_vision_analysis_prompt(
    user_goal: str,
    focus_area: str,
    profile_ctx: str,
    style_hint: str,
    semantic_ctx: str,
) -> str:
    goal_line = user_goal.strip() or "فهم الشاشة، استخراج العناصر التفاعلية وإحداثياتها، واقتراح أفضل خطوات أو ردود مناسبة."
    focus_line = f"\nFocus specifically on: {focus_area.strip()}" if focus_area.strip() else ""
    return (
        "You are A3MELY's Vision-Guided Mobile UI & Screen Reasoning Engine.\n"
        "Analyze the attached mobile app or webpage screenshot with precision and return ONLY a valid JSON object (no markdown commentary) with this exact schema:\n"
        "{\n"
        '  "app_name": "Detected app or site name (e.g. WhatsApp, Fiverr, Mostaql, Android Settings, Chrome)",\n'
        '  "screen_type": "client_chat | job_listing | error_dialog | settings_menu | form_checkout | dashboard | general_ui",\n'
        '  "context_summary": "Concise Arabic summary of what is happening on screen right now",\n'
        '  "extracted_text": "Verbatim key messages, sender name, prices, or error text visible on screen",\n'
        '  "ui_elements": [\n'
        '    {"label": "Exact visible button/input/tab label", "type": "button|input|link|tab|toggle|message", "bbox_1000": [ymin, xmin, ymax, xmax], "action_hint": "What tapping it does in Arabic"}\n'
        "  ],\n"
        '  "resolution_steps": ["Ordered concrete Arabic step-by-step instructions referencing the exact buttons/positions"],\n'
        '  "suggested_replies": [\n'
        '    {"tone": "مباشر وعملي", "text": "Ready-to-send reply strictly matching the user style and REAL skills/projects (ONLY for chat/client/inbox screens; empty list otherwise)"}\n'
        "  ]\n"
        "}\n\n"
        "STRICT GROUNDING RULES:\n"
        "- Coordinates in `bbox_1000` MUST be integers in 0..1000 (`[ymin, xmin, ymax, xmax]`).\n"
        "- For client chats (WhatsApp/Telegram/Fiverr/Upwork/Mostaql): craft 2-3 realistic ready-to-send replies grounded ONLY in the user's real profile, skills, and past projects below. NEVER invent fake skills, years, or portfolio items!\n"
        "- Match the user's own tone cleanly (avoid forced slang like 'يا غالي' or 'يا وحش').\n\n"
        f"USER GOAL: {goal_line}{focus_line}\n"
        f"USER STYLE: {style_hint}\n"
        f"USER VERIFIED PROFILE & PROJECTS:\n{profile_ctx[:2200] or 'No saved profile yet — keep replies honest and general without fabricating projects.'}\n"
        + (f"\nRELATED SEMANTIC MEMORY:\n{semantic_ctx[:800]}\n" if semantic_ctx else "")
    )


def _call_gemini_vision_sync(image_bytes: bytes, mime_type: str, prompt: str) -> str:
    """Invoke Gemini Vision synchronously via google-genai SDK."""
    from google import genai
    from google.genai import types

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return ""
    client = genai.Client(api_key=api_key)
    model_name = os.getenv("GEMINI_VISION_MODEL", os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"))
    resp = client.models.generate_content(
        model=model_name,
        contents=[
            types.Part.from_bytes(data=image_bytes, mime_type=mime_type or "image/jpeg"),
            types.Part.from_text(text=prompt),
        ],
        config=types.GenerateContentConfig(temperature=0.2, max_output_tokens=1800),
    )
    return (getattr(resp, "text", None) or "").strip()


async def analyze_screen_image(
    user_id: int,
    image_bytes: bytes,
    mime_type: str = "image/jpeg",
    *,
    user_goal: str = "",
    focus_area: str = "",
    tz: ZoneInfo | None = None,
) -> dict[str, Any]:
    """Analyze a mobile/web screenshot via Gemini Vision, ground in user profile/style, and persist to SQLite."""
    await init_vision_screen_tables()

    # Load user's verified profile + migrated projects + communication style + semantic memory
    profile_parts: list[str] = []
    try:
        sp = await format_profile_for_agent(user_id)
        if sp:
            profile_parts.append(sp)
    except Exception:
        pass
    try:
        mm = await build_migrated_memory_context(user_id, user_query=user_goal or "مشاريع مهارات شغل عميل")
        if mm:
            profile_parts.append(mm)
    except Exception:
        pass
    profile_ctx = "\n\n".join(profile_parts)

    style_info = await get_user_style(user_id)
    dialect = style_info.get("dialect", "ar_eg")
    style_hint = (
        "Egyptian Arabic, natural, direct, respectful (no forced hype nicknames)"
        if dialect == "ar_eg"
        else ("Clean professional Arabic" if dialect == "ar_msa" else "Clean concise English")
    )

    semantic_ctx = ""
    if user_goal.strip():
        try:
            semantic_ctx = await build_semantic_proactive_context(user_id, user_goal, tz=tz)
        except Exception:
            semantic_ctx = ""

    prompt = _build_vision_analysis_prompt(
        user_goal=user_goal,
        focus_area=focus_area,
        profile_ctx=profile_ctx,
        style_hint=style_hint,
        semantic_ctx=semantic_ctx,
    )

    raw_out = await asyncio.to_thread(_call_gemini_vision_sync, image_bytes, mime_type, prompt)
    parsed = _extract_json_object(raw_out)

    app_name = str(parsed.get("app_name") or "شاشة تطبيق").strip()[:80]
    screen_type = str(parsed.get("screen_type") or "general_ui").strip().lower()[:40]
    context_summary = str(parsed.get("context_summary") or "").strip()[:800]
    extracted_text = str(parsed.get("extracted_text") or "").strip()[:2000]
    elements = normalize_ui_elements(parsed.get("ui_elements"))

    raw_steps = parsed.get("resolution_steps")
    steps = [str(s).strip()[:240] for s in raw_steps if str(s).strip()][:8] if isinstance(raw_steps, list) else []

    raw_replies = parsed.get("suggested_replies")
    replies: list[dict[str, str]] = []
    if isinstance(raw_replies, list):
        for r in raw_replies[:4]:
            if isinstance(r, dict) and str(r.get("text") or "").strip():
                replies.append(
                    {
                        "tone": str(r.get("tone") or "رد مقترح").strip()[:40],
                        "text": str(r.get("text") or "").strip()[:1200],
                    }
                )
            elif isinstance(r, str) and r.strip():
                replies.append({"tone": "رد مقترح", "text": r.strip()[:1200]})

    if not context_summary and raw_out:
        context_summary = raw_out[:500]

    db = await get_db()
    cur = await db.execute(
        """
        INSERT INTO vision_screen_sessions
            (user_id, app_name, screen_type, context_summary, elements_json, steps_json, replies_json, extracted_text)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            int(user_id),
            app_name,
            screen_type,
            context_summary,
            json.dumps(elements, ensure_ascii=False),
            json.dumps(steps, ensure_ascii=False),
            json.dumps(replies, ensure_ascii=False),
            extracted_text,
        ),
    )
    session_id = int(cur.lastrowid or 0)
    await db.commit()

    return {
        "session_id": session_id,
        "app_name": app_name,
        "screen_type": screen_type,
        "context_summary": context_summary,
        "extracted_text": extracted_text,
        "ui_elements": elements,
        "resolution_steps": steps,
        "suggested_replies": replies,
    }


async def get_latest_vision_screen_session(user_id: int) -> dict[str, Any] | None:
    """Load the user's latest persisted screen analysis session from SQLite."""
    try:
        await init_vision_screen_tables()
        db = await get_db()
        row = await (
            await db.execute(
                """
                SELECT id, app_name, screen_type, context_summary, elements_json, steps_json, replies_json, extracted_text, created_at
                FROM vision_screen_sessions
                WHERE user_id = ?
                ORDER BY id DESC LIMIT 1
                """,
                (int(user_id),),
            )
        ).fetchone()
    except Exception:
        return None
    if not row:
        return None
    try:
        elements = json.loads(row["elements_json"] or "[]")
    except Exception:
        elements = []
    try:
        steps = json.loads(row["steps_json"] or "[]")
    except Exception:
        steps = []
    try:
        replies = json.loads(row["replies_json"] or "[]")
    except Exception:
        replies = []
    return {
        "session_id": int(row["id"]),
        "app_name": str(row["app_name"] or ""),
        "screen_type": str(row["screen_type"] or "general_ui"),
        "context_summary": str(row["context_summary"] or ""),
        "ui_elements": elements if isinstance(elements, list) else [],
        "resolution_steps": steps if isinstance(steps, list) else [],
        "suggested_replies": replies if isinstance(replies, list) else [],
        "extracted_text": str(row["extracted_text"] or ""),
        "created_at": str(row["created_at"] or ""),
    }


async def get_vision_session_by_id(user_id: int, session_id: int) -> dict[str, Any] | None:
    try:
        await init_vision_screen_tables()
        db = await get_db()
        row = await (
            await db.execute(
                """
                SELECT id, app_name, screen_type, context_summary, elements_json, steps_json, replies_json, extracted_text
                FROM vision_screen_sessions
                WHERE id = ? AND user_id = ?
                """,
                (int(session_id), int(user_id)),
            )
        ).fetchone()
    except Exception:
        return None
    if not row:
        return None
    return {
        "session_id": int(row["id"]),
        "app_name": str(row["app_name"] or ""),
        "screen_type": str(row["screen_type"] or "general_ui"),
        "context_summary": str(row["context_summary"] or ""),
        "ui_elements": json.loads(row["elements_json"] or "[]"),
        "resolution_steps": json.loads(row["steps_json"] or "[]"),
        "suggested_replies": json.loads(row["replies_json"] or "[]"),
        "extracted_text": str(row["extracted_text"] or ""),
    }


async def build_vision_screen_context_for_agent(user_id: int, user_query: str) -> str:
    """Inject the latest analyzed mobile screen UI map into Agent context on screen/reply follow-ups."""
    q_low = (user_query or "").lower()
    if not any(cue in q_low for cue in _VISION_FOLLOWUP_CUES):
        return ""
    sess = await get_latest_vision_screen_session(user_id)
    if not sess:
        return ""
    lines = [
        f"LAST ANALYZED MOBILE SCREEN (Vision UI Session #{sess['session_id']} — {sess['app_name']} / {sess['screen_type']}):",
        f"Summary: {sess['context_summary'][:400]}",
    ]
    if sess["ui_elements"]:
        el_parts = [
            f"• {e['label']} ({e['type']}) @ ({e['center_xy'][0]},{e['center_xy'][1]}) [{e.get('position_ar', '')}]"
            for e in sess["ui_elements"][:8]
        ]
        lines.append("Interactive UI Elements (0..1000 coords):\n" + "\n".join(el_parts))
    if sess["suggested_replies"]:
        rep_parts = [
            f"{i}. [{r.get('tone', 'رد')}]: {r.get('text', '')[:260]}"
            for i, r in enumerate(sess["suggested_replies"][:3], start=1)
        ]
        lines.append("Suggested Replies Already Prepared:\n" + "\n".join(rep_parts))
    return "\n".join(lines)


def build_vision_action_keyboard(analysis: dict[str, Any]) -> InlineKeyboardMarkup | None:
    """Build 1-Tap phone action buttons (copy suggested reply to phone clipboard / open detected app)."""
    sid = int(analysis.get("session_id") or 0)
    if sid <= 0:
        return None
    rows: list[list[InlineKeyboardButton]] = []
    replies = analysis.get("suggested_replies") or []
    for idx, rep in enumerate(replies[:3]):
        tone = str(rep.get("tone") or f"الرد {idx + 1}")[:22]
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"📋 انسخ الرد {idx + 1} ({tone}) للموبايل",
                    callback_data=f"vis:copy:{sid}:{idx}",
                )
            ]
        )
    app_name = str(analysis.get("app_name") or "").strip()
    if app_name and app_name != "شاشة تطبيق":
        rows.append(
            [
                InlineKeyboardButton(
                    text=f"📱 افتح {app_name[:22]} على الموبايل",
                    callback_data=f"vis:open:{sid}",
                )
            ]
        )
    if (analysis.get("ui_elements") or []) and (analysis.get("resolution_steps") or replies):
        rows.append(
            [
                InlineKeyboardButton(
                    text="⚡ نفّذ الخطوات تلقائياً على الموبايل (Macro)",
                    callback_data=f"vis:macro:{sid}",
                )
            ]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows) if rows else None


def format_vision_analysis_report(analysis: dict[str, Any]) -> str:
    """Render a clean, executive Arabic Telegram report from a Vision UI analysis."""
    lines = [
        f"👁️ تحليل الشاشة البصري — {analysis.get('app_name') or 'التطبيق'}",
        "",
        f"📌 السياق:\n{analysis.get('context_summary') or 'تم تحليل محتوى الشاشة بنجاح.'}",
    ]
    elements = analysis.get("ui_elements") or []
    if elements:
        lines.append("\n🎯 أهم العناصر التفاعلية على الشاشة:")
        for el in elements[:6]:
            cx, cy = el["center_xy"]
            hint = f" — {el['action_hint']}" if el.get("action_hint") else ""
            lines.append(f"• {el['label']} ({el.get('position_ar', '')} | إحداثيات {cx},{cy}){hint}")

    steps = analysis.get("resolution_steps") or []
    if steps:
        lines.append("\n🧭 خطوات التنفيذ المقترحة:")
        for i, st in enumerate(steps[:6], start=1):
            lines.append(f"{i}. {st}")

    replies = analysis.get("suggested_replies") or []
    if replies:
        lines.append("\n💬 ردود مقترحة بأسلوبك ومبنية على خبراتك الحقيقية:")
        for i, r in enumerate(replies[:3], start=1):
            lines.append(f"{i}. ({r.get('tone', 'رد مقترح')}):\n«{r.get('text', '')}»")

    return "\n".join(lines)


async def handle_vision_callback_action(user_id: int, callback_data: str) -> str:
    """Execute 1-Tap phone actions from Vision UI inline buttons (`vis:copy:<sid>:<idx>` or `vis:open:<sid>`)."""
    parts = (callback_data or "").split(":")
    if len(parts) < 3 or parts[0] != "vis":
        return "⚠️ إجراء غير صالح."
    action = parts[1]
    try:
        sid = int(parts[2])
    except ValueError:
        return "⚠️ الجلسة غير صالحة."

    sess = await get_vision_session_by_id(user_id, sid)
    if not sess:
        return "⚠️ بيانات تحليل الشاشة دي قديمة أو مش موجودة."

    if action == "copy" and len(parts) >= 4:
        try:
            idx = int(parts[3])
            reply_txt = str(sess["suggested_replies"][idx]["text"]).strip()
        except Exception:
            return "⚠️ ملقتش الرد المطلوب."
        ok, msg = await send_command_to_phone(user_id, "clipboard", {"text": reply_txt}, timeout_sec=12.0)
        if ok:
            return f"📋 تم نسخ الرد #{idx + 1} لحافظة موبايلك فوراً — اعمل Paste وابعته!"
        return f"⚠️ مقدرتش أنسخه للموبايل دلوقتي ({msg[:120]}) — تقدر تنسخه من الرسالة فوق."

    if action == "open":
        app_name = str(sess.get("app_name") or "").strip()
        if not app_name:
            return "⚠️ مفيش تطبيق محدد للفتح."
        from phone.android_tools import resolve_app_package

        pkg = await resolve_app_package(app_name)
        ok, msg = await send_command_to_phone(
            user_id,
            "open_app",
            {"app": app_name, "package": pkg or ""},
            timeout_sec=12.0,
        )
        if ok:
            return f"📱 فتحتلك {app_name} على موبايلك."
        return f"⚠️ مقدرتش أفتح {app_name} على الموبايل ({msg[:120]})."

    if action == "macro":
        from features.vision_macro_engine import execute_adaptive_ui_macro

        goal_txt = str(sess.get("context_summary") or "تنفيذ خطوات الشاشة الحالية")
        res = await execute_adaptive_ui_macro(
            user_id=user_id,
            goal_text=goal_txt,
            app_name=str(sess.get("app_name") or ""),
            auto_adapt=True,
        )
        return str(res.get("summary") or "⚠️ تعذر تنفيذ خطوات الماكرو حالياً.")

    return "⚠️ إجراء غير مدعوم."


def build_vision_screen_agent_tools(
    bot: Bot | None,
    user_id: int,
    chat_id: int,
    tz: ZoneInfo,
    _mark,
) -> list:
    async def analyze_mobile_screen_ui(
        user_goal: str = "",
        focus_area: str = "",
        send_action_buttons: bool = True,
    ) -> str:
        """Vision-Guided UI & Screen Reasoning tool!
        Analyzes the user's latest attached app/website screenshot (with Gemini Vision) to extract:
        - Detected app & screen context (e.g., WhatsApp client chat, Fiverr/Mostaql screen, settings/error dialog)
        - Interactive UI elements with exact normalized (0..1000) coordinates & screen locations
        - Concrete step-by-step resolution actions
        - Profile-grounded, user-style suggested replies (with 1-tap buttons to copy to phone clipboard or open the app)!
        Call this whenever the user sends a screenshot of a mobile app/website, client chat, or asks for UI steps/coordinates/tailored replies."""
        _mark("analyze_mobile_screen_ui", focus_area=focus_area[:60], user_goal=user_goal[:80])
        cached = get_last_screen_image(user_id)
        if not cached:
            prev = await get_latest_vision_screen_session(user_id)
            if prev:
                return format_vision_analysis_report(prev)
            return (
                "NO_SCREENSHOT_ATTACHED: مفيش سكرين شوت مرفق حالياً — اطلب من المستخدم يبعت سكرين شوت للشاشة "
                "اللي مفتوحة قدامه عشان تحللها وتطلعله العناصر والخطوات أو الرد الأنسب."
            )

        img_bytes, mime_type = cached
        analysis = await analyze_screen_image(
            user_id=user_id,
            image_bytes=img_bytes,
            mime_type=mime_type,
            user_goal=user_goal,
            focus_area=focus_area,
            tz=tz,
        )
        report = format_vision_analysis_report(analysis)
        if send_action_buttons and bot is not None:
            kb = build_vision_action_keyboard(analysis)
            if kb is not None:
                try:
                    await bot.send_message(
                        chat_id=chat_id,
                        text="⚡ إجراءات سريعة على موبايلك من تحليل الشاشة:",
                        reply_markup=kb,
                    )
                except Exception:
                    pass
        return report

    async def execute_mobile_ui_macro(
        goal: str,
        app_name: str = "",
        steps_json: str = "",
        auto_adapt: bool = True,
    ) -> str:
        """Vision UI Agent Automation (Tap & Type Macros + Adaptive Cross-App Execution)!
        Dynamically plans and executes a multi-step sequence on ANY Android app (even without an official API),
        combining contacts lookup, local file search/sharing, app launch, clipboard/typing, and normalized (0..1000)
        Tap/Type/Swipe/Visual Overlay Guide macros — with automatic self-recovery if any step fails!
        Examples:
        - 'افتح واتساب، ابعت لأحمد ملف العقد، وراجع الرد'
        - Execute Tap & Type steps derived from `analyze_mobile_screen_ui` coordinates (`steps_json`).
        Pass optional `steps_json` as a JSON list of steps `[{"action":"open_app|lookup_contact|find_file|share_file|tap|type|swipe|clipboard|intent_action|sms_read|sms_send|wait|overlay_guide", "params":{...}}]` or leave empty for dynamic planning."""
        _mark("execute_mobile_ui_macro", app_name=app_name[:50], goal=goal[:90])
        from features.vision_macro_engine import execute_adaptive_ui_macro

        res = await execute_adaptive_ui_macro(
            user_id=user_id,
            goal_text=goal,
            app_name=app_name,
            explicit_steps_json=steps_json,
            auto_adapt=bool(auto_adapt),
            bot=bot,
            chat_id=chat_id,
        )
        return str(res.get("summary") or "⚠️ تعذر تنفيذ الماكرو حالياً.")

    return [analyze_mobile_screen_ui, execute_mobile_ui_macro]
