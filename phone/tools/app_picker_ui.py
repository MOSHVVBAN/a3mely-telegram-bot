"""One-Tap Telegram Inline App Picker & Zero-API Auto-Resume for A3MELY.

When Universal App Discovery finds 2+ suitable installed apps on the user's phone
(e.g., Samsung Notes & ColorNote, or Spotify & YouTube Music), this module:
  1. Persists the paused intent (`save_note`, `open_note`, `open_app`, `pick_only`) in
     SQLite `pending_app_choices` with a 30-minute TTL.
  2. Sends clean 1-tap Telegram InlineKeyboard buttons (`apick:<choice_id>:<idx>`).
  3. On button tap, permanently saves the user's preferred app for that category AND
     immediately executes the paused action at $0 LLM cost!
"""
from __future__ import annotations

import json
import logging
import secrets
import time

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from core.db import get_db

APP_PICKER_TTL_SEC = 1800  # 30 minutes
MAX_PICKER_BUTTONS = 6


async def init_pending_app_choices_table() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS pending_app_choices (
            choice_id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL,
            chat_id INTEGER NOT NULL,
            category TEXT NOT NULL,
            action_type TEXT NOT NULL,
            payload_json TEXT NOT NULL,
            apps_json TEXT NOT NULL,
            created_at INTEGER NOT NULL
        )
        """
    )
    await db.commit()


def _normalize_picker_apps(apps: list[dict]) -> list[dict]:
    cleaned: list[dict] = []
    seen_pkgs: set[str] = set()
    for app in apps or []:
        pkg = str(app.get("package") or "").strip()
        lbl = str(app.get("label") or pkg).strip()
        if not pkg or pkg in seen_pkgs:
            continue
        seen_pkgs.add(pkg)
        cleaned.append({"label": lbl[:40], "package": pkg})
        if len(cleaned) >= MAX_PICKER_BUTTONS:
            break
    return cleaned


def _build_picker_keyboard(choice_id: str, apps: list[dict]) -> InlineKeyboardMarkup:
    rows: list[list[InlineKeyboardButton]] = []
    row: list[InlineKeyboardButton] = []
    for idx, app in enumerate(apps):
        label = str(app.get("label") or app.get("package") or f"App {idx + 1}").strip()
        btn = InlineKeyboardButton(
            text=f"📱 {label[:28]}",
            callback_data=f"apick:{choice_id}:{idx}",
        )
        row.append(btn)
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def send_app_picker_keyboard(
    bot,
    user_id: int,
    chat_id: int,
    category: str,
    action_type: str,
    payload: dict,
    apps: list[dict],
) -> tuple[bool, str]:
    """Store pending action + send 1-tap Telegram inline app buttons. Returns `(sent_ok, choice_id)`."""
    clean_apps = _normalize_picker_apps(apps)
    if not clean_apps:
        return False, ""

    await init_pending_app_choices_table()
    db = await get_db()
    now_ts = int(time.time())
    cutoff = now_ts - APP_PICKER_TTL_SEC
    await db.execute("DELETE FROM pending_app_choices WHERE created_at < ?", (cutoff,))

    choice_id = secrets.token_hex(4)
    target_chat = int(chat_id or user_id)
    await db.execute(
        """
        INSERT INTO pending_app_choices
            (choice_id, user_id, chat_id, category, action_type, payload_json, apps_json, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            choice_id,
            int(user_id),
            target_chat,
            (category or "general").strip().lower(),
            (action_type or "pick_only").strip().lower(),
            json.dumps(payload or {}, ensure_ascii=False),
            json.dumps(clean_apps, ensure_ascii=False),
            now_ts,
        ),
    )
    await db.commit()

    if bot is None or not target_chat:
        return False, choice_id

    kb = _build_picker_keyboard(choice_id, clean_apps)
    prompt_text = (
        "📱 لقيت أكتر من تطبيق مناسب على موبايلك — اضغط على التطبيق اللي تحب أستخدمه "
        "وهحفظ اختيارك للمرات الجاية تلقائياً:"
    )
    try:
        await bot.send_message(chat_id=target_chat, text=prompt_text, reply_markup=kb)
        return True, choice_id
    except Exception as exc:
        logging.warning("send_app_picker_keyboard send_message failed: %s", exc)
        return False, choice_id


