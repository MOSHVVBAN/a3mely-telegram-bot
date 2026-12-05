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
    if period in ("الصبح", "صباحا") and hour == 12:
        return 0
    if not period and default_evening_if_ambiguous and 1 <= hour <= 6:
        # People saying "الساعة 5" without AM/PM usually mean 5 PM
        return hour + 12
    return hour


def parse_relative_minutes(norm: str) -> tuple[int, str] | None:
    """Parse Arabic/English relative reminders & alarms into (minutes, label)."""
    m_en = re.match(
        r"^(?:remind me|set (?:an )?alarm) in (\d+)\s*(minute|minutes|min|mins|hour|hours|hr|hrs)\s*(?:to\s+|for\s+)?(.*)$",
        norm,
    )
    if m_en:
        val = int(m_en.group(1))
        mins = val * 60 if m_en.group(2).startswith(("hour", "hr")) else val
        label = m_en.group(3).strip() or "منبه ⏰"
        return mins, label

    # Supports: فكرني / ذكرني / ظبطلي منبه / اضبط منبه / حط منبه / عايز منبه ... (بعد|كمان) ...
    m_ar = re.match(
        r"^(?:يا اعملي\s+)?(?:(?:فكرني|ذكرني)|(?:(?:ظبطلي|اضبطلي|اضبط|ظبط|اعمل|اعملي|حط|حطلي|عايز|عاوز)\s+)?منبه)\s+(?:بعد|كمان)\s+(.+)$",
        norm,
    )
    if not m_ar:
        return None
    rest = re.sub(r"\s+بالظبط$", "", m_ar.group(1).strip()).strip()

    special_patterns = [
        (r"^دقيقه(?:\s+واحده)?(?:\s+(.+))?$", 1),
        (r"^دقيقتين(?:\s+(.+))?$", 2),
        (r"^ربع ساعه(?:\s+(.+))?$", 15),
        (r"^(?:تلت|ثلث) ساعه(?:\s+(.+))?$", 20),
        (r"^(?:نص|نصف) ساعه(?:\s+(.+))?$", 30),
        (r"^ساعه الا ربع(?:\s+(.+))?$", 45),
        (r"^ساعه(?:\s+واحده)?(?:\s+(.+))?$", 60),
        (r"^ساعتين(?:\s+(.+))?$", 120),
        (r"^ساعه ونص(?:\s+(.+))?$", 90),
    ]
    for pat, mins in special_patterns:
        m_sp = re.match(pat, rest)
        if m_sp:
            raw_lbl = (m_sp.group(1) or "").strip()
            lbl = re.sub(r"^(?:ب|علي|عشان)\s*", "", raw_lbl).strip() or f"منبه بعد {mins} دقيقة"
            return mins, lbl

    m_num = re.match(r"^(\d+)\s*(دقيقه|دقايق|دقائق|د|ساعه|ساعات|س)(?:\s+(.+))?$", rest)
    if m_num:
        val = int(m_num.group(1))
        mins = val * 60 if m_num.group(2).startswith("س") else val
        raw_lbl = (m_num.group(3) or "").strip()
        lbl = re.sub(r"^(?:ب|علي|عشان)\s*", "", raw_lbl).strip() or "منبه ⏰"
        return mins, lbl

    return None


def parse_daily_reminder(norm: str) -> tuple[int, int, str] | None:
    """Parse 'فكرني كل يوم الساعة 9 ...' or 'منبه كل يوم الساعة 7 الصبح'."""
    m = re.match(
        rf"^(?:(?:فكرني|ذكرني)|(?:(?:ظبطلي|اضبط|ظبط|اعمل|حط)?\s*منبه))\s+كل يوم\s+(?:الساعه\s+)?(\d{{1,2}})(?::(\d{{1,2}})|\s+ونص)?(?:\s+({_PERIOD_AR}))?(?:\s+(.+))?$",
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
    """Parse weekday/today/tomorrow/exact-time alarms like:
    'ظبطلي منبه يوم الخميس الساعه 5' or 'منبه بكره الساعه 8 الصبح' or 'منبه الساعه 6ونص'."""
    m = re.match(
        rf"^(?:(?:ظبطلي|اضبطلي|اضبط|ظبط|اعمل|اعملي|حط|حطلي|عايز|عاوز)\s+)?منبه(?:\s+(?:يوم\s+)?({'|'.join(_WEEKDAYS_AR)}|النهارده|اليوم|بكره|غدا))?\s+(?:علي\s+)?(?:الساعه\s+)?(\d{{1,2}})(?::(\d{{1,2}})|\s*ونص)?(?:\s+({_PERIOD_AR}))?(?:\s+(.+))?$",
        norm,
    )
    if not m:
        return None

    day_kw = m.group(1) or ""
    hour = int(m.group(2))
    minute = int(m.group(3)) if m.group(3) else (30 if "ونص" in norm else 0)
    period = m.group(4) or ""
    label = (m.group(5) or "").strip()
    label = re.sub(r"^(?:ب|علي|عشان)\s*", "", label).strip() or "منبه ⏰"

    hour = _apply_ampm(hour, period, default_evening_if_ambiguous=True)
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return None

    target_date = now.date()
    if day_kw in ("بكره", "غدا"):
        target_date = now.date() + timedelta(days=1)
    elif day_kw in _WEEKDAYS_AR:
        target_wd = _WEEKDAYS_AR[day_kw]
        days_ahead = (target_wd - now.weekday()) % 7
        if days_ahead == 0:
            candidate = datetime(target_date.year, target_date.month, target_date.day, hour, minute, tzinfo=now.tzinfo)
            if candidate <= now:
                days_ahead = 7
        target_date = now.date() + timedelta(days=days_ahead)

    run_at = datetime(target_date.year, target_date.month, target_date.day, hour, minute, tzinfo=now.tzinfo)
    if not day_kw and run_at <= now:
        run_at += timedelta(days=1)

    return run_at, label
