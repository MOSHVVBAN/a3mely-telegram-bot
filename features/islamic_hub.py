"""Modular Islamic Hub: Prayer Times, Quran Surahs, Azkar, and Hadith with SQLite local self-learning cache."""
import asyncio
import json
import logging
import random
import re
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from core.db import get_db, record_local_brain_hit

AZKAR_URL = "https://raw.githubusercontent.com/nawafalqari/azkar-api/56df51279ab6eb86dc2f6202c7de26c8948331c1/azkar.json"
HADITH_URL = "https://hadis-api-id.vercel.app/hadith/abu-dawud?page=2&limit=300"
QURAN_SURAH_URL = "https://api.alquran.cloud/v1/surah/{num}"
PRAYER_URL = "https://api.aladhan.com/v1/timingsByCity"

SURAH_MAP: dict[str, int] = {
    "الفاتحه": 1, "البقره": 2, "ال عمران": 3, "الكهف": 18, "مريم": 19,
    "يس": 36, "الرحمن": 55, "الواقعه": 56, "الملك": 67, "الضحي": 93,
    "الشرح": 94, "القدر": 97, "العصر": 103, "الكوثر": 108, "الكافرون": 109,
    "النصر": 110, "الاخلاص": 112, "الفلق": 113, "الناس": 114,
}

# (city_en, country_en, label_ar, aladhan_method, tz_name)
COUNTRY_PRESETS: dict[str, tuple[str, str, str, int, str]] = {
    "eg": ("Cairo", "Egypt", "مصر (القاهرة) 🇪🇬", 5, "Africa/Cairo"),
    "sa": ("Riyadh", "Saudi Arabia", "السعودية (الرياض) 🇸🇦", 4, "Asia/Riyadh"),
    "ae": ("Dubai", "United Arab Emirates", "الإمارات (دبي) 🇦🇪", 8, "Asia/Dubai"),
    "kw": ("Kuwait City", "Kuwait", "الكويت 🇰🇼", 9, "Asia/Kuwait"),
    "jo": ("Amman", "Jordan", "الأردن (عمّان) 🇯🇴", 3, "Asia/Amman"),
    "ma": ("Casablanca", "Morocco", "المغرب 🇲🇦", 3, "Africa/Casablanca"),
}

CITY_KEYWORDS: dict[str, str] = {
    "مصر": "eg", "القاهره": "eg", "اسكندريه": "eg", "الاسكندريه": "eg",
    "السعوديه": "sa", "الرياض": "sa", "جده": "sa", "مكه": "sa", "المدينه": "sa",
    "الامارات": "ae", "دبي": "ae", "ابوظبي": "ae",
    "الكويت": "kw", "الاردن": "jo", "عمان": "jo", "المغرب": "ma",
}


def _clean_zikr_text(raw: str) -> str:
    """Strip escaped newlines and stray list-quote artifacts from azkar.json."""
    txt = str(raw or "")
    txt = txt.replace("\\n", "\n").replace("', '", " ").replace("', \"", " ").replace("\", '", " ")
    txt = re.sub(r"[\[\]'\"]+\s*$", "", txt)
    txt = re.sub(r"^[\[\]'\"]+", "", txt)
    txt = re.sub(r"\n{2,}", "\n", txt)
    return txt.strip()


def _fmt_zikr_count(count_str: str) -> str:
    c = str(count_str or "").strip().lstrip("0")
    return f" (×{c})" if c and c != "1" else ""


def _to_12h_ar(hhmm: str) -> str:
    """Convert '17:05 (EET)' or '05:12' -> '5:05 م' / '5:12 ص'."""
    m = re.match(r"(\d{1,2}):(\d{2})", hhmm.strip())
    if not m:
        return hhmm
    h, mins = int(m.group(1)), int(m.group(2))
    period = "ص" if h < 12 else "م"
    h12 = h % 12 or 12
    return f"{h12}:{mins:02d} {period}"


