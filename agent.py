import asyncio
import os
from datetime import datetime
from zoneinfo import ZoneInfo
from aiogram import Bot
from google import genai
from google.genai import types

from db import get_memories, get_recent_messages, get_tasks
from tools import build_user_tools

# Compact system prompt engineered to minimize input token cost across 100k+ requests
BASE_SYSTEM_PROMPT = """You are A3MELY (اعملي), an autonomous personal AI agent in Telegram.
Speak naturally and concisely in Egyptian Arabic (or match the user's language).
Rules:
1. Action-first: proactively call tools (`save_personal_memory` for personal facts, `add_user_task`, `log_expense`, `create_reminder`, `read_webpage` for URLs, `web_search` for live info).
2. Keep replies brief and direct. Never use **asterisks** or ### markdown; use plain text, • bullets, and light emojis."""

# Singleton Gemini client & concurrency semaphore (prevents socket exhaustion & OOM spikes)
_genai_client: genai.Client | None = None
_ai_semaphore: asyncio.Semaphore | None = None


def get_genai_client() -> genai.Client:
    global _genai_client
    if _genai_client is None:
        _genai_client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    return _genai_client


def get_ai_semaphore() -> asyncio.Semaphore:
    global _ai_semaphore
    if _ai_semaphore is None:
        max_conc = int(os.getenv("MAX_CONCURRENT_AI_CALLS", "50"))
        _ai_semaphore = asyncio.Semaphore(max_conc)
    return _ai_semaphore


def _clean_telegram_text(text: str) -> str:
    return text.replace("**", "").strip()


async def _build_dynamic_system_prompt(user_id: int, tz: ZoneInfo) -> str:
    now_str = datetime.now(tz).strftime("%Y-%m-%d %H:%M (%A) %Z")
    memories = await get_memories(user_id)
    open_tasks = await get_tasks(user_id, include_done=False)

    sections = [BASE_SYSTEM_PROMPT, f"Now: {now_str}"]
    if memories:
        mem_lines = "\n".join(f"- [#{m['id']}] {m['fact']}" for m in memories[:15])
        sections.append(f"User Facts:\n{mem_lines}")
    if open_tasks:
        task_lines = "\n".join(
            f"- [#{t['id']}] {t['title']}" + (f" ({t['due_date']})" if t["due_date"] else "")
            for t in open_tasks[:8]
        )
        sections.append(f"Open Tasks:\n{task_lines}")
    return "\n".join(sections)


async def run_agent(
    bot: Bot,
    user_id: int,
    chat_id: int,
    user_message: str = "",
    media_bytes: bytes | None = None,
    media_mime_type: str | None = None,
) -> str:
    """Run the cost-optimized, concurrency-bounded Gemini agent."""
    client = get_genai_client()
    tz = ZoneInfo(os.getenv("DEFAULT_TIMEZONE", "Africa/Cairo"))
    max_input_chars = int(os.getenv("MAX_INPUT_CHARS", "1500"))
    max_output_tokens = int(os.getenv("MAX_OUTPUT_TOKENS", "600"))

    trimmed_msg = user_message.strip()[:max_input_chars]
    system_instruction = await _build_dynamic_system_prompt(user_id, tz)
    tools = build_user_tools(bot, user_id, chat_id, tz)

    # Keep history window tight (8 turns) to cut input token costs by ~50%
    history = await get_recent_messages(user_id, limit=8)
    chat_history = [
        types.Content(
            role="user" if m["role"] == "user" else "model",
            parts=[types.Part.from_text(text=m["content"])],
        )
        for m in history
    ]

    # Route to ultra-low-cost gemini-3.5-flash-lite by default
    if media_bytes:
        model_name = os.getenv("GEMINI_VISION_MODEL", "gemini-3.5-flash-lite")
    else:
        model_name = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")

    message_parts: list = []
    if media_bytes and media_mime_type:
        message_parts.append(types.Part.from_bytes(data=media_bytes, mime_type=media_mime_type))
    if trimmed_msg:
        message_parts.append(types.Part.from_text(text=trimmed_msg))
    elif media_bytes:
        prompt_hint = (
            "اسمع الرسالة الصوتية دي ونفذ المطلوب ورد باختصار."
            if (media_mime_type and media_mime_type.startswith("audio/"))
            else "حلل الصورة أو الملف ده واستخرج الفاتورة أو المواعيد أو المهام ونفذ المطلوب."
        )
        message_parts.append(types.Part.from_text(text=prompt_hint))

    sem = get_ai_semaphore()
    async with sem:
        chat = client.aio.chats.create(
            model=model_name,
            history=chat_history,
            config=types.GenerateContentConfig(
                system_instruction=system_instruction,
                tools=tools,
                temperature=0.5,
                max_output_tokens=max_output_tokens,
            ),
        )
        # Automatic retry once on transient 429/503 upstream burst
        for attempt in range(2):
            try:
                response = await chat.send_message(message_parts)
                return _clean_telegram_text(response.text or "تم التنفيذ ✅")
            except Exception as exc:
                err_str = str(exc)
                if attempt == 0 and ("429" in err_str or "503" in err_str):
                    await asyncio.sleep(1.5)
                    continue
                raise
