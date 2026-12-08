import asyncio
import ipaddress
import json
import socket
from datetime import datetime, timedelta
from urllib.parse import urlparse
from zoneinfo import ZoneInfo
import requests
from aiogram import Bot
from aiogram.types import BufferedInputFile
from bs4 import BeautifulSoup
from ddgs import DDGS

from phone.android_bridge import send_command_to_phone
from phone.android_tools import build_android_agent_tools
from core.calendar_ics import (
    build_alarm_created_keyboard,
    build_gmail_keyboard,
    build_ics_file,
    build_meet_keyboard,
)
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
from core.action_confirm import create_pending_confirmation
from core.google_workspace import (
    create_google_calendar_or_meet_event,
    fetch_unread_gmail_summary,
    get_valid_google_access_token,
    send_gmail_direct,
)
from knowledge.text_utils import normalize_text
from core.moderation import contains_profanity
from core.scheduler import schedule_daily_reminder, schedule_reminder, unschedule_reminder
from core.tool_router import filter_tools_for_message
from phone.smart_fallback import set_alarm_with_smart_fallback

_WEB_SEMAPHORE = asyncio.Semaphore(20)


def _is_safe_public_url(url: str) -> tuple[bool, str]:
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
        allow_redirects=False,
    )
    if resp.is_redirect or resp.is_permanent_redirect:
        loc = resp.headers.get("Location", "")
        safe_redirect, reason_r = _is_safe_public_url(loc)
        if not safe_redirect:
            return f"Blocked redirect URL: {reason_r}"
        resp = requests.get(loc, headers={"User-Agent": "Mozilla/5.0"}, timeout=8, allow_redirects=False)
    resp.raise_for_status()

    soup = BeautifulSoup(resp.text[:250_000], "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "footer", "nav", "header"]):
        tag.decompose()
    title = soup.title.string.strip() if soup.title and soup.title.string else ""
    text = "\n".join(
        line.strip() for line in soup.get_text(separator="\n").splitlines() if line.strip()
    )
    content = f"Title: {title}\n\n{text}" if title else text
    return content[:4000] if content else "Page loaded, but no readable text was found."


def build_user_tools(
    bot: Bot,
    user_id: int,
    chat_id: int,
    tz: ZoneInfo,
    tool_tracker: dict,
    user_message: str = "",
    has_media: bool = False,
    progress_tracker=None,
) -> list:
    """Create user-scoped async tools, emit live progress updates, and dynamically route relevant tools."""

    def _mark(name: str = "other", **kwargs) -> None:
        tool_tracker["called"] = True
        tool_tracker.setdefault("calls", []).append({"name": name, "args": kwargs})
        if progress_tracker is not None:
            try:
                asyncio.create_task(progress_tracker.start_step(name))
            except RuntimeError:
                pass

    async def web_search(query: str) -> str:
        """Search the live internet for news, prices, facts, or current events."""
        _mark("web_search", query=query[:80])
        if contains_profanity(query):
            return "Blocked: unsafe search query."
        async with _WEB_SEMAPHORE:
            try:
                return await asyncio.to_thread(_sync_web_search, query[:200])
            except Exception as e:
                return f"Search temporarily unavailable: {e}"

    async def read_webpage(url: str) -> str:
        """Fetch and read the text content of any public HTTP/HTTPS webpage or article URL."""
        _mark("read_webpage", url=url[:100])
        if contains_profanity(url):
            return "Blocked: unsafe URL."
        async with _WEB_SEMAPHORE:
            try:
                return await asyncio.to_thread(_sync_read_webpage, url[:500])
            except Exception as e:
                return f"Failed to read webpage: {e}"

    async def save_personal_memory(fact: str, category: str = "general") -> str:
        """Save an important permanent fact about the user (job, study, friends, habits, preferences, goals).
        Categories: 'personal', 'work', 'preference', 'contact', 'goal'."""
        _mark()
        mem_id = await add_memory(user_id, fact, category)
        return f"Saved memory #{mem_id} [{category}]: {fact}"

    async def remove_personal_memory(memory_id: int) -> str:
        """Delete an outdated personal memory by ID."""
        _mark()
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
        _mark()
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
        _mark()
        ok = await complete_task(user_id, task_id)
        return f"Task #{task_id} completed!" if ok else f"Task #{task_id} not found."

    async def delete_user_task(task_id: int) -> str:
        """Delete a task from the user's to-do list."""
        _mark()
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

    async def create_reminder(
        text: str, minutes_from_now: int = 0, exact_datetime: str = ""
    ) -> str:
        """Set an alarm directly on the user's Android phone (NEVER as a chat message).
        Provide EITHER `minutes_from_now` (> 0) OR `exact_datetime` ('YYYY-MM-DD HH:MM' 24h local time)."""
        _mark("create_reminder")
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

        _, msg = await set_alarm_with_smart_fallback(
            bot=bot,
            user_id=user_id,
            chat_id=chat_id,
            tz=tz,
            hour=run_at.hour,
            minute=run_at.minute,
            message=text,
            daily=False,
            run_at=run_at,
        )
        return msg

    async def create_daily_reminder(text: str, hour: int, minute: int = 0) -> str:
        """Set a recurring DAILY alarm directly on the user's Android phone Clock app (`hour`:`minute` 24h)."""
        _mark("create_daily_reminder")
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            return "Error: hour must be 0-23 and minute 0-59."
        _, msg = await set_alarm_with_smart_fallback(
            bot=bot,
            user_id=user_id,
            chat_id=chat_id,
            tz=tz,
            hour=hour,
            minute=minute,
            message=text,
            daily=True,
        )
        return msg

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
        _mark()
        ok = await cancel_reminder(user_id, reminder_id)
        if ok:
            unschedule_reminder(reminder_id)
            return f"Reminder #{reminder_id} canceled."
        return f"Active reminder #{reminder_id} not found."

    async def configure_daily_briefing(enabled: bool, hour: int = 9) -> str:
        """Enable/disable or change the hour (0-23) of the daily morning briefing."""
        _mark()
        if not (0 <= hour <= 23):
            return "Error: hour must be 0-23."
        await update_briefing_settings(user_id, enabled=enabled, hour=hour, pinned=True)
        return f"Daily briefing {'enabled at ' + f'{hour:02d}:00' if enabled else 'disabled'}."

    async def schedule_google_meet(title: str = "اجتماع Google Meet", datetime_str: str = "") -> str:
        """Create or schedule a Google Meet video meeting (and add to Google Calendar)."""
        _mark("schedule_google_meet")
        now = datetime.now(tz)
        start_dt = now + timedelta(minutes=10)
        if datetime_str.strip():
            try:
                start_dt = datetime.strptime(datetime_str.strip()[:16], "%Y-%m-%d %H:%M").replace(tzinfo=tz)
            except ValueError:
                pass
        ev = await create_google_calendar_or_meet_event(user_id, title, start_dt, duration_minutes=45, with_meet=True)
        if ev and ev.get("hangoutLink"):
            return f"Created live Google Meet: {ev['hangoutLink']} (Calendar: {ev.get('htmlLink', '')})"
        if bot is not None:
            await bot.send_message(
                chat_id=chat_id,
                text=f"📹 غرفة واجتماع «{title}» جاهزة بضغطة واحدة:",
                reply_markup=build_meet_keyboard(title, start_dt),
            )
        return "Sent instant Google Meet creation & Google Calendar buttons to user."

    async def send_or_draft_gmail(to_email: str = "", subject: str = "", body: str = "") -> str:
        """Send an email via Gmail (shows a Preview Confirmation Card first if OAuth is connected) or send a 1-tap pre-filled Gmail compose button."""
        _mark("send_or_draft_gmail")
        if to_email and subject and await get_valid_google_access_token(user_id):
            import html as _html

            preview = (
                "📧 <b>إرسال بريد إلكتروني عبر Gmail</b>\n"
                f"• إلى: <code>{_html.escape(to_email)}</code>\n"
                f"• الموضوع: {_html.escape(subject)}\n"
                f"• المحتوى:\n{_html.escape(body[:500])}"
            )
            _, status_msg = await create_pending_confirmation(
                bot,
                user_id,
                chat_id,
                action_type="send_gmail",
                payload={"to_email": to_email, "subject": subject, "body": body},
                preview_text=preview,
            )
            return status_msg
        if bot is not None:
            await bot.send_message(
                chat_id=chat_id,
                text="📧 مسودة الإيميل جاهزة للإرسال عبر Gmail بضغطة واحدة:",
                reply_markup=build_gmail_keyboard(to=to_email, subject=subject, body=body),
            )
        return "Sent pre-filled 1-tap Gmail compose button to user."

    async def check_unread_gmail() -> str:
        """Check recent unread emails in the user's connected Gmail inbox."""
        _mark("check_unread_gmail")
        msgs = await fetch_unread_gmail_summary(user_id, max_results=5)
        if msgs is None:
            return "User has not linked direct Google OAuth yet. Tell them they can use /google."
        if not msgs:
            return "No unread emails in Gmail."
        return "\n".join(f"- From {m['from']} | {m['subject']}: {m['snippet']}" for m in msgs)

    async def monitor_webpage_or_price(url: str = "", label: str = "", target_keyword: str = "", product_name: str = "") -> str:
        """Monitor a product price or webpage every 15 minutes in the background!
        Provide EITHER `url` OR `product_name` (if no URL is given, automatically searches Egyptian stores for `product_name` and watches the best offer)."""
        _mark("monitor_webpage_or_price")
        from features.price_watchdog import add_watch_item, add_watch_item_by_name
        if url.strip():
            _, msg = await add_watch_item(user_id, chat_id, url, label=label, target_keyword=target_keyword)
            return msg
        _, msg = await add_watch_item_by_name(user_id, chat_id, product_name or label, target_keyword=target_keyword)
        return msg

    async def compare_product_prices_egypt(product_name: str) -> str:
        """Compare live prices for any product across top Egyptian stores (Amazon.eg, Noon, B.TECH, Jumia, 2B, Dream2000) sorted cheapest first!"""
        _mark("compare_product_prices_egypt")
        from features.price_hunter import hunt_best_egypt_price
        return await hunt_best_egypt_price(product_name)

    async def create_interactive_telegram_quiz(quiz_json: str) -> str:
        """Send real clickable Telegram Quiz Polls (with green/red instant grading & explanations) based on any PDF, lecture, link, or topic!
        Pass `quiz_json` as a JSON array string of objects:
        `[{"question": "...", "options": ["A", "B", "C", "D"], "correct_index": 0, "explanation": "..."}]`."""
        _mark("create_interactive_telegram_quiz")
        from features.quiz_maker import send_interactive_quiz_polls
        try:
            parsed = json.loads(quiz_json)
            if isinstance(parsed, dict) and "questions" in parsed:
                parsed = parsed["questions"]
            if not isinstance(parsed, list):
                return "Error: quiz_json must be a JSON array of question objects."
        except Exception as exc:
            return f"Error parsing quiz_json: {exc}"
        return await send_interactive_quiz_polls(bot, chat_id, parsed)

    async def generate_excel_or_pdf_file(
        file_format: str,
        title: str,
        content_or_table_json: str = "",
        export_user_expenses: bool = False,
    ) -> str:
        """Create and send a REAL `.xlsx` Excel spreadsheet (with =SUM formulas) or `.pdf` document right into Telegram!
        - Set `export_user_expenses=True` to export the user's logged expenses report (`file_format='xlsx'` or `'pdf'`).
        - Otherwise:
          - For `file_format='pdf'`: pass full report/summary text in `content_or_table_json`.
          - For `file_format='xlsx'`: pass JSON string `{"headers": ["Col1", "Col2"], "rows": [["A", 100]], "sum_col": 2}` in `content_or_table_json`."""
        _mark("generate_excel_or_pdf_file")
        from features.doc_exporter import (
            build_arabic_pdf_bytes,
            build_excel_workbook_bytes,
            export_user_expenses_excel,
            export_user_expenses_pdf,
        )
        fmt = file_format.strip().lower()
        if export_user_expenses:
            doc = (
                await export_user_expenses_excel(user_id, 30)
                if fmt in ("xlsx", "excel")
                else await export_user_expenses_pdf(user_id, 30)
            )
            if not doc:
                return "User has no recorded expenses in the last 30 days."
            if bot is not None:
                await bot.send_document(chat_id=chat_id, document=doc, caption=f"📊 {title or 'تقرير المصاريف'}")
            return "Expense report file sent to user!"

        if fmt in ("xlsx", "excel"):
            try:
                spec = json.loads(content_or_table_json)
                headers = spec.get("headers", ["البند", "القيمة"])
                rows = spec.get("rows", [])
                sum_col = spec.get("sum_col")
            except Exception as exc:
                return f"Invalid JSON for Excel table: {exc}"
            raw = await asyncio.to_thread(build_excel_workbook_bytes, title or "جدول بيانات", headers, rows, sum_col)
            if bot is not None:
                doc = BufferedInputFile(raw, filename="a3mely_sheet.xlsx")
                await bot.send_document(chat_id=chat_id, document=doc, caption=f"📊 {title}")
            return "Excel (.xlsx) file generated and sent!"

        raw_pdf = await asyncio.to_thread(build_arabic_pdf_bytes, title or "مستند اعملي", [content_or_table_json])
        if bot is not None:
            doc = BufferedInputFile(raw_pdf, filename="a3mely_document.pdf")
            await bot.send_document(chat_id=chat_id, document=doc, caption=f"📄 {title}")
        return "PDF (.pdf) file generated and sent!"

    all_tools = [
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
        schedule_google_meet,
        send_or_draft_gmail,
        check_unread_gmail,
        monitor_webpage_or_price,
        compare_product_prices_egypt,
        create_interactive_telegram_quiz,
        generate_excel_or_pdf_file,
        web_search,
        read_webpage,
        *build_android_agent_tools(user_id, _mark, bot=bot, chat_id=chat_id, tz=tz),
        *__import__("features.habits", fromlist=["*"]).build_habit_agent_tools(user_id, tz, _mark),
        *__import__("features.pomodoro", fromlist=["*"]).build_pomodoro_agent_tools(bot, user_id, chat_id, tz, _mark),
        *__import__("features.islamic_hub", fromlist=["*"]).build_islamic_agent_tools(bot, user_id, chat_id, _mark),
        *__import__("features.qr_maker", fromlist=["*"]).build_qr_agent_tools(bot, chat_id, _mark),
        *__import__("features.cv_builder", fromlist=["*"]).build_cv_agent_tools(bot, chat_id, _mark),
        *__import__("features.formal_letters", fromlist=["*"]).build_formal_letter_agent_tools(bot, chat_id, _mark),
        *__import__("features.exam_coach", fromlist=["*"]).build_exam_agent_tools(user_id, chat_id, tz, _mark),
        *__import__("features.med_tracker", fromlist=["*"]).build_med_agent_tools(user_id, chat_id, tz, _mark),
        *__import__("features.vault", fromlist=["*"]).build_vault_agent_tools(user_id, _mark),
        *__import__("features.web_workflows", fromlist=["*"]).build_web_workflow_agent_tools(user_id, chat_id, _mark),
        *__import__("phone.security_camera_tools", fromlist=["*"]).build_security_camera_agent_tools(user_id, _mark),
        *__import__("features.owner_bridge", fromlist=["*"]).build_owner_bridge_agent_tools(bot, user_id, chat_id, _mark),
        *__import__("features.browser_agent", fromlist=["*"]).build_browser_agent_tools(bot, user_id, chat_id, _mark),
        *__import__("features.smart_profile", fromlist=["*"]).build_smart_profile_agent_tools(user_id, _mark),
    ]
    return filter_tools_for_message(all_tools, user_message=user_message, has_media=has_media)
