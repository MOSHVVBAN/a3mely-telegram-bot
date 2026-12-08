"""Modular Habit Tracker + Streak counter with Inline buttons and morning briefing integration."""
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from core.db import get_db, record_local_brain_hit

DEFAULT_STARTER_HABITS = ("صلاة في وقتها", "شرب 2 لتر مية", "مشي 30 دقيقة", "قراءة 10 صفحات")

HABIT_PACKS: dict[str, tuple[str, tuple[str, ...]]] = {
    "worship": ("🕌 عبادة وروحانيات", ("صلاة في وقتها", "أذكار الصباح والمساء", "ورد قرآن يومي")),
    "work": ("💼 شغل وإنتاجية", ("تخطيط مهام اليوم", "ساعة تركيز عميق", "مراجعة الإنجاز")),
    "health": ("💪 صحة ونشاط", ("شرب 2 لتر مية", "مشي 30 دقيقة", "نوم بدري")),
    "study": ("📚 طالب ومذاكرة", ("مذاكرة يومية", "مراجعة محاضرة", "حل تمارين")),
    "growth": ("🧠 تطوير ذات", ("قراءة 10 صفحات", "تعلم مهارة جديدة", "تقليل السوشيال")),
}


async def init_habits_tables() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS habits (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, name)
        )
        """
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS habit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            habit_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            done_date TEXT NOT NULL,
            UNIQUE(habit_id, done_date)
        )
        """
    )
    await db.execute("CREATE INDEX IF NOT EXISTS idx_habits_user ON habits(user_id)")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_habit_logs_lookup ON habit_logs(habit_id, done_date)")
    await db.execute("CREATE INDEX IF NOT EXISTS idx_habit_logs_user_date ON habit_logs(user_id, done_date)")
    await db.commit()


async def add_habit(user_id: int, name: str) -> tuple[bool, str]:
    clean = name.strip()[:45]
    if not clean:
        return False, "اكتب اسم العادة الأول."
    db = await get_db()
    try:
        await db.execute("INSERT INTO habits (user_id, name) VALUES (?, ?)", (user_id, clean))
        await db.commit()
        return True, f"✅ ضفت عادة «{clean}» لمتابع العادات!"
    except Exception:
        return False, f"عادة «{clean}» موجودة عندك بالفعل."


async def seed_starter_habits(user_id: int) -> None:
    db = await get_db()
    for name in DEFAULT_STARTER_HABITS:
        await db.execute("INSERT OR IGNORE INTO habits (user_id, name) VALUES (?, ?)", (user_id, name))
    await db.commit()


async def seed_habit_pack(user_id: int, pack_key: str) -> str:
    pack = HABIT_PACKS.get(pack_key)
    if not pack:
        return "باقة غير موجودة."
    label, items = pack
    db = await get_db()
    for name in items:
        await db.execute("INSERT OR IGNORE INTO habits (user_id, name) VALUES (?, ?)", (user_id, name))
    await db.commit()
    return f"تم إضافة باقة {label}! 🔥"


