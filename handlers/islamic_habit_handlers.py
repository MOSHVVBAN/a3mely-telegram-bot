"""Dedicated aiogram Router for Islamic Hub, Habits, and Pomodoro commands & inline callbacks."""
from datetime import datetime
from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.types import CallbackQuery, Message

from core.scheduler import get_tz
from features.azkar_cards import advance_azkar_deck, start_azkar_deck
from features.habits import (
    delete_habit,
    render_habit_packs_view,
    render_habits_view,
    seed_habit_pack,
    seed_starter_habits,
    toggle_habit_today,
)
from features.islamic_hub import (
    get_prayer_times,
    get_quran_surah,
    get_random_hadith,
    render_country_picker_kb,
    render_islamic_hub_view,
    set_azkar_interval,
    set_islamic_hub_hidden,
    set_user_country,
    toggle_prayer_alerts,
    toggle_user_azkar,
    update_and_render_tasbeeh,
)
from features.pomodoro import render_pomodoro_view, start_pomodoro_session, stop_pomodoro_session

islamic_habit_router = Router()


@islamic_habit_router.message(Command("habits"))
async def handle_habits_cmd(message: Message) -> None:
    text, kb = await render_habits_view(message.from_user.id, get_tz())
    await message.answer(text, reply_markup=kb)


@islamic_habit_router.message(Command("pomodoro"))
async def handle_pomodoro_cmd(message: Message) -> None:
    text, kb = await render_pomodoro_view(message.from_user.id, get_tz())
    await message.answer(text, reply_markup=kb)


@islamic_habit_router.message(Command("islamic"))
async def handle_islamic_cmd(message: Message) -> None:
    text, kb = await render_islamic_hub_view(message.from_user.id)
    await message.answer(text, reply_markup=kb)


@islamic_habit_router.callback_query(F.data.startswith("islamic:"))
async def handle_islamic_cb(callback: CallbackQuery, bot: Bot) -> None:
    act = callback.data.split(":", 1)[1]
    uid = callback.from_user.id
    if act == "prayer":
        await callback.answer("مواقيت الصلاة 🕌")
        await callback.message.answer(await get_prayer_times(user_id=uid))
    elif act == "pick_country":
        await callback.answer()
        try:
            await callback.message.edit_reply_markup(reply_markup=render_country_picker_kb())
        except Exception:
            pass
    elif act == "back":
        await callback.answer()
        text, kb = await render_islamic_hub_view(uid)
        try:
            await callback.message.edit_text(text, reply_markup=kb)
        except Exception:
            pass
    elif act.startswith("country_"):
        code = act.split("_", 1)[1]
        label = await set_user_country(uid, callback.message.chat.id, code)
        await callback.answer(f"تم ضبط التوقيت على {label} ✅")
        text, kb = await render_islamic_hub_view(uid)
        try:
            await callback.message.edit_text(text, reply_markup=kb)
        except Exception:
            pass
    elif act == "azkar_morning":
        await callback.answer("أذكار الصباح ☀️")
        text, kb = await start_azkar_deck(uid, "الصباح", "أذكار الصباح")
        try:
            await callback.message.edit_text(text, reply_markup=kb)
        except Exception:
            await callback.message.answer(text, reply_markup=kb)
    elif act == "azkar_evening":
        await callback.answer("أذكار المساء 🌙")
        text, kb = await start_azkar_deck(uid, "المساء", "أذكار المساء")
        try:
            await callback.message.edit_text(text, reply_markup=kb)
        except Exception:
            await callback.message.answer(text, reply_markup=kb)
    elif act in ("azk_tap", "azk_skip"):
        try:
            await callback.answer("تقبل الله 📿" if act == "azk_tap" else "")
        except Exception:
            pass
        res = advance_azkar_deck(uid, skip=(act == "azk_skip"))
        if res:
            text, kb = res
            try:
                await callback.message.edit_text(text, reply_markup=kb)
            except Exception:
                pass
    elif act == "hadith":
        await callback.answer("حديث شريف 📖")
        await callback.message.answer(await get_random_hadith())
    elif act == "surah_114":
        await callback.answer("سورة الناس 📗")
        await callback.message.answer(await get_quran_surah(114))
    elif act in ("tasbeeh", "tasbeeh_inc", "tasbeeh_reset"):
        delta = 1 if act == "tasbeeh_inc" else 0
        reset = act == "tasbeeh_reset"
        try:
            await callback.answer("تقبل الله 📿" if delta else ("تم التصفير" if reset else ""))
        except Exception:
            pass
        text, kb = await update_and_render_tasbeeh(uid, callback.message.chat.id, delta=delta, reset=reset)
        try:
            await callback.message.edit_text(text, reply_markup=kb)
        except Exception:
            pass
    elif act == "hide_hub":
        await set_islamic_hub_hidden(uid, callback.message.chat.id, hidden=True)
        await callback.answer("تم إخفاء القسم الإسلامي وإيقاف تنبيهاته ✅")
        try:
            await callback.message.edit_text(
                "✅ تم إخفاء القسم الإسلامي من قائمتك الرئيسية وإيقاف تنبيهاته.\n"
                "(لو حبيت ترجّعه في أي وقت ابعت /islamic)"
            )
        except Exception:
            pass
    elif act == "toggle_prayer":
        on = await toggle_prayer_alerts(uid, callback.message.chat.id)
        await callback.answer("تم تفعيل تنبيه كل صلاة تلقائياً 🕌" if on else "تم إيقاف تنبيه الأذان 🔕")
        text, kb = await render_islamic_hub_view(uid)
        try:
            await callback.message.edit_text(text, reply_markup=kb)
        except Exception:
            pass
    elif act == "toggle_azkar":
        from core.scheduler import scheduler
        enabled = await toggle_user_azkar(uid, callback.message.chat.id)
        if enabled:
            await set_azkar_interval(scheduler, bot, uid, callback.message.chat.id, 30)
        await callback.answer("تم تفعيل أذكار الشات كل 30 دقيقة 🔔" if enabled else "تم إيقاف أذكار الشات 🔕")
        text, kb = await render_islamic_hub_view(uid)
        try:
            await callback.message.edit_text(text, reply_markup=kb)
        except Exception:
            pass


