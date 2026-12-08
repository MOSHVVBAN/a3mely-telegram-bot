"""Smart Error Recovery & Offline Fallback for Android Phone Commands.
When a phone alarm fails because the paired phone is offline/timed out:
1. Automatically falls back to scheduling a Telegram Nag Alarm + sending an `.ics` file.
2. Queues the command in SQLite (`deferred_phone_commands`) so it auto-delivers
   to the Android Clock the moment the phone comes back online!
"""
from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from aiogram import Bot

from core.calendar_ics import build_ics_file
from core.db import add_reminder, get_db
from core.scheduler import schedule_daily_reminder, schedule_reminder

DEFERRED_TTL_SEC = 24 * 3600


async def init_deferred_commands_table() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS deferred_phone_commands (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            action TEXT NOT NULL,
            params_json TEXT NOT NULL,
            label TEXT DEFAULT '',
            created_at INTEGER NOT NULL,
            expires_at INTEGER NOT NULL,
            delivered INTEGER DEFAULT 0
        )
        """
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_deferred_user ON deferred_phone_commands(user_id, delivered)"
    )
    await db.commit()


async def queue_deferred_phone_command(
    user_id: int, action: str, params: dict, label: str = ""
) -> int:
    now = int(time.time())
    db = await get_db()
    cur = await db.execute(
        """
        INSERT INTO deferred_phone_commands (user_id, action, params_json, label, created_at, expires_at, delivered)
        VALUES (?, ?, ?, ?, ?, ?, 0)
        """,
        (
            user_id,
            action,
            json.dumps(params, ensure_ascii=False),
            label[:120],
            now,
            now + DEFERRED_TTL_SEC,
        ),
    )
    await db.commit()
    return int(cur.lastrowid)


async def flush_deferred_commands_for_user(bot: Bot | None, user_id: int) -> int:
    """Deliver any unexpired deferred phone commands once the device is back online."""
    from phone.android_bridge import send_command_to_phone

    now = int(time.time())
    db = await get_db()
    await db.execute("DELETE FROM deferred_phone_commands WHERE expires_at < ? OR delivered = 1", (now,))
    rows = await (
        await db.execute(
            """
            SELECT id, action, params_json, label
            FROM deferred_phone_commands
            WHERE user_id = ? AND delivered = 0 AND expires_at >= ?
            ORDER BY id ASC LIMIT 5
            """,
            (user_id, now),
        )
    ).fetchall()
    if not rows:
        await db.commit()
        return 0

    delivered_count = 0
    for r in rows:
        try:
            params = json.loads(r["params_json"])
            ok, msg = await send_command_to_phone(user_id, r["action"], params, timeout_sec=12.0)
            if ok:
                await db.execute("UPDATE deferred_phone_commands SET delivered = 1 WHERE id = ?", (r["id"],))
                delivered_count += 1
                if bot is not None:
                    try:
                        await bot.send_message(
                            chat_id=user_id,
                            text=f"📲 موبايلك رجع أونلاين ونفّذت الأمر المؤجل تلقائياً:\n✅ {msg}",
                        )
                    except Exception:
                        pass
            else:
                break
        except Exception:
            logging.debug("Deferred command delivery skipped for user %s", user_id, exc_info=True)
            break
    await db.commit()
    return delivered_count


async def set_alarm_with_smart_fallback(
    bot: Bot | None,
    user_id: int,
    chat_id: int,
    tz: ZoneInfo,
    hour: int,
    minute: int,
    message: str,
    daily: bool = False,
    run_at: datetime | None = None,
) -> tuple[bool, str]:
    """Try setting native Android Clock alarm; if phone is offline/timed out,
    auto-fallback to Telegram Nag Alarm + .ics calendar file + queue for phone reconnect!"""
    from phone.android_bridge import get_paired_device, send_command_to_phone

    params = {"hour": hour, "minute": minute, "message": message, "daily": daily}
    dev = await get_paired_device(user_id)
    if dev:
        ok, ph_msg = await send_command_to_phone(user_id, "set_alarm", params, timeout_sec=15.0)
        if ok:
            return True, ph_msg
        # If permission error (overlay missing), surface the real permission instruction directly
        if "الظهور فوق التطبيقات" in ph_msg or "صلاحية" in ph_msg:
            return False, ph_msg

    # Smart Fallback: schedule Telegram Nag Alarm + send .ics + defer phone delivery if paired
    now = datetime.now(tz)
    if run_at is None:
        run_at = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if run_at <= now:
            run_at += timedelta(days=1)

    cron_expr = f"{hour:02d}:{minute:02d}" if daily else None
    rem_id = await add_reminder(
        user_id,
        chat_id,
        message,
        run_at.isoformat(),
        cron_expr=cron_expr,
    )
    if bot is not None:
        if daily:
            schedule_daily_reminder(bot, rem_id, chat_id, message, hour, minute, user_id=user_id)
        else:
            schedule_reminder(bot, rem_id, chat_id, message, run_at, user_id=user_id)
            try:
                ics_doc = build_ics_file(rem_id, message, run_at)
                await bot.send_document(
                    chat_id=chat_id,
                    document=ics_doc,
                    caption="📅 ملف تقويم احتياطي — اضغط عليه لو حابب تضيفه مباشرة في منبه التقويم.",
                )
            except Exception:
                pass

    queued_note = ""
    if dev:
        await queue_deferred_phone_command(user_id, "set_alarm", params, label=message)
        queued_note = "\n📲 وأول ما موبايلك يرجع أونلاين هبعته تلقائياً لساعة الموبايل!"

    when_str = f"يومياً {hour:02d}:{minute:02d}" if daily else run_at.strftime("%Y-%m-%d %H:%M")
    return (
        True,
        f"⚠️ موبايلك غير متصل حالياً، ففعّلتلك خطة بديلة تلقائياً:\n"
        f"⏰ سجّلتلك منبه تليجرام متكرر (#{rem_id}) على {when_str} — «{message}» ✅{queued_note}",
    )
