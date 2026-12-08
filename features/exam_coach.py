"""Modular Proactive Exam Coach: stores student exams and sends motivating alerts before every exam."""
import json
import random
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from core.db import get_db, record_local_brain_hit

_EXAM_SCHEDULE_QUERY_RE = re.compile(
    r"(?:"
    r"^(?:امتحاناتي|كويزاتي|جدول امتحاناتي|جدول الامتحانات|جدول الكويزات|الامتحانات|الكويزات|مواعيد الامتحانات|مواعيد الكويزات)$"
    r"|(?:امتحان|امتحانات|كويز|كويزات|ميدترم|فاينل|exam|exams|quiz|quizzes).{0,35}(?:عليا|عندي|جدول|مواعيد|امتي|الجاي|الجايه|القادم|القادمه|بتاعتي|الاسبوع|الشهر|ايه|اي|upcoming|schedule|when)"
    r"|(?:اي|ايه|امتي|فين|وريني|قولي|عرض|جدول|مواعيد|عندي|عليا|ورايا|what|when|list|show|my).{0,30}(?:امتحان|امتحانات|كويز|كويزات|ميدترم|فاينل|exam|exams|quiz|quizzes)"
    r")",
    re.IGNORECASE,
)

_CREATE_PRACTICE_QUIZ_RE = re.compile(
    r"(?:اعمل|اعملي|سوي|سويلي|جهز|انشئ|اختبرني|اسالني|اسئله\s+عن|كويز\s+عن|كويز\s+في|امتحان\s+تجريبي|make|create|generate|test\s+me)",
    re.IGNORECASE,
)

_NIGHT_BEFORE_MSGS = (
    "🔥 ليلة امتحان «{subj}» يا بطل!\nراجع أهم النقط بهدوء، نام كويس، وقولي لو عايز نعمل كويز سريع تراجع بيه دلوقتي 💪📚",
    "✨ بكرة امتحان «{subj}»! إنت تعبت وعملت اللي عليك.. راجع الملخصات وارتاح كويس عشان تصحى فايق 🚀",
)

_EXAM_DAY_MSGS = (
    "🚀 النهاردة امتحان «{subj}»{time_str}!\nتوكل على الله وسمّي قبل ما تبدأ.. إنت قدها وزيادة وبإذن الله تطلع مبسوط 🤲✨",
    "💪 جه وقت التألق! امتحان «{subj}»{time_str} قرب — خليك هادي وواثق في نفسك، ربنا يوفقك ويفتح عليك 🎓🔥",
)


