"""Self-Learning Reward & Penalty Trainer (نظام الثواب والعقاب).
Stores per-user 'avoid' (penalties/mistakes) and 'prefer' (rewards/good habits)
in SQLite and injects them into the agent's live system prompt so it never repeats mistakes."""
import re

from core.db import get_db

_PENALTY_RE = re.compile(
    r"^(?:لا\s+غلط|غلط(?:\s+يا\s+اعملي)?|متعملش\s+كدا\s+تاني|متكررش\s+(?:الغلط\s+ده)?|اوعى\s+تاني|اوعي\s+تاني|بلاش\s+تاني)\s*[:،,-]?\s*(.+)$",
    re.IGNORECASE,
)

_REWARD_RE = re.compile(
    r"^(?:عاش|برافو|شاطر|حلو\s+جدا|ممتاز)\s*[,،:-]?\s*(?:خليك\s+دايما|خليك\s+دايماً|دايما|دايماً|ثبت\s+الطريقة\s+دي|اعمل\s+كدا\s+دايما)\s*[:،,-]?\s*(.+)$",
    re.IGNORECASE,
)


async def init_feedback_trainer_table() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS user_lessons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            lesson_type TEXT NOT NULL,
            rule_text TEXT NOT NULL,
            weight INTEGER DEFAULT 1,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, lesson_type, rule_text)
        )
        """
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_lessons_user ON user_lessons(user_id, weight DESC)"
    )
    await db.commit()


async def record_user_lesson(user_id: int, lesson_type: str, rule_text: str) -> None:
    clean = (rule_text or "").strip()[:240]
    if len(clean) < 4:
        return
    db = await get_db()
    await db.execute(
        """
        INSERT INTO user_lessons (user_id, lesson_type, rule_text, weight)
        VALUES (?, ?, ?, 1)
        ON CONFLICT(user_id, lesson_type, rule_text)
        DO UPDATE SET weight = weight + 1
        """,
        (user_id, lesson_type, clean),
    )
    await db.commit()


async def get_user_lessons(user_id: int, limit: int = 12) -> list[dict]:
    db = await get_db()
    cur = await db.execute(
        "SELECT id, lesson_type, rule_text, weight FROM user_lessons WHERE user_id=? ORDER BY weight DESC, id DESC LIMIT ?",
        (user_id, limit),
    )
    return [dict(r) for r in await cur.fetchall()]


async def build_lessons_prompt_section(user_id: int) -> str:
    """Build dynamic Reward/Penalty rules injected into the agent's prompt."""
    lessons = await get_user_lessons(user_id, limit=10)
    if not lessons:
        return ""
    avoids = [l["rule_text"] for l in lessons if l["lesson_type"] == "avoid"]
    prefers = [l["rule_text"] for l in lessons if l["lesson_type"] == "prefer"]
    lines = ["Learned User Feedback (STRICTLY OBEY):"]
    for a in avoids:
        lines.append(f"- ❌ PENALTY / NEVER REPEAT: {a}")
    for p in prefers:
        lines.append(f"- ✅ REWARD / ALWAYS DO: {p}")
    return "\n".join(lines)


async def try_local_feedback_command(user_id: int, norm: str, clean_raw: str) -> str | None:
    """Zero-API NLU for teaching the bot via Reward & Penalty."""
    if norm in ("اتعلمت ايه", "دروسك", "قواعدك", "اتعلمت اي"):
        lessons = await get_user_lessons(user_id, limit=15)
        if not lessons:
            return (
                "🧠 لسه مفيش دروس ثواب أو عقاب مسجلة ليك.\n"
                "تقدر تدربني في أي وقت:\n"
                "• عقاب/تصحيح: «غلط: متسجلش مصروف لما بسأل عن تقسيم حساب»\n"
                "• ثواب/تثبيت: «عاش، خليك دايماً ترد عليا باختصار»"
            )
        lines = ["🧠 الدروس اللي اتعلمتها منك (ثواب وعقاب):\n"]
        for l in lessons:
            icon = "❌ تجنّب" if l["lesson_type"] == "avoid" else "✅ التزم"
            lines.append(f"• {icon}: {l['rule_text']}")
        return "\n".join(lines)

    m_pen = _PENALTY_RE.match(clean_raw.strip())
    if m_pen:
        rule = m_pen.group(1).strip()
        if len(rule) >= 4:
            await record_user_lesson(user_id, "avoid", rule)
            return f"🧠 حقك عليا! حفظت الدرس ده (عقاب) ومش هكرر الغلط ده تاني:\n• ❌ {rule}"

    m_rew = _REWARD_RE.match(clean_raw.strip())
    if m_rew:
        rule = m_rew.group(1).strip()
        if len(rule) >= 4:
            await record_user_lesson(user_id, "prefer", rule)
            return f"🌟 تسلم! ثبتّ الطريقة دي عندي (ثواب) وهلتزم بيها دايماً:\n• ✅ {rule}"

    return None
