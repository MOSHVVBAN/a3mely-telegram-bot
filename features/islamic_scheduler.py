"""Islamic Hub prayer timings, country preferences, scheduled Azkar loops, and Adhan alerts."""
import json
import re
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from core.db import get_db
from features.islamic_data import (
    COUNTRY_PRESETS,
    PRAYER_URL,
    _clean_zikr_text,
    _fmt_zikr_count,
    _to_12h_ar,
    ensure_azkar_cached,
)

_PRAYER_NAMES_AR = {
    "Fajr": "الفجر",
    "Dhuhr": "الظهر",
    "Asr": "العصر",
    "Maghrib": "المغرب",
    "Isha": "العشاء",
}
_sent_prayer_keys: set[str] = set()


async def set_user_country(user_id: int, chat_id: int, code: str) -> str:
    if code not in COUNTRY_PRESETS:
        code = "eg"
    city, _, label, _, _ = COUNTRY_PRESETS[code]
    db = await get_db()
    await db.execute(
        """
        INSERT INTO islamic_prefs (user_id, chat_id, city, country_code) VALUES (?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET city = excluded.city, country_code = excluded.country_code, chat_id = excluded.chat_id
        """,
        (user_id, chat_id, city, code),
    )
    await db.commit()
    return label


async def get_user_country_code(user_id: int) -> str:
    db = await get_db()
    row = await (await db.execute("SELECT country_code FROM islamic_prefs WHERE user_id = ?", (user_id,))).fetchone()
    code = (row["country_code"] if row and row["country_code"] else "eg")
    return code if code in COUNTRY_PRESETS else "eg"


async def get_prayer_times(user_id: int = 0, country_code: str = "") -> str:
    code = country_code if country_code in COUNTRY_PRESETS else (await get_user_country_code(user_id) if user_id else "eg")
    city, country, label, method, tz_name = COUNTRY_PRESETS[code]
    today = datetime.now(ZoneInfo(tz_name)).strftime("%Y-%m-%d")
    cache_key = f"{code}:{today}"
    db = await get_db()
    row = await (
        await db.execute("SELECT timings_json FROM islamic_prayer_cache WHERE cache_key = ?", (cache_key,))
    ).fetchone()
    if row:
        timings = json.loads(row["timings_json"])
    else:
        try:
            async with httpx.AsyncClient(timeout=10.0, follow_redirects=True) as client:
                resp = await client.get(PRAYER_URL, params={"city": city, "country": country, "method": method})
                resp.raise_for_status()
                timings = resp.json()["data"]["timings"]
            await db.execute(
                "INSERT OR REPLACE INTO islamic_prayer_cache (cache_key, timings_json) VALUES (?, ?)",
                (cache_key, json.dumps(timings)),
            )
            await db.commit()
        except Exception:
            return "تعذر جلب مواقيت الصلاة حالياً، جرب بعد لحظة."
    return (
        f"🕌 مواقيت الصلاة اليوم ({today} — {label}):\n\n"
        f"• الفجر: {_to_12h_ar(timings.get('Fajr', '-'))}\n"
        f"• الشروق: {_to_12h_ar(timings.get('Sunrise', '-'))}\n"
        f"• الظهر: {_to_12h_ar(timings.get('Dhuhr', '-'))}\n"
        f"• العصر: {_to_12h_ar(timings.get('Asr', '-'))}\n"
        f"• المغرب: {_to_12h_ar(timings.get('Maghrib', '-'))}\n"
        f"• العشاء: {_to_12h_ar(timings.get('Isha', '-'))}"
    )


async def _send_scheduled_zikr(bot, user_id: int, chat_id: int) -> None:
    await ensure_azkar_cached()
    db = await get_db()
    row = await (
        await db.execute("SELECT category, content, count_str FROM islamic_azkar ORDER BY RANDOM() LIMIT 1")
    ).fetchone()
    if not row:
        return
    cnt = _fmt_zikr_count(row["count_str"])
    kb = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="🔕 إيقاف تذكير الأذكار", callback_data="islamic:toggle_azkar")]]
    )
    try:
        await bot.send_message(
            chat_id=chat_id,
            text=f"📿 ذكر — {row['category']}:\n\n{_clean_zikr_text(row['content'])}{cnt}",
            reply_markup=kb,
        )
    except Exception:
        pass


async def set_azkar_interval(scheduler, bot, user_id: int, chat_id: int, minutes: int) -> str:
    minutes = max(0, min(minutes, 1440))
    db = await get_db()
    await db.execute(
        """
        INSERT INTO islamic_prefs (user_id, chat_id, azkar_enabled, azkar_interval_min) VALUES (?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            chat_id = excluded.chat_id,
            azkar_enabled = excluded.azkar_enabled,
            azkar_interval_min = excluded.azkar_interval_min
        """,
        (user_id, chat_id, 1 if minutes > 0 else 0, minutes),
    )
    await db.commit()
    job_id = f"azkar_loop_{user_id}"
    if scheduler.get_job(job_id):
        scheduler.remove_job(job_id)
    if minutes > 0 and bot is not None:
        scheduler.add_job(
            _send_scheduled_zikr,
            trigger="interval",
            minutes=minutes,
            args=[bot, user_id, chat_id],
            id=job_id,
            replace_existing=True,
        )
        return f"📿 تم تفعيل تذكير الأذكار في الشات كل {minutes} دقيقة! هبعتلك ذكر جديد تلقائياً ✅\n(ولإيقافه في أي وقت اكتب: «وقف الأذكار»)"
    return "🔕 تم إيقاف تذكير الأذكار التلقائي في الشات."


