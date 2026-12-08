"""Mostaql Freelance Project Radar (رادار مشاريع مستقل الفوري).
Monitors public Mostaql projects matching user skills every 10 minutes, alerts instantly
with a direct project link + 1-tap tailored proposal generator (via Groq / Gemini)."""
import asyncio
import logging
import re
import requests
from bs4 import BeautifulSoup
from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from apscheduler.triggers.interval import IntervalTrigger

from core.db import get_db, record_local_brain_hit
from core.groq_client import groq_chat_sync

_MOSTAQL_URL = "https://mostaql.com/projects"
_HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
_PROJECT_CACHE: dict[str, dict] = {}


async def init_freelance_radar_table() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS freelance_radar_subs (
            user_id INTEGER PRIMARY KEY,
            chat_id INTEGER NOT NULL,
            keywords TEXT NOT NULL,
            last_seen_ids TEXT DEFAULT '',
            active INTEGER DEFAULT 1,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.commit()


def _fetch_mostaql_projects_sync(limit: int = 12) -> list[dict]:
    """Fetch latest public projects from Mostaql."""
    try:
        r = requests.get(_MOSTAQL_URL, headers=_HEADERS, timeout=12)
        if not r.ok:
            return []
        soup = BeautifulSoup(r.text, "html.parser")
        projects: list[dict] = []
        seen: set[str] = set()
        for a in soup.select("h2 a[href*='/project/']"):
            href = a.get("href", "").strip()
            title = a.get_text(" ", strip=True)
            m = re.search(r"/project/(\d+)", href)
            if not m or m.group(1) in seen or not title:
                continue
            pid = m.group(1)
            seen.add(pid)
            url = href if href.startswith("http") else f"https://mostaql.com{href}"
            row = a.find_parent("tr") or a.find_parent("div")
            snippet = row.get_text(" ", strip=True)[:240] if row else title
            item = {"id": pid, "title": title, "url": url, "snippet": snippet}
            _PROJECT_CACHE[pid] = item
            projects.append(item)
            if len(projects) >= limit:
                break
        return projects
    except Exception:
        logging.debug("Mostaql public feed fetch failed")
        return []


def _matches_keywords(project: dict, keywords: list[str]) -> bool:
    if not keywords:
        return True
    hay = f"{project['title']} {project['snippet']}".lower()
    return any(kw.lower() in hay for kw in keywords)


def _generate_proposal_sync(project: dict) -> str:
    prompt = (
        f"اكتب عرض عمل (Proposal) احترافي ومقنع جداً باللغة العربية الفصحى البسيطة لمشروع على موقع مستقل:\n"
        f"عنوان المشروع: {project['title']}\n"
        f"وصف مختصر: {project['snippet']}\n\n"
        "القواعد:\n"
        "• ابدأ بتحية احترافية وإظهار فهمك الدقيق للمشروع.\n"
        "• اذكر خطة تنفيذ واضحة من 3 خطوات.\n"
        "• اذكر إنك تقدر تشارك نماذج أعمالك السابقة (واكتب [رابط معرض أعمالك] ليضع المستخدم رابطه الخاص).\n"
        "• اختم بدعوة لطيفة للتواصل وتحديد التفاصيل.\n"
        "• بدون علامات ** أو مقدمات خارج العرض (اكتب نص العرض الجاهز للنسخ مباشرة)."
    )
    out = groq_chat_sync(prompt, system_prompt="You are a top-rated Arab freelance proposal writer.", temperature=0.4, max_tokens=800)
    if out:
        return out.replace("**", "").strip()
    return (
        f"مرحباً،\nاطلعت على تفاصيل مشروع «{project['title']}» ومستعد لتنفيذه بأعلى جودة وفي الوقت المحدد.\n"
        "يمكنني البدء فوراً وتقسيم العمل لمراحل واضحة مع متابعة مستمرة.\n"
        "يمكنك الاطلاع على نماذج أعمالي: [رابط معرض أعمالك]\n"
        "يسعدني تواصلك لمناقشة التفاصيل!"
    )


async def generate_proposal_for_project_id(pid: str) -> str:
    proj = _PROJECT_CACHE.get(pid)
    if not proj:
        return "⚠️ بيانات المشروع ده انتهت صلاحيتها، ابعت «مشاريع مستقل» لتحديث القائمة."
    proposal = await asyncio.to_thread(_generate_proposal_sync, proj)
    return f"✍️ عرض جاهز للنسخ لمشروع ({proj['title']}):\n\n{proposal}"


async def subscribe_radar(user_id: int, chat_id: int, keywords: str) -> None:
    db = await get_db()
    await db.execute(
        """
        INSERT INTO freelance_radar_subs (user_id, chat_id, keywords, active)
        VALUES (?, ?, ?, 1)
        ON CONFLICT(user_id) DO UPDATE SET chat_id=excluded.chat_id, keywords=excluded.keywords, active=1
        """,
        (user_id, chat_id, keywords.strip()),
    )
    await db.commit()


async def stop_radar(user_id: int) -> None:
    db = await get_db()
    await db.execute("UPDATE freelance_radar_subs SET active=0 WHERE user_id=?", (user_id,))
    await db.commit()


def register_freelance_radar_job(scheduler, bot: Bot) -> None:
    """Check Mostaql every 10 minutes and notify subscribed users about brand-new matching projects."""

    async def _radar_tick() -> None:
        db = await get_db()
        cur = await db.execute("SELECT user_id, chat_id, keywords, last_seen_ids FROM freelance_radar_subs WHERE active=1")
        subs = await cur.fetchall()
        if not subs:
            return
        projects = await asyncio.to_thread(_fetch_mostaql_projects_sync, 15)
        if not projects:
            return

        for s in subs:
            kws = [k.strip() for k in re.split(r"[,،\s]+", s["keywords"]) if len(k.strip()) >= 2]
            seen = set((s["last_seen_ids"] or "").split(","))
            new_seen = set(seen)
            sent_count = 0
            for p in projects:
                if p["id"] in seen or not _matches_keywords(p, kws):
                    continue
                new_seen.add(p["id"])
                kb = InlineKeyboardMarkup(
                    inline_keyboard=[
                        [InlineKeyboardButton(text="🔗 فتح المشروع على مستقل", url=p["url"])],
                        [InlineKeyboardButton(text="✍️ جهّز عرض احترافي جاهز للنسخ", callback_data=f"fr_prop:{p['id']}")],
                    ]
                )
                try:
                    await bot.send_message(
                        chat_id=s["chat_id"],
                        text=f"🎯 مشروع جديد على مستقل يطابق مهاراتك!\n\n📌 {p['title']}",
                        reply_markup=kb,
                    )
                    sent_count += 1
                    if sent_count >= 2:
                        break
                except Exception:
                    logging.debug("Radar alert failed for %s", s["chat_id"])
            if new_seen != seen:
                trimmed = ",".join(list(new_seen)[-60:])
                await db.execute("UPDATE freelance_radar_subs SET last_seen_ids=? WHERE user_id=?", (trimmed, s["user_id"]))
        await db.commit()

    scheduler.add_job(_radar_tick, trigger=IntervalTrigger(minutes=10), id="mostaql_radar_tick", replace_existing=True)


async def try_local_freelance_radar(bot: Bot | None, user_id: int, chat_id: int, norm: str, clean_raw: str, today_str: str) -> str | None:
    if any(k in norm for k in ("وقف رادار مستقل", "ايقاف رادار مستقل", "الغي رادار مستقل")):
        await stop_radar(user_id)
        await record_local_brain_hit(today_str)
        return "🛑 تم إيقاف رادار مشاريع مستقل بنجاح."

    m = re.search(r"رادار\s+مستقل\s*[:،,-]?\s*(.+)", clean_raw.strip())
    if m and len(m.group(1).strip()) >= 2:
        kws = m.group(1).strip()
        await subscribe_radar(user_id, chat_id, kws)
        await record_local_brain_hit(today_str)
        return (
            f"🎯 تم تفعيل رادار مشاريع مستقل!\n"
            f"• الكلمات المراقَبة: {kws}\n"
            f"🔔 هبعتلك إشعار فوري أول ما ينزل مشروع جديد مع زرار يجهزلك عرض احترافي للنسخ فوراً."
        )

    if any(k in norm for k in ("مشاريع مستقل", "هات مشاريع مستقل", "شغل مستقل")) or (
        "مستقل" in norm and any(w in norm for w in ("وظايف", "وظائف", "مشاريع", "فرص", "شغل"))
    ):
        await record_local_brain_hit(today_str)
        projects = await asyncio.to_thread(_fetch_mostaql_projects_sync, 5)
        if not projects:
            return "⚠️ تعذر جلب مشاريع مستقل حالياً، جرب تاني بعد لحظة."
        if bot is not None:
            buttons = []
            lines = ["🎯 أحدث المشاريع على مستقل الآن:\n"]
            for i, p in enumerate(projects, 1):
                lines.append(f"{i}. {p['title']}")
                buttons.append(
                    [
                        InlineKeyboardButton(text=f"🔗 مشروع #{i}", url=p["url"]),
                        InlineKeyboardButton(text=f"✍️ عرض #{i}", callback_data=f"fr_prop:{p['id']}"),
                    ]
                )
            await bot.send_message(
                chat_id=chat_id,
                text="\n".join(lines),
                reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
            )
            return "__QR_SENT__"
    return None
