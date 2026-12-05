from datetime import datetime, timedelta
from urllib.parse import urlparse
from zoneinfo import ZoneInfo
import requests
from aiogram import Bot
from bs4 import BeautifulSoup
from ddgs import DDGS

from db import (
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
    update_briefing_settings,
)
from scheduler import schedule_daily_reminder, schedule_reminder, unschedule_reminder


def web_search(query: str) -> str:
    """Search the live internet for news, prices, facts, or current events."""
    results = list(DDGS().text(query, max_results=5))
    if not results:
        return "No search results found."
    return "\n\n".join(
        f"- {r.get('title', '')}: {r.get('body', '')} ({r.get('href', '')})"
        for r in results
    )


def read_webpage(url: str) -> str:
    """Fetch and read the text content of any HTTP/HTTPS webpage or article URL."""
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        return "Error: Only http:// and https:// URLs are supported."
    try:
        resp = requests.get(
            url.strip(),
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                )
            },
            timeout=12,
        )
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        for tag in soup(["script", "style", "noscript", "svg", "footer", "nav"]):
            tag.decompose()
        title = soup.title.string.strip() if soup.title and soup.title.string else ""
        text = "\n".join(
            line.strip() for line in soup.get_text(separator="\n").splitlines() if line.strip()
        )
        content = f"Title: {title}\n\n{text}" if title else text
        return content[:8000] if content else "Page loaded, but no readable text was found."
    except Exception as e:
        return f"Failed to read webpage: {e}"


