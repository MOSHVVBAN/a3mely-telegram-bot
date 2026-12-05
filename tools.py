import asyncio
import ipaddress
import socket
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

# Limit concurrent external HTTP/search worker threads under heavy load
_WEB_SEMAPHORE = asyncio.Semaphore(20)


def _is_safe_public_url(url: str) -> tuple[bool, str]:
    """Validate URL scheme and block private/internal IP ranges (SSRF protection for multi-user cloud)."""
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return False, "Only valid public http:// and https:// URLs are allowed."
    try:
        infos = socket.getaddrinfo(parsed.hostname, None)
        for info in infos:
            ip = ipaddress.ip_address(info[4][0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast:
                return False, "Access to private or internal network addresses is blocked."
    except Exception:
        return False, "Could not resolve hostname."
    return True, ""


def _sync_web_search(query: str) -> str:
    results = list(DDGS().text(query, max_results=4))
    if not results:
        return "No search results found."
    return "\n\n".join(
        f"- {r.get('title', '')}: {r.get('body', '')[:250]} ({r.get('href', '')})"
        for r in results
    )


def _sync_read_webpage(url: str) -> str:
    safe, reason = _is_safe_public_url(url)
    if not safe:
        return f"Blocked URL: {reason}"
    resp = requests.get(
        url.strip(),
        headers={
            "User-Agent": (
                "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
            )
        },
        timeout=8,
        allow_redirects=True,
    )
    resp.raise_for_status()
    if resp.url != url.strip():
        safe_redirect, reason_r = _is_safe_public_url(resp.url)
        if not safe_redirect:
            return f"Blocked redirect URL: {reason_r}"

    soup = BeautifulSoup(resp.text[:250_000], "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "footer", "nav", "header"]):
        tag.decompose()
    title = soup.title.string.strip() if soup.title and soup.title.string else ""
    text = "\n".join(
        line.strip() for line in soup.get_text(separator="\n").splitlines() if line.strip()
    )
    content = f"Title: {title}\n\n{text}" if title else text
    # Cap at 4000 chars to keep Gemini input token usage low
    return content[:4000] if content else "Page loaded, but no readable text was found."


async def web_search(query: str) -> str:
    """Search the live internet for news, prices, facts, or current events."""
    async with _WEB_SEMAPHORE:
        try:
            return await asyncio.to_thread(_sync_web_search, query[:200])
        except Exception as e:
            return f"Search temporarily unavailable: {e}"


async def read_webpage(url: str) -> str:
    """Fetch and read the text content of any public HTTP/HTTPS webpage or article URL."""
    async with _WEB_SEMAPHORE:
        try:
            return await asyncio.to_thread(_sync_read_webpage, url[:500])
        except Exception as e:
            return f"Failed to read webpage: {e}"


def build_user_tools(bot: Bot, user_id: int, chat_id: int, tz: ZoneInfo) -> list:
    """Create user-scoped async tools for the Gemini agent."""

    async def save_personal_memory(fact: str, category: str = "general") -> str:
        """Save an important permanent fact about the user (job, study, friends, habits, preferences, goals).
        Categories: 'personal', 'work', 'preference', 'contact', 'goal'."""
        mem_id = await add_memory(user_id, fact, category)
        return f"Saved memory #{mem_id} [{category}]: {fact}"

    async def remove_personal_memory(memory_id: int) -> str:
        """Delete an outdated personal memory by ID."""
        ok = await delete_memory(user_id, memory_id)
        return f"Memory #{memory_id} deleted." if ok else f"Memory #{memory_id} not found."

    async def add_user_task(title: str, due_date: str = "") -> str:
        """Add a task to the user's to-do list. Optional due_date (e.g. '2026-12-06')."""
        task_id = await add_task(user_id, title, due_date)
        return f"Task #{task_id} added: {title}" + (f" (due: {due_date})" if due_date else "")

    async def list_user_tasks(include_completed: bool = False) -> str:
        """List the user's open tasks (or all tasks if include_completed is True)."""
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
        ok = await complete_task(user_id, task_id)
        return f"Task #{task_id} completed!" if ok else f"Task #{task_id} not found."

    async def delete_user_task(task_id: int) -> str:
        """Delete a task from the user's to-do list."""
        ok = await delete_task(user_id, task_id)
        return f"Task #{task_id} deleted." if ok else f"Task #{task_id} not found."

    async def log_expense(
        amount: float, category: str, note: str = "", currency: str = "EGP"
    ) -> str:
        """Record an expense spent by the user (food, transport, coffee, bills, shopping)."""
        today = datetime.now(tz).strftime("%Y-%m-%d")
        exp_id = await add_expense(user_id, amount, category, note, currency, today)
        return f"Logged expense #{exp_id}: {amount} {currency} in '{category}' ({note or today})"

    async def get_expense_report(days: int = 30) -> str:
        """Get a summary of the user's expenses over the past N days."""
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

    async def create_reminder(
        text: str, minutes_from_now: int = 0, exact_datetime: str = ""
    ) -> str:
        """Schedule a one-time Telegram reminder.
        Provide EITHER `minutes_from_now` (> 0) OR `exact_datetime` ('YYYY-MM-DD HH:MM' 24h local time)."""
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
            return f"Error: {run_at.strftime('%Y-%m-%d %H:%M')} is in the past (now: {now.strftime('%Y-%m-%d %H:%M')})."

        reminder_id = await add_reminder(user_id, chat_id, text, run_at.isoformat(), cron_expr=None)
        schedule_reminder(bot, reminder_id, chat_id, text, run_at)
        return f"Reminder #{reminder_id} scheduled for {run_at.strftime('%Y-%m-%d %H:%M %Z')}: {text}"

    async def create_daily_reminder(text: str, hour: int, minute: int = 0) -> str:
        """Schedule a recurring DAILY reminder every day at `hour`:`minute` (24h format)."""
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            return "Error: hour must be 0-23 and minute 0-59."
        cron_str = f"{hour:02d}:{minute:02d}"
        reminder_id = await add_reminder(user_id, chat_id, text, cron_str, cron_expr=cron_str)
        schedule_daily_reminder(bot, reminder_id, chat_id, text, hour, minute)
        return f"Daily reminder #{reminder_id} set for {cron_str}: {text}"

    async def list_active_reminders() -> str:
        """List upcoming one-time and daily reminders for the user."""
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
        ok = await cancel_reminder(user_id, reminder_id)
        if ok:
            unschedule_reminder(reminder_id)
            return f"Reminder #{reminder_id} canceled."
        return f"Active reminder #{reminder_id} not found."

    async def configure_daily_briefing(enabled: bool, hour: int = 9) -> str:
        """Enable/disable or change the hour (0-23) of the daily morning briefing."""
        if not (0 <= hour <= 23):
            return "Error: hour must be 0-23."
        await update_briefing_settings(user_id, enabled=enabled, hour=hour)
        return f"Daily briefing {'enabled at ' + f'{hour:02d}:00' if enabled else 'disabled'}."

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
