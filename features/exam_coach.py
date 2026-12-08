"""Modular Proactive Exam Coach: stores student exams and sends motivating alerts before every exam."""
import json
import random
import re
from datetime import datetime
from zoneinfo import ZoneInfo

from core.db import get_db, record_local_brain_hit
from features.exam_reminders import (
    get_exam_reminder_pref,
    init_exam_prefs_table,
    process_custom_lead_exam_alerts,
    set_exam_lead_reminders,
)

_EXAM_SCHEDULE_QUERY_RE = re.compile(
    r"(?:"
    r"^(?:امتحاناتي|كويزاتي|جدول امتحاناتي|جدول الامتحانات|جدول الكويزات|الامتحانات|الكويزات|مواعيد الامتحانات|مواعيد الكويزات)$"
    r"|(?:^|\s)(?:امتحان|امتحانات|كويز|كويزات|ميدترم|فاينل|exam|exams|quiz|quizzes).{0,35}(?:^|\s)(?:عليا|عندي|جدول|مواعيد|امتي|الجاي|الجايه|القادم|القادمه|بتاعتي|الاسبوع|الشهر|ايه|اي|upcoming|schedule|when)(?:\s|$)"
    r"|(?:^|\s)(?:اي|ايه|امتي|فين|وريني|قولي|عرض|جدول|مواعيد|عندي|عليا|ورايا|what|when|list|show|my)\s+.{0,25}(?:امتحان|امتحانات|كويز|كويزات|ميدترم|فاينل|exam|exams|quiz|quizzes)"
    r")",
    re.IGNORECASE,
)

