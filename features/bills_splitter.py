"""Bill Splitter (تقسيم الخروجات) & Recurring Bills/Subscriptions Tracker.
100% local, zero-API, SQLite-backed with APScheduler reminders."""
import logging
import re
from datetime import datetime
from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from apscheduler.triggers.cron import CronTrigger

from core.db import get_db

_AR_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")


def _norm_nums(text: str) -> str:
    return (text or "").translate(_AR_DIGITS)


async def init_bills_table() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS user_subscriptions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            chat_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            amount REAL NOT NULL DEFAULT 0,
            billing_day INTEGER NOT NULL,
            last_notified_ym TEXT DEFAULT '',
            active INTEGER DEFAULT 1,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_subs_user ON user_subscriptions(user_id, active)"
    )
    await db.commit()


async def add_subscription(
    user_id: int, chat_id: int, name: str, amount: float, billing_day: int
) -> int:
    day = max(1, min(31, int(billing_day)))
    db = await get_db()
    cur = await db.execute(
        "INSERT INTO user_subscriptions (user_id, chat_id, name, amount, billing_day) VALUES (?, ?, ?, ?, ?)",
        (user_id, chat_id, name.strip(), float(amount), day),
    )
    await db.commit()
    return cur.lastrowid


async def list_subscriptions(user_id: int) -> list[dict]:
    db = await get_db()
    cur = await db.execute(
        "SELECT id, name, amount, billing_day FROM user_subscriptions WHERE user_id=? AND active=1 ORDER BY billing_day ASC",
        (user_id,),
    )
    return [dict(r) for r in await cur.fetchall()]


async def delete_subscription(user_id: int, sub_id: int) -> bool:
    db = await get_db()
    cur = await db.execute(
        "UPDATE user_subscriptions SET active=0 WHERE id=? AND user_id=?",
        (sub_id, user_id),
    )
    await db.commit()
    return cur.rowcount > 0


async def render_subscriptions_view(user_id: int) -> tuple[str, InlineKeyboardMarkup]:
    subs = await list_subscriptions(user_id)
    if not subs:
        text = (
            "🧾 <b>اشتراكاتك وفواتيرك الشهرية</b>\n\n"
            "لسه مفيش اشتراكات مسجلة.\n"
            "تقدر تضيف بسهولة بأي رسالة زي:\n"
            "• <code>اشتراك نت 300 يوم 15</code>\n"
            "• <code>فاتورة كهرباء 450 يوم 1</code>\n"
            "• <code>اشتراك جيم 500 يوم 5</code>\n\n"
            "💡 وكمان لتقسيم حساب الخروجات ابعت:\n"
            "• <code>قسم 600 على 4</code>\n"
            "• <code>قسم الحساب: أنا 400، أحمد 200، كريم 0</code>"
        )
        kb = InlineKeyboardMarkup(inline_keyboard=[])
        return text, kb

    total = sum(s["amount"] for s in subs)
    lines = ["🧾 <b>اشتراكاتك وفواتيرك الشهرية:</b>\n"]
    buttons: list[list[InlineKeyboardButton]] = []
    for s in subs:
        amt = f"{s['amount']:g}"
        lines.append(f"• <b>{s['name']}</b> — {amt} ج.م (يوم {s['billing_day']} كل شهر)")
        buttons.append(
            [InlineKeyboardButton(text=f"🗑️ حذف {s['name']}", callback_data=f"bill_del:{s['id']}")]
        )
    lines.append(f"\n💰 <b>الإجمالي الشهري:</b> {total:g} ج.م")
    lines.append("🔔 هفكرك قبل ميعاد كل فاتورة بيوم تلقائياً.")
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons)


async def build_bills_briefing_section(user_id: int, tz) -> str:
    subs = await list_subscriptions(user_id)
    if not subs:
        return ""
    today = datetime.now(tz).day
    upcoming = []
    for s in subs:
        diff = (s["billing_day"] - today) % 31
        if diff in (0, 1):
            when = "النهاردة" if diff == 0 else "بكرة"
            upcoming.append(f"• {s['name']} ({s['amount']:g} ج.م) — {when}")
    if not upcoming:
        return ""
    return "🧾 فواتير واشتراكات قريبة:\n" + "\n".join(upcoming)


