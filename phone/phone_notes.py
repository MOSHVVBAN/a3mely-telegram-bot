"""Silent Background Phone Notes & Verified On-Screen Viewer for A3MELY (v39.0).

Writes, appends, lists, reads, opens on screen, and deletes notes directly on the paired Android phone
(internal JSON + public Documents/A3MELY/*.txt + native NoteViewerActivity) AND syncs to SQLite `saved_vault`,
completely silently in the background with ZERO clipboard copy/paste.
Strictly honest: NEVER claims a note opened on screen if the Android companion did not verify the launch!
"""
from __future__ import annotations

from features.vault import (
    delete_vault_item,
    get_vault_item,
    list_vault_items,
    save_vault_item,
)
from phone.android_bridge import get_paired_device, send_command_to_phone
from phone.smart_fallback import queue_deferred_phone_command


async def _get_latest_vault_note(user_id: int, search_q: str) -> dict | None:
    if search_q:
        found = await get_vault_item(user_id, search_q)
        if found:
            return found
    from core.db import get_db

    db = await get_db()
    row = await (
        await db.execute(
            "SELECT title, content FROM saved_vault WHERE user_id = ? ORDER BY id DESC LIMIT 1",
            (user_id,),
        )
    ).fetchone()
    return dict(row) if row else None


async def execute_phone_note_action(
    user_id: int,
    action: str = "save",
    title: str = "",
    content: str = "",
    append: bool = False,
    show_on_screen: bool = False,
    query: str = "",
) -> str:
    act = (action or "save").strip().lower()

    if act in ("save", "create", "write", "add", "append", "update"):
        is_append = bool(append) or act == "append"
        clean_title = (title or "").strip()[:80]
        clean_content = (content or "").strip()[:4000]
        if not clean_title and not clean_content:
            return "اكتب محتوى الملاحظة أو القائمة اللي عايزني أكتبها وأحفظها لك."
        if not clean_title:
            first_line = clean_content.splitlines()[0].strip("•-*# ")[:40]
            clean_title = first_line or "ملاحظة سريعة"

        # Merge with existing cloud vault copy if appending
        merged_content = clean_content
        if is_append:
            existing = await get_vault_item(user_id, clean_title)
            if existing and existing.get("content"):
                merged_content = f"{existing['content'].rstrip()}\n{clean_content}".strip()

        # Always persist safely in cloud vault so nothing is ever lost
        await save_vault_item(user_id, clean_title, merged_content or clean_title)

        if not await get_paired_device(user_id):
            if show_on_screen:
                return (
                    f"SAVED_ONLY_NOT_OPENED: حفظت الملاحظة «{clean_title}» في خزنتك السحابية بنجاح ✅\n"
                    "لكن مفيش موبايل مربوط حالياً عشان أفتحها قدامك على الشاشة (استخدم /phone لربط موبايلك)."
                )
            return (
                f"📝 كتبت وحفظت الملاحظة «{clean_title}» في الخلفية بنجاح ✅\n\n"
                f"{merged_content}"
            )

        params = {
            "title": clean_title,
            "content": clean_content if is_append else merged_content,
            "append": is_append,
            "show_on_screen": bool(show_on_screen),
        }
        ok, msg = await send_command_to_phone(user_id, "save_note", params, timeout_sec=14.0)
        if ok:
            return f"📝 {msg}\n(ومحفوظة كمان في سحابة اعملي عشان تقدر تقرأها أو تفتحها من هنا في أي وقت ✅)"

        if "SAVED_ONLY_NOT_OPENED" in msg:
            return msg

        if "أمر غير معروف" in msg:
            return (
                f"SAVED_ONLY_NOT_OPENED: كتبت وحفظت الملاحظة «{clean_title}» في خزنتك السحابية ✅، "
                "لكن إصدار تطبيق اعملي على موبايلك قديم ومحتاج تحديث للإصدار الجديد عشان يكتب ويفتح الملاحظات على الموبايل مباشرة."
            )

        # Phone temporarily offline -> queue silent background sync for auto-delivery
        await queue_deferred_phone_command(
            user_id,
            "save_note",
            {**params, "show_on_screen": False},
            label=f"ملاحظة: {clean_title}",
        )
        prefix = "SAVED_ONLY_NOT_OPENED: " if show_on_screen else "📝 "
        return (
            f"{prefix}كتبت وحفظت الملاحظة «{clean_title}» في الخلفية بنجاح ✅\n"
            "📲 موبايلك غير متصل لحظياً (فما اتفتحتش على الشاشة دلوقتي)، وجدولت مزامنتها تلقائياً على تخزين الموبايل أول ما يرجع أونلاين."
        )

    if act == "open" or (act in ("read", "get", "find") and show_on_screen):
        search_q = (query or title or "").strip()
        if not await get_paired_device(user_id):
            return "FAILED: مفيش موبايل مربوط حالياً عشان أفتح الملاحظة على الشاشة — اربط موبايلك الأول بـ /phone."

        vault_item = await _get_latest_vault_note(user_id, search_q)
        fb_title = (vault_item.get("title") if vault_item else title) or ""
        fb_content = (vault_item.get("content") if vault_item else content) or ""

        ok, msg = await send_command_to_phone(
            user_id,
            "open_note",
            {
                "query": search_q,
                "title": fb_title,
                "content": fb_content,
                "prefer_external": False,
            },
            timeout_sec=14.0,
        )
        if ok:
            return f"📲 {msg}"
        if "أمر غير معروف" in msg:
            return (
                "FAILED: إصدار تطبيق اعملي على موبايلك قديم ولا يدعم فتح الملاحظة على الشاشة بعد — "
                "نزّل التحديث الأخير للتطبيق من /phone وجرب تاني."
            )
        return msg if msg.startswith("FAILED:") else f"FAILED: {msg}"

    if act in ("list", "show_all", "all"):
        if await get_paired_device(user_id):
            ok, msg = await send_command_to_phone(user_id, "list_notes", {}, timeout_sec=10.0)
            if ok and msg and "مافيش ملاحظات" not in msg:
                return msg
        return await list_vault_items(user_id)

    if act in ("read", "get", "find"):
        search_q = (query or title or "").strip()
        if await get_paired_device(user_id):
            ok, msg = await send_command_to_phone(
                user_id, "read_note", {"query": search_q}, timeout_sec=10.0
            )
            if ok and msg:
                return msg
        item = await _get_latest_vault_note(user_id, search_q)
        if item:
            return f"📝 {item['title']}\n\n{item['content']}"
        return f"ملقتش ملاحظة بعنوان «{search_q}»."

    if act in ("delete", "remove"):
        search_q = (query or title or "").strip()
        if not search_q:
            return "حدد اسم الملاحظة اللي عايز تمسحها."
        vault_deleted = await delete_vault_item(user_id, search_q)
        phone_msg = ""
        phone_deleted = False
        if await get_paired_device(user_id):
            phone_deleted, phone_msg = await send_command_to_phone(
                user_id, "delete_note", {"query": search_q}, timeout_sec=10.0
            )
        if phone_deleted:
            return phone_msg
        if vault_deleted:
            return f"🗑️ مسحت الملاحظة «{search_q}» في الخلفية بنجاح ✅"
        return f"ملقتش ملاحظة مطابقة لـ «{search_q}»."

    return "حدد العملية المطلوبة للملاحظات: save أو open أو list أو read أو delete."