_NON_SCHEDULE_ACTION_RE = re.compile(
    r"(?:اعمل|اعملي|سوي|سويلي|جهز|انشئ|اختبرني|اسالني|اسئله\s+عن|كويز\s+عن|كويز\s+في|امتحان\s+تجريبي|"
    r"فكرني|تفكرني|ذكرني|تذكرني|نبهني|تنبهني|قبل\s+كل|بعد\s+كل|قبل\s+كويز|قبل\s+امتحان|"
    r"حدث|عدل|اجل|اتاجل|الغي|امسح|احذف|خليه|ذاكر|اذاكر|مذاكر|خطه|عايزك|محتاجك|"
    r"make|create|generate|test\s+me|remind|notify|update|reschedule|postpone|delete|cancel)",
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
    await init_exam_prefs_table()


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
    await process_custom_lead_exam_alerts(bot, now)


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
    if _NON_SCHEDULE_ACTION_RE.search(norm):
        return None
    if not _EXAM_SCHEDULE_QUERY_RE.search(norm):
        return None
    exams = await get_upcoming_exams(user_id, tz)
    if not exams:
        # Fall through to AI Agent so it checks active reminders, tasks, memories, and chat history!
        return None
    await record_local_brain_hit(today_str)
    return await render_exams_view(user_id, tz)


_SUBJECT_ALIAS_GROUPS: tuple[tuple[str, ...], ...] = (
    ("probability", "statistics", "stats", "prob", "بروبابيلتي", "البروبابيلتي", "بروبابلتي", "احتمالات", "الاحتمالات", "احصاء", "الاحصاء"),
    ("database", "db", "sql", "داتابيز", "الداتابيز", "قواعد البيانات", "قاعده البيانات", "قواعد بيانات"),
    ("software", "se", "سوفتوير", "السوفتوير", "هندسه البرمجيات", "هندسة البرمجيات", "برمجيات"),
    ("network", "networks", "networking", "شبكات", "الشبكات", "نتورك"),
    ("algorithm", "algorithms", "data structure", "خوارزميات", "هياكل البيانات"),
    ("math", "mathematics", "calculus", "رياضه", "رياضيات", "تفاضل", "جبر"),
    ("programming", "python", "java", "cpp", "برمجه", "بايثون", "جافا"),
    ("ai", "machine learning", "ml", "ذكاء اصطناعي", "تعلم الاله"),
    ("operating system", "os", "نظم التشغيل", "انظمه التشغيل"),
)


def _norm_subject(text: str) -> str:
    s = (text or "").lower().strip()
    s = (
        s.replace("أ", "ا")
        .replace("إ", "ا")
        .replace("آ", "ا")
        .replace("ة", "ه")
        .replace("ى", "ي")
        .replace("ؤ", "و")
        .replace("ئ", "ي")
    )
    return re.sub(r"[\u064b-\u065f\u0670]", "", s)


def _subject_match_score(query: str, candidate_subject: str) -> int:
    qn = _norm_subject(query)
    cn = _norm_subject(candidate_subject)
    if not qn or not cn:
        return 0
    if qn == cn:
        return 100
    score = 0
    if qn in cn or cn in qn:
        score += 40
    q_tokens = [t for t in re.findall(r"\w{2,}", qn) if t not in ("كويز", "امتحان", "ماده", "quiz", "exam", "ال")]
    for tok in q_tokens:
        if tok in cn:
            score += 18
    for group in _SUBJECT_ALIAS_GROUPS:
        q_hit = any(alias in qn for alias in group)
        c_hit = any(alias in cn for alias in group)
        if q_hit and c_hit:
            score += 55
    return score


async def _find_matching_exam(user_id: int, exam_id: int | None, subject_query: str) -> dict | None:
    db = await get_db()
    if exam_id and int(exam_id) > 0:
        row = await (
            await db.execute(
                "SELECT id, subject, exam_date, exam_time FROM user_exams WHERE id = ? AND user_id = ?",
                (int(exam_id), user_id),
            )
        ).fetchone()
        if row:
            return dict(row)
    rows = await (
        await db.execute(
            "SELECT id, subject, exam_date, exam_time FROM user_exams WHERE user_id = ? ORDER BY exam_date ASC LIMIT 30",
            (user_id,),
        )
    ).fetchall()
    best: tuple[int, dict | None] = (0, None)
    for r in rows:
        d = dict(r)
        sc = _subject_match_score(subject_query, d["subject"])
        if sc > best[0]:
            best = (sc, d)
    return best[1] if best[0] >= 18 else None


async def update_exam_in_db(
    user_id: int,
    new_date: str,
    subject_query: str = "",
    new_time: str = "",
    new_subject: str = "",
    exam_id: int = 0,
) -> tuple[bool, str]:
    """Update an existing exam/quiz date, time, or title in SQLite and reset alert flags."""
    clean_date = (new_date or "").strip()[:10]
    if not re.match(r"^\d{4}-\d{2}-\d{2}$", clean_date):
        return False, f"Invalid new_date '{new_date}'. Must be YYYY-MM-DD."
    target = await _find_matching_exam(user_id, exam_id, subject_query)
    if not target:
        return False, f"No saved exam/quiz matched '{subject_query or exam_id}'."

    final_subject = (new_subject or "").strip()[:80] or target["subject"]
    final_time = (new_time or "").strip()[:20] if new_time.strip() else target["exam_time"]
    old_date = target["exam_date"]

    db = await get_db()
    # Avoid UNIQUE(user_id, subject, exam_date) conflict if another row already has the exact same target date
    await db.execute(
        "DELETE FROM user_exams WHERE user_id = ? AND subject = ? AND exam_date = ? AND id != ?",
        (user_id, final_subject, clean_date, target["id"]),
    )
    await db.execute(
        """
        UPDATE user_exams
        SET subject = ?, exam_date = ?, exam_time = ?, notified_eve = 0, notified_day = 0
        WHERE id = ? AND user_id = ?
        """,
        (final_subject, clean_date, final_time, target["id"], user_id),
    )
    await db.commit()
    t_str = f" at {final_time}" if final_time else ""
    return True, f"Updated [#{target['id']}] {final_subject}: {old_date} -> {clean_date}{t_str} (alerts reset)."


async def delete_exam_in_db(user_id: int, subject_query: str = "", exam_id: int = 0) -> tuple[bool, str]:
    """Delete an existing exam/quiz from SQLite."""
    target = await _find_matching_exam(user_id, exam_id, subject_query)
    if not target:
        return False, f"No saved exam/quiz matched '{subject_query or exam_id}'."
    db = await get_db()
    await db.execute("DELETE FROM user_exams WHERE id = ? AND user_id = ?", (target["id"], user_id))
    await db.commit()
    return True, f"Deleted [#{target['id']}] {target['subject']} ({target['exam_date']})."


def build_exam_agent_tools(user_id: int, chat_id: int, tz: ZoneInfo, _mark, bot=None) -> list:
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
        """Save the student's exam/quiz schedule extracted from a webpage, photo, PDF, or text so the bot proactively motivates & reminds them before every exam/quiz!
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

    async def update_exam_or_quiz(
        subject_query: str,
        new_date: str,
        new_time: str = "",
        exam_id: int = 0,
    ) -> str:
        """Reschedule / update an existing saved exam or quiz date/time in the database!
        ALWAYS call this tool whenever the user says an exam or quiz was postponed, moved, or rescheduled.
        - `subject_query`: Subject name (Arabic or English, e.g. 'Probability', 'البروبابيلتي', 'Database').
        - `new_date`: Exact new date in `YYYY-MM-DD` format (e.g. if a Monday 2026-12-14 quiz moved to the week after next, pass '2026-12-21').
        - `new_time`: Optional new time string (leave empty to keep current time).
        - `exam_id`: Optional numeric exam ID shown as `[#id]` in Upcoming Exams & Quizzes."""
        _mark("update_exam_or_quiz", {"subject_query": subject_query, "new_date": new_date, "new_time": new_time, "exam_id": exam_id})
        ok, msg = await update_exam_in_db(
            user_id=user_id,
            new_date=new_date,
            subject_query=subject_query,
            new_time=new_time,
            exam_id=exam_id,
        )
        return f"OK: {msg}" if ok else f"FAILED: {msg}"

    async def delete_exam_or_quiz(subject_query: str = "", exam_id: int = 0) -> str:
        """Delete / cancel an existing saved exam or quiz from the database."""
        _mark("delete_exam_or_quiz", {"subject_query": subject_query, "exam_id": exam_id})
        ok, msg = await delete_exam_in_db(user_id=user_id, subject_query=subject_query, exam_id=exam_id)
        return f"OK: {msg}" if ok else f"FAILED: {msg}"

    async def configure_exam_lead_reminders(
        days_before: int,
        remind_hour: int = 18,
        custom_note: str = "",
    ) -> str:
        """Schedule automatic study reminders N days BEFORE EVERY upcoming & future exam/quiz!
        ALWAYS call this tool when the user asks to be reminded before every exam/quiz (e.g. 'فكرني قبل كل كويز بيومين اذاكرله').
        - `days_before`: Number of days before each exam/quiz (e.g. 2 for 'قبل كل كويز بيومين').
        - `remind_hour`: Local hour 0-23 (default 18 = 6:00 PM; use 9/10 if user says morning).
        - `custom_note`: Optional study note (e.g. 'مذاكرة ومراجعة الكويز')."""
        _mark(
            "configure_exam_lead_reminders",
            {"days_before": days_before, "remind_hour": remind_hour, "custom_note": custom_note},
        )
        res = await set_exam_lead_reminders(
            user_id=user_id,
            chat_id=chat_id,
            tz=tz,
            days_before=days_before,
            remind_hour=remind_hour,
            custom_note=custom_note,
            bot=bot,
        )
        lines = [
            f"OK: Saved permanent rule — remind {res['lead_days']} day(s) before every exam/quiz at {res['remind_hour']:02d}:00 (applies to future exams too)."
        ]
        if res["scheduled"]:
            lines.append("Scheduled active reminders:")
            for item in res["scheduled"]:
                lines.append(f"- #{item['reminder_id']} {item['subject']} (exam {item['exam_date']}) -> alert on {item['remind_at']}")
        if res["skipped_past"]:
            lines.append("Already closer than lead window (remind today/ASAP):")
            for item in res["skipped_past"]:
                lines.append(f"- {item['subject']} (exam {item['exam_date']})")
        return "\n".join(lines)

    async def list_upcoming_exams() -> str:
        """List the student's upcoming saved exams and quizzes with countdown days."""
        _mark("list_upcoming_exams")
        return await render_exams_view(user_id, tz)

    return [
        submit_web_form_and_read,
        save_exam_schedule,
        update_exam_or_quiz,
        delete_exam_or_quiz,
        configure_exam_lead_reminders,
        list_upcoming_exams,
    ]