def register_bills_reminder_job(scheduler, bot: Bot) -> None:
    """Daily 10:00 AM check to remind users 1 day before each subscription billing_day."""

    async def _check_due_bills() -> None:
        from core.scheduler import get_tz

        now = datetime.now(get_tz())
        ym = now.strftime("%Y-%m")
        tomorrow_day = (now.day % 31) + 1
        db = await get_db()
        cur = await db.execute(
            """
            SELECT id, user_id, chat_id, name, amount, billing_day
            FROM user_subscriptions
            WHERE active=1 AND (billing_day=? OR billing_day=?) AND last_notified_ym != ?
            """,
            (now.day, tomorrow_day, ym),
        )
        rows = await cur.fetchall()
        for r in rows:
            when = "النهاردة" if r["billing_day"] == now.day else "بكرة"
            msg = (
                f"🧾 تذكير فاتورة / اشتراك:\n"
                f"• <b>{r['name']}</b> — {r['amount']:g} ج.م\n"
                f"📅 الميعاد: {when} (يوم {r['billing_day']})"
            )
            try:
                await bot.send_message(chat_id=r["chat_id"], text=msg, parse_mode="HTML")
                await db.execute(
                    "UPDATE user_subscriptions SET last_notified_ym=? WHERE id=?",
                    (ym, r["id"]),
                )
            except Exception:
                logging.debug("Failed sending bill reminder to %s", r["chat_id"])
        await db.commit()

    scheduler.add_job(
        _check_due_bills,
        trigger=CronTrigger(hour=10, minute=0),
        id="daily_bills_reminder",
        replace_existing=True,
    )


# ── Bill Splitter Math ──────────────────────────────────────────────────────

def split_bill_contributions(contributions: dict[str, float]) -> str:
    """Compute fair share & minimal greedy transfers between participants."""
    if len(contributions) < 2:
        return "⚠️ محتاج شخصين على الأقل عشان نقسم الحساب."
    total = sum(contributions.values())
    n = len(contributions)
    share = total / n

    balances = {name: round(paid - share, 2) for name, paid in contributions.items()}
    debtors = sorted([(k, -v) for k, v in balances.items() if v < -0.01], key=lambda x: -x[1])
    creditors = sorted([(k, v) for k, v in balances.items() if v > 0.01], key=lambda x: -x[1])

    transfers: list[str] = []
    i = j = 0
    while i < len(debtors) and j < len(creditors):
        d_name, d_amt = debtors[i]
        c_name, c_amt = creditors[j]
        pay = round(min(d_amt, c_amt), 2)
        if pay > 0.01:
            transfers.append(f"• {d_name} يحول لـ {c_name}: {pay:g} ج.م")
        debtors[i] = (d_name, round(d_amt - pay, 2))
        creditors[j] = (c_name, round(c_amt - pay, 2))
        if debtors[i][1] <= 0.01:
            i += 1
        if creditors[j][1] <= 0.01:
            j += 1

    lines = [
        "🧾 تقسيم الحساب:",
        f"💰 الإجمالي: {total:g} ج.م | 👥 العدد: {n} | نصيب الفرد: {round(share, 2):g} ج.م\n",
    ]
    if transfers:
        lines.append("💸 التسوية:")
        lines.extend(transfers)
    else:
        lines.append("✅ الكل دفع نفس النصيب بالظبط، مفيش تحويلات!")
    return "\n".join(lines)


