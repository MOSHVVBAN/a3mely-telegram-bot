"""Modular Islamic Hub: Interactive UI views, Tasbeeh, Local NLU commands, and Agent Tools.
Data/caching lives in `features/islamic_data.py` and scheduling/prayer alerts live in `features/islamic_scheduler.py`.
All public symbols are re-exported here for 100% backward compatibility.
"""
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from core.db import get_db, record_local_brain_hit
from features.islamic_data import (  # noqa: F401
    AZKAR_URL,
    CITY_KEYWORDS,
    COUNTRY_PRESETS,
    HADITH_URL,
    PRAYER_URL,
    QURAN_SURAH_URL,
    SURAH_MAP,
    _clean_zikr_text,
    _fmt_zikr_count,
    _to_12h_ar,
    ensure_azkar_cached,
    ensure_hadith_cached,
    get_azkar_by_category,
    get_quran_surah,
    get_random_hadith,
    init_islamic_tables,
)
from features.islamic_scheduler import (  # noqa: F401
    _check_prayer_alerts_tick,
    _get_today_timings,
    _hhmm_to_min,
    _send_scheduled_zikr,
    get_prayer_times,
    get_user_country_code,
    register_prayer_alert_job,
    restore_azkar_interval_jobs,
    set_azkar_interval,
    set_user_country,
    toggle_prayer_alerts,
    toggle_user_azkar,
)


async def _get_azkar_time_button(code: str) -> InlineKeyboardButton | None:
    """Show Morning Azkar ONLY during best window (Fajr -> Sunrise) and Evening Azkar ONLY during best window (Asr -> Maghrib)."""
    tz_name = COUNTRY_PRESETS[code][4]
    now = datetime.now(ZoneInfo(tz_name))
    now_min = now.hour * 60 + now.minute
    timings = await _get_today_timings(code)
    fajr_min = _hhmm_to_min(timings.get("Fajr", ""), 5 * 60)
    sunrise_min = _hhmm_to_min(timings.get("Sunrise", ""), 6 * 60 + 30)
    asr_min = _hhmm_to_min(timings.get("Asr", ""), 15 * 60 + 30)
    maghrib_min = _hhmm_to_min(timings.get("Maghrib", ""), 18 * 60)

    if fajr_min <= now_min <= sunrise_min:
        return InlineKeyboardButton(text="☀️ أذكار الصباح", callback_data="islamic:azkar_morning")
    if asr_min <= now_min <= maghrib_min:
        return InlineKeyboardButton(text="🌙 أذكار المساء", callback_data="islamic:azkar_evening")
    return None


async def render_islamic_hub_view(user_id: int) -> tuple[str, InlineKeyboardMarkup]:
    db = await get_db()
    row = await (
        await db.execute(
            "SELECT azkar_enabled, azkar_interval_min, prayer_enabled, country_code FROM islamic_prefs WHERE user_id = ?",
            (user_id,),
        )
    ).fetchone()
    enabled = bool(row and row["azkar_enabled"])
    prayer_on = bool(row and row["prayer_enabled"])
    mins = int(row["azkar_interval_min"] or 0) if row else 0
    code = (row["country_code"] if row and row["country_code"] in COUNTRY_PRESETS else "eg")
    country_label = COUNTRY_PRESETS[code][2]
    azkar_st = f"🟢 كل {mins} دقيقة" if (enabled and mins > 0) else ("🟢 مفعّل" if enabled else "⚪ متوقف")
    prayer_st = "🟢 مفعّل" if prayer_on else "⚪ متوقف"
    text = (
        "🕌 المركز الإسلامي\n\n"
        f"🌍 الدولة: {country_label}\n"
        f"🕌 تنبيه كل صلاة: {prayer_st}\n"
        f"🔔 أذكار الشات: {azkar_st}"
    )
    toggle_btn = InlineKeyboardButton(
        text="🔕 إيقاف أذكار الشات" if enabled else "🔔 أذكار الشات (كل 30 د)",
        callback_data="islamic:toggle_azkar",
    )
    prayer_btn = InlineKeyboardButton(
        text="🔕 إيقاف تنبيه الأذان" if prayer_on else "🕌 تفعيل تنبيه كل صلاة",
        callback_data="islamic:toggle_prayer",
    )
    azkar_time_btn = await _get_azkar_time_button(code)
    second_row = [InlineKeyboardButton(text="📿 سبحة إلكترونية", callback_data="islamic:tasbeeh")]
    if azkar_time_btn is not None:
        second_row.insert(0, azkar_time_btn)
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🕌 مواقيت الصلاة", callback_data="islamic:prayer"),
                InlineKeyboardButton(text="📖 حديث شريف", callback_data="islamic:hadith"),
            ],
            second_row,
            [prayer_btn, toggle_btn],
            [
                InlineKeyboardButton(text="🌍 تغيير الدولة", callback_data="islamic:pick_country"),
                InlineKeyboardButton(text="🙈 إخفاء القسم", callback_data="islamic:hide_hub"),
            ],
        ]
    )
    return text, kb