def build_phone_notes_agent_tools(user_id: int, _mark) -> list:
    async def manage_phone_notes(
        action: str = "save",
        title: str = "",
        content: str = "",
        append: bool = False,
        show_on_screen: bool = False,
        query: str = "",
    ) -> str:
        """Write, append, open visibly on phone screen, list, read, or delete notes & checklists on the user's phone AND cloud vault.

        CRITICAL SILENT-FIRST, ZERO-PASTE & STRICT HONESTY RULES:
        - Writing/creating/saving a note (`action='save'`): Runs 100% SILENTLY IN THE BACKGROUND by default (`show_on_screen=False`).
          NEVER copy to clipboard or ask the user to Paste!
        - Displaying/opening a saved note visibly on the phone screen (e.g. 'افتحها على الموبايل' / 'افتح الملاحظة قدامي'):
          Call `action='open', show_on_screen=True, query=<title or empty for latest>`!
        - Reading a note silently in chat (`action='read', show_on_screen=False`): returns the text in chat without opening the phone screen.
        - STRICT HONESTY: If this tool returns `FAILED:` or `SAVED_ONLY_NOT_OPENED:`, NEVER tell the user it opened on their phone screen! Explain honestly what succeeded and why the phone screen could not open (e.g. needs APK update or Overlay permission).

        Args:
            action: 'save', 'append', 'open' (visibly opens note on phone screen), 'list', 'read' (chat text only), or 'delete'.
            title: Short descriptive title for the note.
            content: Full formatted note/list body.
            append: True to append `content` to an existing note with the same title.
            show_on_screen: Default False (100% silent background). Set True ONLY when user explicitly asks to see it on their phone screen.
            query: Search title/keyword when action is 'open', 'read', or 'delete' (empty opens/reads latest note).
        """
        _mark(
            "manage_phone_notes",
            {
                "action": action,
                "title": title,
                "append": append,
                "show_on_screen": show_on_screen,
                "query": query,
            },
        )
        return await execute_phone_note_action(
            user_id=user_id,
            action=action,
            title=title,
            content=content,
            append=append,
            show_on_screen=show_on_screen,
            query=query,
        )

    return [manage_phone_notes]
