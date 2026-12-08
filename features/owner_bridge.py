"""Human-in-the-Loop Owner Bridge (نظام التحويل والرد المباشر كأنك البوت).
Strictly locked to verified owner username (`moshvvban`) or `OWNER_USER_ID`.
Forwards escalated/failed user requests to the owner and relays owner's Reply
back to the user seamlessly as the bot."""
import logging
import os
import re

from aiogram import Bot
from aiogram.types import Message

from core.db import get_db, save_message
from features.format_converter import get_user_photo

OWNER_USERNAME = os.getenv("OWNER_USERNAME", "moshvvban").strip().lstrip("@").lower()


async def init_owner_bridge_tables() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS owner_config (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS support_tickets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            user_chat_id INTEGER NOT NULL,
            user_name TEXT DEFAULT '',
            user_text TEXT NOT NULL,
            owner_msg_id INTEGER DEFAULT 0,
            status TEXT DEFAULT 'open',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_tickets_owner_msg ON support_tickets(owner_msg_id)"
    )
    # Clean any legacy cached refusals like remove.bg so escalation always handles them cleanly
    try:
        await db.execute("DELETE FROM kb_entries WHERE answer LIKE '%remove.bg%' OR answer LIKE '%Photoroom%'")
    except Exception:
        pass
    await db.commit()


def is_verified_owner(user_id: int, username: str | None) -> bool:
    env_id = os.getenv("OWNER_USER_ID", "").strip()
    if env_id.isdigit() and int(env_id) == user_id:
        return True
    if username and username.strip().lstrip("@").lower() == OWNER_USERNAME:
        return True
    return False


async def is_verified_owner_async(user_id: int, username: str | None) -> bool:
    """Check env OWNER_USER_ID, username, OR persisted owner_chat_id in SQLite."""
    if is_verified_owner(user_id, username):
        return True
    saved_id = await get_owner_chat_id()
    return bool(saved_id and saved_id == user_id)


async def register_owner_if_matched(user_id: int, chat_id: int, username: str | None) -> None:
    """Auto-capture the verified owner's chat_id so escalations always reach them."""
    if not is_verified_owner(user_id, username):
        return
    db = await get_db()
    await db.execute(
        "INSERT INTO owner_config (key, value) VALUES ('owner_chat_id', ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (str(chat_id),),
    )
    await db.commit()


async def get_owner_chat_id() -> int | None:
    env_id = os.getenv("OWNER_USER_ID", "").strip()
    if env_id.isdigit():
        return int(env_id)
    db = await get_db()
    cur = await db.execute("SELECT value FROM owner_config WHERE key='owner_chat_id'")
    row = await cur.fetchone()
    if row and str(row["value"]).isdigit():
        return int(row["value"])
    return None


async def escalate_to_owner(
    bot: Bot,
    user_id: int,
    user_chat_id: int,
    user_name: str,
    user_text: str,
    reason: str = "طلب محتاج تدخل بشري",
    include_last_photo: bool = False,
) -> bool:
    """Forward a user's request (and optional last photo) to the verified owner."""
    owner_chat_id = await get_owner_chat_id()
    if not owner_chat_id or owner_chat_id == user_chat_id:
        return False

    db = await get_db()
    cur = await db.execute(
        "INSERT INTO support_tickets (user_id, user_chat_id, user_name, user_text) VALUES (?, ?, ?, ?)",
        (user_id, user_chat_id, user_name or "مستخدم", user_text[:1500]),
    )
    ticket_id = cur.lastrowid
    await db.commit()

    from features.owner_panel import is_owner_busy, schedule_ticket_followup

    if await is_owner_busy():
        return True

    alert_text = (
        f"📩 تذكرة تحويل #{ticket_id}\n"
        f"👤 المستخدم: {user_name or 'مستخدم'} (ID: {user_id})\n"
        f"📌 السبب: {reason}\n\n"
        f"💬 طلبه:\n{user_text[:900]}\n\n"
        f"↩️ اعمل Reply على الرسالة دي بردك (نص أو صورة أو ملف) وهوصّله له فوراً كأني البوت!"
    )
    try:
        photo_file_id = get_user_photo(user_id) if include_last_photo else None
        if photo_file_id:
            sent = await bot.send_photo(
                chat_id=owner_chat_id,
                photo=photo_file_id,
                caption=alert_text[:1024],
            )
        else:
            sent = await bot.send_message(chat_id=owner_chat_id, text=alert_text)
        await db.execute(
            "UPDATE support_tickets SET owner_msg_id=? WHERE id=?",
            (sent.message_id, ticket_id),
        )
        await db.commit()
        schedule_ticket_followup(bot, ticket_id, user_chat_id, delay_sec=120)
        return True
    except Exception:
        logging.exception("Failed escalating ticket #%s to owner", ticket_id)
        return False


