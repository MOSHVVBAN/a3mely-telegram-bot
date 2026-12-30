"""Background Native OS Push Notifier for Paired Android Phone & Windows PC.

Delivers proactive alerts (reminders, morning briefings, monitors, admin alerts)
directly to the user's paired Android phone (`notify` via BridgeService) and
Windows laptop (`copilot_popup` via Tauri Tray Toast) even when the web app
or browser is completely closed.
"""
from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any

logger = logging.getLogger("a3mely.device_push")


async def dispatch_device_push_notification(
    user_id: int,
    title: str,
    body: str,
) -> dict[str, bool]:
    """Push a native OS notification to the user's paired Windows PC and Android phone."""
    uid = int(user_id or 0)
    clean_title = (title or "A3MELY | اعملي").strip()[:90]
    clean_body = (body or "").strip()[:280]
    sent = {"pc": False, "phone": False}
    if not uid or not clean_body:
        return sent

    async def _push_pc() -> bool:
        try:
            from pc.pc_bridge import get_paired_pc, send_command_to_pc

            pc = await get_paired_pc(uid)
            if not pc or not pc.get("device_token") or int(pc.get("last_seen") or 0) <= 0:
                return False
            ok, _msg, _data = await send_command_to_pc(
                uid,
                "copilot_popup",
                {"title": clean_title, "summary": clean_body, "copy_text": "", "auto_copy": False},
                timeout_sec=6.0,
            )
            return bool(ok)
        except Exception as exc:
            logger.debug("PC push notify skipped for %s: %s", uid, exc)
            return False

    async def _push_phone() -> bool:
        try:
            from phone.android_bridge import get_paired_device, send_command_to_phone

            ph = await get_paired_device(uid)
            if not ph or not ph.get("device_token") or int(ph.get("last_seen") or 0) <= 0:
                return False
            ok, _msg = await send_command_to_phone(
                uid,
                "notify",
                {"title": clean_title, "body": clean_body},
                timeout_sec=6.0,
            )
            return bool(ok)
        except Exception as exc:
            logger.debug("Phone push notify skipped for %s: %s", uid, exc)
            return False

    pc_ok, ph_ok = await asyncio.gather(_push_pc(), _push_phone(), return_exceptions=True)
    sent["pc"] = pc_ok is True
    sent["phone"] = ph_ok is True
    return sent


def schedule_device_push_notification(user_id: int, title: str, body: str) -> None:
    """Fire-and-forget wrapper safe to call from both sync worker threads and async loops."""
    try:
        loop = asyncio.get_running_loop()
        loop.create_task(dispatch_device_push_notification(user_id, title, body))
        return
    except RuntimeError:
        pass

    def _runner() -> None:
        try:
            asyncio.run(dispatch_device_push_notification(user_id, title, body))
        except Exception:
            pass

    threading.Thread(target=_runner, daemon=True, name="a3mely-device-push").start()