async def set_islamic_hub_hidden(user_id: int, chat_id: int, hidden: bool = True) -> None:
    db = await get_db()
    await db.execute(
        """
        INSERT INTO islamic_prefs (user_id, chat_id, hide_hub, prayer_enabled, azkar_enabled)
        VALUES (?, ?, ?, 0, 0)
        ON CONFLICT(user_id) DO UPDATE SET
            hide_hub = excluded.hide_hub,
            prayer_enabled = CASE WHEN excluded.hide_hub = 1 THEN 0 ELSE islamic_prefs.prayer_enabled END,
            azkar_enabled = CASE WHEN excluded.hide_hub = 1 THEN 0 ELSE islamic_prefs.azkar_enabled END
        """,
        (user_id, chat_id, 1 if hidden else 0),
    )
    await db.commit()


async def is_islamic_hub_hidden(user_id: int) -> bool:
    db = await get_db()
    row = await (
        await db.execute("SELECT hide_hub FROM islamic_prefs WHERE user_id = ?", (user_id,))
    ).fetchone()
    return bool(row and row["hide_hub"])


async def update_and_render_tasbeeh(user_id: int, chat_id: int, delta: int = 0, reset: bool = False) -> tuple[str, InlineKeyboardMarkup]:
    today = datetime.now(ZoneInfo("Africa/Cairo")).strftime("%Y-%m-%d")
    db = await get_db()
    row = await (
        await db.execute("SELECT tasbeeh_count, tasbeeh_date FROM islamic_prefs WHERE user_id = ?", (user_id,))
    ).fetchone()
    count = int(row["tasbeeh_count"] or 0) if (row and row["tasbeeh_date"] == today) else 0
    if reset:
        count = 0
    else:
        count += delta
    await db.execute(
        """
        INSERT INTO islamic_prefs (user_id, chat_id, tasbeeh_count, tasbeeh_date) VALUES (?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            chat_id = excluded.chat_id,
            tasbeeh_count = excluded.tasbeeh_count,
            tasbeeh_date = excluded.tasbeeh_date
        """,
        (user_id, chat_id, count, today),
    )
    await db.commit()

    pos = count % 100
    if pos < 33:
        phrase, step = "سبحان الله", f"{pos} / 33"
        btn_txt = f"📿 سبّح ({pos + 1} / 33)"
    elif pos < 66:
        c = pos - 33
        phrase, step = "الحمد لله", f"{c} / 33"
        btn_txt = f"📿 سبّح ({c + 1} / 33)"
    elif pos < 99:
        c = pos - 66
        phrase, step = "الله أكبر", f"{c} / 33"
        btn_txt = f"📿 سبّح ({c + 1} / 33)"
    else:
        phrase, step = "لا إله إلا الله وحده لا شريك له، له الملك وله الحمد وهو على كل شيء قدير", "100 / 100 ✨"
        btn_txt = "📿 تمام المئة (100)"

    text = (
        "📿 السبحة الإلكترونية\n\n"
        f"✨ {phrase}\n"
        f"🔢 الدورة الحالية: {step}\n"
        f"📊 إجمالي تسبيحاتك اليوم: {count}"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=btn_txt, callback_data="islamic:tasbeeh_inc")],
            [
                InlineKeyboardButton(text="🔄 تصفير اليوم", callback_data="islamic:tasbeeh_reset"),
                InlineKeyboardButton(text="↩️ رجوع", callback_data="islamic:back"),
            ],
        ]
    )
    return text, kb