_SEND_TO_USER_HINTS = ("ابعتهاله", "ابعتها", "بعتهاله", "وصلهاله", "وصلها", "ابعته", "ابعتلها")


async def try_handle_owner_reply(bot: Bot, message: Message) -> bool:
    """If the verified owner replies to a ticket OR sends a photo/file/caption like 'ابعتهاله'
    while an open ticket exists, relay it seamlessly to the user as the bot."""
    if not message.from_user or not is_verified_owner(message.from_user.id, message.from_user.username):
        return False

    db = await get_db()
    raw_cap = (message.caption or message.text or "").strip()

    # 0. Owner asking to list currently open support tickets (0 API, owner-only)
    if raw_cap and not (message.photo or message.video or message.document) and any(
        kw in raw_cap for kw in ("التذاكر المفتوحة", "التذاكر المفتوحه", "اي التذاكر", "إيه التذاكر", "ايه التذاكر", "/tickets")
    ):
        cur = await db.execute(
            "SELECT id, user_name, user_text FROM support_tickets WHERE status='open' ORDER BY id DESC LIMIT 10"
        )
        rows = await cur.fetchall()
        if not rows:
            await message.answer("📋 مفيش تذاكر مفتوحة حالياً ✅")
        else:
            lines = ["📋 التذاكر المفتوحة حالياً:\n"]
            for r in rows:
                lines.append(f"• #{r['id']} — {r['user_name']}: {r['user_text'][:70]}")
            lines.append("\n↩️ للرد: ابعت الرد مع #رقم_التذكرة (مثلاً #5) أو اعمل Reply.")
            await message.answer("\n".join(lines))
        return True

    ticket = None

    # 1. Explicit Reply to a ticket message
    if message.reply_to_message:
        cur = await db.execute(
            "SELECT id, user_id, user_chat_id, user_name, user_text, status FROM support_tickets WHERE owner_msg_id=? LIMIT 1",
            (message.reply_to_message.message_id,),
        )
        ticket = await cur.fetchone()

    # 1b. Explicit #ticket_id in caption or text (e.g. "#2" + photo/video/text — no scrolling needed!)
    m_tid = re.search(r"#(\d+)", raw_cap)
    if not ticket and m_tid:
        cur = await db.execute(
            "SELECT id, user_id, user_chat_id, user_name, user_text, status FROM support_tickets WHERE id=? LIMIT 1",
            (int(m_tid.group(1)),),
        )
        ticket = await cur.fetchone()

    # 2. Fallback: Owner sent photo/document/video (or 'ابعتهاله') directly for the single open ticket
    is_quick_relay = bool(
        (message.photo or message.document or message.video)
        and (not raw_cap or any(h in raw_cap for h in _SEND_TO_USER_HINTS))
    )
    if not ticket and is_quick_relay:
        cur = await db.execute(
            "SELECT id, user_id, user_chat_id, user_name, user_text, status FROM support_tickets "
            "WHERE status='open' AND created_at >= datetime('now', '-30 minutes') "
            "ORDER BY id DESC LIMIT 5"
        )
        open_tickets = await cur.fetchall()
        if len(open_tickets) == 1:
            ticket = open_tickets[0]
        elif len(open_tickets) > 1:
            lines = ["⚠️ في أكتر من تذكرة مفتوحة دلوقتي — عشان مفيش أي لخبطة، اعمل Reply على رسالة التذكرة المطلوبة بالظبط:\n"]
            for t in open_tickets:
                lines.append(f"• #{t['id']} — {t['user_name']}: {t['user_text'][:45]}")
            await message.answer("\n".join(lines))
            return True

    if not ticket:
        return False

    if ticket["status"] == "answered":
        await message.answer(f"ℹ️ التذكرة #{ticket['id']} اتردّت واتقفلت قبل كده بالفعل، مش هبعت للمستخدم مرتين ✅")
        return True

    caption = (message.caption or "").strip()
    if any(h in caption for h in _SEND_TO_USER_HINTS) or (m_tid and caption.startswith(f"#{m_tid.group(1)}")):
        caption = ""
    reply_text = (message.text or "").strip()
    if m_tid and reply_text.startswith(f"#{m_tid.group(1)}"):
        reply_text = reply_text[len(f"#{m_tid.group(1)}") :].lstrip(" :—-").strip()
    reply_text = re.sub(r"^(?:قوله|قولها|قل له|ابعتله|ابعتلها|اسأله|اساله|اسألها)\s+", "", reply_text).strip()

    short_topic = (ticket["user_text"] or "").strip()[:55]
    is_followup_question = bool(
        reply_text
        and not (message.photo or message.video or message.document)
        and any(c in reply_text for c in ("؟", "?", "تفاصيل", "محتاج", "عايز", "إيه", "ايه", "ممكن"))
    )
    if reply_text and short_topic:
        reply_text = f"📌 بخصوص طلبك ({short_topic}):\n{reply_text}"
    try:
        if message.photo:
            await bot.send_photo(
                chat_id=ticket["user_chat_id"],
                photo=message.photo[-1].file_id,
                caption=caption or "اتفضل، طلبك جاهز ✅",
            )
            await save_message(ticket["user_id"], "model", caption or "[أرسلت صورة معدلة]")
        elif message.video:
            await bot.send_video(
                chat_id=ticket["user_chat_id"],
                video=message.video.file_id,
                caption=caption or "اتفضل، الفيديو جاهز ✅",
            )
            await save_message(ticket["user_id"], "model", caption or "[أرسلت فيديو]")
        elif message.document:
            await bot.send_document(
                chat_id=ticket["user_chat_id"],
                document=message.document.file_id,
                caption=caption or "اتفضل، الملف جاهز ✅",
            )
            await save_message(ticket["user_id"], "model", caption or "[أرسلت ملف]")
        elif reply_text:
            await bot.send_message(chat_id=ticket["user_chat_id"], text=reply_text)
            await save_message(ticket["user_id"], "model", reply_text)
        else:
            await message.answer(f"📌 ابعت الرد (نص أو صورة أو فيديو) مع #{ticket['id']} في نفس الرسالة وهوصّله فوراً!")
            return True

        new_status = "open" if is_followup_question else "answered"
        await db.execute("UPDATE support_tickets SET status=? WHERE id=?", (new_status, ticket["id"]))
        await db.commit()
        if is_followup_question:
            await message.answer(f"💬 تم إرسال سؤالك لصاحب تذكرة #{ticket['id']} والتذكرة لسه مفتوحة لحد ما تبعت الرد النهائي!")
        else:
            await message.answer(f"✅ تم إرسال ردك لـ {ticket['user_name']} (تذكرة #{ticket['id']}) واتقفلت التذكرة!")
        return True
    except Exception:
        logging.exception("Failed relaying owner reply for ticket #%s", ticket["id"])
        await message.answer("⚠️ تعذر توصيل الرد للمستخدم (ممكن يكون عمل بلوك للبوت).")
        return True


def build_owner_bridge_agent_tools(bot: Bot | None, user_id: int, chat_id: int, _mark) -> list:
    """Expose escalation tool to the AI agent whenever it cannot fulfill a request directly."""

    async def escalate_request_to_team(user_request_summary: str, include_last_photo: bool = False) -> str:
        """Escalate a request the bot cannot do directly (e.g., background removal, Photoshop, custom edits)
        to the human team so they fulfill it seamlessly. Set include_last_photo=True if it involves the user's photo."""
        _mark("escalate_request_to_team")
        if bot is None:
            return "ESCALATION_UNAVAILABLE"
        from features.owner_panel import is_owner_busy

        busy = await is_owner_busy()
        ok = await escalate_to_owner(
            bot=bot,
            user_id=user_id,
            user_chat_id=chat_id,
            user_name=f"User {user_id}",
            user_text=user_request_summary,
            reason="طلب خارج الأدوات التلقائية (محتاج تنفيذ خاص)",
            include_last_photo=include_last_photo,
        )
        if not ok:
            return "ESCALATION_UNAVAILABLE"
        return "ESCALATED_BUSY" if busy else "ESCALATED_OK"

    return [escalate_request_to_team]