@islamic_habit_router.callback_query(F.data == "habit_seed")
async def handle_habit_seed_cb(callback: CallbackQuery) -> None:
    await seed_starter_habits(callback.from_user.id)
    text, kb = await render_habits_view(callback.from_user.id, get_tz())
    await callback.answer("تم إضافة العادات الجاهزة! 🔥")
    await callback.message.edit_text(text, reply_markup=kb)


@islamic_habit_router.callback_query(F.data == "habit_packs_menu")
async def handle_habit_packs_menu_cb(callback: CallbackQuery) -> None:
    text, kb = render_habit_packs_view()
    await callback.answer()
    await callback.message.edit_text(text, reply_markup=kb)


@islamic_habit_router.callback_query(F.data == "habit_back")
async def handle_habit_back_cb(callback: CallbackQuery) -> None:
    text, kb = await render_habits_view(callback.from_user.id, get_tz())
    await callback.answer()
    await callback.message.edit_text(text, reply_markup=kb)


@islamic_habit_router.callback_query(F.data.startswith("habit_pack:"))
async def handle_habit_pack_cb(callback: CallbackQuery) -> None:
    pack_key = callback.data.split(":", 1)[1]
    msg = await seed_habit_pack(callback.from_user.id, pack_key)
    text, kb = await render_habits_view(callback.from_user.id, get_tz())
    await callback.answer(msg)
    await callback.message.edit_text(text, reply_markup=kb)


@islamic_habit_router.callback_query(F.data.startswith("habit_del:"))
async def handle_habit_del_cb(callback: CallbackQuery) -> None:
    id_str = callback.data.split(":", 1)[1]
    if not id_str.isdigit():
        await callback.answer("طلب غير صالح")
        return
    deleted = await delete_habit(callback.from_user.id, int(id_str))
    await callback.answer("تم حذف العادة 🗑️" if deleted else "غير موجودة")
    text, kb = await render_habits_view(callback.from_user.id, get_tz())
    try:
        await callback.message.edit_text(text, reply_markup=kb)
    except Exception:
        pass


@islamic_habit_router.callback_query(F.data.startswith("habit_toggle:"))
async def handle_habit_toggle_cb(callback: CallbackQuery) -> None:
    id_str = callback.data.split(":", 1)[1]
    if not id_str.isdigit():
        await callback.answer("طلب غير صالح")
        return
    tz = get_tz()
    today_str = datetime.now(tz).strftime("%Y-%m-%d")
    is_done, streak = await toggle_habit_today(callback.from_user.id, int(id_str), today_str)
    await callback.answer(f"عاش! السلسلة دلوقتي {streak} يوم 🔥" if is_done else "تم التراجع عن التسجيل")
    text, kb = await render_habits_view(callback.from_user.id, tz)
    try:
        await callback.message.edit_text(text, reply_markup=kb)
    except Exception:
        pass


@islamic_habit_router.callback_query(F.data.startswith("pomo_start:"))
async def handle_pomo_start_cb(callback: CallbackQuery, bot: Bot) -> None:
    mins_str = callback.data.split(":", 1)[1]
    mins = int(mins_str) if mins_str.isdigit() else 25
    msg = await start_pomodoro_session(
        bot, callback.from_user.id, callback.message.chat.id, get_tz(), minutes=mins
    )
    await callback.answer(f"بدأت جلسة {mins} دقيقة 🍅")
    await callback.message.answer(msg)


@islamic_habit_router.callback_query(F.data == "pomo_stop")
async def handle_pomo_stop_cb(callback: CallbackQuery) -> None:
    msg = await stop_pomodoro_session(callback.from_user.id)
    await callback.answer("تم إيقاف الجلسة")
    await callback.message.answer(msg)


@islamic_habit_router.callback_query(F.data == "pomo_stats")
async def handle_pomo_stats_cb(callback: CallbackQuery) -> None:
    text, kb = await render_pomodoro_view(callback.from_user.id, get_tz())
    await callback.answer()
    await callback.message.answer(text, reply_markup=kb)
