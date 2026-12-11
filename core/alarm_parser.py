import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

_WEEKDAYS_AR = {
    "الاثنين": 0, "الاتنين": 0,
    "الثلاثاء": 1, "التلات": 1,
    "الاربعاء": 2, "الاربع": 2,
    "الخميس": 3,
    "الجمعه": 4,
    "السبت": 5,
    "الاحد": 6, "الحد": 6,
}

_PERIOD_AR = r"(?:الصبح|صباحا|الضهر|الظهر|العصر|المغرب|بليل|بالليل|مساء|مساءا)"


def _apply_ampm(hour: int, period: str, default_evening_if_ambiguous: bool = False) -> int:
    if period in ("العصر", "المغرب", "بليل", "بالليل", "مساء", "مساءا") and hour < 12:
        return hour + 12
    if period in ("الضهر", "الظهر") and 1 <= hour <= 11:
        return hour + 12 if hour < 11 else hour
    if period in ("الصبح", "صباحا", "الفجر") and hour == 12:
        return 0
    if not period and default_evening_if_ambiguous and 1 <= hour <= 6:
        # People saying "الساعة 5" without AM/PM usually mean 5 PM
        return hour + 12
    return hour


def format_remaining_duration_ar(delta_seconds: float) -> str:
    """Format positive delta seconds into natural Egyptian Arabic remaining duration."""
    total_mins = max(1, int(round(delta_seconds / 60.0)))
    days, rem_m = divmod(total_mins, 1440)
    hours, mins = divmod(rem_m, 60)
    parts: list[str] = []
    if days == 1:
        parts.append("يوم")
    elif days == 2:
        parts.append("يومين")
    elif days > 2:
        parts.append(f"{days} أيام")
    if hours == 1:
        parts.append("ساعة")
    elif hours == 2:
        parts.append("ساعتين")
    elif hours > 2:
        parts.append(f"{hours} ساعات")
    if mins == 1:
        parts.append("دقيقة")
    elif mins == 2:
        parts.append("دقيقتين")
    elif 3 <= mins <= 10:
        parts.append(f"{mins} دقايق")
    elif mins > 10:
        parts.append(f"{mins} دقيقة")
    return " و".join(parts) if parts else "أقل من دقيقة"


def _resolve_upcoming_clock_datetime(
    hour: int, minute: int, period: str, day_kw: str, now: datetime
) -> datetime | None:
    """Resolve Arabic clock hour/minute/period/day into the intended future local datetime."""
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None

    target_date = now.date()
    if day_kw in ("بكره", "غدا"):
        resolved_hour = _apply_ampm(hour, period, default_evening_if_ambiguous=True)
        target_date = now.date() + timedelta(days=1)
        return datetime(target_date.year, target_date.month, target_date.day, resolved_hour, minute, tzinfo=now.tzinfo)

    if day_kw in _WEEKDAYS_AR:
        resolved_hour = _apply_ampm(hour, period, default_evening_if_ambiguous=True)
        target_wd = _WEEKDAYS_AR[day_kw]
        days_ahead = (target_wd - now.weekday()) % 7
        if days_ahead == 0:
            candidate = datetime(target_date.year, target_date.month, target_date.day, resolved_hour, minute, tzinfo=now.tzinfo)
            if candidate <= now:
                days_ahead = 7
        target_date = now.date() + timedelta(days=days_ahead)
        return datetime(target_date.year, target_date.month, target_date.day, resolved_hour, minute, tzinfo=now.tzinfo)

    if not period and not day_kw and 1 <= hour <= 11:
        # When no AM/PM is given for today (e.g. at 5:50 PM user says "ميتنج الساعة 7"), pick earliest upcoming valid time
        am_dt = datetime(target_date.year, target_date.month, target_date.day, hour, minute, tzinfo=now.tzinfo)
        pm_dt = datetime(target_date.year, target_date.month, target_date.day, hour + 12, minute, tzinfo=now.tzinfo)
        today_future = [dt for dt in (am_dt, pm_dt) if dt > now]
        if len(today_future) == 2:
            # Both AM and PM are ahead today (e.g. 9:00 AM user says "الساعة 5" -> usually 5 PM; "الساعة 10" -> 10 AM)
            return pm_dt if 1 <= hour <= 6 else am_dt
        if len(today_future) == 1:
            return today_future[0]
        # Both passed today -> tomorrow morning AM
        next_day = target_date + timedelta(days=1)
        return datetime(next_day.year, next_day.month, next_day.day, hour, minute, tzinfo=now.tzinfo)

    resolved_hour = _apply_ampm(hour, period, default_evening_if_ambiguous=True)
    run_at = datetime(target_date.year, target_date.month, target_date.day, resolved_hour, minute, tzinfo=now.tzinfo)
    if not day_kw and run_at <= now:
        run_at += timedelta(days=1)
    return run_at


