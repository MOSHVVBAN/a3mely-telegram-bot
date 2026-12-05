import asyncio
import logging
import os
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.types import Message
from dotenv import load_dotenv

from agent import run_agent
from db import init_db, save_message
from scheduler import load_pending_reminders, scheduler

load_dotenv()
logging.basicConfig(level=logging.INFO)

dp = Dispatcher()


@dp.message(CommandStart())
async def handle_start(message: Message) -> None:
    """Handle /start command."""
    await message.answer(
        "أهلاً بك! أنا A3MELY | اعملي — مساعدك الشخصي على تليجرام.\n"
        "اكتبلي أي حاجة: اسألني، اطلب مني أبحثلك على النت، أو قولي أفكرك بحاجة في ميعاد معين."
    )


@dp.message(F.text)
async def handle_text(message: Message, bot: Bot) -> None:
    """Handle incoming text messages by routing them to the AI agent."""
    user_id = message.from_user.id
    chat_id = message.chat.id
    user_text = message.text

    await bot.send_chat_action(chat_id=chat_id, action="typing")
    try:
        reply = await run_agent(bot, user_id, chat_id, user_text)
        await save_message(user_id, "user", user_text)
        await save_message(user_id, "model", reply)
        await message.answer(reply)
    except Exception as e:
        logging.exception("Error in handle_text")
        await message.answer(f"حصل خطأ أثناء المعالجة:\n{e}")


async def main() -> None:
    """Initialize DB, scheduler, and start Telegram polling."""
    bot = Bot(token=os.environ["TELEGRAM_BOT_TOKEN"])
    await init_db()
    scheduler.start()
    await load_pending_reminders(bot)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