def build_user_tools(bot: Bot, user_id: int, chat_id: int, tz: ZoneInfo) -> list:
    """Create user-scoped async/sync tools for the Gemini agent."""

    # 1. Memory Tools
    async def save_personal_memory(fact: str, category: str = "general") -> str:
        """Save an important permanent fact about the user (e.g. job, university, friends, habits, preferences, goals).
        Categories: 'personal', 'work', 'preference', 'contact', 'goal'."""
        mem_id = await add_memory(user_id, fact, category)
        return f"Saved permanent memory #{mem_id} [{category}]: {fact}"

    async def remove_personal_memory(memory_id: int) -> str:
        """Delete an outdated or incorrect personal memory by its ID."""
        ok = await delete_memory(user_id, memory_id)
        return f"Memory #{memory_id} deleted." if ok else f"Memory #{memory_id} not found."

    # 2. Task / To-Do Tools
    async def add_user_task(title: str, due_date: str = "") -> str:
        """Add a task or action item to the user's to-do list. Optional due_date (e.g. '2026-12-06 18:00' or 'غداً')."""
        task_id = await add_task(user_id, title, due_date)
        return f"Task #{task_id} added: {title}" + (f" (due: {due_date})" if due_date else "")

    async def list_user_tasks(include_completed: bool = False) -> str:
        """List the user's open tasks (or all tasks if include_completed is True)."""
        tasks = await get_tasks(user_id, include_done=include_completed)
        if not tasks:
            return "No tasks found."
        lines = []
        for t in tasks:
            status = "✅" if t["done"] else "⬜"
            due = f" (due: {t['due_date']})" if t["due_date"] else ""
            lines.append(f"{status} #{t['id']}: {t['title']}{due}")
        return "\n".join(lines)

    async def complete_user_task(task_id: int) -> str:
        """Mark a task on the user's to-do list as completed by its task_id."""
        ok = await complete_task(user_id, task_id)
        return f"Task #{task_id} marked as completed!" if ok else f"Task #{task_id} not found."

    async def delete_user_task(task_id: int) -> str:
        """Delete a task from the user's to-do list by its task_id."""
        ok = await delete_task(user_id, task_id)
        return f"Task #{task_id} deleted." if ok else f"Task #{task_id} not found."

    # 3. Expense Tracking Tools
    async def log_expense(
        amount: float, category: str, note: str = "", currency: str = "EGP"
    ) -> str:
        """Record an expense spent by the user (e.g. food, transport, coffee, bills, shopping)."""
        today = datetime.now(tz).strftime("%Y-%m-%d")
        exp_id = await add_expense(user_id, amount, category, note, currency, today)
        return f"Logged expense #{exp_id}: {amount} {currency} in '{category}' ({note or today})"

    async def get_expense_report(days: int = 30) -> str:
        """Get a summary of the user's expenses over the past N days, grouped by category plus recent items."""
        summary = await get_expenses_summary(user_id, days=days)
        if not summary["by_category"]:
            return f"No expenses recorded in the last {days} days."
        lines = [f"Expenses summary (last {days} days):"]
        for row in summary["by_category"]:
            lines.append(f"- {row['category']}: {row['total']:,.2f} {row['currency']} ({row['count']} items)")
        lines.append("\nRecent transactions:")
        for item in summary["recent"]:
            note_str = f" - {item['note']}" if item["note"] else ""
            lines.append(
                f"  #{item['id']} [{item['spent_at']}] {item['amount']:,.2f} {item['currency']} ({item['category']}){note_str}"
            )
        return "\n".join(lines)

    # 4. Smart Reminder & Briefing Tools
    async def create_reminder(
        text: str, minutes_from_now: int = 0, exact_datetime: str = ""
    ) -> str:
        """Schedule a one-time Telegram reminder.
        Provide EITHER `minutes_from_now` (e.g. 15 for 15 minutes from now)
        OR `exact_datetime` in 'YYYY-MM-DD HH:MM' format (24-hour local time)."""
        now = datetime.now(tz)
        if exact_datetime.strip():
            try:
                parsed = datetime.strptime(exact_datetime.strip()[:16], "%Y-%m-%d %H:%M")
                run_at = parsed.replace(tzinfo=tz)
            except ValueError:
                return "Error: exact_datetime must be in 'YYYY-MM-DD HH:MM' format."
        elif minutes_from_now > 0:
            run_at = now + timedelta(minutes=minutes_from_now)
        else:
            return "Error: Provide either minutes_from_now > 0 or exact_datetime ('YYYY-MM-DD HH:MM')."

        if run_at <= now:
            return f"Error: Requested time {run_at.strftime('%Y-%m-%d %H:%M')} is in the past (now is {now.strftime('%Y-%m-%d %H:%M')})."

        reminder_id = await add_reminder(user_id, chat_id, text, run_at.isoformat(), cron_expr=None)
        schedule_reminder(bot, reminder_id, chat_id, text, run_at)
        return f"Reminder #{reminder_id} scheduled for {run_at.strftime('%Y-%m-%d %H:%M %Z')}: {text}"

    async def create_daily_reminder(text: str, hour: int, minute: int = 0) -> str:
        """Schedule a recurring DAILY reminder every day at `hour`:`minute` (24-hour format, 0-23)."""
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            return "Error: hour must be 0-23 and minute must be 0-59."
        cron_str = f"{hour:02d}:{minute:02d}"
        reminder_id = await add_reminder(user_id, chat_id, text, cron_str, cron_expr=cron_str)
        schedule_daily_reminder(bot, reminder_id, chat_id, text, hour, minute)
        return f"Daily recurring reminder #{reminder_id} set for every day at {cron_str}: {text}"

    async def list_active_reminders() -> str:
        """List all upcoming one-time and recurring daily reminders for the user."""
        reminders = await get_user_active_reminders(user_id)
        if not reminders:
            return "No active reminders."
        lines = []
        for r in reminders:
            if r["cron_expr"]:
                lines.append(f"🔁 #{r['id']} [Daily at {r['cron_expr']}]: {r['text']}")
            else:
                lines.append(f"⏰ #{r['id']} [{r['run_at'][:16].replace('T', ' ')}]: {r['text']}")
        return "\n".join(lines)

    async def cancel_user_reminder(reminder_id: int) -> str:
        """Cancel and remove an active one-time or recurring reminder by its reminder_id."""
        ok = await cancel_reminder(user_id, reminder_id)
        if ok:
            unschedule_reminder(reminder_id)
            return f"Reminder #{reminder_id} canceled."
        return f"Active reminder #{reminder_id} not found."

    async def configure_daily_briefing(enabled: bool, hour: int = 9) -> str:
        """Enable/disable or change the hour (0-23) of the user's proactive daily morning briefing."""
        if not (0 <= hour <= 23):
            return "Error: hour must be between 0 and 23."
        await update_briefing_settings(user_id, enabled=enabled, hour=hour)
        if enabled:
            return f"Proactive daily briefing enabled at {hour:02d}:00 every day."
        return "Proactive daily briefing disabled."

    return [
        save_personal_memory,
        remove_personal_memory,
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
        web_search,
        read_webpage,
    ]
