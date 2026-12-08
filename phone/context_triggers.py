"""Smart Context Triggers (أتمتة بناءً على حالة الموبايل — Battery / Wi-Fi / Charging).
Stores user-configured trigger -> routine/action rules in SQLite and runs them automatically
when the Android companion reports a context event via Firebase Relay inbox (with zero sensitive permissions).
"""
from __future__ import annotations

import json
import re
import time
from aiogram import Bot

from core.db import get_db, record_local_brain_hit
from core.scheduler import build_briefing_text
from knowledge.text_utils import normalize_text
from phone.smart_routines import try_local_routine

# Valid context event keys emitted by Android ContextTriggerReceiver:
# - battery_low (<= 15%, not charging)
# - battery_full (100%, charging)
# - wifi_connected (reconnected to Wi-Fi)
# - charger_connected (plugged in)
_EVENT_LABELS = {
    "battery_low": "البطارية وصلت 15% أو أقل 🪫",
    "battery_full": "البطارية شحنت 100% 🔋",
    "wifi_connected": "الاتصال بشبكة الواي فاي 📶",
    "charger_connected": "توصيل الشاحن ⚡",
}


async def init_context_triggers_table() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS phone_context_triggers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            event_type TEXT NOT NULL,
            action_phrase TEXT NOT NULL,
            last_fired_at INTEGER DEFAULT 0,
            active INTEGER DEFAULT 1,
            UNIQUE(user_id, event_type)
        )
        """
    )
    await db.commit()


async def save_context_trigger(user_id: int, event_type: str, action_phrase: str) -> str:
    if event_type not in _EVENT_LABELS:
        return "⚠️ نوع الحدث غير مدعوم."
    db = await get_db()
    await db.execute(
        """
        INSERT INTO phone_context_triggers (user_id, event_type, action_phrase, active)
        VALUES (?, ?, ?, 1)
        ON CONFLICT(user_id, event_type) DO UPDATE SET
            action_phrase = excluded.action_phrase,
            active = 1
        """,
        (user_id, event_type, action_phrase.strip()[:120]),
    )
    await db.commit()
    return (
        f"⚡ تم حفظ الأتمتة التلقائية بنجاح!\n"
        f"• عند: {_EVENT_LABELS[event_type]}\n"
        f"• التنفيذ التلقائي: «{action_phrase.strip()}» ✅"
    )


async def list_context_triggers(user_id: int) -> str:
    db = await get_db()
    rows = await (
        await db.execute(
            "SELECT event_type, action_phrase FROM phone_context_triggers WHERE user_id = ? AND active = 1",
            (user_id,),
        )
    ).fetchall()
    if not rows:
        return (
            "🤖 مفيش أتمتة تلقائية لحالة الموبايل متفعلة لسه.\n\n"
            "💡 تقدر تقولي مثلاً:\n"
            "• «لما البطارية توصل 15% شغل وضع النوم»\n"
            "• «أول ما أوصل الواي فاي ابعتلي ملخص يومي»\n"
            "• «لما الشاحن يتوصل اعمل الموبايل عام»"
        )
    lines = ["⚡ الأتمتة التلقائية لحالة الموبايل:\n"]
    for r in rows:
        lines.append(f"• عند {_EVENT_LABELS.get(r['event_type'], r['event_type'])} ← «{r['action_phrase']}»")
    return "\n".join(lines)


async def handle_phone_context_event(bot: Bot, user_id: int, event_type: str, meta: dict | None = None) -> None:
    """Process an incoming Android context event (with 10-minute cooldown per event type)."""
    meta = meta or {}
    now_ts = int(time.time())
    db = await get_db()
    row = await (
        await db.execute(
            "SELECT id, action_phrase, last_fired_at FROM phone_context_triggers WHERE user_id = ? AND event_type = ? AND active = 1",
            (user_id, event_type),
        )
    ).fetchone()

    # Built-in helpful low/full battery notification even without custom rules
    if not row:
        if event_type == "battery_low":
            pct = int(meta.get("battery_pct", 15))
            await bot.send_message(
                chat_id=user_id,
                text=f"🪫 تنبيه تلقائي من موبايلك: الشحن نزل لـ {pct}%! إلحق حطه في الشاحن قبل ما يفصل 🔌",
            )
        elif event_type == "battery_full":
            await bot.send_message(
                chat_id=user_id,
                text="🔋 موبايلك شحن 100% بالكامل! تقدر تفصل الشاحن دلوقتي للحفاظ على البطارية ✨",
            )
        return

    if now_ts - int(row["last_fired_at"] or 0) < 600:
        return

    await db.execute("UPDATE phone_context_triggers SET last_fired_at = ? WHERE id = ?", (now_ts, row["id"]))
    await db.commit()

    phrase = str(row["action_phrase"])
    norm_phrase = normalize_text(phrase)
    today_str = time.strftime("%Y-%m-%d")

    if any(k in norm_phrase for k in ("ملخص يومي", "ملخص مهامي", "مهامي")):
        briefing = await build_briefing_text(user_id, "", skip_if_empty=False)
        await bot.send_message(
            chat_id=user_id,
            text=f"⚡ تم تشغيل أتمتة ({_EVENT_LABELS.get(event_type, event_type)}):\n\n{briefing or 'مفيش مهام مفتوحة حالياً!'}",
        )
        return

    routine_res = await try_local_routine(user_id, norm_phrase, phrase, today_str)
    if routine_res and not routine_res.startswith("__"):
        await bot.send_message(
            chat_id=user_id,
            text=f"⚡ أتمتة تلقائية ({_EVENT_LABELS.get(event_type, event_type)}):\n{routine_res}",
        )
        return

    from phone.android_tools import try_local_android_command

    cmd_res = await try_local_android_command(user_id, norm_phrase, phrase, today_str)
    if cmd_res:
        await bot.send_message(
            chat_id=user_id,
            text=f"⚡ أتمتة تلقائية ({_EVENT_LABELS.get(event_type, event_type)}):\n{cmd_res}",
        )


async def try_local_context_trigger_command(
    user_id: int, norm: str, clean_raw: str, today_str: str
) -> str | None:
    """Zero-API NLU to configure or list Smart Context Triggers."""
    if norm in ("اتمته الموبايل", "أتمتة الموبايل", "اعدادات الاوتوميشن", "اوامر تلقائيه"):
        await record_local_brain_hit(today_str)
        return await list_context_triggers(user_id)

    patterns = [
        ("battery_low", r"^(?:لما|اول ما|عندما)\s+(?:البطاري[هة]|الشحن)\s+(?:توصل|تقل|تنزل).*?(?:15|20|تخلص|تضعف)\s*%?\s*(.+)$"),
        ("battery_full", r"^(?:لما|اول ما|عندما)\s+(?:البطاري[هة]|الشحن)\s+(?:توصل|يكتمل|تكتمل).*?(?:100|فل|تملي)\s*%?\s*(.+)$"),
        ("wifi_connected", r"^(?:لما|اول ما|عندما)\s+(?:اوصل|اتوصل|يتوصل|الموبايل يتوصل).*?(?:واي فاي|الواي فاي|البيت|النت)\s*(.+)$"),
        ("charger_connected", r"^(?:لما|اول ما|عندما)\s+(?:اوصل|احط|يتوصل).*?(?:الشاحن|الشحن)\s*(.+)$"),
    ]
    for ev_key, pat in patterns:
        m = re.match(pat, norm)
        if m:
            action_part = m.group(1).strip(" :-،")
            if len(action_part) >= 3:
                await record_local_brain_hit(today_str)
                return await save_context_trigger(user_id, ev_key, action_part)
    return None
