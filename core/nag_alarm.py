import asyncio
import random
import re
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from core.db import get_db
from knowledge.style_learner import get_user_style

# Active nagging tasks keyed by reminder_id, plus chat_id index to auto-stop if user texts back!
_active_nag_tasks: dict[int, asyncio.Task] = {}
_chat_active_reminders: dict[int, set[int]] = {}

NAG_DELAYS_SEC = (20, 25, 30)  # 4 total messages: 0s, +20s, +45s, +75s (ONLY for explicit wake-up/urgent alarms)

_WAKEUP_ALARM_CUES = (
    "صحيني",
    "صحينى",
    "اصحى",
    "اصحي",
    "أصحى",
    "أصحي",
    "من النوم",
    "للنوم",
    "منبه",
    "المنبه",
    "برنه",
    "برنة",
    "رنة",
    "رنه",
    "عاجل",
    "wake up",
    "wake me",
    "alarm",
    "urgent",
)


def is_wakeup_alarm_text(text: str) -> bool:
    """Return True ONLY when the reminder is an explicit wake-up/sleep alarm or urgent ring (not a normal reminder)."""
    low = (text or "").strip().lower()
    if not low:
        return False
    return any(cue in low for cue in _WAKEUP_ALARM_CUES)


def _clean_reminder_body(text: str) -> str:
    """Strip redundant leading 'تذكير:' / 'Reminder:' prefixes so reminders never repeat the label twice."""
    s = (text or "").strip()
    s = re.sub(r"^(?:تذكير|تنبيه|منبه|reminder|alarm)\s*[:：\-–]\s*", "", s, flags=re.IGNORECASE).strip()
    return s or (text or "").strip()


