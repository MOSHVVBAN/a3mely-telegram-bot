"""Interactive Telegram Quiz Poll Generator: sends native clickable Telegram Quiz polls
with instant right/wrong grading and explanations for lectures, PDFs, links, or topics."""
import asyncio
import re
from aiogram import Bot


async def send_interactive_quiz_polls(
    bot: Bot | None,
    chat_id: int,
    questions: list[dict],
) -> str:
    """Send up to 8 native Telegram Quiz polls (`type='quiz'`) to the user's chat.
    Each item in `questions` expects:
      - question: str (max 300 chars)
      - options: list[str] (2..4 choices, max 100 chars each)
      - correct_index: int (0-based index of the right answer)
      - explanation: str (max 200 chars shown when user answers)"""
    if bot is None:
        return "Quiz preview generated (no active bot instance)."
    if not questions:
        return "No quiz questions provided."

    sent_count = 0
    for idx, q in enumerate(questions[:8], start=1):
        raw_q = str(q.get("question", "")).strip()
        if not raw_q:
            continue
        if re.search(r"[\u0600-\u06FF]", raw_q):
            q_text = raw_q if re.match(r"^س\s*\d+\s*[:.\-]", raw_q) else f"س{idx}: {raw_q}"
        else:
            q_text = raw_q if re.match(r"^(?:Q\s*)?\d+\s*[:.)\-]", raw_q, re.I) else f"{idx}. {raw_q}"
        q_text = q_text[:295]
        raw_opts = q.get("options") or []
        opts = [str(o).strip()[:98] for o in raw_opts if str(o).strip()][:4]
        if len(opts) < 2 or not q_text:
            continue

        corr = int(q.get("correct_index", 0))
        if not (0 <= corr < len(opts)):
            corr = 0
        expl = str(q.get("explanation", "")).strip()[:195] or None

        try:
            await bot.send_poll(
                chat_id=chat_id,
                question=q_text,
                options=opts,
                type="quiz",
                correct_option_id=corr,
                explanation=expl,
                is_anonymous=True,
            )
            sent_count += 1
            await asyncio.sleep(0.25)
        except Exception:
            continue

    return f"Sent {sent_count} interactive Telegram Quiz polls to the chat!"