async def init_exams_table() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS user_exams (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            chat_id INTEGER NOT NULL,
            subject TEXT NOT NULL,
            exam_date TEXT NOT NULL,
            exam_time TEXT DEFAULT '',
            notified_eve INTEGER DEFAULT 0,
            notified_day INTEGER DEFAULT 0,
            UNIQUE(user_id, subject, exam_date)
        )
        """
    )
    await db.execute("CREATE INDEX IF NOT EXISTS idx_exams_user_date ON user_exams(user_id, exam_date)")
    await db.commit()


async def save_exams_batch(user_id: int, chat_id: int, exams: list[dict]) -> int:
    db = await get_db()
    saved = 0
    for ex in exams[:25]:
        subj = str(ex.get("subject") or "").strip()[:80]
        edate = str(ex.get("exam_date") or "").strip()[:10]
        etime = str(ex.get("exam_time") or "").strip()[:20]
        if not subj or len(edate) != 10:
            continue
        await db.execute(
            """
            INSERT INTO user_exams (user_id, chat_id, subject, exam_date, exam_time)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(user_id, subject, exam_date) DO UPDATE SET
                exam_time = excluded.exam_time,
                chat_id = excluded.chat_id
            """,
            (user_id, chat_id, subj, edate, etime),
        )
        saved += 1
    await db.commit()
    return saved


async def get_upcoming_exams(user_id: int, tz: ZoneInfo) -> list[dict]:
    today = datetime.now(tz).strftime("%Y-%m-%d")
    db = await get_db()
    rows = await (
        await db.execute(
            "SELECT id, subject, exam_date, exam_time FROM user_exams WHERE user_id = ? AND exam_date >= ? ORDER BY exam_date ASC LIMIT 15",
            (user_id, today),
        )
    ).fetchall()
    return [dict(r) for r in rows]


async def render_exams_view(user_id: int, tz: ZoneInfo) -> str:
    exams = await get_upcoming_exams(user_id, tz)
    if not exams:
        return (
            "🎓 مفيش امتحانات أو كويزات متسجلة في الجدول حالياً!\n"
            "ابعتلي مواعيد امتحاناتك أو كويزاتك (نص أو صورة أو لينك) وهسجلها وأتابعك وأحمسك قبل كل ميعاد تلقائياً 💪"
        )
    today_d = datetime.now(tz).date()
    lines = [f"🎓 جدول امتحاناتك وكويزاتك القادمة ({len(exams)}):\n"]
    for ex in exams:
        try:
            d = datetime.strptime(ex["exam_date"], "%Y-%m-%d").date()
            diff = (d - today_d).days
            rem = "النهاردة! 🔥" if diff == 0 else ("بكرة! ⚡" if diff == 1 else f"باقي {diff} يوم")
        except Exception:
            rem = ""
        t_str = f" — ⏰ {ex['exam_time']}" if ex["exam_time"] else ""
        lines.append(f"• {ex['subject']}: {ex['exam_date']}{t_str} ({rem})")
    return "\n".join(lines)


async def build_exams_briefing_section(user_id: int, tz: ZoneInfo) -> str:
    exams = await get_upcoming_exams(user_id, tz)
    if not exams:
        return ""
    today_d = datetime.now(tz).date()
    lines = ["\n🎓 امتحاناتك القادمة:"]
    for ex in exams[:4]:
        try:
            diff = (datetime.strptime(ex["exam_date"], "%Y-%m-%d").date() - today_d).days
            rem = "النهاردة! 🔥" if diff == 0 else ("بكرة! ⚡" if diff == 1 else f"باقي {diff} يوم")
        except Exception:
            rem = ""
        lines.append(f"  • {ex['subject']} ({ex['exam_date']} — {rem})")
    return "\n".join(lines)


async def _exam_coach_tick(bot) -> None:
    tz = ZoneInfo("Africa/Cairo")
    now = datetime.now(tz)
    today_d = now.date()
    db = await get_db()
    rows = await (
        await db.execute(
            "SELECT id, chat_id, subject, exam_date, exam_time, notified_eve, notified_day FROM user_exams WHERE exam_date >= ?",
            (today_d.strftime("%Y-%m-%d"),),
        )
    ).fetchall()
    for r in rows:
        try:
            ed = datetime.strptime(r["exam_date"], "%Y-%m-%d").date()
            diff = (ed - today_d).days
        except Exception:
            continue
        if diff == 1 and not r["notified_eve"] and now.hour >= 18:
            msg = random.choice(_NIGHT_BEFORE_MSGS).format(subj=r["subject"])
            try:
                await bot.send_message(chat_id=r["chat_id"], text=msg)
                await db.execute("UPDATE user_exams SET notified_eve = 1 WHERE id = ?", (r["id"],))
                await db.commit()
            except Exception:
                pass
        elif diff == 0 and not r["notified_day"] and now.hour >= 7:
            t_str = f" الساعة {r['exam_time']}" if r["exam_time"] else ""
            msg = random.choice(_EXAM_DAY_MSGS).format(subj=r["subject"], time_str=t_str)
            try:
                await bot.send_message(chat_id=r["chat_id"], text=msg)
                await db.execute("UPDATE user_exams SET notified_day = 1 WHERE id = ?", (r["id"],))
                await db.commit()
            except Exception:
                pass


def register_exam_coach_job(scheduler, bot) -> None:
    scheduler.add_job(
        _exam_coach_tick,
        trigger="interval",
        minutes=30,
        args=[bot],
        id="proactive_exam_coach_tick",
        replace_existing=True,
    )


async def try_local_exam_command(user_id: int, norm: str, tz: ZoneInfo, today_str: str) -> str | None:
    """Handle natural-language exam/quiz schedule queries locally ONLY when upcoming exams exist;
    otherwise fall through to the AI Agent so quizzes saved in reminders/tasks/memories are found too."""
    if not norm or len(norm) > 90:
        return None
    if _CREATE_PRACTICE_QUIZ_RE.search(norm):
        return None
    if not _EXAM_SCHEDULE_QUERY_RE.search(norm):
        return None
    exams = await get_upcoming_exams(user_id, tz)
    if not exams:
        # Fall through to AI Agent so it checks active reminders, tasks, memories, and chat history!
        return None
    await record_local_brain_hit(today_str)
    return await render_exams_view(user_id, tz)


def build_exam_agent_tools(user_id: int, chat_id: int, tz: ZoneInfo, _mark) -> list:
    async def submit_web_form_and_read(url: str, input_value: str) -> str:
        """Open a webpage containing a search/lookup form (e.g. university exam schedule ASP.NET/HTML form),
        fill the input field with `input_value` (like a Student ID), submit the form, and return the resulting page text/table!"""
        _mark("submit_web_form_and_read")
        import httpx
        from bs4 import BeautifulSoup
        from urllib.parse import urljoin

        try:
            async with httpx.AsyncClient(
                timeout=18.0,
                follow_redirects=True,
                headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
            ) as client:
                r1 = await client.get(url.strip())
                r1.raise_for_status()
                soup = BeautifulSoup(r1.text, "html.parser")
                form = soup.find("form")
                if not form:
                    return soup.get_text(" ", strip=True)[:4000]

                action_url = urljoin(str(r1.url), form.get("action") or "")
                data: dict[str, str] = {}
                filled_text = False
                for inp in form.find_all("input"):
                    name = inp.get("name")
                    if not name:
                        continue
                    itype = (inp.get("type") or "text").lower()
                    if itype == "hidden":
                        data[name] = inp.get("value") or ""
                    elif itype in ("text", "search", "number", "tel") and not filled_text:
                        data[name] = input_value.strip()
                        filled_text = True
                    elif itype == "submit":
                        data[name] = inp.get("value") or "Submit"
                for btn in form.find_all("button"):
                    if btn.get("name") and (btn.get("type") or "submit").lower() == "submit":
                        data[btn["name"]] = btn.get("value") or ""

                r2 = await client.post(action_url, data=data)
                r2.raise_for_status()
                soup2 = BeautifulSoup(r2.text, "html.parser")
                for tag in soup2(["script", "style", "noscript"]):
                    tag.decompose()
                return soup2.get_text("\n", strip=True)[:5000]
        except Exception as exc:
            return f"Form submit error: {exc}"

    async def save_exam_schedule(exams_json: str) -> str:
        """Save the student's exam schedule extracted from a webpage, photo, PDF, or text so the bot proactively motivates & reminds them before every exam!
        `exams_json`: JSON array of `[{"subject": "Machine Learning", "exam_date": "2027-01-15", "exam_time": "09:00 AM"}]`."""
        _mark("save_exam_schedule")
        try:
            parsed = json.loads(exams_json)
            if isinstance(parsed, dict) and "exams" in parsed:
                parsed = parsed["exams"]
            if not isinstance(parsed, list):
                return "Error: exams_json must be a JSON array."
        except Exception as exc:
            return f"Error parsing exams_json: {exc}"
        cnt = await save_exams_batch(user_id, chat_id, parsed)
        today_str = datetime.now(tz).strftime("%Y-%m-%d")
        upcoming = [e for e in parsed if str(e.get("exam_date") or "")[:10] >= today_str]
        past = cnt - len(upcoming)
        if not upcoming and past > 0:
            return f"NOTE: Today is {today_str}, so all {past} exams in this schedule have ALREADY PASSED! Tell the student clearly that these exams are already finished (old schedule) and congratulate them."
        return f"Saved {len(upcoming)} upcoming exams (and skipped {past} past exams; today is {today_str}). Proactive alerts are active for upcoming exams only."

    async def list_upcoming_exams() -> str:
        """List the student's upcoming saved exams with countdown days."""
        _mark("list_upcoming_exams")
        return await render_exams_view(user_id, tz)

    return [submit_web_form_and_read, save_exam_schedule, list_upcoming_exams]