def _packs_keyboard(include_back: bool = False) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = [
        [
            InlineKeyboardButton(text=HABIT_PACKS["worship"][0], callback_data="habit_pack:worship"),
            InlineKeyboardButton(text=HABIT_PACKS["health"][0], callback_data="habit_pack:health"),
        ],
        [
            InlineKeyboardButton(text=HABIT_PACKS["work"][0], callback_data="habit_pack:work"),
            InlineKeyboardButton(text=HABIT_PACKS["study"][0], callback_data="habit_pack:study"),
        ],
        [
            InlineKeyboardButton(text=HABIT_PACKS["growth"][0], callback_data="habit_pack:growth"),
        ],
    ]
    if include_back:
        rows.append([InlineKeyboardButton(text="🔙 رجوع لعاداتي", callback_data="habit_back")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def render_habit_packs_view() -> tuple[str, InlineKeyboardMarkup]:
    text = (
        "📦 اختار الباقة اللي تناسب يومك وحياتك:\n\n"
        "• 🕌 عبادة وروحانيات: صلاة، أذكار، ورد قرآن\n"
        "• 💪 صحة ونشاط: مية، مشي 30 دقيقة، نوم بدري\n"
        "• 💼 شغل وإنتاجية: تخطيط اليوم، تركيز عميق، مراجعة\n"
        "• 📚 طالب ومذاكرة: مذاكرة يومية، مراجعة، تمارين\n"
        "• 🧠 تطوير ذات: قراءة، مهارة جديدة، تقليل السوشيال\n\n"
        "💡 أو اكتب أي عادة بنفسك: «ضيف عادة ...»"
    )
    return text, _packs_keyboard(include_back=True)


async def delete_habit(user_id: int, habit_id: int) -> bool:
    db = await get_db()
    cur = await db.execute("DELETE FROM habits WHERE id = ? AND user_id = ?", (habit_id, user_id))
    await db.execute("DELETE FROM habit_logs WHERE habit_id = ? AND user_id = ?", (habit_id, user_id))
    await db.commit()
    return cur.rowcount > 0


async def toggle_habit_today(user_id: int, habit_id: int, today_str: str) -> tuple[bool, int]:
    """Toggle today's completion for habit_id. Returns (is_now_done, new_streak)."""
    db = await get_db()
    row = await (
        await db.execute(
            "SELECT id FROM habit_logs WHERE habit_id = ? AND user_id = ? AND done_date = ?",
            (habit_id, user_id, today_str),
        )
    ).fetchone()
    if row:
        await db.execute("DELETE FROM habit_logs WHERE id = ?", (row["id"],))
        is_done = False
    else:
        await db.execute(
            "INSERT OR IGNORE INTO habit_logs (habit_id, user_id, done_date) VALUES (?, ?, ?)",
            (habit_id, user_id, today_str),
        )
        is_done = True
    await db.commit()
    streak = await _compute_streak(habit_id, today_str)
    return is_done, streak


def _calc_streak_from_dates(dates: set[str], today_str: str) -> int:
    if not dates:
        return 0
    cursor_dt = datetime.strptime(today_str, "%Y-%m-%d").date()
    if today_str not in dates:
        cursor_dt -= timedelta(days=1)
    streak = 0
    while cursor_dt.strftime("%Y-%m-%d") in dates:
        streak += 1
        cursor_dt -= timedelta(days=1)
    return streak


async def _compute_streak(habit_id: int, today_str: str) -> int:
    db = await get_db()
    rows = await (
        await db.execute(
            "SELECT done_date FROM habit_logs WHERE habit_id = ? ORDER BY done_date DESC LIMIT 365",
            (habit_id,),
        )
    ).fetchall()
    dates = {r["done_date"] for r in rows}
    return _calc_streak_from_dates(dates, today_str)


async def get_user_habits_with_streaks(user_id: int, today_str: str) -> list[dict]:
    """Fetch all user habits and compute today's status + streaks in 2 queries total (zero N+1)."""
    db = await get_db()
    rows = await (
        await db.execute("SELECT id, name FROM habits WHERE user_id = ? ORDER BY id ASC LIMIT 20", (user_id,))
    ).fetchall()
    if not rows:
        return []

    cutoff_str = (datetime.strptime(today_str, "%Y-%m-%d").date() - timedelta(days=366)).strftime("%Y-%m-%d")
    log_rows = await (
        await db.execute(
            "SELECT habit_id, done_date FROM habit_logs WHERE user_id = ? AND done_date >= ?",
            (user_id, cutoff_str),
        )
    ).fetchall()

    logs_by_habit: dict[int, set[str]] = {}
    for lr in log_rows:
        logs_by_habit.setdefault(int(lr["habit_id"]), set()).add(str(lr["done_date"]))

    result = []
    for r in rows:
        hid = int(r["id"])
        dates = logs_by_habit.get(hid, set())
        result.append(
            {
                "id": hid,
                "name": r["name"],
                "done_today": today_str in dates,
                "streak": _calc_streak_from_dates(dates, today_str),
            }
        )
    return result


async def render_habits_view(user_id: int, tz: ZoneInfo) -> tuple[str, InlineKeyboardMarkup]:
    today_str = datetime.now(tz).strftime("%Y-%m-%d")
    habits = await get_user_habits_with_streaks(user_id, today_str)
    if not habits:
        text = (
            "🔥 متابع العادات اليومية (Habit Tracker):\n\n"
            "لسه مضفتش عادات! اختار باقة تناسب روتينك من تحت بضغطة واحدة،\n"
            "أو اكتبلي أي عادة خاصة بيك (ولو فيها ميعاد هظبطلك تذكيرها أوتوماتيك!) ✨"
        )
        return text, _packs_keyboard(include_back=False)

    done_cnt = sum(1 for h in habits if h["done_today"])
    total = len(habits)
    pct = int(round((done_cnt / total) * 100)) if total else 0
    filled = int(round((done_cnt / total) * 8)) if total else 0
    bar = "█" * filled + "░" * (8 - filled)

    lines = [
        f"🔥 عاداتك اليومية ({done_cnt}/{total} مكتمل):",
        f"[{bar}] {pct}%\n",
    ]
    buttons: list[list[InlineKeyboardButton]] = []
    for h in habits:
        icon = "✅" if h["done_today"] else "⬜"
        streak_txt = f" — 🔥 {h['streak']} يوم" if h["streak"] > 0 else ""
        lines.append(f"{icon} {h['name']}{streak_txt}")
        btn_label = f"✅ {h['name']}" if not h["done_today"] else f"↩️ {h['name']}"
        buttons.append(
            [
                InlineKeyboardButton(text=btn_label[:30], callback_data=f"habit_toggle:{h['id']}"),
                InlineKeyboardButton(text="🗑️", callback_data=f"habit_del:{h['id']}"),
            ]
        )

    buttons.append([InlineKeyboardButton(text="📦 إضافة باقة عادات جاهزة", callback_data="habit_packs_menu")])
    lines.append("\n💡 لإضافة أي عادة خاصة اكتب: «ضيف عادة ...»")
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons)


async def build_habits_briefing_section(user_id: int, tz: ZoneInfo) -> str:
    today_str = datetime.now(tz).strftime("%Y-%m-%d")
    habits = await get_user_habits_with_streaks(user_id, today_str)
    if not habits:
        return ""
    lines = [f"\n🔥 عاداتك اليومية ({len(habits)}):"]
    for h in habits[:6]:
        icon = "✅" if h["done_today"] else "⬜"
        st = f" (سلسلة {h['streak']} يوم 🔥)" if h["streak"] > 0 else ""
        lines.append(f"  {icon} {h['name']}{st}")
    return "\n".join(lines)


async def try_local_habit_command(
    user_id: int, norm: str, clean_raw: str, today_str: str
) -> str | None:
    """Zero-API local NLU for habits."""
    if norm in ("عاداتي", "وريني عاداتي", "متابع العادات", "العادات", "habits"):
        await record_local_brain_hit(today_str)
        return "__VIEW_HABITS__"

    m_add = re.match(r"^(?:ضيف|اضف|سجل|اعمل)\s+عاده\s+(.+)$", norm)
    if m_add:
        _TIME_CUES = ("الساعه", "الساعة", "ساعه", "ساعة", "الصبح", "صباح", "مساء", "بليل", "الظهر", "العصر", "المغرب", "العشاء", "كل يوم", "فكرني", "منبه")
        if any(k in norm for k in _TIME_CUES) or re.search(r"\d", norm):
            return None
        parts = clean_raw.split(maxsplit=2)
        name = parts[2].strip() if len(parts) >= 3 else m_add.group(1).strip()
        _, msg = await add_habit(user_id, name)
        await record_local_brain_hit(today_str)
        return msg

    m_done = re.match(r"^(?:عملت|خلصت|تم)\s+(?:عاده\s+)?(.+)$", norm)
    if m_done:
        target = m_done.group(1).strip()
        habits = await get_user_habits_with_streaks(user_id, today_str)
        for h in habits:
            if target in h["name"] or h["name"] in target:
                if not h["done_today"]:
                    _, streak = await toggle_habit_today(user_id, h["id"], today_str)
                    await record_local_brain_hit(today_str)
                    return f"🔥 عاش يا بطل! سجلت «{h['name']}» النهاردة ✅ (سلسلتك: {streak} يوم متتالي!)"
                await record_local_brain_hit(today_str)
                return f"✅ عادة «{h['name']}» متسجلة النهاردة بالفعل! (سلسلتك: {h['streak']} يوم 🔥)"
    return None


def build_habit_agent_tools(user_id: int, tz: ZoneInfo, _mark) -> list:
    async def manage_daily_habit(action: str, habit_name: str = "") -> str:
        """Manage the user's daily Habit Tracker & Streaks.
        `action`: 'add' (adds ONLY the clean short habit_name, e.g. 'الجري' without time words), 'done' (marks habit_name done today), or 'list' (lists habits & streaks).
        IMPORTANT: If the user specifies a time/schedule (e.g. 'الجري الساعة 7 الصبح كل يوم'), pass ONLY the clean habit name ('الجري') here AND ALSO call `create_daily_reminder` (or `create_reminder`) for that exact time!"""
        _mark("manage_daily_habit")
        today_str = datetime.now(tz).strftime("%Y-%m-%d")
        if action == "add" and habit_name.strip():
            _, msg = await add_habit(user_id, habit_name)
            return msg
        habits = await get_user_habits_with_streaks(user_id, today_str)
        if action == "done" and habit_name.strip():
            for h in habits:
                if habit_name.strip() in h["name"] or h["name"] in habit_name.strip():
                    is_done, streak = await toggle_habit_today(user_id, h["id"], today_str)
                    return f"Habit '{h['name']}' done={is_done}, streak={streak} days."
            return f"Habit '{habit_name}' not found."
        if not habits:
            return "No habits yet. Tell the user they can open /habits."
        return "\n".join(
            f"{'✅' if h['done_today'] else '⬜'} {h['name']} (streak: {h['streak']}d)" for h in habits
        )

    return [manage_daily_habit]