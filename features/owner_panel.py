"""Owner-Only Control Panel (`/busy`, `/admin_stats`, 2-minute ticket follow-up).
Strictly locked to verified owner (`is_verified_owner`); completely invisible to regular users."""
import asyncio
import logging
import os
import time
from datetime import datetime

from aiogram import Bot

from core.db import get_db
from core.scheduler import get_tz
from features.owner_bridge import is_verified_owner


async def is_owner_busy() -> bool:
    db = await get_db()
    cur = await db.execute("SELECT value FROM owner_config WHERE key='owner_busy'")
    row = await cur.fetchone()
    return bool(row and row["value"] == "1")


async def toggle_owner_busy() -> bool:
    currently_busy = await is_owner_busy()
    new_val = "0" if currently_busy else "1"
    db = await get_db()
    await db.execute(
        "INSERT INTO owner_config (key, value) VALUES ('owner_busy', ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (new_val,),
    )
    await db.commit()
    return new_val == "1"


_last_followup_sent: dict[int, float] = {}


def schedule_ticket_followup(bot: Bot, ticket_id: int, user_chat_id: int, delay_sec: int = 120) -> None:
    """If a ticket is still open after 2 minutes, send at most ONE polite reassurance per user every 5 min."""

    async def _followup() -> None:
        await asyncio.sleep(delay_sec)
        try:
            now_ts = time.time()
            if now_ts - _last_followup_sent.get(user_chat_id, 0.0) < 300:
                return
            db = await get_db()
            cur = await db.execute("SELECT status FROM support_tickets WHERE id=?", (ticket_id,))
            row = await cur.fetchone()
            if row and row["status"] == "open":
                _last_followup_sent[user_chat_id] = now_ts
                await bot.send_message(
                    chat_id=user_chat_id,
                    text="⚡ جاري وضع اللمسات الأخيرة ومعالجة الجودة... لحظات ويكون جاهز!",
                )
        except Exception:
            logging.debug("Ticket #%s follow-up skipped", ticket_id)

    asyncio.create_task(_followup())


async def build_admin_stats_report() -> str:
    """Build a private daily executive report for the verified owner only."""
    db = await get_db()
    today_str = datetime.now(get_tz()).strftime("%Y-%m-%d")

    total_users = (await (await db.execute("SELECT COUNT(*) as c FROM users")).fetchone())["c"]
    new_today = (
        await (
            await db.execute("SELECT COUNT(*) as c FROM users WHERE date(created_at)=date('now')")
        ).fetchone()
    )["c"]
    usage = await (
        await db.execute("SELECT ai_calls, local_hits FROM global_usage WHERE day=?", (today_str,))
    ).fetchone()
    ai_calls = usage["ai_calls"] if usage else 0
    local_hits = usage["local_hits"] if usage else 0
    total_reqs = ai_calls + local_hits
    save_pct = round((local_hits / total_reqs) * 100, 1) if total_reqs else 100.0

    total_usage = await (
        await db.execute("SELECT COALESCE(SUM(ai_calls),0) as ai_all, COALESCE(SUM(local_hits),0) as loc_all FROM global_usage")
    ).fetchone()
    ai_all = total_usage["ai_all"] if total_usage else 0
    loc_all = total_usage["loc_all"] if total_usage else 0

    daily_cap = int(os.getenv("GLOBAL_DAILY_API_CAP", os.getenv("GLOBAL_DAILY_AI_LIMIT", "50000")))
    cap_pct = round((ai_calls / daily_cap) * 100, 1) if daily_cap > 0 else 0.0

    open_t = (
        await (
            await db.execute("SELECT COUNT(*) as c FROM support_tickets WHERE status='open'")
        ).fetchone()
    )["c"]
    done_t = (
        await (
            await db.execute("SELECT COUNT(*) as c FROM support_tickets WHERE status='answered'")
        ).fetchone()
    )["c"]
    busy = await is_owner_busy()
    mode_str = "🌙 مشغول (صامت)" if busy else "🟢 متاح"

    return (
        f"📊 تقرير المالك ({today_str})\n\n"
        f"👥 إجمالي المستخدمين: {total_users} (جدد اليوم: +{new_today})\n"
        f"🤖 استهلاك الـ API اليوم: {ai_calls} / {daily_cap} ({cap_pct}%)\n"
        f"⚡ ردود محلية اليوم (0 API): {local_hits} | توفير: {save_pct}%\n"
        f"📈 الإجمالي التراكمي: {ai_all} API | {loc_all} محلي\n"
        f"📩 التذاكر: {open_t} مفتوحة | {done_t} مكتملة\n"
        f"🔔 حالتك الحالية: {mode_str}\n\n"
        f"💡 استخدم /busy لتبديل وضع متاح/مشغول."
    )