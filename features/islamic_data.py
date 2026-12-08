"""Islamic Hub data constants, text formatters, SQLite cache tables, and Azkar/Hadith/Quran loaders."""
import logging
import re

import httpx

from core.db import get_db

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
    for col_sql in (
        "ALTER TABLE islamic_prefs ADD COLUMN country_code TEXT DEFAULT 'eg'",
        "ALTER TABLE islamic_prefs ADD COLUMN azkar_interval_min INTEGER DEFAULT 0",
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
            """
            SELECT category, content, count_str FROM islamic_azkar
            WHERE category LIKE ?
              AND lower(trim(content)) != 'stop'
              AND length(trim(content)) >= 8
            ORDER BY RANDOM() LIMIT ?
            """,
            (f"%{keyword}%", limit),
        )
    ).fetchall()
    if not rows:
        rows = await (
            await db.execute(
                """
                SELECT category, content, count_str FROM islamic_azkar
                WHERE lower(trim(content)) != 'stop' AND length(trim(content)) >= 8
                ORDER BY RANDOM() LIMIT ?
                """,
                (limit,),
            )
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
