"""Proactive one-time Telegram update notifier for Windows PC Companion (mirrors Android notifier)."""
from __future__ import annotations

import logging
from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from pc.pc_bridge import LATEST_PC_AGENT_VERSION, get_available_pc_exe_info, get_paired_pc

# Track (user_id, latest_ver) already notified in this server process so we never spam
_NOTIFIED_PC_VERSIONS: set[tuple[int, int]] = set()


async def maybe_notify_pc_update(bot: Bot, user_id: int) -> bool:
    """Send a single proactive Telegram alert when a paired PC is on an older agent version."""
    try:
        exe_info = get_available_pc_exe_info()
        if not exe_info.get("is_valid_binary"):
            return False
        latest_ver = int(exe_info.get("version_code") or LATEST_PC_AGENT_VERSION)
        key = (int(user_id), latest_ver)
        if key in _NOTIFIED_PC_VERSIONS:
            return False

        dev = await get_paired_pc(user_id)
        if not dev or not dev.get("online"):
            return False
        installed_ver = int(dev.get("agent_version") or 0)
        if installed_ver <= 0 or installed_ver >= latest_ver:
            _NOTIFIED_PC_VERSIONS.add(key)
            return False

        _NOTIFIED_PC_VERSIONS.add(key)
        ver_name = str(exe_info.get("version_name") or "1.8")
        kb = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=f"⬆️ تحديث تطبيق الكمبيوتر تلقائياً (v{ver_name})",
                        callback_data="pc:self_update",
                    )
                ]
            ]
        )
        await bot.send_message(
            chat_id=user_id,
            text=(
                f"💻 <b>يتوفر تحديث جديد لتطبيق اعملي للكمبيوتر (v{ver_name})!</b>\n"
                f"جهازك <b>{dev.get('device_name', 'PC')}</b> شغال على نسخة أقدم — "
                "اضغط الزرار تحت للتحديث التلقائي بضغطة واحدة بدون حذف التطبيق 👇"
            ),
            reply_markup=kb,
            parse_mode="HTML",
        )
        return True
    except Exception:
        logging.debug("Proactive PC update notification skipped for %s", user_id, exc_info=True)
        return False