_REL_UNIT_SPECIALS: tuple[tuple[str, int], ...] = (
    (r"^دقيقه(?:\s+واحده)?(?:\s+(.+))?$", 1),
    (r"^دقيقتين(?:\s+(.+))?$", 2),
    (r"^ربع ساعه(?:\s+(.+))?$", 15),
    (r"^(?:تلت|ثلث) ساعه(?:\s+(.+))?$", 20),
    (r"^(?:نص|نصف) ساعه(?:\s+(.+))?$", 30),
    (r"^ساعه الا ربع(?:\s+(.+))?$", 45),
    (r"^ساعه(?:\s+واحده)?(?:\s+(.+))?$", 60),
    (r"^ساعتين(?:\s+(.+))?$", 120),
    (r"^ساعه ونص(?:\s+(.+))?$", 90),
    (r"^ساعتين ونص(?:\s+(.+))?$", 150),
)


def _extract_relative_mins_and_label(rest: str, default_lbl: str = "تذكير ⏰") -> tuple[int, str] | None:
    clean = re.sub(r"\s+بالظبط$", "", (rest or "").strip()).strip()
    if not clean:
        return None

    m_hm = re.match(
        r"^(\d+)\s*(?:ساعه|ساعات|س)\s+و\s*(\d+)\s*(?:دقيقه|دقايق|دقائق|د)(?:\s+(.+))?$",
        clean,
    )
    if m_hm:
        mins = int(m_hm.group(1)) * 60 + int(m_hm.group(2))
        raw_lbl = (m_hm.group(3) or "").strip()
        lbl = re.sub(r"^(?:ب|علي|عشان|علشان|ان|اني)\s*", "", raw_lbl).strip() or default_lbl
        return mins, lbl

    for pat, mins in _REL_UNIT_SPECIALS:
        m_sp = re.match(pat, clean)
        if m_sp:
            raw_lbl = (m_sp.group(1) or "").strip()
            lbl = re.sub(r"^(?:ب|علي|عشان|علشان|ان|اني)\s*", "", raw_lbl).strip() or default_lbl
            return mins, lbl

    m_num = re.match(r"^(\d+)\s*(دقيقه|دقايق|دقائق|د|ساعه|ساعات|س)(?:\s+(.+))?$", clean)
    if m_num:
        val = int(m_num.group(1))
        mins = val * 60 if m_num.group(2).startswith("س") else val
        raw_lbl = (m_num.group(3) or "").strip()
        lbl = re.sub(r"^(?:ب|علي|عشان|علشان|ان|اني)\s*", "", raw_lbl).strip() or default_lbl
        return mins, lbl
    return None


_ALARM_CANCEL_OR_CORRECTION_RE = re.compile(
    r"(?:^|\s)و?(?:"
    r"امسح(?:ه|ها|هم)?|احذف(?:ه|ها|هم)?|الغي(?:ه|ها|هم)?|الغاء|"
    r"شيل(?:ه|ها|هم)?|اقفل(?:ه|ها|هم)?|وقف(?:ه|ها|هم)?|اطفي(?:ه|ها|هم)?|طفي(?:ه|ها|هم)?|"
    r"بلاش|استني|خلي(?:ه|ها|هم)|غير(?:ه|ها)|عدل(?:ه|ها)|بدل(?:ه|ها)?|"
    r"cancel|delete|remove|dismiss|turn\s+off|disable|stop|never\s*mind|instead|wait"
    r")(?:\s|$|[،,.;؛?!])",
    re.IGNORECASE,
)