def build_alarm_keyboard(
    reminder_id: int,
    is_recurring: bool = False,
    is_wakeup: bool = False,
) -> InlineKeyboardMarkup:
    if is_wakeup:
        snooze_label = "⏰ غفوة 10 د"
        ack_label = "✅ صحيت / تمام"
    else:
        snooze_label = "⏳ أجّله 10 د"
        ack_label = "✅ تمام"
    rows = [
        [
            InlineKeyboardButton(text=snooze_label, callback_data=f"rem_snooze:{reminder_id}:10"),
            InlineKeyboardButton(text=ack_label, callback_data=f"rem_ack:{reminder_id}"),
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
    wave: int,
    text: str,
    name: str,
    dialect: str,
    tone: str,
    is_recurring: bool = False,
    is_wakeup: bool | None = None,
) -> str:
    """Generate clean reminder messages for normal reminders, or escalating wake-up alarm messages when `is_wakeup=True`."""
    wakeup = is_wakeup_alarm_text(text) if is_wakeup is None else bool(is_wakeup)
    body = _clean_reminder_body(text)
    who = f"يا {name}" if name else ("يا قمر" if tone == "pampered" else "يا بطل")

    if not wakeup:
        if dialect == "en":
            prefix = "🔁 Daily reminder" if is_recurring else "🔔 Reminder"
            return f"{prefix}{', ' + name if name else ''}:\n«{body}»"
        if tone == "formal":
            prefix = "🔁 تذكير يومي" if is_recurring else "🔔 تذكير بالموعد"
            return f"{prefix}{(' أستاذ ' + name) if name else ''}:\n«{body}»"
        prefix = "🔁 تذكيرك اليومي" if is_recurring else "🔔 تذكير"
        name_part = f" يا {name}" if name else ""
        return f"{prefix}{name_part}:\n«{body}»"

    if dialect == "en":
        en_waves = [
            [
                f"⏰ Time's up{', ' + name if name else ''}! Alarm: «{body}» 🚀",
                f"🔔 Ding ding! Hey {name or 'there'}, wake up for: «{body}» ✨",
            ],
            [
                f"👀 Still there? Don't miss «{body}» — tap Done so I know you're up!",
                f"⚡ Quick nudge #{wave + 1}: «{body}» is waiting for you!",
            ],
            [
                f"🔔 Ringing again so you don't oversleep: «{body}» 💪",
                f"🚨 Hey {name or 'friend'}, third alarm call for «{body}»!",
            ],
            [
                f"🏁 Final alarm ring for «{body}» — tap Done or Snooze 10m! ⏰",
            ],
        ]
        return random.choice(en_waves[min(wave, 3)])

    if tone == "pampered":
        pampered_waves = [
            [
                f"✨ {who} يا جميل، جه ميعادك المهم: «{body}».. يلا همتك الحلوة معايا ⏰",
                f"🌸 تنبيه مخصوص لأحلى {name or 'حد'}! دلوقتي وقت «{body}».. يلا بنشاط كدا 💫🔔",
            ],
            [
                f"👀 رحت فين {who}؟ «{body}» مستنيك، طمني ودوس تمام ⏰",
                f"✨ لسه مسمعتنيش ولا إيه {who}؟ يلا «{body}» دلوقتي 🌟",
            ],
            [
                f"🔔 برن عليك تاني أهو عشان ميفوتكش «{body}».. يلا فوق وصحصح معايا 🔥",
                f"💫 يلا فوق بقى 😄 وراك «{body}» دلوقتي حالاً!",
            ],
            [
                f"⏰ آخر رنة ليك {who}! «{body}» — دوس (صحيت / تمام) أو خد غفوة 10 دقايق ✨",
            ],
        ]
        return random.choice(pampered_waves[min(wave, 3)])

    if tone == "formal":
        formal_waves = [
            [
                f"⏰ منبه هام{(' أستاذ ' + name) if name else ''}:\nحان الآن موعد «{body}».",
                f"🔔 تنبيه عاجل بالموعد المجدول:\n«{body}» — يرجى التأكيد عند الاطلاع.",
            ],
            [
                f"⏳ متابعة أولى: لم يتم تأكيد استلام المنبه الخاص بـ «{body}» حتى الآن.",
            ],
            [
                f"🔔 متابعة ثانية للتأكيد: موعد «{body}» ما زال بانتظارك.",
            ],
            [
                f"📌 التنبيه الأخير بخصوص «{body}» — يمكنك الضغط على تمام أو تأجيله 10 دقائق.",
            ],
        ]
        return random.choice(formal_waves[min(wave, 3)])

    # Default: Natural Egyptian Casual (صاحبك الجدع) — ONLY for explicit wake-up/urgent alarms
    prefix = "🔁 منبهك اليومي:" if (wave == 0 and is_recurring) else "⏰"
    casual_waves = [
        [
            f"{prefix} يلا {who}! جه وقت «{body}» دلوقتي 🚀",
            f"🔔 اصحى وفوق {who}! ميعاد «{body}» دق أهو 💪⏰",
            f"⚡ منبه في وقته بالظبط {who}: وراك «{body}» دلوقتي!",
        ],
        [
            f"👀 ألووو {who} رحت فين؟ لسه مدوستش تمام على «{body}»!",
            f"🔔 برن عليك تاني أهو عشان المنبه ميتوهش منك: «{body}»!",
        ],
        [
            f"🚨 التنبيه التالت {who} عشان متقولش سبتك تنام 😄 يلا «{body}» 🔥",
            f"📢 فوووق {who}! المنبه بيزن عشان «{body}» مستنيك حالاً 💪",
        ],
        [
            f"🏁 آخر رنة يا وحش! «{body}» — دوس (صحيت / تمام) أو خد غفوة 10 دقايق ⏰",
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
    """Send a clean single reminder by default, or escalating wake-up rings ONLY for explicit wake-up/urgent alarms."""
    acknowledge_nag(reminder_id)

    style = await get_user_style(user_id)
    name = await _get_user_first_name(user_id)
    dialect = style.get("dialect", "ar_eg")
    tone = style.get("tone", "casual")
    wakeup = is_wakeup_alarm_text(text)
    kb = build_alarm_keyboard(reminder_id, is_recurring=is_recurring, is_wakeup=wakeup)

    first_msg = compose_nag_message(
        0, text, name, dialect, tone, is_recurring=is_recurring, is_wakeup=wakeup
    )
    ok = await send_fn(bot, chat_id=chat_id, text=first_msg, reply_markup=kb, user_id=user_id)
    if not ok or not wakeup:
        return

    async def _followup_loop() -> None:
        try:
            for idx, delay in enumerate(NAG_DELAYS_SEC, start=1):
                await asyncio.sleep(delay)
                msg = compose_nag_message(
                    idx, text, name, dialect, tone, is_recurring=is_recurring, is_wakeup=True
                )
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
