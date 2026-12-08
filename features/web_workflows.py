"""Scheduled Personal Web-Agent Workflows (أتمتة مهام الويب الشخصية على IP الموبايل).
Uses the user's paired Android phone (`BackgroundWebReader` via `web_read`) with their local IP
and saved cookies on a daily schedule (e.g. 09:00 AM every day) to check portals like Mostaql,
university portals, or job boards — and notifies the user ONLY when meaningful changes appear!
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import re
from datetime import datetime
from aiogram import Bot
from apscheduler.triggers.cron import CronTrigger

from core.db import get_db, record_local_brain_hit
from core.scheduler import get_tz
from phone.android_bridge import get_paired_device, send_command_to_phone


async def init_web_workflows_table() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS scheduled_web_workflows (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            chat_id INTEGER NOT NULL,
            label TEXT NOT NULL,
            url TEXT NOT NULL,
            check_hour INTEGER NOT NULL DEFAULT 9,
            check_minute INTEGER NOT NULL DEFAULT 0,
            watch_keyword TEXT DEFAULT '',
            last_hash TEXT DEFAULT '',
            last_checked_at TEXT DEFAULT '',
            active INTEGER DEFAULT 1,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.execute(
        "CREATE INDEX IF NOT EXISTS idx_web_wf_time ON scheduled_web_workflows(active, check_hour, check_minute)"
    )
    await db.commit()


async def add_web_workflow(
    user_id: int,
    chat_id: int,
    url: str,
    label: str = "",
    check_hour: int = 9,
    check_minute: int = 0,
    watch_keyword: str = "",
) -> tuple[bool, str]:
    clean_url = url.strip()
    if not (clean_url.startswith("http://") or clean_url.startswith("https://")):
        return False, "⚠️ لازم تبعت رابط يبدأ بـ https:// أو http://."
    hr = max(0, min(23, int(check_hour)))
    mn = max(0, min(59, int(check_minute)))
    clean_label = (label or clean_url[:40]).strip()[:80]
    db = await get_db()
    cur = await db.execute(
        """
        INSERT INTO scheduled_web_workflows
            (user_id, chat_id, label, url, check_hour, check_minute, watch_keyword, active)
        VALUES (?, ?, ?, ?, ?, ?, ?, 1)
        """,
        (user_id, chat_id, clean_label, clean_url, hr, mn, watch_keyword.strip()[:80]),
    )
    await db.commit()
    wf_id = int(cur.lastrowid)
    kw_note = f"\n🔎 الكلمة المستهدفة: «{watch_keyword.strip()}»" if watch_keyword.strip() else ""
    return (
        True,
        f"🤖 تم تفعيل المتابعة اليومية الذكية (#{wf_id}):\n"
        f"• العنوان: {clean_label}\n"
        f"• الرابط: {clean_url}\n"
        f"• الموعد: يومياً الساعة {hr:02d}:{mn:02d} (من خلال موبايلك وجلساتك المحفوظة){kw_note}\n"
        "🔔 هبعتلك ملخص فوري أول ما يظهر أي جديد!",
    )


async def list_web_workflows(user_id: int) -> str:
    db = await get_db()
    rows = await (
        await db.execute(
            """
            SELECT id, label, url, check_hour, check_minute, watch_keyword
            FROM scheduled_web_workflows
            WHERE user_id = ? AND active = 1
            ORDER BY id DESC LIMIT 15
            """,
            (user_id,),
        )
    ).fetchall()
    if not rows:
        return (
            "🌐 مفيش متابعات ويب يومية مفعّلة حالياً.\n"
            "💡 تقدر تقولي مثلاً:\n"
            "«تابع يومياً الساعة 9 https://mostaql.com/messages»"
        )
    lines = [f"🌐 متابعات الويب اليومية المفعّلة ({len(rows)}):\n"]
    for r in rows:
        kw = f" [كلمة: {r['watch_keyword']}]" if r["watch_keyword"] else ""
        lines.append(
            f"• #{r['id']} [{r['check_hour']:02d}:{r['check_minute']:02d}] {r['label']}{kw}\n  {r['url']}"
        )
    lines.append("\n🗑️ لإيقاف أي متابعة اكتب: «وقف متابعة الويب رقم 1»")
    return "\n".join(lines)


async def remove_web_workflow(user_id: int, workflow_id: int) -> bool:
    db = await get_db()
    cur = await db.execute(
        "UPDATE scheduled_web_workflows SET active = 0 WHERE id = ? AND user_id = ?",
        (workflow_id, user_id),
    )
    await db.commit()
    return cur.rowcount > 0


async def run_due_web_workflows(bot: Bot, now: datetime | None = None) -> int:
    """Execute scheduled web workflows due at the current hour:minute via user's paired phone."""
    tz = get_tz()
    curr = now or datetime.now(tz)
    db = await get_db()
    rows = await (
        await db.execute(
            """
            SELECT id, user_id, chat_id, label, url, watch_keyword, last_hash
            FROM scheduled_web_workflows
            WHERE active = 1 AND check_hour = ? AND check_minute = ?
            """,
            (curr.hour, curr.minute),
        )
    ).fetchall()
    triggered = 0
    for r in rows:
        uid = int(r["user_id"])
        dev = await get_paired_device(uid)
        if not dev:
            continue
        try:
            ok, content = await send_command_to_phone(
                uid, "web_read", {"url": r["url"]}, timeout_sec=24.0
            )
            if not ok or not content:
                continue
            digest = hashlib.sha256(content[:4000].encode("utf-8", errors="ignore")).hexdigest()[:24]
            prev_hash = str(r["last_hash"] or "")
            await db.execute(
                "UPDATE scheduled_web_workflows SET last_hash = ?, last_checked_at = ? WHERE id = ?",
                (digest, curr.isoformat(), r["id"]),
            )
            await db.commit()

            kw = str(r["watch_keyword"] or "").strip().lower()
            has_change = bool(prev_hash and digest != prev_hash)
            kw_found = bool(kw and kw in content.lower())
            # Notify on first baseline snapshot, when content changes, or when target keyword matches
            if not prev_hash or has_change or kw_found:
                snippet = content.strip()[:900]
                badge = "🆕 تحديث جديد!" if has_change else ("🎯 لقيت الكلمة المستهدفة!" if kw_found else "📋 أول قراءة مرجعية:")
                await bot.send_message(
                    chat_id=int(r["chat_id"]),
                    text=(
                        f"🌐 <b>متابعة الويب اليومية — {r['label']}</b>\n"
                        f"{badge}\n\n"
                        f"{snippet}\n\n"
                        f"🔗 {r['url']}"
                    ),
                    parse_mode="HTML",
                    disable_web_page_preview=True,
                )
                triggered += 1
        except Exception:
            logging.debug("Web workflow #%s failed", r["id"], exc_info=True)
        await asyncio.sleep(0.2)
    return triggered


