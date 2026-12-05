from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from db import get_expenses_summary, get_tasks, get_user_active_reminders
from knowledge import get_knowledge_stats


def main_menu_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="📋 مهامي", callback_data="menu:tasks"),
                InlineKeyboardButton(text="⏰ تذكيراتي", callback_data="menu:reminders"),
            ],
            [
                InlineKeyboardButton(text="💸 مصاريفي", callback_data="menu:expenses"),
                InlineKeyboardButton(text="☀️ ملخص اليوم", callback_data="menu:briefing"),
            ],
        ]
    )


def kb_feedback_keyboard(cache_id: int) -> InlineKeyboardMarkup:
    """Subtle thumbs-up / thumbs-down buttons to verify or auto-purge KB answers."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="👍 رد مفيد", callback_data=f"kb_vote:{cache_id}:up"),
                InlineKeyboardButton(text="👎 غير دقيق", callback_data=f"kb_vote:{cache_id}:down"),
            ]
        ]
    )


async def render_tasks_view(user_id: int) -> tuple[str, InlineKeyboardMarkup | None]:
    tasks = await get_tasks(user_id, include_done=False)
    if not tasks:
        return "📋 معندكش أي مهام مفتوحة دلوقتي! ابعتلي أي مهمة صوت أو كتابة وهسجلها.", None

    lines = [f"📋 مهامك المفتوحة ({len(tasks)}):\n"]
    buttons = []
    for t in tasks[:10]:
        due = f" — 📅 {t['due_date']}" if t["due_date"] else ""
        lines.append(f"• [{t['id']}] {t['title']}{due}")
        short_title = t["title"][:22] + ("…" if len(t["title"]) > 22 else "")
        buttons.append(
            [InlineKeyboardButton(text=f"✅ إنجاز: {short_title}", callback_data=f"task_done:{t['id']}")]
        )
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons)


async def render_reminders_view(user_id: int) -> tuple[str, InlineKeyboardMarkup | None]:
    reminders = await get_user_active_reminders(user_id)
    if not reminders:
        return "⏰ مفيش تذكيرات نشطة حالياً. قولي مثلاً: «فكرني بعد نص ساعة أشرب مية».", None

    lines = [f"⏰ تذكيراتك النشطة ({len(reminders)}):\n"]
    buttons = []
    for r in reminders[:10]:
        when = f"يومياً {r['cron_expr']}" if r["cron_expr"] else r["run_at"][:16].replace("T", " ")
        icon = "🔁" if r["cron_expr"] else "⏰"
        lines.append(f"{icon} [{r['id']}] {r['text']} ({when})")
        short_txt = r["text"][:20] + ("…" if len(r["text"]) > 20 else "")
        buttons.append(
            [InlineKeyboardButton(text=f"❌ إلغاء: {short_txt}", callback_data=f"rem_cancel:{r['id']}")]
        )
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=buttons)


async def render_expenses_view(user_id: int) -> str:
    summary = await get_expenses_summary(user_id, days=30)
    if not summary["by_category"]:
        return "💸 مفيش مصاريف متسجلة آخر 30 يوم.\nقولي مثلاً: «صرفت 120 جنيه قهوة» أو ابعتلي صورة فاتورة!"

    lines = ["💸 ملخص مصاريفك (آخر 30 يوم):\n"]
    totals_by_curr: dict[str, float] = {}
    for row in summary["by_category"]:
        curr = row["currency"]
        totals_by_curr[curr] = totals_by_curr.get(curr, 0.0) + row["total"]
        lines.append(f"• {row['category']}: {row['total']:,.0f} {curr} ({row['count']} عملية)")

    grand = " | ".join(f"{amt:,.0f} {curr}" for curr, amt in totals_by_curr.items())
    lines.append(f"\n💰 الإجمالي: {grand}")
    return "\n".join(lines)


async def render_stats_view(today_str: str) -> str:
    st = await get_knowledge_stats(today_str)
    return (
        "🧠 إحصائيات العقل المحلي الذاتي (A3MELY Brain v2):\n\n"
        f"📚 قاعدة المعرفة (FTS5): {st['kb_entries']:,} معلومة متعلمة ({st['kb_hits']:,} استخدام)\n"
        f"🗣️ الصياغات العامية المكتسبة: {st['learned_patterns']:,} قالب ({st['pattern_hits']:,} تنفيذ محلي)\n"
        f"🎭 بصمات أسلوب المستخدمين: {st['styled_users']:,} مستخدم\n\n"
        f"⚡ ردود محلية اليوم ($0 API): {st['local_today']:,}\n"
        f"🤖 طلبات Gemini API اليوم: {st['ai_today']:,}\n"
        f"💰 نسبة توفير الـ API اليوم: {st['savings_pct']}%"
    )