async def handle_app_picker_callback(user_id: int, callback_data: str) -> tuple[bool, str]:
    """Process `apick:<choice_id>:<idx>` tap: save preference + auto-resume paused action at $0."""
    parts = (callback_data or "").strip().split(":")
    if len(parts) != 3 or parts[0] != "apick" or not parts[2].isdigit():
        return False, "⚠️ طلب اختيار التطبيق غير صالح."

    choice_id = parts[1].strip()
    idx = int(parts[2])

    await init_pending_app_choices_table()
    db = await get_db()
    row = await (
        await db.execute(
            """
            SELECT choice_id, user_id, chat_id, category, action_type, payload_json, apps_json, created_at
            FROM pending_app_choices
            WHERE choice_id = ?
            """,
            (choice_id,),
        )
    ).fetchone()

    if not row:
        return False, "⚠️ الاختيار ده انتهت صلاحيته أو تم تنفيذه بالفعل — ابعتلي طلبك تاني وهظبطهولك فوراً."

    if int(row["user_id"]) != int(user_id):
        return False, "⚠️ الاختيار ده خاص بمستخدم آخر."

    now_ts = int(time.time())
    if (now_ts - int(row["created_at"] or 0)) > APP_PICKER_TTL_SEC:
        await db.execute("DELETE FROM pending_app_choices WHERE choice_id = ?", (choice_id,))
        await db.commit()
        return False, "⚠️ انتهت صلاحية أزرار الاختيار — ابعتلي طلبك تاني وهبعتلك أزرار جديدة فوراً."

    try:
        apps = json.loads(row["apps_json"] or "[]")
        payload = json.loads(row["payload_json"] or "{}")
    except Exception:
        apps, payload = [], {}

    if not isinstance(apps, list) or idx < 0 or idx >= len(apps):
        return False, "⚠️ اختيار التطبيق غير موجود."

    chosen = apps[idx]
    chosen_label = str(chosen.get("label") or chosen.get("package") or "").strip()
    chosen_pkg = str(chosen.get("package") or "").strip()
    category = str(row["category"] or "general").strip().lower()
    action_type = str(row["action_type"] or "pick_only").strip().lower()

    # Consume row so double-taps cannot re-trigger the action
    await db.execute("DELETE FROM pending_app_choices WHERE choice_id = ?", (choice_id,))
    await db.commit()

    # Permanently remember user's preference for this category + app alias
    from phone.tools.app_discovery import set_preferred_app
    from phone.tools.apps_and_sites import save_learned_app

    if chosen_pkg:
        await set_preferred_app(user_id, category, chosen_label or chosen_pkg, chosen_pkg)
        if chosen_label:
            await save_learned_app(chosen_label, chosen_pkg)

    header = f"✅ اخترت «{chosen_label}» وحفظته كتطبيقك المفضل!"

    if action_type == "save_note":
        from phone.phone_notes import execute_phone_note_action

        res = await execute_phone_note_action(
            user_id=user_id,
            action=str(payload.get("action") or "save"),
            title=str(payload.get("title") or ""),
            content=str(payload.get("content") or ""),
            append=bool(payload.get("append", False)),
            show_on_screen=True,
            target_app=chosen_label,
            target_package=chosen_pkg,
            auto_discover_app=False,
        )
        return True, f"{header}\n{res}"

    if action_type == "open_note":
        from phone.phone_notes import execute_phone_note_action

        res = await execute_phone_note_action(
            user_id=user_id,
            action="open",
            query=str(payload.get("query") or ""),
            title=str(payload.get("title") or ""),
            content=str(payload.get("content") or ""),
            show_on_screen=True,
            target_app=chosen_label,
            target_package=chosen_pkg,
            auto_discover_app=False,
        )
        return True, f"{header}\n{res}"

    if action_type == "open_app":
        import phone.android_tools as _at

        ok, msg = await _at.send_command_to_phone(
            user_id,
            "open_app",
            {"package": chosen_pkg, "label": chosen_label},
        )
        status_line = f"📱 {msg}" if ok else f"⚠️ {msg}"
        return True, f"{header}\n{status_line}"

    return True, header
