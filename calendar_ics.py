from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup


def _escape_ics(val: str) -> str:
    return (
        val.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
    )


def build_ics_file(
    reminder_id: int,
    title: str,
    start_dt: datetime,
    duration_minutes: int = 30,
    description: str = "تم ضبط هذا الموعد عبر مساعدك الذكي A3MELY | اعملي",
    location: str = "",
) -> BufferedInputFile:
    """Create an official RFC-5545 .ics calendar file with native device audio/display alarms."""
    start_utc = start_dt.astimezone(timezone.utc)
    end_utc = (start_dt + timedelta(minutes=max(5, duration_minutes))).astimezone(timezone.utc)
    now_utc = datetime.now(timezone.utc)

    fmt = "%Y%m%dT%H%M%SZ"
    clean_title = _escape_ics(title.strip() or "موعد مهم")
    clean_desc = _escape_ics(description)
    clean_loc = _escape_ics(location)

    ics_lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//VORA//A3MELY Smart Assistant//AR",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "BEGIN:VEVENT",
        f"UID:a3mely-rem-{reminder_id}-{int(start_utc.timestamp())}@vora.ai",
        f"DTSTAMP:{now_utc.strftime(fmt)}",
        f"DTSTART:{start_utc.strftime(fmt)}",
        f"DTEND:{end_utc.strftime(fmt)}",
        f"SUMMARY:⏰ {clean_title}",
        f"DESCRIPTION:{clean_desc}",
    ]
    if clean_loc:
        ics_lines.append(f"LOCATION:{clean_loc}")

    # Alarm 1: Exact time native alert + audio chime
    ics_lines.extend(
        [
            "BEGIN:VALARM",
            "TRIGGER:PT0S",
            "ACTION:DISPLAY",
            f"DESCRIPTION:⏰ حان موعد: {clean_title}",
            "END:VALARM",
            "BEGIN:VALARM",
            "TRIGGER:-PT5M",
            "ACTION:DISPLAY",
            f"DESCRIPTION:⏳ باقي 5 دقائق على: {clean_title}",
            "END:VALARM",
            "END:VEVENT",
            "END:VCALENDAR",
        ]
    )

    payload = ("\r\n".join(ics_lines) + "\r\n").encode("utf-8")
    return BufferedInputFile(payload, filename=f"a3mely_alarm_{reminder_id}.ics")


def build_google_calendar_url(
    title: str,
    start_dt: datetime,
    duration_minutes: int = 30,
    details: str = "تم الضبط بواسطة A3MELY | اعملي",
    add_meet_hint: bool = False,
) -> str:
    """Build a 1-tap Google Calendar event creation URL."""
    start_utc = start_dt.astimezone(timezone.utc)
    end_utc = (start_dt + timedelta(minutes=max(5, duration_minutes))).astimezone(timezone.utc)
    fmt = "%Y%m%dT%H%M%SZ"
    if add_meet_hint:
        details = f"{details}\n📹 اجتماع Google Meet: https://meet.google.com/new"
    params = {
        "action": "TEMPLATE",
        "text": title,
        "dates": f"{start_utc.strftime(fmt)}/{end_utc.strftime(fmt)}",
        "details": details,
    }
    return f"https://calendar.google.com/calendar/render?{urlencode(params)}"


def build_gmail_compose_url(to: str = "", subject: str = "", body: str = "") -> str:
    """Build a 1-tap pre-filled Gmail compose URL."""
    params = {"view": "cm", "fs": "1"}
    if to.strip():
        params["to"] = to.strip()
    if subject.strip():
        params["su"] = subject.strip()
    if body.strip():
        params["body"] = body.strip()
    return f"https://mail.google.com/mail/?{urlencode(params)}"


def build_alarm_created_keyboard(
    reminder_id: int, title: str, start_dt: datetime, include_ics_btn: bool = False
) -> InlineKeyboardMarkup:
    """Inline buttons attached when an alarm/appointment is created."""
    gcal_url = build_google_calendar_url(title, start_dt)
    rows = [[InlineKeyboardButton(text="📅 أضف لـ Google Calendar", url=gcal_url)]]
    if include_ics_btn:
        rows.append(
            [InlineKeyboardButton(text="📲 رنة تقويم الموبايل (.ics)", callback_data=f"ics_dl:{reminder_id}")]
        )
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_meet_keyboard(title: str = "اجتماع عمل", start_dt: datetime | None = None) -> InlineKeyboardMarkup:
    rows = [[InlineKeyboardButton(text="📹 فتح غرفة Google Meet فورية", url="https://meet.google.com/new")]]
    if start_dt:
        gcal_url = build_google_calendar_url(title, start_dt, duration_minutes=45, add_meet_hint=True)
        rows.append([InlineKeyboardButton(text="📅 جدولة الميتنج في تقويم جوجل", url=gcal_url)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def build_gmail_keyboard(to: str = "", subject: str = "", body: str = "") -> InlineKeyboardMarkup:
    url = build_gmail_compose_url(to=to, subject=subject, body=body)
    return InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="📧 فتح وإرسال عبر Gmail", url=url)]]
    )
