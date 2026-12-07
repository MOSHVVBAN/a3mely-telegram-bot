import asyncio
import json
import re
from phone.android_bridge import get_paired_device, send_command_to_phone
from phone.android_tools import resolve_app_package
from core.db import get_db, record_local_brain_hit
from knowledge.text_utils import normalize_text


async def init_routines_table() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS user_routines (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            trigger_phrase TEXT NOT NULL,
            steps_json TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, trigger_phrase)
        )
        """
    )
    await db.commit()


async def _get_user_wake_hour(user_id: int) -> int:
    db = await get_db()
    row = await (
        await db.execute("SELECT briefing_hour FROM users WHERE user_id = ?", (user_id,))
    ).fetchone()
    return int(row["briefing_hour"]) if row and row["briefing_hour"] is not None else 8


async def save_custom_routine(user_id: int, trigger_phrase: str, steps: list[dict]) -> None:
    norm_trig = normalize_text(trigger_phrase)
    db = await get_db()
    await db.execute(
        """
        INSERT INTO user_routines (user_id, trigger_phrase, steps_json)
        VALUES (?, ?, ?)
        ON CONFLICT(user_id, trigger_phrase) DO UPDATE SET
            steps_json = excluded.steps_json
        """,
        (user_id, norm_trig, json.dumps(steps, ensure_ascii=False)),
    )
    await db.commit()


async def get_user_routines_list(user_id: int) -> list[dict]:
    db = await get_db()
    rows = await (
        await db.execute(
            "SELECT trigger_phrase, steps_json FROM user_routines WHERE user_id = ? ORDER BY id ASC",
            (user_id,),
        )
    ).fetchall()
    return [dict(r) for r in rows]


async def _parse_single_clause_to_step(clause: str) -> dict | None:
    c = normalize_text(clause)
    if not c:
        return None
    if any(k in c for k in ("صامت", "اقفل الصوت", "اكتم الصوت")):
        return {"action": "ringer", "params": {"mode": "silent"}}
    if any(k in c for k in ("هزاز", "اهتزاز")):
        return {"action": "ringer", "params": {"mode": "vibrate"}}
    if any(k in c for k in ("علي الصوت", "صوت عالي", "افتح الصوت", "عام")):
        return {"action": "ringer", "params": {"mode": "normal", "max_volume": True}}
    if any(k in c for k in ("افتح الكشاف", "شغل الكشاف", "نور الكشاف", "شغل الفلاش")):
        return {"action": "flashlight", "params": {"on": True}}
    if any(k in c for k in ("اطفي الكشاف", "اقفل الكشاف", "طفي الكشاف", "اقفل الفلاش")):
        return {"action": "flashlight", "params": {"on": False}}

    m_timer = re.search(r"مؤقت\s+(\d+)\s*(دقيقه|دقايق|دقائق|ثانيه|ثواني|ساعه)?", c)
    if m_timer:
        val = int(m_timer.group(1))
        unit = m_timer.group(2) or "دقيقه"
        secs = val * 3600 if unit.startswith("ساع") else (val if unit.startswith("ث") else val * 60)
        return {"action": "set_timer", "params": {"seconds": secs, "message": "مؤقت اعملي"}}

    m_alarm = re.search(r"منبه\s+(?:الساعه\s+)?(\d{1,2})(?::(\d{1,2}))?(?:\s+(الصبح|صباحا|بليل|بالليل|مساء|العصر))?", c)
    if m_alarm:
        hr = int(m_alarm.group(1))
        mn = int(m_alarm.group(2)) if m_alarm.group(2) else 0
        per = m_alarm.group(3) or ""
        if per in ("بليل", "بالليل", "مساء", "العصر") and hr < 12:
            hr += 12
        return {"action": "set_alarm", "params": {"hour": hr % 24, "minute": mn, "message": "منبه اعملي"}}

    m_open = re.match(r"^(?:افتح|شغل)\s+(?:تطبيق\s+|برنامج\s+|لعبه\s+)?(.+)$", c)
    if m_open:
        label = m_open.group(1).strip()
        pkg = await resolve_app_package(label)
        return {"action": "open_app", "params": {"package": pkg or "", "label": label}}

    m_say = re.match(r"^(?:قول|انطق|خلي الموبايل يقول)\s+(.+)$", c)
    if m_say:
        return {"action": "tts", "params": {"text": m_say.group(1).strip()}}

    return None


async def _execute_routine_steps(user_id: int, routine_title: str, steps: list[dict]) -> str:
    if not await get_paired_device(user_id):
        return "__NEED_PHONE_APP__"

    results: list[str] = []
    for st in steps:
        ok, msg = await send_command_to_phone(user_id, st["action"], st.get("params", {}), timeout_sec=10.0)
        results.append(f"{'✅' if ok else '⚠️'} {msg}")
        await asyncio.sleep(0.35)

    return f"⚡ نفذت «{routine_title}» على موبايلك ({len(steps)} أوامر متتالية):\n\n" + "\n".join(results)


async def try_local_routine(user_id: int, norm: str, clean_raw: str, today_str: str) -> str | None:
    """Teach or execute multi-step Android Smart Routines at $0 API cost."""
    # 1. Teach a new multi-step routine naturally:
    # "لما اقولك وضع المذاكرة: اعمل الموبايل صامت، وشغل مؤقت 45 دقيقة، وافتح يوتيوب"
    m_teach = re.match(r"^لما اقول(?:ك)?\s+(.+?)\s*(?:[:،\-]|اعمل الموبايل|خلي الموبايل|شغل|افتح|اطفي|اقفل)\s*(.+)$", clean_raw)
    if m_teach and ("وضع " in normalize_text(m_teach.group(1)) or "روتين " in normalize_text(m_teach.group(1)) or ":" in clean_raw):
        if ":" in clean_raw:
            left, right = clean_raw.split(":", 1)
            trig = re.sub(r"^لما اقول(?:ك)?\s+", "", normalize_text(left)).strip()
            raw_clauses = right
        else:
            trig = normalize_text(m_teach.group(1)).strip()
            idx = clean_raw.find(m_teach.group(2))
            raw_clauses = clean_raw[idx - 15:] if idx > 15 else m_teach.group(2)

        parts = re.split(r"(?:\s+و(?=\s*(?:اعمل|خلي|شغل|افتح|اطفي|اقفل|ظبط|مؤقت|منبه|قول))|[،,])", raw_clauses)
        steps = []
        for p in parts:
            st = await _parse_single_clause_to_step(p.strip())
            if st:
                steps.append(st)

        if len(steps) >= 2 and len(trig) >= 2:
            await save_custom_routine(user_id, trig, steps)
            await record_local_brain_hit(today_str)
            return f"🧠 حفظت الوضع الذكي «{trig}» بـ {len(steps)} أوامر متتالية! جرب تقولي «{trig}» دلوقتي وهنفذهم كلهم في خبطة واحدة ⚡"

    # 2. Check user's custom saved routines first (allows overriding built-in ones!)
    db = await get_db()
    row = await (
        await db.execute(
            "SELECT steps_json FROM user_routines WHERE user_id = ? AND trigger_phrase = ?",
            (user_id, norm),
        )
    ).fetchone()
    if row:
        await record_local_brain_hit(today_str)
        steps = json.loads(row["steps_json"])
        return await _execute_routine_steps(user_id, clean_raw, steps)

    # 3. Built-in Ready Smart Routines ($0 API)
    if norm in ("وضع النوم", "داخل انام", "تصبح علي خير", "هنام دلوقتي"):
        await record_local_brain_hit(today_str)
        wake_hr = await _get_user_wake_hour(user_id)
        steps = [
            {"action": "ringer", "params": {"mode": "silent"}},
            {"action": "flashlight", "params": {"on": False}},
            {"action": "set_alarm", "params": {"hour": wake_hr, "minute": 0, "message": "منبه الصبح"}},
        ]
        return await _execute_routine_steps(user_id, "وضع النوم", steps)

    if norm in ("وضع المذاكره", "وضع التركيز", "وضع الشغل", "هبدا مذاكره", "هبدا شغل"):
        await record_local_brain_hit(today_str)
        steps = [
            {"action": "ringer", "params": {"mode": "vibrate"}},
            {"action": "flashlight", "params": {"on": False}},
            {"action": "set_timer", "params": {"seconds": 45 * 60, "message": "جلسة تركيز 45 دقيقة"}},
        ]
        return await _execute_routine_steps(user_id, clean_raw, steps)

    if norm in ("وضع الخروج", "وضع الطريق", "وضع المشوار", "انا نازل"):
        await record_local_brain_hit(today_str)
        steps = [
            {"action": "ringer", "params": {"mode": "normal", "max_volume": True}},
            {"action": "open_app", "params": {"package": "com.google.android.apps.maps", "label": "خرائط جوجل"}},
        ]
        return await _execute_routine_steps(user_id, "وضع الخروج", steps)

    if norm in ("اوضاعي", "الاوضاع الذكيه", "وريني الاوضاع"):
        await record_local_brain_hit(today_str)
        custom = await get_user_routines_list(user_id)
        lines = [
            "⚡ الأوضاع الذكية الجاهزة (قولي اسم الوضع في الشات وهنفذه فوراً):",
            "• «وضع النوم»: صامت + إطفاء الكشاف + ضبط منبه صحيانك الصبح",
            "• «وضع المذاكرة» / «وضع الشغل»: هزاز + مؤقت تركيز 45 دقيقة",
            "• «وضع الخروج»: تعلية الصوت لأقصى درجة + فتح خرائط جوجل",
        ]
        if custom:
            lines.append("\n🧠 أوضاعك الخاصة اللي علمتهاني:")
            for r in custom:
                cnt = len(json.loads(r["steps_json"]))
                lines.append(f"• «{r['trigger_phrase']}» ({cnt} أوامر)")
        lines.append("\n💡 لتعليمي وضع جديد قولي مثلاً:\n«لما أقولك وضع الجيم: علي الصوت، وافتح سبوتيفاي، وشغل مؤقت 60 دقيقة»")
        return "\n".join(lines)

    return None