def parse_relative_minutes(norm: str) -> tuple[int, str] | None:
    """Parse Arabic/English relative reminders & alarms into (minutes, label)."""
    if _ALARM_CANCEL_OR_CORRECTION_RE.search(norm or ""):
        return None
    m_en = re.match(
        r"^(?:remind me|set (?:an )?alarm) in (\d+)\s*(minute|minutes|min|mins|hour|hours|hr|hrs)\s*(?:to\s+|for\s+)?(.*)$",
        norm,
    )
    if m_en:
        val = int(m_en.group(1))
        mins = val * 60 if m_en.group(2).startswith(("hour", "hr")) else val
        label = m_en.group(3).strip() or "منبه ⏰"
        return mins, label

    # Supports: فكرني / ذكرني / نبهني / عايزك تفكرني / ظبطلي منبه ... (بعد|كمان) ...
    m_ar = re.match(
        r"^(?:(?:يا اعملي|ممكن|لو سمحت)\s+)?(?:(?:عايزك|عاوزك|محتاجك|ياريت)\s+)?(?:(?:تفكرني|فكرني|تذكرني|ذكرني|تنبهني|نبهني)|(?:(?:ظبطلي|اضبطلي|اضبط|ظبط|اعمل|اعملي|حط|حطلي|عايز|عاوز)\s+)?منبه)\s+(?:بعد|كمان)\s+(.+)$",
        norm,
    )
    if not m_ar:
        return None
    is_alarm_word = "منبه" in norm.split("بعد")[0].split("كمان")[0]
    default_lbl = "منبه ⏰" if is_alarm_word else "تذكير"
    return _extract_relative_mins_and_label(m_ar.group(1), default_lbl=default_lbl)


def parse_daily_reminder(norm: str) -> tuple[int, int, str] | None:
    """Parse 'فكرني كل يوم الساعة 9 ...' or 'منبه كل يوم الساعة 7 الصبح'."""
    if _ALARM_CANCEL_OR_CORRECTION_RE.search(norm or ""):
        return None
    m = re.match(
        rf"^(?:(?:عايزك|عاوزك|ممكن)\s+)?(?:(?:تفكرني|فكرني|تذكرني|ذكرني)|(?:(?:ظبطلي|اضبط|ظبط|اعمل|حط)?\s*منبه))\s+كل يوم\s+(?:الساعه\s+)?(\d{{1,2}})(?::(\d{{1,2}})|\s+ونص)?(?:\s+({_PERIOD_AR}))?(?:\s+(.+))?$",
        norm,
    )
    if not m:
        return None
    hour = int(m.group(1))
    minute = int(m.group(2)) if m.group(2) else (30 if "ونص" in norm else 0)
    period = m.group(3) or ""
    hour = _apply_ampm(hour, period, default_evening_if_ambiguous=False)
    txt = (m.group(4) or "").strip() or "منبه يومي 🔁"
    if 0 <= hour <= 23 and 0 <= minute <= 59:
        return hour, minute, txt
    return None


def parse_scheduled_alarm(norm: str, now: datetime) -> tuple[datetime, str] | None:
    """Parse weekday/today/tomorrow/exact-time alarms/reminders like:
    'ظبطلي منبه يوم الخميس الساعه 5' or 'منبه بكره الساعه 8 الصبح' or 'فكرني الساعه 6ونص'."""
    if _ALARM_CANCEL_OR_CORRECTION_RE.search(norm or ""):
        return None
    m = re.match(
        rf"^(?:(?:عايزك|عاوزك|ممكن)\s+)?(?:(?:(?:ظبطلي|اضبطلي|اضبط|ظبط|اعمل|اعملي|حط|حطلي|عايز|عاوز)\s+)?منبه|تفكرني|فكرني|تذكرني|ذكرني|صحيني)(?:\s+(?:يوم\s+)?({'|'.join(_WEEKDAYS_AR)}|النهارده|اليوم|بكره|غدا))?\s+(?:علي\s+)?(?:الساعه\s+)?(\d{{1,2}})(?::(\d{{1,2}})|\s*ونص)?(?:\s+({_PERIOD_AR}))?(?:\s+(.+))?$",
        norm,
    )
    if not m:
        return None

    day_kw = m.group(1) or ""
    hour = int(m.group(2))
    minute = int(m.group(3)) if m.group(3) else (30 if "ونص" in norm else 0)
    period = m.group(4) or ""
    label = (m.group(5) or "").strip()
    label = re.sub(r"^(?:ب|علي|عشان|علشان)\s*", "", label).strip() or "منبه ⏰"

    run_at = _resolve_upcoming_clock_datetime(hour, minute, period, day_kw, now)
    if run_at is None:
        return None
    return run_at, label


