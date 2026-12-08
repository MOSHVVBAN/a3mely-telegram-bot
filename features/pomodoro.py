"""Modular Pomodoro Study Timer linked with Android `focus_lock` and study hours tracking."""
import asyncio
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from phone.android_bridge import get_paired_device, send_command_to_phone
from core.brain_backup import backup_db_snapshot
from core.db import get_db, record_local_brain_hit

_active_sessions: dict[int, dict] = {}


async def init_pomodoro_tables() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS pomodoro_sessions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            minutes INTEGER NOT NULL,
            topic TEXT DEFAULT 'مذاكرة',
            completed_date TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.execute("CREATE INDEX IF NOT EXISTS idx_pomo_user_date ON pomodoro_sessions(user_id, completed_date)")
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS active_pomodoro_sessions (
            user_id INTEGER PRIMARY KEY,
            chat_id INTEGER NOT NULL,
            minutes INTEGER NOT NULL,
            break_minutes INTEGER NOT NULL DEFAULT 5,
            topic TEXT DEFAULT 'مذاكرة',
            ends_at_ts REAL NOT NULL
        )
        """
    )
    await db.commit()


async def _delete_active_pomo_row(user_id: int) -> None:
    db = await get_db()
    await db.execute("DELETE FROM active_pomodoro_sessions WHERE user_id = ?", (user_id,))
    await db.commit()


async def log_completed_pomodoro(user_id: int, minutes: int, topic: str, date_str: str) -> None:
    db = await get_db()
    await db.execute(
        "INSERT INTO pomodoro_sessions (user_id, minutes, topic, completed_date) VALUES (?, ?, ?, ?)",
        (user_id, minutes, topic[:60], date_str),
    )
    await db.commit()


async def get_study_stats(user_id: int, tz: ZoneInfo) -> dict:
    today = datetime.now(tz).date()
    today_str = today.strftime("%Y-%m-%d")
    week_ago = (today - timedelta(days=7)).strftime("%Y-%m-%d")
    db = await get_db()

    r_today = await (
        await db.execute(
            "SELECT COALESCE(SUM(minutes), 0) AS mins, COUNT(*) AS cnt FROM pomodoro_sessions WHERE user_id = ? AND completed_date = ?",
            (user_id, today_str),
        )
    ).fetchone()
    r_week = await (
        await db.execute(
            "SELECT COALESCE(SUM(minutes), 0) AS mins FROM pomodoro_sessions WHERE user_id = ? AND completed_date >= ?",
            (user_id, week_ago),
        )
    ).fetchone()
    r_all = await (
        await db.execute(
            "SELECT COALESCE(SUM(minutes), 0) AS mins, COUNT(*) AS cnt FROM pomodoro_sessions WHERE user_id = ?",
            (user_id,),
        )
    ).fetchone()
    return {
        "today_mins": int(r_today["mins"]),
        "today_sessions": int(r_today["cnt"]),
        "week_mins": int(r_week["mins"]),
        "total_mins": int(r_all["mins"]),
        "total_sessions": int(r_all["cnt"]),
    }


def _fmt_duration(total_mins: int) -> str:
    hrs, mins = divmod(total_mins, 60)
    if hrs and mins:
        return f"{hrs} ساعة و {mins} دقيقة"
    if hrs:
        return f"{hrs} ساعة"
    return f"{mins} دقيقة"


async def start_pomodoro_session(
    bot: Bot | None,
    user_id: int,
    chat_id: int,
    tz: ZoneInfo,
    minutes: int = 25,
    break_minutes: int = 5,
    topic: str = "مذاكرة",
) -> str:
    minutes = max(1, min(minutes, 180))
    break_minutes = max(1, min(break_minutes, 30))

    # Cancel any previous session for this user
    prev = _active_sessions.pop(user_id, None)
    if prev and prev.get("task") and not prev["task"].done():
        prev["task"].cancel()

    paired = await get_paired_device(user_id)
    phone_note = ""
    if paired:
        ok, _ = await send_command_to_phone(user_id, "focus_lock", {"minutes": minutes}, timeout_sec=8.0)
        phone_note = "\n🔒 قفلتلك شاشة الموبايل بـ وضع التركيز طول الجلسة!" if ok else "\n⚠️ الموبايل مش متصل حالياً — المؤقت شغال في البوت."

    ends_at = datetime.now(tz) + timedelta(minutes=minutes)
    await _spawn_pomo_timer(bot, user_id, chat_id, tz, minutes, break_minutes, topic, ends_at)

    db = await get_db()
    await db.execute(
        """
        INSERT INTO active_pomodoro_sessions (user_id, chat_id, minutes, break_minutes, topic, ends_at_ts)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            chat_id=excluded.chat_id, minutes=excluded.minutes,
            break_minutes=excluded.break_minutes, topic=excluded.topic, ends_at_ts=excluded.ends_at_ts
        """,
        (user_id, chat_id, minutes, break_minutes, topic[:60], ends_at.timestamp()),
    )
    await db.commit()
    asyncio.create_task(backup_db_snapshot())

    return (
        f"🍅 بدأت جلسة «{topic}» لمدة {minutes} دقيقة!{phone_note}\n"
        f"⏰ هتخلص الساعة {ends_at.strftime('%H:%M')} وهبعتلك تاخد راحة {break_minutes} دقايق.\n"
        "💡 لو حبيت توقفها بدري اكتب: «وقف جلسة المذاكرة»"
    )


async def _spawn_pomo_timer(
    bot: Bot | None,
    user_id: int,
    chat_id: int,
    tz: ZoneInfo,
    minutes: int,
    break_minutes: int,
    topic: str,
    ends_at: datetime,
) -> None:
    remaining_sec = max(1.0, (ends_at - datetime.now(tz)).total_seconds())

    async def _finish_loop() -> None:
        try:
            await asyncio.sleep(remaining_sec)
            _active_sessions.pop(user_id, None)
            await _delete_active_pomo_row(user_id)
            today_str = datetime.now(tz).strftime("%Y-%m-%d")
            await log_completed_pomodoro(user_id, minutes, topic, today_str)
            if await get_paired_device(user_id):
                await send_command_to_phone(user_id, "focus_unlock", {}, timeout_sec=6.0)
            stats = await get_study_stats(user_id, tz)
            if bot is not None:
                kb = InlineKeyboardMarkup(
                    inline_keyboard=[
                        [
                            InlineKeyboardButton(text=f"🍅 جولة جديدة ({minutes} د)", callback_data=f"pomo_start:{minutes}"),
                            InlineKeyboardButton(text="📊 إحصائياتي", callback_data="pomo_stats"),
                        ]
                    ]
                )
                await bot.send_message(
                    chat_id=chat_id,
                    text=(
                        f"🎉 برافو يا بطل! خلصت جلسة «{topic}» ({minutes} دقيقة) وفكيت قفل الموبايل ✅\n"
                        f"☕ خد راحة {break_minutes} دقايق دلوقتي.\n\n"
                        f"📚 مذاكرتك النهاردة: {_fmt_duration(stats['today_mins'])}\n"
                        f"🏆 إجمالي مذاكرتك: {_fmt_duration(stats['total_mins'])} ({stats['total_sessions']} جلسة)"
                    ),
                    reply_markup=kb,
                )
        except asyncio.CancelledError:
            pass

    task = asyncio.create_task(_finish_loop())
    _active_sessions[user_id] = {"task": task, "ends_at": ends_at, "minutes": minutes, "topic": topic}


async def restore_active_pomodoro_sessions(bot: Bot, tz: ZoneInfo) -> None:
    """Restore any running Pomodoro sessions from SQLite after a server restart."""
    db = await get_db()
    rows = await (await db.execute("SELECT * FROM active_pomodoro_sessions")).fetchall()
    now_ts = datetime.now(tz).timestamp()
    for r in rows:
        uid = int(r["user_id"])
        ends_ts = float(r["ends_at_ts"])
        if ends_ts <= now_ts:
            await _delete_active_pomo_row(uid)
            continue
        ends_dt = datetime.fromtimestamp(ends_ts, tz=tz)
        await _spawn_pomo_timer(
            bot, uid, int(r["chat_id"]), tz, int(r["minutes"]), int(r["break_minutes"]), str(r["topic"]), ends_dt
        )


async def stop_pomodoro_session(user_id: int) -> str:
    prev = _active_sessions.pop(user_id, None)
    await _delete_active_pomo_row(user_id)
    if prev and prev.get("task") and not prev["task"].done():
        prev["task"].cancel()
        if await get_paired_device(user_id):
            await send_command_to_phone(user_id, "focus_unlock", {}, timeout_sec=6.0)
        return "🛑 وقفت جلسة المذاكرة وفكيت قفل الموبايل ✅"
    return "مفيش جلسة بومودورو شغالة حالياً."


async def render_pomodoro_view(user_id: int, tz: ZoneInfo) -> tuple[str, InlineKeyboardMarkup]:
    stats = await get_study_stats(user_id, tz)
    active = _active_sessions.get(user_id)
    active_line = (
        f"🟢 جلسة شغالة الآن: «{active['topic']}» (تنتهي {active['ends_at'].strftime('%H:%M')})\n\n"
        if active
        else "⚪ مفيش جلسة شغالة حالياً.\n\n"
    )
    text = (
        "🍅 مؤقت بومودورو للتركيز والمذاكرة:\n\n"
        f"{active_line}"
        f"📅 مذاكرة النهاردة: {_fmt_duration(stats['today_mins'])} ({stats['today_sessions']} جلسة)\n"
        f"📆 آخر 7 أيام: {_fmt_duration(stats['week_mins'])}\n"
        f"🏆 الإجمالي الكلي: {_fmt_duration(stats['total_mins'])} ({stats['total_sessions']} جلسة)\n\n"
        "اختار مدة الجلسة (بتقفل شاشة الموبايل المربوط تلقائياً):"
    )
    rows = [
        [
            InlineKeyboardButton(text="🍅 25 دقيقة", callback_data="pomo_start:25"),
            InlineKeyboardButton(text="📚 45 دقيقة", callback_data="pomo_start:45"),
            InlineKeyboardButton(text="🔥 60 دقيقة", callback_data="pomo_start:60"),
        ]
    ]
    if active:
        rows.append([InlineKeyboardButton(text="🛑 إيقاف الجلسة وفك القفل", callback_data="pomo_stop")])
    return text, InlineKeyboardMarkup(inline_keyboard=rows)


async def try_local_pomodoro_command(
    bot: Bot | None, user_id: int, chat_id: int, norm: str, tz: ZoneInfo, today_str: str
) -> str | None:
    if norm in ("بومودورو", "مذاكرتي", "ساعات مذاكرتي", "احصائيات المذاكره", "pomodoro"):
        await record_local_brain_hit(today_str)
        return "__VIEW_POMODORO__"

    if norm in ("وقف المذاكره", "وقف جلسه المذاكره", "انهي جلسه المذاكره", "الغاء بومودورو", "stop pomodoro"):
        await record_local_brain_hit(today_str)
        return await stop_pomodoro_session(user_id)

    m_start = re.match(
        r"^(?:ابدا|شغل|اعمل)\s+(?:جلسه\s+)?(?:مذاكره|تركيز|بومودورو)(?:\s+(?:لمده\s+)?(\d+)\s*(?:دقيقه|دقايق|دقائق|د)?)?$",
        norm,
    )
    if m_start:
        mins = int(m_start.group(1)) if m_start.group(1) else 25
        await record_local_brain_hit(today_str)
        return await start_pomodoro_session(bot, user_id, chat_id, tz, minutes=mins)
    return None


def build_pomodoro_agent_tools(bot: Bot | None, user_id: int, chat_id: int, tz: ZoneInfo, _mark) -> list:
    async def control_pomodoro_study(action: str, minutes: int = 25, topic: str = "مذاكرة") -> str:
        """Start, stop, or check stats for a Pomodoro study session (auto-locks paired phone with focus_lock).
        `action`: 'start', 'stop', or 'stats'."""
        _mark("control_pomodoro_study")
        if action == "start":
            return await start_pomodoro_session(bot, user_id, chat_id, tz, minutes=minutes, topic=topic)
        if action == "stop":
            return await stop_pomodoro_session(user_id)
        st = await get_study_stats(user_id, tz)
        return f"Today: {_fmt_duration(st['today_mins'])}, Week: {_fmt_duration(st['week_mins'])}, Total: {_fmt_duration(st['total_mins'])}."

    return [control_pomodoro_study]
