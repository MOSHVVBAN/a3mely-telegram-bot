import asyncio
import random
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from core.db import get_db
from knowledge.style_learner import get_user_style

# Active nagging tasks keyed by reminder_id, plus chat_id index to auto-stop if user texts back!
_active_nag_tasks: dict[int, asyncio.Task] = {}
_chat_active_reminders: dict[int, set[int]] = {}

NAG_DELAYS_SEC = (20, 25, 30)  # 4 total messages: 0s, +20s, +45s, +75s


def build_alarm_keyboard(reminder_id: int, is_recurring: bool = False) -> InlineKeyboardMarkup:
    rows = [
        [
            InlineKeyboardButton(text="⏰ غفوة 10 د", callback_data=f"rem_snooze:{reminder_id}:10"),
            InlineKeyboardButton(text="✅ صحيت / تمام", callback_data=f"rem_ack:{reminder_id}"),
        ]
    ]
    if is_recurring:
        rows.append(
            [InlineKeyboardButton(text="🔕 إيقاف التكرار اليومي", callback_data=f"rem_cancel:{reminder_id}")]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def _get_user_first_name(user_id: int) -> str:
    db = await get_db()
    row = await (await db.execute("SELECT first_name FROM users WHERE user_id = ?", (user_id,))).fetchone()
    return (row["first_name"] if row and row["first_name"] else "").strip()


def compose_nag_message(
    wave: int, text: str, name: str, dialect: str, tone: str, is_recurring: bool = False
) -> str:
    """Generate varied, non-robotic alarm messages matching the user's learned personality."""
    who = f"يا {name}" if name else ("يا قمر" if tone == "pampered" else "يا بطل")

    if dialect == "en":
        en_waves = [
            [
                f"⏰ Time's up{', ' + name if name else ''}! Reminder: «{text}» 🚀",
                f"🔔 Ding ding! Hey {name or 'there'}, it's time for: «{text}» ✨",
            ],
            [
                f"👀 Still there? Don't miss «{text}» — tap Done so I know you saw it!",
                f"⚡ Quick nudge #{wave + 1}: «{text}» is waiting for you!",
            ],
            [
                f"🔔 Ringing again so you don't oversleep or forget: «{text}» 💪",
                f"🚨 Hey {name or 'friend'}, third call for «{text}»!",
            ],
            [
                f"🏁 Final alarm ring for «{text}» — tap Done or Snooze 10m! ⏰",
            ],
        ]
        return random.choice(en_waves[min(wave, 3)])

    if tone == "pampered":
        pampered_waves = [
            [
                f"✨ {who} يا جميل، جه ميعادك المهم: «{text}».. يلا همتك الحلوة معايا 🥰⏰",
                f"🌸 تنبيه مخصوص لأحلى {name or 'حد'}! دلوقتي وقت «{text}».. يلا بنشاط كدا 💫🔔",
            ],
            [
                f"👀 رحت فين {who}؟ قلبي حاسس إنك مطنش الإشعار! «{text}» مستنيك، طمني ودوس تمام 🥰",
                f"✨ لسه مسمعتنيش ولا إيه {who}؟ يلا متكسلش عن «{text}» عشان يومك يبقى قمر زيك 🌟",
            ],
            [
                f"🔔 برن عليك تاني أهو عشان ميهونش عليا يفوتك «{text}».. يلا فوق وصحصح معايا ❤️🔥",
                f"💫 يا دلع الدلع فوق بقى 😄 وراك «{text}» دلوقتي حالاً!",
            ],
            [
                f"🥰 آخر رنة دلع ليك {who}! «{text}» — دوس (صحيت / تمام) أو خدلك غفوة 10 دقايق ⏰✨",
            ],
        ]
        return random.choice(pampered_waves[min(wave, 3)])

    if tone == "formal":
        formal_waves = [
            [
                f"⏰ تذكير هام{(' أستاذ ' + name) if name else ''}:\nحان الآن موعد «{text}».",
                f"🔔 تنبيه بالموعد المجدول:\n«{text}» — يرجى التأكيد عند الاطلاع.",
            ],
            [
                f"⏳ متابعة أولى: لم يتم تأكيد استلام التذكير الخاص بـ «{text}» حتى الآن.",
            ],
            [
                f"🔔 متابعة ثانية للتأكيد: موعد «{text}» ما زال بانتظارك.",
            ],
            [
                f"📌 التنبيه الأخير بخصوص «{text}» — يمكنك الضغط على تمام أو تأجيله 10 دقائق.",
            ],
        ]
        return random.choice(formal_waves[min(wave, 3)])

    # Default: Natural Egyptian Casual (صاحبك الجدع)
    prefix = "🔁 ميعادك اليومي:" if (wave == 0 and is_recurring) else "⏰"
    casual_waves = [
        [
            f"{prefix} يلا {who}! جه وقت «{text}» دلوقتي 🚀",
            f"🔔 اصحى وفوق {who}! ميعاد «{text}» دق أهو 💪⏰",
            f"⚡ تنبيه في وقته بالظبط {who}: وراك «{text}» دلوقتي!",
        ],
        [
            f"👀 ألووو {who} رحت فين؟ لسه مدوستش تمام على «{text}»!",
            f"🔔 برن عليك تاني أهو عشان الإشعار الأول ميتوهش منك: «{text}»!",
        ],
        [
            f"🚨 التنبيه التالت {who} عشان متقولش سبتك تنام أو تنسى 😄 يلا انجز «{text}» 🔥",
            f"📢 فوووق {who}! التليفون بيزن عشان «{text}» مستنيك حالاً 💪",
        ],
        [
            f"🏁 آخر رنة يا وحش! «{text}» — دوس (صحيت / تمام) أو خد غفوة 10 دقايق ⏰",
        ],
    ]
    return random.choice(casual_waves[min(wave, 3)])


def acknowledge_nag(reminder_id: int) -> None:
    """Stop ongoing nagging follow-ups for a specific reminder."""
    task = _active_nag_tasks.pop(reminder_id, None)
    if task and not task.done():
        task.cancel()
    for s in _chat_active_reminders.values():
        s.discard(reminder_id)


def acknowledge_all_chat_nags(chat_id: int) -> None:
    """Automatically silence ringing alarms if the user replies with text in chat."""
    rem_ids = list(_chat_active_reminders.pop(chat_id, set()))
    for rid in rem_ids:
        acknowledge_nag(rid)


async def start_nagging_sequence(
    send_fn,
    bot,
    reminder_id: int,
    user_id: int,
    chat_id: int,
    text: str,
    is_recurring: bool = False,
) -> None:
    """Send initial persona-matched alarm and schedule escalating follow-ups until acknowledged."""
    acknowledge_nag(reminder_id)

    style = await get_user_style(user_id)
    name = await _get_user_first_name(user_id)
    dialect = style.get("dialect", "ar_eg")
    tone = style.get("tone", "casual")
    kb = build_alarm_keyboard(reminder_id, is_recurring=is_recurring)

    first_msg = compose_nag_message(0, text, name, dialect, tone, is_recurring=is_recurring)
    ok = await send_fn(bot, chat_id=chat_id, text=first_msg, reply_markup=kb, user_id=user_id)
    if not ok:
        return

    async def _followup_loop() -> None:
        try:
            for idx, delay in enumerate(NAG_DELAYS_SEC, start=1):
                await asyncio.sleep(delay)
                msg = compose_nag_message(idx, text, name, dialect, tone, is_recurring=is_recurring)
                sent = await send_fn(bot, chat_id=chat_id, text=msg, reply_markup=kb, user_id=user_id)
                if not sent:
                    break
        except asyncio.CancelledError:
            pass
        finally:
            _active_nag_tasks.pop(reminder_id, None)
            if chat_id in _chat_active_reminders:
                _chat_active_reminders[chat_id].discard(reminder_id)

    _chat_active_reminders.setdefault(chat_id, set()).add(reminder_id)
    _active_nag_tasks[reminder_id] = asyncio.create_task(_followup_loop())
