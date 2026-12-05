import os
from datetime import datetime
from zoneinfo import ZoneInfo
from aiogram import Bot
from google import genai
from google.genai import types

from db import get_memories, get_recent_messages, get_tasks
from tools import build_user_tools

BASE_SYSTEM_PROMPT = """You are A3MELY (اعملي), an autonomous, proactive Zero-UI personal AI agent living inside Telegram (inspired by Instinct AI).
You are NOT a generic chatbot—you are the user's personal chief-of-staff who remembers everything, listens to voice notes, reads images/receipts/links, and executes real actions immediately.

Personality & Style:
- Speak naturally, warmly, and concisely in Egyptian Arabic (unless the user speaks to you in English).
- Be action-first: if the user mentions a fact about themselves (name, work, study, friends, habits, preferences), IMMEDIATELY save it using `save_personal_memory` without waiting to be asked!
- If the user sends a voice note, photo (like a receipt, schedule, or screenshot), or document, understand it directly and execute the right tools (`log_expense`, `add_user_task`, `create_reminder`, `save_personal_memory`, etc.).
- If the user sends a URL/link, use `read_webpage` to read its actual content before answering.
- For live facts, prices, weather, or news, use `web_search`.
- Formatting rule: Do NOT use Markdown double-asterisks (**bold**) or raw markdown headers (###); format cleanly using plain text, bullet points (•), and tasteful emojis."""


def _clean_telegram_text(text: str) -> str:
    """Strip raw markdown asterisks so plain-text Telegram messages look clean."""
    return text.replace("**", "").strip()


async def _build_dynamic_system_prompt(user_id: int, tz: ZoneInfo) -> str:
    now_str = datetime.now(tz).strftime("%Y-%m-%d %H:%M (%A) %Z")
    memories = await get_memories(user_id)
    open_tasks = await get_tasks(user_id, include_done=False)

    sections = [BASE_SYSTEM_PROMPT, f"\nCurrent Local Date & Time: {now_str}"]

    if memories:
        mem_lines = "\n".join(f"- [#{m['id']} | {m['category']}] {m['fact']}" for m in memories)
        sections.append(f"\nKnown Permanent Facts About User (Long-Term Memory):\n{mem_lines}")
    else:
        sections.append("\nKnown Permanent Facts About User: None saved yet. Proactively save useful facts as you learn them!")

    if open_tasks:
        task_lines = "\n".join(
            f"- [#{t['id']}] {t['title']}" + (f" (due: {t['due_date']})" if t["due_date"] else "")
            for t in open_tasks[:10]
        )
        sections.append(f"\nUser's Currently Open Tasks ({len(open_tasks)} total):\n{task_lines}")

    return "\n".join(sections)


async def run_agent(
    bot: Bot,
    user_id: int,
    chat_id: int,
    user_message: str = "",
    media_bytes: bytes | None = None,
    media_mime_type: str | None = None,
) -> str:
    """Run the multimodal Gemini AI agent with long-term memory and 15 action tools."""
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    tz = ZoneInfo(os.getenv("DEFAULT_TIMEZONE", "Africa/Cairo"))

    system_instruction = await _build_dynamic_system_prompt(user_id, tz)
    tools = build_user_tools(bot, user_id, chat_id, tz)

    history = await get_recent_messages(user_id, limit=14)
    chat_history = [
        types.Content(
            role="user" if m["role"] == "user" else "model",
            parts=[types.Part.from_text(text=m["content"])],
        )
        for m in history
    ]

    model_name = os.getenv("GEMINI_MODEL", "gemini-3.5-flash")
    chat = client.aio.chats.create(
        model=model_name,
        history=chat_history,
        config=types.GenerateContentConfig(
            system_instruction=system_instruction,
            tools=tools,
            temperature=0.6,
        ),
    )

    message_parts: list = []
    if media_bytes and media_mime_type:
        message_parts.append(types.Part.from_bytes(data=media_bytes, mime_type=media_mime_type))
    if user_message.strip():
        message_parts.append(types.Part.from_text(text=user_message.strip()))
    elif media_bytes:
        if media_mime_type and media_mime_type.startswith("audio/"):
            message_parts.append(
                types.Part.from_text(
                    text="اسمع الرسالة الصوتية دي ونفذ أي طلب أو تذكير أو مهمة أو مصروف فيها، ورد عليا."
                )
            )
        else:
            message_parts.append(
                types.Part.from_text(
                    text="حلل الصورة أو الملف ده بدقة، ولو فيه فاتورة أو مواعيد أو مهام اعرض إنك تسجلها أو نفذ المطلوب."
                )
            )

    response = await chat.send_message(message_parts)
    raw_reply = response.text or "تم التنفيذ ✅"
    return _clean_telegram_text(raw_reply)
