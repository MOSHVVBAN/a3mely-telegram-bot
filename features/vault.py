"""Modular Saved Links & Quick Notes Vault (Zero-API local storage & instant retrieval)."""
import re
from core.db import get_db, record_local_brain_hit
from knowledge.text_utils import normalize_text


async def init_vault_table() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS saved_vault (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            norm_title TEXT NOT NULL,
            content TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(user_id, norm_title)
        )
        """
    )
    await db.execute("CREATE INDEX IF NOT EXISTS idx_vault_user ON saved_vault(user_id, norm_title)")
    await db.commit()


async def save_vault_item(user_id: int, title: str, content: str) -> str:
    clean_title = title.strip()[:60]
    norm_t = normalize_text(clean_title)
    clean_content = content.strip()[:2000]
    if not norm_t or not clean_content:
        return "اكتب الاسم والمحتوى، مثلاً: «احفظ باسم حسابي: ...»"
    db = await get_db()
    await db.execute(
        """
        INSERT INTO saved_vault (user_id, title, norm_title, content)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(user_id, norm_title) DO UPDATE SET
            title = excluded.title,
            content = excluded.content
        """,
        (user_id, clean_title, norm_t, clean_content),
    )
    await db.commit()
    return f"🔐 حفظت «{clean_title}» في خزنتك بنجاح ✅\nلما تحتاجه اكتب بس: «هات {clean_title}»"


async def get_vault_item(user_id: int, query: str) -> dict | None:
    norm_q = normalize_text(query)
    if not norm_q:
        return None
    db = await get_db()
    row = await (
        await db.execute(
            "SELECT title, content FROM saved_vault WHERE user_id = ? AND (norm_title = ? OR norm_title LIKE ?) LIMIT 1",
            (user_id, norm_q, f"%{norm_q}%"),
        )
    ).fetchone()
    return dict(row) if row else None


async def delete_vault_item(user_id: int, query: str) -> bool:
    norm_q = normalize_text(query)
    db = await get_db()
    cur = await db.execute(
        "DELETE FROM saved_vault WHERE user_id = ? AND norm_title = ?",
        (user_id, norm_q),
    )
    await db.commit()
    return cur.rowcount > 0


async def list_vault_items(user_id: int) -> str:
    db = await get_db()
    rows = await (
        await db.execute(
            "SELECT title, content FROM saved_vault WHERE user_id = ? ORDER BY id DESC LIMIT 25",
            (user_id,),
        )
    ).fetchall()
    if not rows:
        return (
            "🔐 خزنتك فاضية حالياً!\n"
            "• لحفظ لينك أو ملاحظة اكتب: «احفظ باسم كذا: اللينك أو النص»\n"
            "• أو اعمل Reply على أي رسالة واكتب: «احفظ باسم كذا»"
        )
    lines = [f"🔐 محفوظاتك في الخزنة ({len(rows)}):\n"]
    for r in rows:
        preview = r["content"][:45] + ("…" if len(r["content"]) > 45 else "")
        lines.append(f"• {r['title']}: {preview}")
    lines.append("\n💡 لاسترجاع أي عنصر اكتب: «هات الاسم»")
    return "\n".join(lines)


async def try_local_vault_command(
    user_id: int, norm: str, clean_raw: str, today_str: str
) -> str | None:
    """Runs BEFORE the http:// filter so URLs can be saved instantly with zero AI calls."""
    if norm in ("خزنتي", "محفوظاتي", "وريني محفوظاتي", "وريني خزنتي", "الملاحظات المحفوظه"):
        await record_local_brain_hit(today_str)
        return await list_vault_items(user_id)

    m_save = re.match(
        r"^(?:احفظ|سجل|خزن)(?:\s+ده|\s+دي|\s+اللينك|\s+الملاحظه)?\s+باسم\s+([^\n:]+?)\s*[:\-]\s*(.+)$",
        clean_raw,
        flags=re.DOTALL,
    )
    if m_save:
        await record_local_brain_hit(today_str)
        return await save_vault_item(user_id, m_save.group(1), m_save.group(2))

    m_del = re.match(r"^(?:امسح|احذف)\s+(?:من الخزنه|محفوظ)\s+(.+)$", norm)
    if m_del:
        ok = await delete_vault_item(user_id, m_del.group(1).strip())
        await record_local_brain_hit(today_str)
        return f"🗑️ مسحت «{m_del.group(1).strip()}» من خزنتك ✅" if ok else "ملقتش العنصر ده في خزنتك."

    m_get = re.match(r"^(?:هات|هاتلي|وريني|فين)\s+(?:محفوظ\s+)?(.+)$", norm)
    if m_get:
        q = m_get.group(1).strip()
        if q not in ("مهامي", "تذكيراتي", "مصاريفي", "عاداتي", "حديث", "تطبيقات موبايلي"):
            item = await get_vault_item(user_id, q)
            if item:
                await record_local_brain_hit(today_str)
                return f"🔐 {item['title']}:\n\n{item['content']}"
    return None


def build_vault_agent_tools(user_id: int, _mark) -> list:
    """Expose Personal Vault saving to Gemini Agent (e.g. saving prescriptions/cards from photos)."""

    async def save_to_personal_vault(title: str, content: str) -> str:
        """Save an important note, prescription summary, contact, or link into the user's Personal Vault."""
        _mark("save_to_personal_vault", title=title)
        return await save_vault_item(user_id, title, content)

    return [save_to_personal_vault]