def register_web_workflows_job(scheduler, bot: Bot) -> None:
    """Check every 5 minutes (aligned on :00, :05, ...) or every minute for due web workflows."""
    scheduler.add_job(
        run_due_web_workflows,
        trigger=CronTrigger(minute="*", timezone=get_tz()),
        args=[bot],
        id="scheduled_web_workflows_runner",
        replace_existing=True,
    )


async def try_local_web_workflow_command(
    user_id: int, chat_id: int, norm: str, clean_raw: str, today_str: str
) -> str | None:
    """Zero-API NLU for listing, deleting, or scheduling personal web workflows."""
    if norm in ("متابعات الويب", "متابعاتي اليوميه", "مهام الويب", "مهامي اليوميه علي المواقع"):
        await record_local_brain_hit(today_str)
        return await list_web_workflows(user_id)

    m_del = re.match(r"^(?:وقف|الغي|امسح|احذف)\s+متابع[هة]\s+(?:الويب\s+)?(?:رقم\s+)?(\d+)$", norm)
    if m_del:
        ok = await remove_web_workflow(user_id, int(m_del.group(1)))
        await record_local_brain_hit(today_str)
        return f"🛑 تم إيقاف متابعة الويب #{m_del.group(1)} بنجاح." if ok else "ملقتش متابعة ويب نشطة بالرقم ده."

    if ("http://" in clean_raw or "https://" in clean_raw) and any(
        k in norm for k in ("كل يوم", "يوميا", "متابعه يوميه", "تابع يوميا")
    ):
        m_url = re.search(r"https?://\S+", clean_raw)
        if m_url:
            url = m_url.group(0).rstrip(".,،)")
            hr, mn = 9, 0
            m_time = re.search(r"(?:الساع[هة]\s*)?(\d{1,2})(?::(\d{1,2}))?", clean_raw)
            if m_time:
                hr = int(m_time.group(1)) % 24
                mn = int(m_time.group(2) or 0) % 60
                if any(p in norm for p in ("مساء", "بليل", "بالليل", "العصر")) and hr < 12:
                    hr += 12
            await record_local_brain_hit(today_str)
            _, msg = await add_web_workflow(user_id, chat_id, url, check_hour=hr, check_minute=mn)
            return msg

    return None


def build_web_workflow_agent_tools(user_id: int, chat_id: int, _mark) -> list:
    """Expose Scheduled Personal Web-Agent Workflows to Gemini Agent."""

    async def manage_scheduled_web_workflow(
        operation: str = "add",
        url: str = "",
        label: str = "",
        check_hour: int = 9,
        check_minute: int = 0,
        watch_keyword: str = "",
        workflow_id: int = 0,
    ) -> str:
        """Manage daily scheduled background website checks running on the user's paired phone (local IP & saved cookies).
        `operation`: 'add' (requires url, optional label/check_hour/check_minute/watch_keyword), 'list', or 'delete' (requires workflow_id)."""
        _mark("manage_scheduled_web_workflow", operation=operation, url=url)
        op = operation.strip().lower()
        if op == "list":
            return await list_web_workflows(user_id)
        if op == "delete":
            ok = await remove_web_workflow(user_id, workflow_id)
            return f"Deleted web workflow #{workflow_id}." if ok else f"Web workflow #{workflow_id} not found."
        _, msg = await add_web_workflow(
            user_id,
            chat_id,
            url=url,
            label=label,
            check_hour=check_hour,
            check_minute=check_minute,
            watch_keyword=watch_keyword,
        )
        return msg

    return [manage_scheduled_web_workflow]