async def restore_azkar_interval_jobs(scheduler, bot) -> None:
    db = await get_db()
    rows = await (
        await db.execute("SELECT user_id, chat_id, azkar_interval_min FROM islamic_prefs WHERE azkar_enabled = 1 AND azkar_interval_min > 0")
    ).fetchall()
    for r in rows:
        mins = max(1, min(int(r["azkar_interval_min"]), 1440))
        scheduler.add_job(
            _send_scheduled_zikr,
            trigger="interval",
            minutes=mins,
            args=[bot, int(r["user_id"]), int(r["chat_id"])],
            id=f"azkar_loop_{r['user_id']}",
            replace_existing=True,
        )


async def toggle_user_azkar(user_id: int, chat_id: int) -> bool:
    from core.scheduler import scheduler
    db = await get_db()
    row = await (await db.execute("SELECT azkar_enabled FROM islamic_prefs WHERE user_id = ?", (user_id,))).fetchone()
    new_val = 0 if (row and row["azkar_enabled"]) else 1
    await db.execute(
        """
        INSERT INTO islamic_prefs (user_id, chat_id, azkar_enabled, azkar_interval_min) VALUES (?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET azkar_enabled = excluded.azkar_enabled, chat_id = excluded.chat_id,
            azkar_interval_min = CASE WHEN excluded.azkar_enabled = 0 THEN 0 ELSE islamic_prefs.azkar_interval_min END
        """,
        (user_id, chat_id, new_val, 0),
    )
    await db.commit()
    if not new_val and scheduler.get_job(f"azkar_loop_{user_id}"):
        scheduler.remove_job(f"azkar_loop_{user_id}")
    return bool(new_val)


async def toggle_prayer_alerts(user_id: int, chat_id: int) -> bool:
    db = await get_db()
    row = await (await db.execute("SELECT prayer_enabled FROM islamic_prefs WHERE user_id = ?", (user_id,))).fetchone()
    new_val = 0 if (row and row["prayer_enabled"]) else 1
    await db.execute(
        """
        INSERT INTO islamic_prefs (user_id, chat_id, prayer_enabled) VALUES (?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET prayer_enabled = excluded.prayer_enabled, chat_id = excluded.chat_id
        """,
        (user_id, chat_id, new_val),
    )
    await db.commit()
    return bool(new_val)


async def _check_prayer_alerts_tick(bot) -> None:
    db = await get_db()
    users = await (
        await db.execute("SELECT user_id, chat_id, country_code FROM islamic_prefs WHERE prayer_enabled = 1")
    ).fetchall()
    if not users:
        return
    for u in users:
        code = u["country_code"] if u["country_code"] in COUNTRY_PRESETS else "eg"
        _, _, label, _, tz_name = COUNTRY_PRESETS[code]
        now_dt = datetime.now(ZoneInfo(tz_name))
        today = now_dt.strftime("%Y-%m-%d")
        now_hhmm = now_dt.strftime("%H:%M")
        cache_key = f"{code}:{today}"
        row = await (
            await db.execute("SELECT timings_json FROM islamic_prayer_cache WHERE cache_key = ?", (cache_key,))
        ).fetchone()
        if not row:
            await get_prayer_times(country_code=code)
            row = await (
                await db.execute("SELECT timings_json FROM islamic_prayer_cache WHERE cache_key = ?", (cache_key,))
            ).fetchone()
        if not row:
            continue
        timings = json.loads(row["timings_json"])
        for key, ar_name in _PRAYER_NAMES_AR.items():
            t_val = str(timings.get(key, ""))[:5]
            sent_key = f"{u['user_id']}:{today}:{key}"
            if t_val == now_hhmm and sent_key not in _sent_prayer_keys:
                _sent_prayer_keys.add(sent_key)
                try:
                    await bot.send_message(
                        chat_id=u["chat_id"],
                        text=f"🕌 حان الآن موعد أذان {ar_name} ({_to_12h_ar(t_val)}) — {label}\nتقبل الله منا ومنكم صالح الأعمال 🤲",
                    )
                except Exception:
                    pass


def register_prayer_alert_job(scheduler, bot) -> None:
    scheduler.add_job(
        _check_prayer_alerts_tick,
        trigger="interval",
        minutes=1,
        args=[bot],
        id="islamic_prayer_alerts_tick",
        replace_existing=True,
    )


def _hhmm_to_min(hhmm: str, default_min: int) -> int:
    m = re.match(r"(\d{1,2}):(\d{2})", hhmm or "")
    if not m:
        return default_min
    return int(m.group(1)) * 60 + int(m.group(2))


async def _get_today_timings(code: str) -> dict:
    city, country, _, method, tz_name = COUNTRY_PRESETS[code]
    today = datetime.now(ZoneInfo(tz_name)).strftime("%Y-%m-%d")
    cache_key = f"{code}:{today}"
    db = await get_db()
    row = await (
        await db.execute("SELECT timings_json FROM islamic_prayer_cache WHERE cache_key = ?", (cache_key,))
    ).fetchone()
    if row:
        return json.loads(row["timings_json"])
    try:
        async with httpx.AsyncClient(timeout=8.0, follow_redirects=True) as client:
            resp = await client.get(PRAYER_URL, params={"city": city, "country": country, "method": method})
            resp.raise_for_status()
            timings = resp.json()["data"]["timings"]
        await db.execute(
            "INSERT OR REPLACE INTO islamic_prayer_cache (cache_key, timings_json) VALUES (?, ?)",
            (cache_key, json.dumps(timings)),
        )
        await db.commit()
        return timings
    except Exception:
        return {}
