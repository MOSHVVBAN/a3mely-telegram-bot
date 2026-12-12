from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from phone.android_bridge import (
    LATEST_APK_VERSION,
    create_pairing_code,
    get_available_apk_info,
    get_paired_device,
)
from core.calendar_ics import build_gmail_compose_url
from core.db import get_expenses_summary, get_tasks, get_user_active_reminders
from core.google_workspace import build_google_oauth_url, get_connected_google_email
from knowledge import get_knowledge_stats


def main_menu_keyboard(hide_islamic: bool = False) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text="📋 مهامي", callback_data="menu:tasks"),
            InlineKeyboardButton(text="⏰ تذكيراتي", callback_data="menu:reminders"),
        ],
        [
            InlineKeyboardButton(text="💸 مصاريفي", callback_data="menu:expenses"),
            InlineKeyboardButton(text="☀️ ملخص اليوم", callback_data="menu:briefing"),
        ],
        [
            InlineKeyboardButton(text="🔥 عاداتي (Streak)", callback_data="menu:habits"),
            InlineKeyboardButton(text="🍅 بومودورو مذاكرة", callback_data="menu:pomodoro"),
        ],
    ]
    if not hide_islamic:
        rows.append([InlineKeyboardButton(text="🕌 المركز الإسلامي (أذكار/صلاة)", callback_data="menu:islamic")])
    rows.append(
        [
            InlineKeyboardButton(text="📱 التحكم في الموبايل", callback_data="menu:phone"),
            InlineKeyboardButton(text="💻 الكمبيوتر (PC)", callback_data="menu:pc"),
        ]
    )
    rows.append([InlineKeyboardButton(text="👤 ملفي الذكي", callback_data="menu:profile")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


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


async def render_phone_hub_view(
    user_id: int, base_url: str = "", generate_code: bool = False
) -> tuple[str, InlineKeyboardMarkup]:
    dev = await get_paired_device(user_id)
    is_connected = bool(dev and int(dev.get("last_seen") or 0) > 0)
    code = await create_pairing_code(user_id) if (generate_code or not is_connected) else ""

    is_armed = bool(dev and dev.get("anti_theft_armed"))
    app_ver = int(dev.get("app_version", 0)) if dev else 0
    apk_info = get_available_apk_info()
    actual_apk_ver = int(apk_info.get("actual_version") or 0)
    binary_matches_latest = bool(apk_info.get("is_valid_binary") and actual_apk_ver >= LATEST_APK_VERSION)
    is_latest = bool(is_connected and app_ver >= LATEST_APK_VERSION)

    if is_connected:
        state_icon = "🟢 متصل الآن" if dev["online"] else "🟡 مربوط (في الخلفية)"
        bat = f" | 🔋 {dev['battery_pct']}%" if dev["battery_pct"] >= 0 else ""
        if is_latest:
            ver_line = "\n✅ حالة التطبيق: على أحدث إصدار"
        elif binary_matches_latest:
            ver_line = "\n⬆️ يتوفر تحديث جديد للتطبيق"
        else:
            ver_line = "\n⏳ جاري تجهيز التحديث الجديد للتطبيق..."
        code_line = f"\n🔑 كود إعادة الربط (اضغط للنسخ): <code>{code}</code>" if code else ""
        text = (
            "📱 ربط والتحكم في الهاتف:\n\n"
            f"📱 جهازك: {dev['device_name']} ({state_icon}{bat}){ver_line}{code_line}\n\n"
            "اطلب مني اللي تحتاجه في الشات وهنفذه على موبايلك فوراً!\n"
            "🛡️ خصوصيتك محفوظة: كل صلاحية (الملفات، جهات الاتصال، SMS) اختيارية تماماً وتعمل بموافقتك فقط بدون Accessibility وتقدر توقفها في أي وقت."
        )
    else:
        status_block = f"📲 موبايلك لسه مش مربوط!\n🔑 كود الربط السريع (اضغط للنسخ — صالح 10 دقائق): <code>{code}</code>"
        text = (
            "📱 ربط والتحكم في الهاتف:\n\n"
            f"{status_block}\n\n"
            "الخطوات:\n"
            "1️⃣ حمّل وثبّت تطبيق اعملي من الزرار تحت.\n"
            "2️⃣ افتحه واكتب كود الربط.\n"
            "3️⃣ بعدها اطلب مني اللي تحتاجه بس!\n\n"
            "🛡️ خصوصيتك محفوظة: كل الصلاحيات اختيارية تماماً وبموافقتك فقط، وبدون أي خدمات Accessibility."
        )

    if is_latest:
        apk_btn = InlineKeyboardButton(text="✅ التطبيق على أحدث إصدار", callback_data="apk_up_to_date")
    elif binary_matches_latest or not is_connected:
        apk_btn = InlineKeyboardButton(text="📥 تحميل أحدث نسخة من التطبيق", callback_data="send_apk")
    else:
        apk_btn = InlineKeyboardButton(text="⏳ جاري تجهيز التحديث الجديد...", callback_data="send_apk")
    theft_btn = (
        InlineKeyboardButton(text="🔓 إيقاف وضع السرقة (مفعل 🟢)", callback_data="sec_action:antitheft_off")
        if is_armed
        else InlineKeyboardButton(text="🛡️ تفعيل وضع ضد السرقة", callback_data="sec_action:antitheft_on")
    )
    rows = [[apk_btn]]
    if is_connected:
        rows.append([InlineKeyboardButton(text="📸 سيلفي أمان", callback_data="sec_action:snap_front"), theft_btn])
        if not code:
            rows.append([InlineKeyboardButton(text="🔗 إظهار كود إعادة الربط", callback_data="menu:phone_code")])
    else:
        rows.append([InlineKeyboardButton(text="🔄 تحديث حالة الربط", callback_data="menu:phone")])
    kb = InlineKeyboardMarkup(inline_keyboard=rows)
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
        "🧠 إحصائيات ذاكرة اعملي الذكية:\n\n"
        f"📚 معلومات متعلمة: {st['kb_entries']:,} معلومة ({st['kb_hits']:,} استخدام)\n"
        f"🗣️ صياغات وعبارات مكتسبة: {st['learned_patterns']:,} عبارة ({st['pattern_hits']:,} تنفيذ تلقائي)\n"
        f"🎭 أساليب محادثة متعلمة: {st['styled_users']:,} مستخدم\n"
        f"⚡ سرعة الرد الفوري اليوم: {st['local_today']:,} استجابة فورية"
    )
