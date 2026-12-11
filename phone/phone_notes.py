"""Real-App-First Phone Notes & Universal App Discovery Integration for A3MELY (v52.0).

Writes, appends, lists, reads, opens on screen, and deletes notes directly inside the user's
REAL installed Notes app on Android (e.g., ColorNote, Samsung Notes, Google Keep, Notion,
MIUI Notes, OneNote) — discovering installed Notes apps automatically and asking the user
to choose whenever multiple Notes apps are installed — while also syncing a backup to SQLite
`saved_vault` with ZERO clipboard copy/paste.
Strictly honest: NEVER claims a note was saved inside a phone app if only the backup vault ran!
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


async def _resolve_target_notes_app(
    user_id: int,
    target_app: str,
    target_package: str,
    auto_discover: bool,
) -> tuple[str, str, str | None, list[dict]]:
    """Resolve `(package, app_label, early_return_message, candidate_apps)` for real phone Notes apps."""
    from phone.tools.app_discovery import (
        discover_phone_apps_for_task,
        set_preferred_app,
    )
    from phone.tools.apps_and_sites import resolve_app_package, save_learned_app

    req_pkg = (target_package or "").strip()
    req_app = (target_app or "").strip()

    if req_pkg or req_app:
        if not req_pkg and req_app:
            req_pkg = (await resolve_app_package(req_app)) or ""
            if not req_pkg:
                disc = await discover_phone_apps_for_task(
                    user_id, category="notes", query=req_app, respect_saved_preference=False
                )
                if disc["status"] in ("single", "preferred") and disc.get("chosen"):
                    req_pkg = disc["chosen"]["package"]
                    req_app = disc["chosen"]["label"]
        if req_pkg:
            await set_preferred_app(user_id, "notes", req_app or req_pkg, req_pkg)
            if req_app:
                await save_learned_app(req_app, req_pkg)
        return req_pkg, req_app, None, []

    if not auto_discover:
        return "", "", None, []

    disc = await discover_phone_apps_for_task(user_id, category="notes", respect_saved_preference=True)
    if disc["status"] == "multiple":
        return "", "", disc["message"], list(disc.get("apps") or [])
    if disc["status"] in ("single", "preferred") and disc.get("chosen"):
        return disc["chosen"]["package"], disc["chosen"]["label"], None, []
    return "", "", None, []


async def execute_phone_note_action(
    user_id: int,
    action: str = "save",
    title: str = "",
    content: str = "",
    append: bool = False,
    show_on_screen: bool = False,
    query: str = "",
    target_app: str = "",
    target_package: str = "",
    auto_discover_app: bool = False,
    bot=None,
    chat_id: int = 0,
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

        # Always persist a backup copy in cloud vault so nothing is ever lost
        await save_vault_item(user_id, clean_title, merged_content or clean_title)

        dev = await get_paired_device(user_id)
        if not dev:
            if show_on_screen or target_app.strip() or target_package.strip():
                return (
                    f"SAVED_ONLY_NOT_OPENED: حفظت نسخة احتياطية من «{clean_title}» هنا في الشات فقط ✅\n"
                    "لكن مفيش موبايل مربوط حالياً عشان أحفظها داخل تطبيق الملاحظات على موبايلك (استخدم /phone لربط موبايلك)."
                )
            return (
                f"📝 كتبت وحفظت الملاحظة «{clean_title}» في الخلفية بنجاح ✅\n\n"
                f"{merged_content}"
            )

        effective_show = bool(show_on_screen or target_app.strip() or target_package.strip())
        resolved_pkg, resolved_app, choose_msg, candidate_apps = await _resolve_target_notes_app(
            user_id=user_id,
            target_app=target_app,
            target_package=target_package,
            auto_discover=bool(auto_discover_app and effective_show),
        )
        if choose_msg:
            if bot is not None and candidate_apps:
                from phone.tools.app_picker_ui import send_app_picker_keyboard

                sent, _ = await send_app_picker_keyboard(
                    bot=bot,
                    user_id=user_id,
                    chat_id=chat_id or user_id,
                    category="notes",
                    action_type="save_note",
                    payload={
                        "action": act,
                        "title": clean_title,
                        "content": clean_content if is_append else merged_content,
                        "append": is_append,
                    },
                    apps=candidate_apps,
                )
                if sent:
                    return (
                        f"{choose_msg}\n"
                        "📲 بعتلك أزرار اختيار سريعة تحت — اضغط على التطبيق المطلوب وهحفظ الملاحظة فيه فوراً!"
                    )
            return choose_msg

        params: dict = {
            "title": clean_title,
            "content": clean_content if is_append else merged_content,
            "append": is_append,
            "show_on_screen": effective_show,
        }
        if resolved_pkg:
            params["target_package"] = resolved_pkg
        if resolved_app:
            params["target_app"] = resolved_app

        ok, msg = await send_command_to_phone(user_id, "save_note", params, timeout_sec=14.0)
        if ok:
            dev_ver = int(dev.get("app_version") or 0)
            if (resolved_pkg or resolved_app) and dev_ver and dev_ver < 52:
                wanted_lbl = resolved_app or resolved_pkg
                return (
                    f"📝 {msg}\n"
                    f"ℹ️ ملحوظة: نسخة تطبيق اعملي على موبايلك (v{dev_ver}) لسه مش بتحدد تطبيق «{wanted_lbl}» بالاسم مباشرة — "
                    "حدّث التطبيق لـ v52 عشان يبعت الملاحظة جوه التطبيق اللي تختاره بالظبط."
                )
            return f"📝 {msg}"

        if "TARGET_APP_NOT_FOUND" in msg or "SAVED_ONLY_NOT_OPENED" in msg:
            return msg

        if "أمر غير معروف" in msg:
            return (
                f"SAVED_ONLY_NOT_OPENED: حفظت نسخة احتياطية من «{clean_title}» فقط، "
                "لكن إصدار تطبيق اعملي على موبايلك قديم ومحتاج تحديث للإصدار الجديد عشان يكتب ويفتح الملاحظات داخل تطبيق الملاحظات على موبايلك."
            )

        # Phone temporarily offline -> queue silent background sync for auto-delivery
        await queue_deferred_phone_command(
            user_id,
            "save_note",
            {**params, "show_on_screen": False},
            label=f"ملاحظة: {clean_title}",
        )
        prefix = "SAVED_ONLY_NOT_OPENED: " if effective_show else "📝 "
        return (
            f"{prefix}كتبت وحفظت الملاحظة «{clean_title}» في الخلفية بنجاح ✅\n"
            "📲 موبايلك غير متصل لحظياً (فما اتفتحتش في تطبيق الملاحظات دلوقتي)، وجدولت مزامنتها تلقائياً على تخزين الموبايل أول ما يرجع أونلاين."
        )

    if act == "open" or (act in ("read", "get", "find") and show_on_screen):
        search_q = (query or title or "").strip()
        if not await get_paired_device(user_id):
            return "FAILED: مفيش موبايل مربوط حالياً عشان أفتح الملاحظة على الشاشة — اربط موبايلك الأول بـ /phone."

        vault_item = await _get_latest_vault_note(user_id, search_q)
        fb_title = (vault_item.get("title") if vault_item else title) or ""
        fb_content = (vault_item.get("content") if vault_item else content) or ""

        resolved_pkg, resolved_app, choose_msg, candidate_apps = await _resolve_target_notes_app(
            user_id=user_id,
            target_app=target_app,
            target_package=target_package,
            auto_discover=bool(auto_discover_app),
        )
        if choose_msg:
            if bot is not None and candidate_apps:
                from phone.tools.app_picker_ui import send_app_picker_keyboard

                sent, _ = await send_app_picker_keyboard(
                    bot=bot,
                    user_id=user_id,
                    chat_id=chat_id or user_id,
                    category="notes",
                    action_type="open_note",
                    payload={"query": search_q, "title": fb_title, "content": fb_content},
                    apps=candidate_apps,
                )
                if sent:
                    return (
                        f"{choose_msg}\n"
                        "📲 بعتلك أزرار اختيار سريعة تحت — اضغط على التطبيق وهفتحلك الملاحظة فيه فوراً!"
                    )
            return choose_msg

        open_params: dict = {
            "query": search_q,
            "title": fb_title,
            "content": fb_content,
            "prefer_external": True,
        }
        if resolved_pkg:
            open_params["target_package"] = resolved_pkg
        if resolved_app:
            open_params["target_app"] = resolved_app

        ok, msg = await send_command_to_phone(user_id, "open_note", open_params, timeout_sec=14.0)
        if ok:
            return f"📲 {msg}"
        if "أمر غير معروف" in msg:
            return (
                "FAILED: إصدار تطبيق اعملي على موبايلك قديم ولا يدعم فتح الملاحظة على الشاشة بعد — "
                "نزّل التحديث الأخير للتطبيق من /phone وجرب تاني."
            )
        return msg if msg.startswith(("FAILED:", "TARGET_APP_NOT_FOUND:")) else f"FAILED: {msg}"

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


def build_phone_notes_agent_tools(user_id: int, _mark, bot=None, chat_id: int = 0) -> list:
    async def manage_phone_notes(
        action: str = "save",
        title: str = "",
        content: str = "",
        append: bool = False,
        show_on_screen: bool = True,
        query: str = "",
        target_app: str = "",
        target_package: str = "",
    ) -> str:
        """Save, append, open, list, read, or delete notes inside the user's REAL installed phone Notes app (e.g., ColorNote, Samsung Notes, Google Keep, Notion, MIUI Notes).

        CRITICAL REAL-APP-FIRST, AUTO-DISCOVERY & STRICT HONESTY RULES:
        - REAL PHONE APP BY DEFAULT (`show_on_screen=True`): Whenever the user asks to save/write a note on their phone, ALWAYS send it into their REAL installed Notes app — NEVER stash it only in an internal database and pretend it's in their phone's Notes app!
        - SPECIFIC APP NAMED BY USER (e.g. 'ابلكيشن النوت اسمه colornote', 'في Samsung Notes', 'في Google Keep'):
          ALWAYS pass `target_app='ColorNote'` (or the exact app name) so it opens directly inside that app and remembers their preference!
        - NO APP NAMED BY USER: This tool automatically scans installed Notes apps on the phone:
          • If 1 Notes app is installed -> opens & saves into it immediately!
          • If 2+ Notes apps are installed -> returns `CHOOSE_APP_REQUIRED:` listing them so YOU MUST ask the user which app they want! Once they reply, re-call with `target_app=<chosen>`!
        - ZERO-PASTE RULE: NEVER copy to clipboard or ask the user to Paste!
        - STRICT HONESTY: If this tool returns `CHOOSE_APP_REQUIRED:`, `TARGET_APP_NOT_FOUND:`, `SAVED_ONLY_NOT_OPENED:`, or `FAILED:`, NEVER claim the note was saved inside their phone Notes app — report the exact result or ask them to pick their app!

        Args:
            action: 'save', 'append', 'open', 'list', 'read' (chat text only), or 'delete'.
            title: Short descriptive title for the note.
            content: Full formatted note/list body.
            append: True to append `content` to an existing note with the same title.
            show_on_screen: Default True (opens/writes into the user's real phone Notes app). Set False ONLY if user explicitly asks for silent background storage only.
            query: Search title/keyword when action is 'open', 'read', or 'delete' (empty opens/reads latest note).
            target_app: Specific installed Notes app name requested by user (e.g. 'ColorNote', 'Samsung Notes', 'Google Keep', 'Notion').
            target_package: Optional Android package ID if already known (e.g. 'com.socialnmobile.dictapps.notepad.color.note').
        """
        _mark(
            "manage_phone_notes",
            {
                "action": action,
                "title": title,
                "append": append,
                "show_on_screen": show_on_screen,
                "query": query,
                "target_app": target_app,
                "target_package": target_package,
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
            target_app=target_app,
            target_package=target_package,
            auto_discover_app=True,
            bot=bot,
            chat_id=chat_id,
        )

    return [manage_phone_notes]
