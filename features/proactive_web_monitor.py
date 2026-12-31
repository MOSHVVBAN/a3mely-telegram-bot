"""Proactive Authenticated Web & Store Monitor (Background Alerts via Lexmount + Encrypted Vault).

Monitors ANY public or logged-in JS/SPA webpage/dashboard (e.g., store orders, stock levels,
freelance feeds, admin panels) on a schedule and alerts the user on Telegram ONLY when real
meaningful changes occur (zero spam!).
"""
from __future__ import annotations

import hashlib
import logging
import sqlite3
import time
from pathlib import Path
from typing import Any

_DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "a3mely.db"


def _connect() -> Any:
    from core.db_pg_sync import get_sync_db
    conn = get_sync_db(_DEFAULT_DB_PATH, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS proactive_monitors (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            chat_id INTEGER NOT NULL,
            url TEXT NOT NULL,
            label TEXT NOT NULL DEFAULT '',
            condition_text TEXT NOT NULL DEFAULT '',
            click_text TEXT NOT NULL DEFAULT '',
            interval_min INTEGER NOT NULL DEFAULT 15,
            last_hash TEXT NOT NULL DEFAULT '',
            last_snippet TEXT NOT NULL DEFAULT '',
            last_checked REAL NOT NULL DEFAULT 0,
            active INTEGER NOT NULL DEFAULT 1,
            created_at REAL NOT NULL DEFAULT 0
        )
        """
    )
    return conn


def init_proactive_monitors_table() -> None:
    with _connect() as conn:
        conn.commit()


def create_proactive_monitor(
    user_id: int,
    chat_id: int,
    url: str,
    *,
    label: str = "",
    condition_text: str = "",
    click_text: str = "",
    interval_min: int = 15,
) -> int:
    mins = max(5, min(int(interval_min or 15), 1440))
    now = time.time()
    with _connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO proactive_monitors
                (user_id, chat_id, url, label, condition_text, click_text, interval_min, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (int(user_id), int(chat_id), url.strip(), label.strip()[:80], condition_text.strip()[:240], click_text.strip()[:80], mins, now),
        )
        conn.commit()
        return int(cur.lastrowid or 0)


def list_proactive_monitors(user_id: int) -> list[dict[str, Any]]:
    with _connect() as conn:
        rows = conn.execute(
            "SELECT * FROM proactive_monitors WHERE user_id = ? AND active = 1 ORDER BY id DESC",
            (int(user_id),),
        ).fetchall()
        return [dict(r) for r in rows]


def delete_proactive_monitor(user_id: int, monitor_id: int) -> bool:
    with _connect() as conn:
        cur = conn.execute(
            "UPDATE proactive_monitors SET active = 0 WHERE user_id = ? AND id = ?",
            (int(user_id), int(monitor_id)),
        )
        conn.commit()
        return cur.rowcount > 0


async def _fetch_monitor_snapshot(mon: dict[str, Any]) -> str:
    """Fetch fresh rendered page text using Lexmount (auto-logging in if saved credentials exist) or cloud reader."""
    url = str(mon.get("url") or "").strip()
    uid = int(mon.get("user_id") or 0)
    click_txt = str(mon.get("click_text") or "").strip()
    if not url:
        return ""
    try:
        from features.lexmount_client import is_lexmount_available, lexmount_login_and_read, lexmount_read_page
        from features.login_diagnostics import _root_host
        from features.web_cookie_store import load_encrypted_credentials

        if is_lexmount_available():
            saved = load_encrypted_credentials(uid, _root_host(url))
            if saved and not click_txt:
                txt = await lexmount_login_and_read(url, saved[0], saved[1], target_url=url, user_id=uid)
                if txt:
                    return txt
            txt = await lexmount_read_page(url, user_id=uid, click_text=click_txt)
            if txt:
                return txt
    except Exception:
        pass
    try:
        from features.cloud_web_reader import fetch_public_cloud_page

        txt, _ = await fetch_public_cloud_page(url)
        return txt or ""
    except Exception:
        return ""


_NOISE_SCREEN_HINTS = (
    "جاري تحميل",
    "loading...",
    "please wait",
    "sign in with google",
    "sign in to your account",
    "تسجيل الدخول",
    "أدخل كلمة المرور",
    "just a moment",
)
_NAVBAR_NOISE_LINES = (
    "اتصل بنا",
    "حسابي",
    "جميع الأقسام",
    "السلة (0",
    "sign in",
    "تسجيل الدخول",
    "جاري تحميل",
)


def _is_transient_or_noise_snapshot(text: str) -> bool:
    low = (text or "").lower().strip()
    if len(low) < 120:
        return True
    if any(h in low for h in _NOISE_SCREEN_HINTS) and len(low) < 600:
        return True
    return False


def _compute_change_diff(old_text: str, new_text: str) -> str:
    old_lines = {ln.strip() for ln in (old_text or "").splitlines() if len(ln.strip()) >= 4}
    added = [
        ln.strip()
        for ln in (new_text or "").splitlines()
        if len(ln.strip()) >= 4
        and ln.strip() not in old_lines
        and not any(nk in ln.lower() for nk in _NAVBAR_NOISE_LINES)
    ]
    return "\n".join(f"• {ln[:160]}" for ln in added[:10])


def _confirm_meaningful_change(condition_text: str, diff_lines: str) -> bool:
    """Use fast Groq check (when condition_text is set) to guarantee ZERO false-positive spam alerts."""
    if not diff_lines.strip():
        return False
    if not condition_text.strip():
        return len(diff_lines.strip()) >= 25
    try:
        from core.groq_client import groq_chat_sync

        ans = (
            groq_chat_sync(
                f"شرط المراقبة: {condition_text}\n\nالسطور الجديدة التي ظهرت في الصفحة:\n{diff_lines[:1200]}\n\n"
                "هل هذه السطور تمثل فعلاً تحققاً حقيقياً للشرط (مثلاً طلب جديد/منتج/سعر جديد) وليست مجرد قائمة موقع أو شاشة تحميل أو تسجيل دخول؟\n"
                "أجب بكلمة واحدة فقط: YES أو NO",
                system_prompt="Strict change detector. Reply ONLY YES or NO.",
                temperature=0.0,
                max_tokens=5,
                record_trace=False,
            )
            or ""
        ).strip().upper()
        return ans.startswith("YES")
    except Exception:
        # Conservative fallback: never spam if we can't verify condition match
        return False


async def run_single_proactive_monitor(bot, mon: dict[str, Any], *, force_notify: bool = False) -> str:
    text = await _fetch_monitor_snapshot(mon)
    now = time.time()
    mid = int(mon["id"])
    if not text or _is_transient_or_noise_snapshot(text):
        with _connect() as conn:
            conn.execute("UPDATE proactive_monitors SET last_checked = ? WHERE id = ?", (now, mid))
            conn.commit()
        return "ℹ️ الصفحة لسه بتحمّل أو بتطلب تسجيل دخول — تم تجاهل اللقطة بدون إزعاج."

    clean_body = text.strip()[:4000]
    new_hash = hashlib.sha256(clean_body.encode("utf-8", errors="ignore")).hexdigest()[:24]
    old_hash = str(mon.get("last_hash") or "")
    old_snip = str(mon.get("last_snippet") or "")

    with _connect() as conn:
        conn.execute(
            "UPDATE proactive_monitors SET last_hash = ?, last_snippet = ?, last_checked = ? WHERE id = ?",
            (new_hash, clean_body[:2500], now, mid),
        )
        conn.commit()

    if not old_hash and not force_notify:
        return f"✅ تم أخذ لقطة البداية لـ {mon.get('label') or mon.get('url')} — هبلّغك فور أي تغيير حقيقي."

    changed = (new_hash != old_hash)
    if changed or force_notify:
        diff_lines = _compute_change_diff(old_snip, clean_body) if old_snip else clean_body[:700]
        cond = str(mon.get("condition_text") or "").strip()
        if not force_notify and not _confirm_meaningful_change(cond, diff_lines):
            return "ℹ️ تغيير شكلي في الصفحة لا يطابق الشرط — تم تجاهله بدون إرسال تنبيه."
        title = mon.get("label") or mon.get("url")
        msg = f"🔔 <b>تحديث جديد في {title}</b>"
        if cond:
            msg += f"\n🎯 الشرط: {cond}"
        msg += f"\n\n{diff_lines or clean_body[:600]}"
        if bot is not None and int(mon.get("chat_id") or 0):
            try:
                await bot.send_message(chat_id=int(mon["chat_id"]), text=msg[:3900], parse_mode="HTML")
            except Exception:
                pass
        return msg
    return "ℹ️ مفيش تغييرات جديدة حتى الآن."


async def run_due_proactive_monitors(bot) -> int:
    now = time.time()
    fired = 0
    try:
        with _connect() as conn:
            rows = conn.execute("SELECT * FROM proactive_monitors WHERE active = 1").fetchall()
            mons = [dict(r) for r in rows]
        for mon in mons:
            interval_sec = max(300, int(mon.get("interval_min") or 15) * 60)
            if now - float(mon.get("last_checked") or 0) >= interval_sec:
                await run_single_proactive_monitor(bot, mon)
                fired += 1
    except Exception as exc:
        logging.debug("Proactive monitors tick skipped: %s", exc)
    return fired


def register_proactive_monitors_job(scheduler, bot) -> None:
    init_proactive_monitors_table()
    try:
        scheduler.add_job(
            run_due_proactive_monitors,
            "interval",
            minutes=3,
            args=[bot],
            id="proactive_web_monitors_tick",
            replace_existing=True,
        )
    except Exception as exc:
        logging.debug("Failed registering proactive_web_monitors_tick: %s", exc)


def build_proactive_monitor_agent_tools(bot, user_id: int, chat_id: int, _mark) -> list:
    async def manage_proactive_monitor(
        action: str = "create",
        url: str = "",
        label: str = "",
        condition: str = "",
        click_text: str = "",
        interval_minutes: int = 15,
        monitor_id: int = 0,
    ) -> str:
        """Create, list, delete, or immediately check a Proactive Background Web/Store Monitor!
        Works on BOTH public pages AND logged-in JS/SPA dashboards (auto-logs in via encrypted vault).
        Alerts the user on Telegram ONLY when new orders/items/changes appear!
        - action='create': start monitoring `url` every `interval_minutes` (default 15, min 5) with optional `click_text` (e.g. 'الطلبات') and `condition`.
        - action='list': list active proactive monitors.
        - action='delete': stop monitor by `monitor_id`.
        - action='check_now': check `monitor_id` immediately."""
        act = (action or "create").strip().lower()
        _mark("manage_proactive_monitor", action=act, url=url[:80], label=label[:50])

        if act == "list":
            items = list_proactive_monitors(user_id)
            if not items:
                return "📭 مفيش مراقبات استباقية شغّالة حالياً."
            return "🔔 المراقبات الاستباقية الشغالة:\n" + "\n".join(
                f"• [#{m['id']}] {m['label'] or m['url']} (كل {m['interval_min']} د) {('— ' + m['condition_text']) if m['condition_text'] else ''}"
                for m in items
            )
        if act == "delete":
            ok = delete_proactive_monitor(user_id, monitor_id)
            return f"🗑️ تم إيقاف المراقبة #{monitor_id}." if ok else f"⚠️ ملقتش مراقبة برقم #{monitor_id}."
        if act == "check_now":
            items = list_proactive_monitors(user_id)
            target = next((m for m in items if int(m["id"]) == int(monitor_id)), items[0] if items else None)
            if not target:
                return "⚠️ مفيش مراقبات شغالة للفحص."
            return await run_single_proactive_monitor(bot, target, force_notify=False)
        if not url.strip():
            from core.web_session_memory import get_last_web_url

            url = get_last_web_url(user_id) or ""
        if not url.strip():
            return "⚠️ حدد رابط الموقع أو لوحة التحكم اللي عايزني أراقبها."
        mid = create_proactive_monitor(
            user_id, chat_id, url.strip(), label=label or url[:45], condition_text=condition, click_text=click_text, interval_min=interval_minutes
        )
        return (
            f"🔔 تم تفعيل المراقب الاستباقي [#{mid}] لـ {label or url.strip()} "
            f"(فحص تلقائي كل {max(5, int(interval_minutes or 15))} دقيقة) — هبعتلك فوراً أول ما يحصل أي جديد ✅"
        )

    return [manage_proactive_monitor]
