"""Background URL & Price Watchdog: monitors public webpages/product prices periodically
and alerts the user on Telegram + paired Android phone when a change occurs."""
import asyncio
import hashlib
import logging
import re
from urllib.parse import urljoin
from aiogram import Bot
from apscheduler.triggers.interval import IntervalTrigger
from bs4 import BeautifulSoup
import requests

from phone.android_bridge import get_paired_device, send_command_to_phone
from core.db import get_db, record_local_brain_hit
from core.tools import _is_safe_public_url

_PRICE_RE = re.compile(
    r"(?:egp|ج\.?م|جنيه|sar|ريال|\$|usd)\s*([\d,]+(?:\.\d{1,2})?)|([\d,]+(?:\.\d{1,2})?)\s*(?:egp|ج\.?م|جنيه|sar|ريال)",
    re.IGNORECASE,
)


async def init_watchdog_table() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS web_watchdogs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            chat_id INTEGER NOT NULL,
            url TEXT NOT NULL,
            label TEXT NOT NULL,
            target_keyword TEXT DEFAULT '',
            last_signature TEXT DEFAULT '',
            last_price TEXT DEFAULT '',
            active INTEGER DEFAULT 1,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    await db.commit()


def _fetch_page_snapshot(url: str, max_redirects: int = 3) -> tuple[str, str, str]:
    """Return (title, signature_hash, detected_price_str) safely for public HTTP/HTTPS pages."""
    headers = {"User-Agent": "Mozilla/5.0 (Linux; Android 14) Chrome/131.0.0.0 Mobile Safari/537.36"}
    current_url = url.strip()
    resp = None
    for _ in range(max_redirects + 1):
        safe, reason = _is_safe_public_url(current_url)
        if not safe:
            raise ValueError(reason)
        resp = requests.get(current_url, headers=headers, timeout=10, allow_redirects=False)
        if (resp.is_redirect or resp.is_permanent_redirect) and resp.headers.get("Location"):
            current_url = urljoin(current_url, resp.headers["Location"])
            continue
        resp.raise_for_status()
        break
    else:
        raise ValueError("Too many redirects.")

    soup = BeautifulSoup(resp.text[:200_000], "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "footer", "nav"]):
        tag.decompose()
    title = (soup.title.string.strip() if soup.title and soup.title.string else current_url)[:80]
    body_text = " ".join(soup.get_text(separator=" ").split())[:15_000]

    m_price = _PRICE_RE.search(body_text)
    price_str = (m_price.group(1) or m_price.group(2) or "").strip() if m_price else ""
    sig = hashlib.sha256(body_text.encode("utf-8")).hexdigest()[:24]
    return title, sig, price_str


async def add_watch_item(
    user_id: int, chat_id: int, url: str, label: str = "", target_keyword: str = ""
) -> tuple[bool, str]:
    try:
        title, sig, price_str = await asyncio.to_thread(_fetch_page_snapshot, url)
    except Exception as exc:
        return False, f"تعذر فتح الرابط للمراقبة: {exc}"

    final_label = (label.strip() or title)[:80]
    db = await get_db()
    cnt_row = await (
        await db.execute("SELECT COUNT(*) as c FROM web_watchdogs WHERE user_id = ? AND active = 1", (user_id,))
    ).fetchone()
    if cnt_row and cnt_row["c"] >= 10:
        return False, "وصلت للحد الأقصى (10 روابط نشطة في نفس الوقت) — احذف رابط قديم عبر /watches"

    cur = await db.execute(
        """
        INSERT INTO web_watchdogs (user_id, chat_id, url, label, target_keyword, last_signature, last_price)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (user_id, chat_id, url.strip(), final_label, target_keyword.strip()[:60], sig, price_str),
    )
    await db.commit()
    price_note = f"\n💰 السعر المرصود حالياً: {price_str}" if price_str else ""
    kw_note = f"\n🎯 الكلمة المنتظرة: «{target_keyword}»" if target_keyword else ""
    return (
        True,
        f"🔔 بدأت أراقبلك «{final_label}» (#{cur.lastrowid}) في الخلفية كل 15 دقيقة!{price_note}{kw_note}\n"
        "أول ما السعر أو المحتوى يتغير هبعتلك فوراً وأنبهك ع الموبايل 🚀",
    )


async def list_watch_items(user_id: int) -> str:
    db = await get_db()
    rows = await (
        await db.execute(
            "SELECT id, label, url, last_price, target_keyword FROM web_watchdogs WHERE user_id = ? AND active = 1",
            (user_id,),
        )
    ).fetchall()
    if not rows:
        return "🔕 مفيش روابط تحت المراقبة حالياً.\nابعت مثلاً: «راقبلي اللينك ده https://...»"
    lines = ["🔔 الروابط والأسعار تحت المراقبة حالياً:\n"]
    for r in rows:
        pr = f" | السعر: {r['last_price']}" if r["last_price"] else ""
        kw = f" | منتظر: {r['target_keyword']}" if r["target_keyword"] else ""
        lines.append(f"• [#{r['id']}] {r['label']}{pr}{kw}\n  {r['url']}")
    lines.append("\nلإيقاف مراقبة اكتب: «الغي مراقبة 1»")
    return "\n".join(lines)


async def cancel_watch_item(user_id: int, watch_id: int) -> str:
    db = await get_db()
    cur = await db.execute(
        "UPDATE web_watchdogs SET active = 0 WHERE id = ? AND user_id = ? AND active = 1",
        (watch_id, user_id),
    )
    await db.commit()
    return f"تم إيقاف المراقبة #{watch_id} ✅" if cur.rowcount > 0 else f"المراقبة #{watch_id} غير موجودة"


async def add_watch_item_by_name(
    user_id: int, chat_id: int, product_name: str, target_keyword: str = ""
) -> tuple[bool, str]:
    """Automatically search Egyptian stores for `product_name`, pick the cheapest/best URL, and watch it."""
    clean_name = product_name.strip()
    if len(clean_name) < 2:
        return False, "اكتب اسم المنتج اللي عايزني أراقب سعره."
    from features.price_hunter import _sync_hunt_prices
    try:
        offers = await asyncio.to_thread(_sync_hunt_prices, clean_name)
    except Exception as exc:
        return False, f"تعذر البحث عن المنتج للمراقبة: {exc}"
    if not offers:
        return False, f"ملقتش صفحة منتج واضحة لـ «{clean_name}» في المتاجر المصرية عشان أراقبها."
    best = offers[0]
    return await add_watch_item(
        user_id, chat_id, best["url"], label=f"{clean_name} ({best['store']})", target_keyword=target_keyword
    )


async def try_local_watchdog_command(
    user_id: int, chat_id: int, norm: str, clean_raw: str, today_str: str
) -> str | None:
    if norm in ("مراقباتي", "الروابط المراقبه", "وريني المراقبات"):
        await record_local_brain_hit(today_str)
        return await list_watch_items(user_id)

    m_cancel = re.match(r"^(?:الغي|وقف|امسح|احذف)\s+مراقبه\s+#?(\d+)$", norm)
    if m_cancel:
        await record_local_brain_hit(today_str)
        return await cancel_watch_item(user_id, int(m_cancel.group(1)))

    if any(clean_raw.strip().startswith(p) for p in ("راقب ", "راقبلي ", "تابع سعر ", "راقب سعر ", "تابع ")) or any(
        k in norm for k in ("راقبلي سعر", "راقب سعر", "تابع سعر")
    ):
        await record_local_brain_hit(today_str)
        m_url = re.search(r"https?://\S+", clean_raw)
        if m_url:
            _, msg = await add_watch_item(user_id, chat_id, m_url.group(0))
            return msg
        prod = re.sub(r"^(?:راقبلي|راقب|تابع)\s+(?:سعر\s+)?", "", clean_raw.strip(), flags=re.IGNORECASE).strip()
        if len(prod) >= 2:
            _, msg = await add_watch_item_by_name(user_id, chat_id, prod)
            return msg
    return None


async def _run_watchdog_checks(bot: Bot) -> None:
    db = await get_db()
    rows = await (await db.execute("SELECT * FROM web_watchdogs WHERE active = 1 LIMIT 100")).fetchall()
    for r in rows:
        try:
            _, new_sig, new_price = await asyncio.to_thread(_fetch_page_snapshot, r["url"])
            changed = False
            detail = ""

            if r["last_price"] and new_price and new_price != r["last_price"]:
                changed = True
                detail = f"💰 السعر اتغير من {r['last_price']} إلى {new_price}!"
            elif not r["last_price"] and new_sig != r["last_signature"]:
                changed = True
                detail = "📄 محتوى الصفحة اتحدث دلوقتي!"

            if changed:
                await db.execute(
                    "UPDATE web_watchdogs SET last_signature = ?, last_price = ? WHERE id = ?",
                    (new_sig, new_price or r["last_price"], r["id"]),
                )
                await db.commit()
                alert_txt = f"🚨 تحديث جديد في الرابط اللي بتراقبه (#{r['id']}):\n«{r['label']}»\n{detail}\n{r['url']}"
                await bot.send_message(chat_id=r["chat_id"], text=alert_txt)
                if await get_paired_device(r["user_id"]):
                    await send_command_to_phone(
                        r["user_id"], "tts", {"text": f"تنبيه من اعملي: حصل تحديث في {r['label']}"}, timeout_sec=5.0
                    )
        except Exception:
            logging.debug("Watchdog check skipped for #%s", r["id"])
        await asyncio.sleep(0.5)


def register_watchdog_job(scheduler, bot: Bot) -> None:
    scheduler.add_job(
        _run_watchdog_checks,
        trigger=IntervalTrigger(minutes=15),
        args=[bot],
        id="web_price_watchdog",
        replace_existing=True,
    )