_DISQUALIFY_COMPOUND_RE = re.compile(
    r"(?:"
    r"(?:^|\s)(?:قبل|بعد)\s+(?:كل|ال|ميعاد|معاد|موعد|كويز|امتحان|صلاه|جرع|فاتور)"
    r"|(?:^|\s)كل\s+(?:ما|كويز|امتحان|محاضر|فاتور|صلاه|جرع)"
    r"|(?:^|\s)و?(?:لما|لو|اول ما|ساعه ما|بشرط|حدث|تحديث|عدل|تعديل|اجل|اتاجل|تاجيل|كويز|امتحان|ميدترم|فاينل|دواء|روشت|جرع)(?:\s|$)"
    r"|(?:^|\s)و?(?:صرفت|دفعت|اشتريت|ضيف مهمه|اضف مهمه|سجل مهمه|افتح|شغل|ابعت ايميل|واتساب|جوجل ميت)(?:\s|$)"
    r")",
    re.IGNORECASE,
)

_REMINDER_CUE_RE = re.compile(
    r"(?:فكرني|تفكرني|ذكرني|تذكرني|نبهني|تنبهني|منبه|صحيني|ابعتلي\s+(?:في|ف)\s+الشات|remind me|set (?:an )?alarm)",
    re.IGNORECASE,
)

_LEAD_IN_REM_RE = re.compile(
    r"^(?:(?:يا اعملي|ممكن|لو سمحت|طيب|طب)\s+)*"
    r"(?:(?:عايزك|عاوزك|محتاجك|ياريت)\s+)?"
    r"(?:(?:تفكرني|فكرني|تذكرني|ذكرني|تنبهني|نبهني|صحيني)"
    r"|(?:(?:ظبطلي|اضبطلي|اضبط|ظبط|اعمل|اعملي|حط|حطلي|عايز|عاوز)\s+)?منبه"
    r"|ابعتلي\s+(?:رساله\s+)?(?:في|ف)\s+الشات)\s*",
    re.IGNORECASE,
)

_ROUGH_EST_AFTER_CLOCK_RE = re.compile(
    r"\s*(?:\(\s*)?يعني\s+(?:بعد|كمان|حوالي)\s+(?:\d+\s*(?:دقيقه|دقايق|دقائق|د|ساعه|ساعات|س)(?:\s+و\s*\d+\s*\w+)?|ساعتين|ساعه(?:\s+ونص|\s+الا\s+ربع)?|نص\s+ساعه|ربع\s+ساعه|تلت\s+ساعه)(?:\s*\))?",
    re.IGNORECASE,
)

_CLOCK_INLINE_RE = re.compile(
    rf"(?:(?:يوم\s+)?({'|'.join(_WEEKDAYS_AR)}|النهارده|اليوم|بكره|غدا)\s+)?"
    rf"(?:علي\s+)?الساعه\s+(\d{{1,2}})(?::(\d{{1,2}})|(\s*ونص|\s*وربع|\s*الا\s*ربع))?"
    rf"(?:\s+({_PERIOD_AR}))?",
    re.IGNORECASE,
)

_REL_AT_START_RE = re.compile(r"^(?:بعد|كمان)\s+(.+)$")


def _clean_clause_label(raw_lbl: str, fallback: str = "تذكير ⏰") -> str:
    lbl = re.sub(r"\s+", " ", (raw_lbl or "")).strip(" ،,;؛.")
    lbl = re.sub(r"^(?:في|ف|عند|عندي|ان|اني|ب|علي|عشان|علشان)\s+", "", lbl).strip()
    lbl = re.sub(r"^(?:في|ف|عند|عندي)\s+", "", lbl).strip()
    return lbl or fallback


