"""Silent Background Phone Notes & Cloud Vault Sync for A3MELY (v38.0).

Writes, appends, lists, reads, and deletes notes directly on the paired Android phone
(internal JSON + public Documents/A3MELY/*.txt) AND syncs to SQLite `saved_vault`,
completely silently in the background with ZERO clipboard copy/paste.
Only launches a pre-filled Notes app on screen when `show_on_screen=True` is explicitly requested.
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
            return f"📝 {msg}\n(ومحفوظة كمان في سحابة اعملي عشان تقدر تقرأها من هنا في أي وقت ✅)"

        if "أمر غير معروف" in msg:
            return (
                f"📝 كتبت وحفظت الملاحظة «{clean_title}» بالكامل في خزنتك السحابية في الخلفية ✅\n\n"
                f"{merged_content}\n\n"
                "💡 لتخزين الملاحظات تلقائياً داخل ملفات الموبايل (Documents/A3MELY) بدون أي نسخ أو لصق، "
                "حدّث تطبيق اعملي على الموبايل للإصدار v38."
            )

        # Phone temporarily offline -> queue silent background sync for auto-delivery
        await queue_deferred_phone_command(
            user_id,
            "save_note",
            {**params, "show_on_screen": False},
            label=f"ملاحظة: {clean_title}",
        )
        return (
            f"📝 كتبت وحفظت الملاحظة «{clean_title}» في الخلفية بنجاح ✅\n"
            f"📲 موبايلك غير متصل لحظياً، فجدولت مزامنتها تلقائياً على تخزين الموبايل أول ما يرجع أونلاين بدون أي تدخل منك."
        )

    if act in ("list", "show_all", "all"):
        if await get_paired_device(user_id):
            ok, msg = await send_command_to_phone(user_id, "list_notes", {}, timeout_sec=10.0)
            if ok and msg and "مافيش ملاحظات" not in msg:
                return msg
        return await list_vault_items(user_id)

    if act in ("read", "get", "open", "find"):
        search_q = (query or title or "").strip()
        if await get_paired_device(user_id):
            ok, msg = await send_command_to_phone(
                user_id, "read_note", {"query": search_q}, timeout_sec=10.0
            )
            if ok and msg:
                return msg
        item = await get_vault_item(user_id, search_q)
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

    return "حدد العملية المطلوبة للملاحظات: save أو list أو read أو delete."


def build_phone_notes_agent_tools(user_id: int, _mark) -> list:
    async def manage_phone_notes(
        action: str = "save",
        title: str = "",
        content: str = "",
        append: bool = False,
        show_on_screen: bool = False,
        query: str = "",
    ) -> str:
        """Write, append, list, read, or delete notes & checklists DIRECTLY on the user's phone AND cloud vault.

        CRITICAL SILENT-FIRST & ZERO-PASTE RULES:
        - ALWAYS use this tool whenever the user asks to write/create/save a note or list (EVEN if they phrase it as
          'افتح تطبيق الملاحظات واكتب قائمة فيها ...' or 'سجل في النوتس ...').
        - Runs 100% SILENTLY IN THE BACKGROUND by default (`show_on_screen=False`): writes directly to phone storage
          (Documents/A3MELY/*.txt + internal notes store) and A3MELY Vault with ZERO screen popups and ZERO manual Copy/Paste!
        - NEVER call `copy_to_phone_clipboard` + `launch_phone_app_or_action` as a workaround for writing notes!
        - ONLY set `show_on_screen=True` if the user EXPLICITLY asks to display/show it visually on their phone screen
          (e.g. 'افتحها قدامي على الشاشة' / 'اظهرها على الموبايل' / 'وريهالي قدامي').

        Args:
            action: 'save' (write/create/update), 'append' (add lines to existing note), 'list', 'read', or 'delete'.
            title: Short descriptive Arabic/English title for the note (e.g. 'قائمة المهام').
            content: Full formatted note/list body (e.g. bullet items '• المذاكرة\\n• شغل المشروع\\n• مراجعة المهام').
            append: True to append `content` to an existing note with the same title.
            show_on_screen: Default False (100% silent background). Set True ONLY if user explicitly asks to see it on screen.
            query: Search title/keyword when action is 'read' or 'delete'.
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