async def init_islamic_tables() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS islamic_prefs (
            user_id INTEGER PRIMARY KEY,
            chat_id INTEGER NOT NULL,
            city TEXT DEFAULT 'Cairo',
            country_code TEXT DEFAULT 'eg',
            azkar_enabled INTEGER DEFAULT 0,
            prayer_enabled INTEGER DEFAULT 0
        )
        """
    )
    try:
        await db.execute("ALTER TABLE islamic_prefs ADD COLUMN country_code TEXT DEFAULT 'eg'")
    except Exception:
        pass
    try:
        await db.execute("ALTER TABLE islamic_prefs ADD COLUMN azkar_interval_min INTEGER DEFAULT 0")
    except Exception:
        pass
    for col_sql in (
        "ALTER TABLE islamic_prefs ADD COLUMN tasbeeh_count INTEGER DEFAULT 0",
        "ALTER TABLE islamic_prefs ADD COLUMN tasbeeh_date TEXT DEFAULT ''",
        "ALTER TABLE islamic_prefs ADD COLUMN hide_hub INTEGER DEFAULT 0",
    ):
        try:
            await db.execute(col_sql)
        except Exception:
            pass
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS islamic_azkar (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category TEXT NOT NULL,
            content TEXT NOT NULL,
            count_str TEXT DEFAULT '1'
        )
        """
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS islamic_hadith (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            number INTEGER,
            arab TEXT NOT NULL
        )
        """
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS islamic_quran (
            surah_num INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            ayahs_text TEXT NOT NULL
        )
        """
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS islamic_prayer_cache (
            cache_key TEXT PRIMARY KEY,
            timings_json TEXT NOT NULL
        )
        """
    )
    await db.execute("CREATE INDEX IF NOT EXISTS idx_azkar_cat ON islamic_azkar(category)")
    await db.commit()


async def ensure_azkar_cached() -> int:
    """Download Azkar once and store permanently in SQLite so future answers are 100% local."""
    db = await get_db()
    row = await (await db.execute("SELECT COUNT(*) AS c FROM islamic_azkar")).fetchone()
    if row and row["c"] > 0:
        return int(row["c"])
    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            resp = await client.get(AZKAR_URL)
            resp.raise_for_status()
            data = resp.json()
        inserted = 0
        for cat, items in data.items():
            if not isinstance(items, list):
                continue
            for it in items:
                if isinstance(it, list):
                    for sub in it:
                        if isinstance(sub, dict) and sub.get("content"):
                            await db.execute(
                                "INSERT INTO islamic_azkar (category, content, count_str) VALUES (?, ?, ?)",
                                (cat, str(sub["content"]).strip(), str(sub.get("count", "1"))),
                            )
                            inserted += 1
                elif isinstance(it, dict) and it.get("content"):
                    await db.execute(
                        "INSERT INTO islamic_azkar (category, content, count_str) VALUES (?, ?, ?)",
                        (cat, str(it["content"]).strip(), str(it.get("count", "1"))),
                    )
                    inserted += 1
        await db.commit()
        return inserted
    except Exception:
        logging.exception("Failed caching Azkar")
        return 0


async def ensure_hadith_cached() -> int:
    """Download Hadith collection once and store permanently in SQLite."""
    db = await get_db()
    row = await (await db.execute("SELECT COUNT(*) AS c FROM islamic_hadith")).fetchone()
    if row and row["c"] > 0:
        return int(row["c"])
    try:
        async with httpx.AsyncClient(timeout=18.0, follow_redirects=True) as client:
            resp = await client.get(HADITH_URL)
            resp.raise_for_status()
            payload = resp.json()
        items = payload.get("items") or payload.get("data", {}).get("hadiths") or []
        inserted = 0
        for h in items:
            arab = str(h.get("arab") or h.get("text") or "").strip()
            if arab:
                await db.execute(
                    "INSERT INTO islamic_hadith (number, arab) VALUES (?, ?)",
                    (int(h.get("number", 0) or 0), arab),
                )
                inserted += 1
        await db.commit()
        return inserted
    except Exception:
        logging.exception("Failed caching Hadith")
        return 0


async def get_azkar_by_category(keyword: str, limit: int = 5) -> str:
    await ensure_azkar_cached()
    db = await get_db()
    rows = await (
        await db.execute(
            "SELECT category, content, count_str FROM islamic_azkar WHERE category LIKE ? ORDER BY RANDOM() LIMIT ?",
            (f"%{keyword}%", limit),
        )
    ).fetchall()
    if not rows:
        rows = await (
            await db.execute("SELECT category, content, count_str FROM islamic_azkar ORDER BY RANDOM() LIMIT ?", (limit,))
        ).fetchall()
    if not rows:
        return "تعذر تحميل الأذكار حالياً، جرب مرة تانية بعد لحظة."
    title = rows[0]["category"]
    lines = [f"📿 {title}:\n"]
    for r in rows:
        cnt = _fmt_zikr_count(r["count_str"])
        lines.append(f"• {_clean_zikr_text(r['content'])}{cnt}\n")
    return "\n".join(lines)[:3900]


async def get_random_hadith(search_word: str = "") -> str:
    await ensure_hadith_cached()
    db = await get_db()
    if search_word:
        row = await (
            await db.execute(
                "SELECT number, arab FROM islamic_hadith WHERE arab LIKE ? ORDER BY RANDOM() LIMIT 1",
                (f"%{search_word}%",),
            )
        ).fetchone()
    else:
        row = None
    if not row:
        row = await (await db.execute("SELECT number, arab FROM islamic_hadith ORDER BY RANDOM() LIMIT 1")).fetchone()
    if not row:
        return "تعذر تحميل الأحاديث حالياً، جرب بعد لحظة."
    num = f" (رقم {row['number']})" if row["number"] else ""
    return f"📖 حديث شريف — سنن أبي داود{num}:\n\n{row['arab'][:3600]}"


async def get_quran_surah(surah_num: int) -> str:
    surah_num = max(1, min(surah_num, 114))
    db = await get_db()
    row = await (
        await db.execute("SELECT name, ayahs_text FROM islamic_quran WHERE surah_num = ?", (surah_num,))
    ).fetchone()
    if row:
        return f"📗 {row['name']}:\n\n{row['ayahs_text'][:3600]}"
    try:
        async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
            resp = await client.get(QURAN_SURAH_URL.format(num=surah_num))
            resp.raise_for_status()
            data = resp.json().get("data", {})
        name = data.get("name", f"سورة رقم {surah_num}")
        ayahs = data.get("ayahs", [])
        text = " ".join(f"{a['text']} ﴿{a['numberInSurah']}﴾" for a in ayahs)
        await db.execute(
            "INSERT OR REPLACE INTO islamic_quran (surah_num, name, ayahs_text) VALUES (?, ?, ?)",
            (surah_num, name, text),
        )
        await db.commit()
        return f"📗 {name}:\n\n{text[:3600]}"
    except Exception:
        return "تعذر جلب السورة حالياً، جرب مرة تانية بعد لحظة."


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


_PRAYER_NAMES_AR = {
    "Fajr": "الفجر",
    "Dhuhr": "الظهر",
    "Asr": "العصر",
    "Maghrib": "المغرب",
    "Isha": "العشاء",
}
_sent_prayer_keys: set[str] = set()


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


async def _get_azkar_time_button(code: str) -> InlineKeyboardButton:
    """Return Morning or Evening Azkar button based on actual daily prayer times, highlighting the best window."""
    tz_name = COUNTRY_PRESETS[code][4]
    now = datetime.now(ZoneInfo(tz_name))
    now_min = now.hour * 60 + now.minute
    timings = await _get_today_timings(code)
    fajr_min = _hhmm_to_min(timings.get("Fajr", ""), 5 * 60)
    sunrise_min = _hhmm_to_min(timings.get("Sunrise", ""), 6 * 60 + 30)
    dhuhr_min = _hhmm_to_min(timings.get("Dhuhr", ""), 12 * 60)
    asr_min = _hhmm_to_min(timings.get("Asr", ""), 15 * 60 + 30)
    maghrib_min = _hhmm_to_min(timings.get("Maghrib", ""), 18 * 60)

    night_len = (24 * 60 - maghrib_min) + fajr_min
    islamic_midnight = (maghrib_min + night_len // 2) % (24 * 60)
    is_morning = (
        (islamic_midnight <= now_min < dhuhr_min)
        if islamic_midnight < dhuhr_min
        else (now_min >= islamic_midnight or now_min < dhuhr_min)
    )
    if is_morning:
        in_best = fajr_min <= now_min <= sunrise_min
        label = "☀️ أذكار الصباح (الوقت الأفضل ✨)" if in_best else "☀️ أذكار الصباح"
        return InlineKeyboardButton(text=label, callback_data="islamic:azkar_morning")
    in_best = asr_min <= now_min <= maghrib_min
    label = "🌙 أذكار المساء (الوقت الأفضل ✨)" if in_best else "🌙 أذكار المساء"
    return InlineKeyboardButton(text=label, callback_data="islamic:azkar_evening")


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
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🕌 مواقيت الصلاة", callback_data="islamic:prayer"),
                InlineKeyboardButton(text="📖 حديث شريف", callback_data="islamic:hadith"),
            ],
            [
                azkar_time_btn,
                InlineKeyboardButton(text="📿 سبحة إلكترونية", callback_data="islamic:tasbeeh"),
            ],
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
        _mark("set_chat_azkar_schedule")
        from core.scheduler import scheduler
        return await set_azkar_interval(scheduler, bot, user_id, chat_id, minutes)

    return [set_chat_azkar_schedule]