def _parse_single_clause(clause: str, now: datetime, base_wants_alarm: bool) -> dict | None:
    seg = _LEAD_IN_REM_RE.sub("", clause.strip()).strip()
    if not seg:
        return None
    clause_alarm = base_wants_alarm or any(w in clause for w in ("منبه", "صحيني", "اصحي", "alarm"))

    # Strip attached rough estimate ("الساعه 7 يعني بعد ساعتين" -> "الساعه 7")
    if "الساعه" in seg:
        seg = _ROUGH_EST_AFTER_CLOCK_RE.sub("", seg).strip()
        # Also catch trailing bare "(بعد ساعتين)" / "بعد ساعتين" immediately after a clock expression with no separate activity
        seg = re.sub(
            r"(الساعه\s+\d+(?::\d+|\s*ونص|\s*وربع)?(?:\s+" + _PERIOD_AR + r")?)\s*\(?\s*(?:بعد|كمان)\s+(?:ساعتين|ساعه(?:\s+ونص)?|نص\s+ساعه|ربع\s+ساعه|\d+\s*(?:دقيقه|دقايق|ساعه|ساعات))\s*\)?$",
            r"\1",
            seg,
        ).strip()

    # 1. Daily recurring inside clause ("كل يوم الساعة 9 ...")
    if seg.startswith("كل يوم "):
        rest_d = seg[len("كل يوم "):].strip()
        m_ck = _CLOCK_INLINE_RE.match(rest_d)
        if m_ck:
            h = int(m_ck.group(2))
            mod = (m_ck.group(4) or "").strip()
            m_val = int(m_ck.group(3)) if m_ck.group(3) else (30 if "ونص" in mod else (15 if "وربع" in mod else (45 if "الا ربع" in mod else 0)))
            if "الا ربع" in mod and h > 0:
                h = (h - 1) if h > 1 else 12
            period = m_ck.group(5) or ""
            h24 = _apply_ampm(h, period, default_evening_if_ambiguous=False)
            if 0 <= h24 <= 23 and 0 <= m_val <= 59:
                lbl = _clean_clause_label(rest_d[m_ck.end():], fallback="تذكير يومي 🔁")
                next_run = now.replace(hour=h24, minute=m_val, second=0, microsecond=0)
                if next_run <= now:
                    next_run += timedelta(days=1)
                return {
                    "kind": "daily",
                    "run_at": next_run,
                    "hour": h24,
                    "minute": m_val,
                    "label": lbl,
                    "wants_alarm": clause_alarm,
                }

    # 2. Clock time anywhere in clause ("في ميتنج الساعه 7", "الساعه 9 الصبح المحاضره", "بكره الساعه 8 اخلص الشيت")
    m_clock = _CLOCK_INLINE_RE.search(seg)
    if m_clock and not _REL_AT_START_RE.match(seg):
        day_kw = (m_clock.group(1) or "").strip()
        h = int(m_clock.group(2))
        mod = (m_clock.group(4) or "").strip()
        if m_clock.group(3):
            m_val = int(m_clock.group(3))
        elif "ونص" in mod:
            m_val = 30
        elif "وربع" in mod:
            m_val = 15
        elif "الا ربع" in mod:
            m_val = 45
            h = (h - 1) if h > 1 else 12
        else:
            m_val = 0
        period = (m_clock.group(5) or "").strip()
        run_at = _resolve_upcoming_clock_datetime(h, m_val, period, day_kw, now)
        if run_at is None or run_at <= now:
            return None
        before_lbl = seg[:m_clock.start()].strip()
        after_lbl = seg[m_clock.end():].strip()
        combined = f"{before_lbl} {after_lbl}".strip()
        lbl = _clean_clause_label(combined, fallback="تذكير ⏰")
        return {
            "kind": "scheduled",
            "run_at": run_at,
            "hour": run_at.hour,
            "minute": run_at.minute,
            "label": lbl,
            "wants_alarm": clause_alarm,
        }

    # 3. Relative duration at start ("بعد 5 دقايق اذاكر السوفت وير علشان البروجيكت")
    m_rel = _REL_AT_START_RE.match(seg)
    if m_rel:
        parsed_rel = _extract_relative_mins_and_label(m_rel.group(1), default_lbl="")
        if parsed_rel and 1 <= parsed_rel[0] <= 525_600:
            mins, lbl = parsed_rel
            lbl_clean = _clean_clause_label(lbl, fallback=f"تذكير بعد {format_remaining_duration_ar(mins * 60)}")
            run_at = now + timedelta(minutes=mins)
            return {
                "kind": "relative",
                "minutes": mins,
                "run_at": run_at,
                "hour": run_at.hour,
                "minute": run_at.minute,
                "label": lbl_clean,
                "wants_alarm": clause_alarm,
            }

    # 4. Label BEFORE relative duration ("اذاكر السوفت وير بعد 5 دقايق")
    m_rel_tail = re.search(
        r"\s+(?:بعد|كمان)\s+(\d+\s*(?:دقيقه|دقايق|دقائق|د|ساعه|ساعات|س)|دقيقه|دقيقتين|ربع ساعه|(?:تلت|ثلث) ساعه|(?:نص|نصف) ساعه|ساعه(?:\s+ونص|\s+الا\s+ربع)?|ساعتين(?:\s+ونص)?)\s*$",
        seg,
    )
    if m_rel_tail:
        parsed_tail = _extract_relative_mins_and_label(m_rel_tail.group(1), default_lbl="")
        if parsed_tail and 1 <= parsed_tail[0] <= 525_600:
            mins = parsed_tail[0]
            lbl_clean = _clean_clause_label(seg[:m_rel_tail.start()], fallback="تذكير ⏰")
            run_at = now + timedelta(minutes=mins)
            return {
                "kind": "relative",
                "minutes": mins,
                "run_at": run_at,
                "hour": run_at.hour,
                "minute": run_at.minute,
                "label": lbl_clean,
                "wants_alarm": clause_alarm,
            }

    return None