def render_country_picker_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🇪🇬 مصر", callback_data="islamic:country_eg"),
                InlineKeyboardButton(text="🇸🇦 السعودية", callback_data="islamic:country_sa"),
                InlineKeyboardButton(text="🇦🇪 الإمارات", callback_data="islamic:country_ae"),
            ],
            [
                InlineKeyboardButton(text="🇰🇼 الكويت", callback_data="islamic:country_kw"),
                InlineKeyboardButton(text="🇯🇴 الأردن", callback_data="islamic:country_jo"),
                InlineKeyboardButton(text="🇲🇦 المغرب", callback_data="islamic:country_ma"),
            ],
            [InlineKeyboardButton(text="↩️ رجوع", callback_data="islamic:back")],
        ]
    )


async def try_local_islamic_command(
    bot, user_id: int, chat_id: int, norm: str, tz: ZoneInfo, today_str: str
) -> str | None:
    from core.scheduler import scheduler

    if norm in ("وقف الاذكار", "اقفل الاذكار", "وقف تذكير الاذكار", "الغي الاذكار", "ايقاف الاذكار"):
        await record_local_brain_hit(today_str)
        return await set_azkar_interval(scheduler, bot, user_id, chat_id, 0)

    if any(w in norm for w in ("اذكار", "ذكار", "ذكر")) and "كل" in norm:
        m_int = re.search(r"كل\s+(\d+)\s*(دقيقه|دقايق|دقائق|د|ساعه|ساعات)", norm)
        m_unit = re.search(r"كل\s+(دقيقه|دقيقتين|ساعه|نص ساعه|نصف ساعه|ربع ساعه)", norm)
        mins = 0
        if m_int:
            val = int(m_int.group(1))
            mins = val * 60 if "ساع" in m_int.group(2) else val
        elif m_unit:
            u = m_unit.group(1)
            mins = 1 if u == "دقيقه" else (2 if u == "دقيقتين" else (60 if u == "ساعه" else (30 if "نص" in u else 15)))
        if mins >= 1:
            await record_local_brain_hit(today_str)
            return await set_azkar_interval(scheduler, bot, user_id, chat_id, mins)

    if norm in ("المركز الاسلامي", "اذكار", "الاذكار", "تفعيل الاذكار", "islamic"):
        await record_local_brain_hit(today_str)
        return "__VIEW_ISLAMIC__"
    if any(k in norm for k in ("مواقيت الصلاه", "مواعيد الصلاه", "اذان", "الصلاه امتي", "ميعاد الصلاه")):
        await record_local_brain_hit(today_str)
        detected = ""
        for kw, c_code in CITY_KEYWORDS.items():
            if kw in norm:
                detected = c_code
                await set_user_country(user_id, user_id, c_code)
                break
        return await get_prayer_times(user_id=user_id, country_code=detected)
    if "اذكار الصباح" in norm:
        await record_local_brain_hit(today_str)
        return await get_azkar_by_category("الصباح")
    if "اذكار المساء" in norm:
        await record_local_brain_hit(today_str)
        return await get_azkar_by_category("المساء")
    if "اذكار النوم" in norm:
        await record_local_brain_hit(today_str)
        return await get_azkar_by_category("النوم")
    if "اذكار بعد الصلاه" in norm:
        await record_local_brain_hit(today_str)
        return await get_azkar_by_category("الصلاة")
    if norm in ("حديث", "حديث شريف", "قولي حديث", "هات حديث", "احاديث") or norm.startswith("حديث عن "):
        await record_local_brain_hit(today_str)
        kw = norm.replace("حديث عن ", "").strip() if norm.startswith("حديث عن ") else ""
        return await get_random_hadith(kw)
    m_surah = re.match(r"^(?:سوره|اقرا سوره|هات سوره)\s+(.+)$", norm)
    if m_surah:
        target = m_surah.group(1).strip()
        num = int(target) if target.isdigit() else SURAH_MAP.get(target)
        if num:
            await record_local_brain_hit(today_str)
            return await get_quran_surah(num)
    return None


def build_islamic_agent_tools(bot, user_id: int, chat_id: int, _mark) -> list:
    async def set_chat_azkar_schedule(minutes: int) -> str:
        """Schedule automatic Azkar messages sent directly in Telegram CHAT every `minutes` (pass 0 to stop).
        NEVER set a phone alarm for Azkar — ALWAYS use this tool!"""
        _mark("set_chat_azkar_schedule", minutes=minutes)
        from core.scheduler import scheduler
        return await set_azkar_interval(scheduler, bot, user_id, chat_id, minutes)

    return [set_chat_azkar_schedule]
