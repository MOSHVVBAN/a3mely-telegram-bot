import os
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo
from aiogram import Bot
from duckduckgo_search import DDGS
from google import genai
from google.genai import types

from db import add_reminder, get_recent_messages
from scheduler import schedule_reminder

SYSTEM_PROMPT = """You are A3MELY (اعملي), a proactive, action-oriented personal AI assistant operating inside Telegram.
You speak naturally in the user's language (Egyptian Arabic or English).
You don't just chat—you use your tools to execute tasks:
- Use `create_reminder` whenever the user asks to be reminded about something.
- Use `web_search` whenever the user asks for current/live information, news, prices, or facts you aren't sure about.
Keep responses concise, helpful, and formatted cleanly for Telegram."""


def web_search(query: str) -> str:
    """Search the web for live information using DuckDuckGo."""
    with DDGS() as ddgs:
        results = list(ddgs.text(query, max_results=4))
    if not results:
        return "No results found."
    return "\n\n".join(
        f"- {r.get('title', '')}: {r.get('body', '')} ({r.get('href', '')})"
        for r in results
    )


async def run_agent(bot: Bot, user_id: int, chat_id: int, user_message: str) -> str:
    """Run the Gemini AI agent with memory and tool calling."""
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    tz = ZoneInfo(os.getenv("DEFAULT_TIMEZONE", "Africa/Cairo"))

    async def create_reminder(text: str, minutes_from_now: int) -> str:
        """Schedule a Telegram reminder for the user after a given number of minutes."""
        run_at = datetime.now(tz) + timedelta(minutes=minutes_from_now)
        reminder_id = await add_reminder(user_id, chat_id, text, run_at.isoformat())
        schedule_reminder(bot, reminder_id, chat_id, text, run_at)
        return f"Reminder #{reminder_id} scheduled for {run_at.strftime('%Y-%m-%d %H:%M %Z')}: {text}"

    history = await get_recent_messages(user_id, limit=12)
    contents = [
        types.Content(
            role="user" if m["role"] == "user" else "model",
            parts=[types.Part.from_text(text=m["content"])],
        )
        for m in history
    ]
    contents.append(
        types.Content(role="user", parts=[types.Part.from_text(text=user_message)])
    )

    response = await client.aio.models.generate_content(
        model="gemini-2.5-flash",
        contents=contents,
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            tools=[create_reminder, web_search],
            temperature=0.7,
        ),
    )
    return response.text or "تم التنفيذ."