def parse_compound_reminders(norm: str, now: datetime) -> list[dict]:
    """Zero-API lossless parser for natural & compound multi-reminder Arabic sentences.
    Returns list of scheduled items ONLY when EVERY clause parses cleanly into a valid reminder;
    otherwise returns [] so complex/conditional/mixed intents fall through to the full AI agent."""
    clean_norm = re.sub(r"\s+", " ", (norm or "").strip())
    if not clean_norm or "?" in clean_norm or "؟" in clean_norm:
        return []
    if not _REMINDER_CUE_RE.search(clean_norm):
        return []
    if _DISQUALIFY_COMPOUND_RE.search(clean_norm) or _ALARM_CANCEL_OR_CORRECTION_RE.search(clean_norm):
        return []

    base_wants_alarm = any(w in clean_norm for w in ("منبه", "المنبه", "صحيني", "اصحي", "alarm", "wake"))

    # Split ONLY at boundaries that clearly start a new timed clause/reminder (preserves "السوفت وير والداتابيز" inside 1 clause)
    raw_clauses = re.split(
        r"(?:\n+|؛|;|،|,|\s+و(?=(?:كمان|بعدين|بعدها|فكرني|تفكرني|ذكرني|تذكرني|نبهني|ظبط|اضبط|منبه|صحيني|في|ف|عند|عندي|بعد|بكره|غدا|النهارده|الساعه)\b)|(?<=\S)\s+(?=وكمان\s|وبعدين\s|وبعدها\s))",
        clean_norm,
    )
    clauses = [c.strip() for c in raw_clauses if c and c.strip()]
    # Remove leading standalone connector remnants ("وكمان", "وبعدين")
    normalized_clauses: list[str] = []
    for c in clauses:
        c2 = re.sub(r"^(?:و|كمان|وكمان|وبعدين|وبعدها)\s+", "", c).strip()
        if c2:
            normalized_clauses.append(c2)

    if not normalized_clauses or len(normalized_clauses) > 6:
        return []

    # Merge any trailing "يعني بعد X" segment if split accidentally back onto its preceding clock clause
    merged_clauses: list[str] = []
    for c in normalized_clauses:
        if merged_clauses and re.match(r"^(?:\(\s*)?يعني\s+(?:بعد|كمان|حوالي)\b", c) and "الساعه" in merged_clauses[-1]:
            merged_clauses[-1] = f"{merged_clauses[-1]} {c}"
        else:
            merged_clauses.append(c)

    results: list[dict] = []
    for cl in merged_clauses:
        item = _parse_single_clause(cl, now, base_wants_alarm)
        if item is None:
            # All-or-nothing strict guarantee: never drop a partial unrecognized clause
            return []
        results.append(item)

    return results