def parse_bill_split_text(text: str) -> str | None:
    """Parse natural Arabic/English bill-splitting requests at zero cost."""
    t = _norm_nums(text).strip()
    has_split_intent = bool(
        re.search(
            r"(قسم|قاسم|اقسم|حساب الخروجة|قسمة|split|كل واحد\s*(?:يدفع\s*)?كام|كل فرد\s*(?:يدفع\s*)?كام|نصيب كل|واحنا\s*\d+|احنا\s*\d+|عددنا\s*\d+)",
            t,
            re.IGNORECASE,
        )
    )
    if not has_split_intent:
        return None

    # Pattern 1: Named contributions e.g. "قسم الحساب: أنا 400، أحمد 200، كريم 0"
    pairs = re.findall(r"([\u0600-\u06FFa-zA-Z]+)\s*(?:دفع|:|=)?\s*(\d+(?:\.\d+)?)", t)
    skip_words = {
        "قسم", "اقسم", "قاسم", "فاتورة", "الفاتورة", "حساب", "الحساب", "على", "علي", "بين",
        "split", "bill", "دفعت", "دفعنا", "صرفت", "صرفنا", "واحنا", "احنا", "عددنا", "ب", "في", "ف",
    }
    clean_pairs = [(name, float(amt)) for name, amt in pairs if name.lower() not in skip_words]
    if len(clean_pairs) >= 2:
        contribs: dict[str, float] = {}
        for name, amt in clean_pairs:
            contribs[name] = contribs.get(name, 0.0) + amt
        return split_bill_contributions(contribs)

    # Pattern 2: Equal split e.g. "قسم 600 على 4" or "دفعت 1000 ف مطعم واحنا 7 المفروض هيبقي كل واحد كام"
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:جنيه|ج\.م|ج)?\s*(?:على|علي|بين|/)\s*(\d+)", t)
    if not m:
        m_amt = re.search(r"(?:دفعت|دفعنا|صرفت|صرفنا|حسابنا|الحساب|فاتورة|الفاتورة|الاجمالي|الإجمالي)?\s*(\d+(?:\.\d+)?)", t)
        m_cnt = re.search(r"(?:واحنا|احنا|عددنا|بين|على|علي)\s*(\d+)", t)
        if m_amt and m_cnt and m_amt.start() != m_cnt.start():
            m = (m_amt.group(1), m_cnt.group(1))

    if m:
        total = float(m[0] if isinstance(m, tuple) else m.group(1))
        count = int(m[1] if isinstance(m, tuple) else m.group(2))
        if count <= 0:
            return "⚠️ عدد الأشخاص لازم يكون أكبر من صفر."
        share = round(total / count, 2)
        return (
            f"🧾 تقسيم الحساب بالتساوي:\n"
            f"💰 الإجمالي: {total:g} ج.م\n"
            f"👥 عدد الأفراد: {count}\n"
            f"✅ نصيب كل فرد: {share:g} ج.م"
        )
    return None


async def try_local_bills_command(user_id: int, chat_id: int, text: str) -> str | None:
    """Zero-API NLU router for bill splitting & subscription management."""
    t = _norm_nums(text).strip()

    # 1. Bill splitting
    split_res = parse_bill_split_text(t)
    if split_res:
        return split_res

    # 2. List subscriptions
    if re.fullmatch(r"(اشتراكاتي|فواتيري|الاشتراكات|الفواتير|عرض الاشتراكات|عرض الفواتير)", t):
        view_text, _ = await render_subscriptions_view(user_id)
        return view_text

    # 3. Add subscription: "اشتراك نت 300 يوم 15" or "فاتورة كهرباء 450 يوم 1"
    m = re.search(
        r"(?:سجل\s+|اضف\s+|أضف\s+)?(?:اشتراك|فاتورة|فاتوره|باقة|باقه)\s+(.+?)\s+(\d+(?:\.\d+)?)\s*(?:جنيه|ج\.م|ج)?\s*(?:يوم|بتاريخ|كل يوم)\s*(\d{1,2})",
        t,
    )
    if m:
        name, amount, day = m.group(1).strip(), float(m.group(2)), int(m.group(3))
        if not (1 <= day <= 31):
            return "⚠️ يوم الفاتورة لازم يكون بين 1 و 31."
        await add_subscription(user_id, chat_id, name, amount, day)
        return (
            f"✅ تم تسجيل الاشتراك/الفاتورة:\n"
            f"• {name} — {amount:g} ج.م\n"
            f"📅 الميعاد: يوم {day} كل شهر (هفكرك قبلها بيوم 🔔)\n"
            f"تقدر تتابعهم في أي وقت بـ /bills"
        )
    return None
