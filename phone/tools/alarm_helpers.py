"""Modular weekday & Android Calendar day helpers for native phone alarms."""
from __future__ import annotations

import re
from datetime import datetime, timedelta

# Android `java.util.Calendar` day constants:
# SUNDAY=1, MONDAY=2, TUESDAY=3, WEDNESDAY=4, THURSDAY=5, FRIDAY=6, SATURDAY=7
_DAY_TOKEN_TO_ANDROID: dict[str, int] = {
    # Sunday = 1
    "1": 1, "sun": 1, "sunday": 1,
    "الاحد": 1, "احد": 1, "الحد": 1, "حد": 1,
    # Monday = 2
    "2": 2, "mon": 2, "monday": 2,
    "الاثنين": 2, "اثنين": 2, "الاتنين": 2, "اتنين": 2,
    # Tuesday = 3
    "3": 3, "tue": 3, "tues": 3, "tuesday": 3,
    "الثلاثاء": 3, "ثلاثاء": 3, "التلات": 3, "تلات": 3, "الثلاث": 3,
    # Wednesday = 4
    "4": 4, "wed": 4, "wednesday": 4,
    "الاربعاء": 4, "اربعاء": 4, "الاربع": 4, "اربع": 4,
    # Thursday = 5
    "5": 5, "thu": 5, "thur": 5, "thurs": 5, "thursday": 5,
    "الخميس": 5, "خميس": 5,
    # Friday = 6
    "6": 6, "fri": 6, "friday": 6,
    "الجمعه": 6, "جمعه": 6,
    # Saturday = 7
    "7": 7, "sat": 7, "saturday": 7,
    "السبت": 7, "سبت": 7,
}

_ANDROID_DAY_TO_AR: dict[int, str] = {
    1: "الأحد",
    2: "الاثنين",
    3: "الثلاثاء",
    4: "الأربعاء",
    5: "الخميس",
    6: "الجمعة",
    7: "السبت",
}


def _norm_day_text(text: str) -> str:
    s = (text or "").lower().strip()
    s = (
        s.replace("أ", "ا")
        .replace("إ", "ا")
        .replace("آ", "ا")
        .replace("ة", "ه")
        .replace("ى", "ي")
    )
    return re.sub(r"[\u064b-\u065f\u0670]", "", s)


def python_weekday_to_android_day(py_weekday: int) -> int:
    """Convert Python `datetime.weekday()` (Mon=0..Sun=6) to Android `Calendar` day (Sun=1..Sat=7)."""
    return ((int(py_weekday) + 1) % 7) + 1


def parse_android_calendar_days(days_of_week: str | list[int] | None) -> list[int]:
    """Parse Arabic/English weekday names or numbers into unique sorted Android Calendar ints (1=Sun..7=Sat)."""
    if not days_of_week:
        return []
    if isinstance(days_of_week, (list, tuple, set)):
        out = sorted({int(d) for d in days_of_week if isinstance(d, int) and 1 <= d <= 7})
        return out

    norm = _norm_day_text(str(days_of_week))
    if not norm:
        return []
    if norm in ("daily", "everyday", "all", "كل يوم", "يوميا"):
        return [1, 2, 3, 4, 5, 6, 7]

    tokens = re.split(r"[\s,،;|/+\-]+", norm)
    found: set[int] = set()
    for tok in tokens:
        t = tok.strip()
        if not t or t in ("يوم", "و", "and"):
            continue
        if t.startswith("و") and t[1:] in _DAY_TOKEN_TO_ANDROID:
            found.add(_DAY_TOKEN_TO_ANDROID[t[1:]])
            continue
        if t in _DAY_TOKEN_TO_ANDROID:
            found.add(_DAY_TOKEN_TO_ANDROID[t])
    return sorted(found)


def format_android_days_ar(days: list[int]) -> str:
    """Format Android Calendar day list into natural Arabic."""
    valid = sorted({d for d in (days or []) if 1 <= d <= 7})
    if not valid:
        return ""
    if len(valid) == 7:
        return "يومياً"
    if len(valid) == 1:
        return f"يوم {_ANDROID_DAY_TO_AR[valid[0]]}"
    return "أيام " + " و".join(_ANDROID_DAY_TO_AR[d] for d in valid)


def next_datetime_for_android_days(
    now: datetime, hour: int, minute: int, days: list[int]
) -> datetime:
    """Compute the earliest future local datetime matching `hour:minute` on one of `days` (Android 1=Sun..7=Sat)."""
    valid = {d for d in (days or []) if 1 <= d <= 7}
    if not valid:
        cand = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        return cand if cand > now else cand + timedelta(days=1)

    for offset in range(0, 8):
        cand_date = now.date() + timedelta(days=offset)
        if python_weekday_to_android_day(cand_date.weekday()) not in valid:
            continue
        cand = datetime(cand_date.year, cand_date.month, cand_date.day, hour, minute, tzinfo=now.tzinfo)
        if cand > now:
            return cand
    cand = now.replace(hour=hour, minute=minute, second=0, microsecond=0) + timedelta(days=7)
    return cand


def target_days_differ_from_next_occurrence(
    now: datetime, hour: int, minute: int, days: list[int]
) -> bool:
    """Return True when the next plain Android alarm (without EXTRA_DAYS) would ring on the WRONG day!"""
    valid = {d for d in (days or []) if 1 <= d <= 7}
    if not valid or len(valid) == 7:
        return False
    plain_next = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if plain_next <= now:
        plain_next += timedelta(days=1)
    return python_weekday_to_android_day(plain_next.weekday()) not in valid


__all__ = [
    "format_android_days_ar",
    "next_datetime_for_android_days",
    "parse_android_calendar_days",
    "python_weekday_to_android_day",
    "target_days_differ_from_next_occurrence",
]
