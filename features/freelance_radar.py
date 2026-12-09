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


def _generate_proposal_sync(project: dict, profile: dict | None = None) -> str:
    prof = profile or {}
    smart = prof.get("smart_profile") or {}
    known_skills = ", ".join(sorted(prof.get("known_skills") or set())) or smart.get("skills", "")
    portfolio_url = smart.get("portfolio_url", "")
    role_title = smart.get("role_title", "")
    profile_block = ""
    if prof.get("has_profile"):
        profile_block = (
            f"\nبيانات المستخدم الحقيقية (التزم بها فقط ولا تخترع أي مهارة أو سنوات خبرة غير موجودة هنا):\n"
            f"- المجال: {role_title or 'غير محدد'}\n"
            f"- المهارات الحقيقية: {known_skills or 'غير محددة'}\n"
            f"- رابط الأعمال: {portfolio_url or 'لا يوجد رابط محفوظ — لا تكتب أي رابط وهمي أو أقواس [رابط]'}\n"
        )
    else:
        profile_block = "\nملاحظة: لا تخترع سنوات خبرة أو أعمال سابقة أو روابط وهمية أو أقواس مثل [رابط معرض أعمالك].\n"

    prompt = (
        f"اكتب عرض عمل (Proposal) احترافي وصادق باللغة العربية الفصحى البسيطة لمشروع على موقع مستقل:\n"
        f"عنوان المشروع: {project['title']}\n"
        f"وصف مختصر: {project['snippet']}\n"
        f"{profile_block}\n"
        "القواعد الصارمة:\n"
        "• ابدأ بتحية احترافية وإظهار فهمك الدقيق للمشروع.\n"
        "• اذكر خطة تنفيذ واضحة من 3 خطوات عملية.\n"
        "• استخدم فقط المهارات الحقيقية المذكورة أعلاه، وممنوع تماماً اختلاق خبرات أو سنوات خبرة أو روابط غير موجودة.\n"
        "• اختم بدعوة لطيفة للتواصل وتحديد التفاصيل.\n"
        "• بدون علامات ** أو مقدمات خارج العرض (اكتب نص العرض الجاهز مباشرة)."
    )
    out = groq_chat_sync(prompt, system_prompt="You are an honest, top-rated Arab freelance proposal writer who never fabricates experience.", temperature=0.35, max_tokens=800)
    if out:
        return out.replace("**", "").strip()
    return (
        f"مرحباً،\nاطلعت على تفاصيل مشروع «{project['title']}» ومستعد لتنفيذه بأعلى جودة وفي الوقت المحدد.\n"
        "يمكنني البدء فوراً وتقسيم العمل لمراحل واضحة مع متابعة مستمرة حتى التسليم النهائي.\n"
        "يسعدني تواصلك لمناقشة التفاصيل!"
    )


async def generate_proposal_for_project_id(pid: str, user_id: int = 0) -> str:
    proj = _PROJECT_CACHE.get(pid)
    if not proj:
        return "⚠️ بيانات المشروع ده انتهت صلاحيتها، ابعت «مشاريع مستقل» لتحديث القائمة."
    profile = None
    header_extra = ""
    if user_id:
        from features.job_apply_engine import check_duplicate_application, evaluate_project_for_user

        dup = await check_duplicate_application(user_id, proj["url"])
        if dup:
            return f"🛑 أنت قدّمت بالفعل على مشروع ({proj['title']}) بتاريخ {str(dup.get('applied_at') or '')[:10]} — تم منع التكرار تلقائياً."
        ev = await evaluate_project_for_user(user_id, proj["url"], proj["snippet"], project_title=proj["title"])
        profile = ev["profile"]
        header_extra = (
            f"📊 التوافق: {ev['match']['label_ar']} | الحجم: {ev['estimate']['scope_ar']} | "
            f"المخاطر: {ev['risk']['label_ar']} | التقدير: {ev['estimate']['summary_ar']}\n\n"
        )
    proposal = await asyncio.to_thread(_generate_proposal_sync, proj, profile)
    return f"✍️ عرض جاهز لمشروع ({proj['title']}):\n{header_extra}{proposal}"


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
        from features.job_apply_engine import check_duplicate_application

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
                if await check_duplicate_application(s["user_id"], p["url"]):
                    new_seen.add(p["id"])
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
