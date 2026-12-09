"""Core productivity agent tools: memories, shortcuts, tasks, expenses, reminders, and daily briefing."""
import json
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from aiogram import Bot

from core.db import (
    add_expense,
    add_memory,
    add_reminder,
    add_task,
    cancel_reminder,
    complete_task,
    delete_memory,
    delete_task,
    get_expenses_summary,
    get_tasks,
    get_user_active_reminders,
    save_user_shortcut,
    update_briefing_settings,
)
from core.scheduler import schedule_daily_reminder, schedule_reminder, unschedule_reminder
from knowledge.text_utils import normalize_text


def build_productivity_tools(bot: Bot, user_id: int, chat_id: int, tz: ZoneInfo, _mark) -> list:
    async def save_personal_memory(fact: str, category: str = "general") -> str:
        """Save an important permanent fact about the user (job, study, friends, habits, preferences, goals).
        Categories: 'personal', 'work', 'preference', 'contact', 'goal'."""
        _mark("save_personal_memory", fact=fact[:120], category=category)
        mem_id = await add_memory(user_id, fact, category)
        return f"Saved memory #{mem_id} [{category}]: {fact}"

    async def remove_personal_memory(memory_id: int) -> str:
        """Delete an outdated personal memory by ID."""
        _mark("remove_personal_memory", memory_id=memory_id)
        ok = await delete_memory(user_id, memory_id)
        return f"Memory #{memory_id} deleted." if ok else f"Memory #{memory_id} not found."

    async def learn_personal_shortcut(
        trigger_phrase: str,
        action_type: str,
        category_or_title: str,
        amount: float = 0.0,
        currency: str = "EGP",
    ) -> str:
        """Teach the bot a permanent instant shortcut for this user so future triggers run locally without AI.
        action_type: 'expense' (requires amount & category_or_title) or 'task' (requires category_or_title)."""
        _mark("learn_personal_shortcut", trigger_phrase=trigger_phrase, action_type=action_type)
        norm_trig = normalize_text(trigger_phrase)
        if action_type == "expense" and amount > 0:
            payload = json.dumps({"amount": amount, "currency": currency.upper(), "category": category_or_title})
        elif action_type == "task":
            payload = json.dumps({"title": category_or_title})
        else:
            return "Error: action_type must be 'expense' (with amount > 0) or 'task'."
        await save_user_shortcut(user_id, norm_trig, action_type, payload)
        return f"Shortcut '{norm_trig}' learned permanently!"

    async def add_user_task(title: str, due_date: str = "") -> str:
        """Add a task to the user's to-do list. Optional due_date (e.g. '2026-12-06')."""
        _mark("add_user_task", title=title, due_date=due_date)
        task_id = await add_task(user_id, title, due_date)
        return f"Task #{task_id} added: {title}" + (f" (due: {due_date})" if due_date else "")

    async def list_user_tasks(include_completed: bool = False) -> str:
        """List the user's open tasks (or all tasks if include_completed is True)."""
        _mark("list_user_tasks", include_completed=include_completed)
        tasks = await get_tasks(user_id, include_done=include_completed)
        if not tasks:
            return "No tasks found."
        return "\n".join(
            f"{'✅' if t['done'] else '⬜'} #{t['id']}: {t['title']}"
            + (f" (due: {t['due_date']})" if t["due_date"] else "")
            for t in tasks
        )

    async def complete_user_task(task_id: int) -> str:
        """Mark a task on the user's to-do list as completed."""
        _mark("complete_user_task", task_id=task_id)
        ok = await complete_task(user_id, task_id)
        return f"Task #{task_id} completed!" if ok else f"Task #{task_id} not found."

    async def delete_user_task(task_id: int) -> str:
        """Delete a task from the user's to-do list."""
        _mark("delete_user_task", task_id=task_id)
        ok = await delete_task(user_id, task_id)
        return f"Task #{task_id} deleted." if ok else f"Task #{task_id} not found."

    async def log_expense(
        amount: float, category: str, note: str = "", currency: str = "EGP"
    ) -> str:
        """Record an expense spent by the user (food, transport, coffee, bills, shopping)."""
        _mark("log_expense", amount=amount, category=category, note=note, currency=currency)
        today = datetime.now(tz).strftime("%Y-%m-%d")
        exp_id = await add_expense(user_id, amount, category, note, currency, today)
        return f"Logged expense #{exp_id}: {amount} {currency} in '{category}' ({note or today})"

    async def get_expense_report(days: int = 30) -> str:
        """Get a summary of the user's expenses over the past N days."""
        _mark("get_expense_report", days=days)
        days = max(1, min(days, 365))
        summary = await get_expenses_summary(user_id, days=days)
        if not summary["by_category"]:
            return f"No expenses recorded in the last {days} days."
        lines = [f"Expenses (last {days} days):"]
        for row in summary["by_category"]:
            lines.append(f"- {row['category']}: {row['total']:,.2f} {row['currency']} ({row['count']} items)")
        for item in summary["recent"][:6]:
            note_str = f" - {item['note']}" if item["note"] else ""
            lines.append(
                f"  #{item['id']} [{item['spent_at']}] {item['amount']:,.2f} {item['currency']} ({item['category']}){note_str}"
            )
        return "\n".join(lines)

    def _format_remaining_duration_ar(delta_seconds: float) -> str:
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

    async def create_reminder(
        text: str, minutes_from_now: int = 0, exact_datetime: str = ""
    ) -> str:
        """Schedule a Telegram CHAT reminder message sent to the user in chat at the specified time (does NOT set a phone Clock alarm!).
        ALWAYS use this tool when the user says 'فكرني...', 'ذكرني...', 'نبهني...', or 'remind me...' (e.g. 'فكرني بكرة أخلص اللي ورايا').
        ONLY use `set_phone_native_alarm` when the user explicitly asks for a phone alarm / wake-up ('منبه' / 'صحيني' / 'alarm').
        Write `text` as a clean, direct activity label (e.g. 'مذاكرة السوفت وير عشان البروجيكت', 'ميتنج الساعة 7') — do NOT prepend 'تذكير:' or wake-up words like 'قوم' unless the user actually asked to wake up from sleep.
        TIME ACCURACY: If the user states BOTH a specific clock time AND a rough relative estimate (e.g. 'الساعة 7 يعني بعد ساعتين' when Now is 5:50 PM), pass the EXACT clock time in `exact_datetime` ('YYYY-MM-DD HH:MM') and report the REAL remaining duration returned by this tool!
        Provide EITHER `minutes_from_now` (> 0) OR `exact_datetime` ('YYYY-MM-DD HH:MM' 24h local time)."""
        _mark("create_reminder", text=text[:100], minutes_from_now=minutes_from_now, exact_datetime=exact_datetime)
        now = datetime.now(tz)
        if exact_datetime.strip():
            try:
                parsed = datetime.strptime(exact_datetime.strip()[:16], "%Y-%m-%d %H:%M")
                run_at = parsed.replace(tzinfo=tz)
            except ValueError:
                return "Error: exact_datetime must be 'YYYY-MM-DD HH:MM'."
        elif minutes_from_now > 0:
            run_at = now + timedelta(minutes=min(minutes_from_now, 525_600))
        else:
            return "Error: Provide minutes_from_now > 0 or exact_datetime ('YYYY-MM-DD HH:MM')."

        if run_at <= now:
            return (
                f"Error: Requested reminder time ({run_at.strftime('%Y-%m-%d %H:%M')}) is in the past "
                f"(current local time is {now.strftime('%Y-%m-%d %H:%M')}). Pass a future exact_datetime."
            )

        rem_id = await add_reminder(user_id, chat_id, text.strip(), run_at.isoformat())
        if bot is not None:
            schedule_reminder(bot, rem_id, chat_id, text.strip(), run_at, user_id=user_id)
        when_str = run_at.strftime("%Y-%m-%d (%A) %I:%M %p")
        ref_now = now.replace(second=0, microsecond=0) if exact_datetime.strip() else now
        rem_ar = _format_remaining_duration_ar((run_at - ref_now).total_seconds())
        return (
            f"OK: Chat reminder #{rem_id} scheduled for {when_str} "
            f"(ACTUAL remaining time from Now {now.strftime('%I:%M %p')}: بعد {rem_ar}) — "
            f"I will message the user in Telegram chat: «{text.strip()}» (NO phone alarm set)."
        )

    async def create_daily_reminder(text: str, hour: int, minute: int = 0) -> str:
        """Schedule a recurring DAILY Telegram CHAT reminder message at `hour`:`minute` 24h (does NOT set a phone Clock alarm!).
        Use for 'فكرني كل يوم...' / 'remind me every day...'; ONLY use `set_phone_native_alarm(daily=True)` for explicit daily phone alarms ('منبه كل يوم' / 'صحيني كل يوم')."""
        _mark("create_daily_reminder", text=text[:100], hour=hour, minute=minute)
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            return "Error: hour must be 0-23 and minute 0-59."
        cron_expr = f"{hour:02d}:{minute:02d}"
        now = datetime.now(tz)
        next_run = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if next_run <= now:
            next_run += timedelta(days=1)
        rem_id = await add_reminder(user_id, chat_id, text.strip(), next_run.isoformat(), cron_expr=cron_expr)
        if bot is not None:
            schedule_daily_reminder(bot, rem_id, chat_id, text.strip(), hour, minute, user_id=user_id)
        return f"OK: Daily chat reminder #{rem_id} scheduled at {cron_expr} — I will message the user in Telegram chat daily: «{text.strip()}»."

    async def list_active_reminders() -> str:
        """List upcoming one-time and daily reminders for the user."""
        _mark("list_active_reminders")
        reminders = await get_user_active_reminders(user_id)
        if not reminders:
            return "No active reminders."
        return "\n".join(
            f"🔁 #{r['id']} [Daily {r['cron_expr']}]: {r['text']}"
            if r["cron_expr"]
            else f"⏰ #{r['id']} [{r['run_at'][:16].replace('T', ' ')}]: {r['text']}"
            for r in reminders
        )

    async def cancel_user_reminder(reminder_id: int) -> str:
        """Cancel an active reminder by reminder_id."""
        _mark("cancel_user_reminder", reminder_id=reminder_id)
        ok = await cancel_reminder(user_id, reminder_id)
        if ok:
            unschedule_reminder(reminder_id)
            return f"Reminder #{reminder_id} canceled."
        return f"Active reminder #{reminder_id} not found."

    async def configure_daily_briefing(enabled: bool, hour: int = 9) -> str:
        """Enable/disable or change the hour (0-23) of the daily morning briefing."""
        _mark("configure_daily_briefing", enabled=enabled, hour=hour)
        if not (0 <= hour <= 23):
            return "Error: hour must be 0-23."
        await update_briefing_settings(user_id, enabled=enabled, hour=hour, pinned=True)
        return f"Daily briefing {'enabled at ' + f'{hour:02d}:00' if enabled else 'disabled'}."

    return [
        save_personal_memory,
        remove_personal_memory,
        learn_personal_shortcut,
        add_user_task,
        list_user_tasks,
        complete_user_task,
        delete_user_task,
        log_expense,
        get_expense_report,
        create_reminder,
        create_daily_reminder,
        list_active_reminders,
        cancel_user_reminder,
        configure_daily_briefing,
    ]
