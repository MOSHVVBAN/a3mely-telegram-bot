from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from android_bridge import create_pairing_code, get_paired_device
from calendar_ics import build_gmail_compose_url
from db import get_expenses_summary, get_tasks, get_user_active_reminders
from google_workspace import build_google_oauth_url, get_connected_google_email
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
            [
                InlineKeyboardButton(text="📱 التحكم في الموبايل", callback_data="menu:phone"),
                InlineKeyboardButton(text="🌐 خدمات جوجل", callback_data="menu:google"),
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


async def render_phone_hub_view(user_id: int, base_url: str = "") -> tuple[str, InlineKeyboardMarkup]:
    dev = await get_paired_device(user_id)
    code = await create_pairing_code(user_id)
    apk_url = f"{base_url.rstrip('/')}/download/a3mely-companion.apk" if base_url else "https://moshvvban-a3mely-bot.hf.space/download/a3mely-companion.apk"

    if dev:
        state_icon = "🟢 متصل الآن" if dev["online"] else "🟡 مربوط (في الخلفية)"
        bat = f" | 🔋 {dev['battery_pct']}%" if dev["battery_pct"] >= 0 else ""
        status_block = f"📱 جهازك: {dev['device_name']} ({state_icon}{bat})\n🔑 كود إعادة الربط (لو احتجته): `{code}`"
    else:
        status_block = f"📲 موبايلك لسه مش مربوط!\n🔑 كود الربط السريع بتاعك (صالح 10 دقائق): `{code}`"

    text = (
        "📱 مركز التحكم المباشر في الموبايل (A3MELY Android Bridge):\n\n"
        f"{status_block}\n\n"
        "إزاي تشغله في 30 ثانية؟\n"
        "1️⃣ حمّل وثبّت تطبيق A3MELY Companion الخفيف من الزرار تحت.\n"
        "2️⃣ افتح التطبيق واكتب كود الربط المكون من 6 أرقام.\n"
        "3️⃣ بعدها اطلب مني أي حاجة في الشات:\n"
        "• «ظبطلي منبه الساعة 7 الصبح» (بيظبط ساعة الموبايل الأصلية تلقائياً!)\n"
        "• «افتح الكشاف» / «اطفي الكشاف»\n"
        "• «اعمل الموبايل صامت» / «علي صوت الموبايل» / «موبايلي فين»\n"
        "• «افتح يوتيوب وشغل سورة الكهف» / «افتح اللوكيشن على مدينة نصر»\n"
        "• «بطارية موبايلي كام؟» / «خلي الموبايل يقول بصوت عالي يلا نتحرك»"
    )
    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📥 ابعت ملف التطبيق (APK) في الشات", callback_data="send_apk")],
            [InlineKeyboardButton(text="🌐 رابط مباشر لتحميل APK", url=apk_url)],
            [InlineKeyboardButton(text="🔄 توليد كود ربط جديد", callback_data="menu:phone")],
        ]
    )
    return text, kb


async def render_google_hub_view(user_id: int) -> tuple[str, InlineKeyboardMarkup]:
    connected_email = await get_connected_google_email(user_id)
    oauth_url = build_google_oauth_url(user_id)

    status_line = (
        f"✅ حساب جوجل مربوط تلقائياً: {connected_email}"
        if connected_email
        else "⚡ الوضع الفوري شغال (ملفات تقويم `.ics` + روابط جوجل السريعة بضغطة واحدة)"
    )

    text = (
        "🌐 مركز خدمات Google الذكي:\n\n"
        f"{status_line}\n\n"
        "• أي منبه أو ميعاد بتظبطه ببعتلك معاه ملف تقويم رسمي (`.ics`) يرن برنة موبايلك الأصلية + زرار تقويم جوجل 📅\n"
        "• تقدر تقولي: «اعملي ميتنج جوجل ميت» أو «ابعت ايميل لـ كذا بعنوان كذا» وهجهزهولك فوراً!"
    )

    rows = [
        [
            InlineKeyboardButton(text="📹 غرفة Google Meet فورية", url="https://meet.google.com/new"),
            InlineKeyboardButton(text="📧 إرسال Gmail سريع", url=build_gmail_compose_url()),
        ],
        [
            InlineKeyboardButton(text="📅 فتح Google Calendar", url="https://calendar.google.com"),
        ],
    ]
    if oauth_url and not connected_email:
        rows.insert(0, [InlineKeyboardButton(text="🔗 ربط حساب Google رسمياً (مزامنة تلقائية)", url=oauth_url)])

    return text, InlineKeyboardMarkup(inline_keyboard=rows)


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
