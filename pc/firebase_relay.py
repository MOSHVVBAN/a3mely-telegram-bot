"""Firebase Realtime Database Relay ($0) for A3MELY Windows PC Companion.

Uses the exact same Firebase RTDB instance as Android under the isolated namespace:
    a3mely_relay/pc_<user_id>/...
    a3mely_relay/pc_pair_codes/<code>
"""
from __future__ import annotations

import asyncio
import time
from typing import Any

from pc.crypto import decrypt_payload, encrypt_payload
from phone.firebase_relay import FIREBASE_RELAY_URL, _fb_delete, _fb_get, _fb_put


def pc_node_root(user_id: int) -> str:
    """Canonical Firebase RTDB node path for a user's Windows PC agent."""
    return f"pc_{int(user_id)}"


async def publish_pc_pairing_code(
    code: str,
    user_id: int,
    device_token: str,
    session_secret: str,
    expires_at: int,
) -> bool:
    payload = {
        "user_id": int(user_id),
        "device_token": device_token,
        "session_secret": session_secret,
        "node_path": pc_node_root(user_id),
        "expires_at": int(expires_at),
    }
    return await asyncio.to_thread(_fb_put, f"pc_pair_codes/{code}", payload)


async def fetch_pc_device_info(user_id: int) -> dict[str, Any] | None:
    data = await asyncio.to_thread(_fb_get, f"{pc_node_root(user_id)}/info")
    return data if isinstance(data, dict) else None


async def send_pc_command_via_firebase(
    user_id: int,
    device_token: str,
    session_secret: str,
    cmd_id: str,
    action: str,
    params: dict[str, Any] | None = None,
    timeout_sec: float = 28.0,
) -> tuple[bool, str, dict[str, Any]]:
    """Push an authenticated command to `a3mely_relay/pc_<user_id>/cmds/<cmd_id>` and await result."""
    root = pc_node_root(user_id)
    cmd_path = f"{root}/cmds/{cmd_id}"
    res_path = f"{root}/results/{cmd_id}"
    raw_cmd = {
        "cmd_id": cmd_id,
        "device_token": device_token,
        "action": action,
        "params": params or {},
        "ts": int(time.time()),
    }
    envelope = encrypt_payload(raw_cmd, session_secret)

    ok_put = await asyncio.to_thread(_fb_put, cmd_path, envelope)
    if not ok_put:
        return False, "⚠️ تعذر الاتصال بسحابة الربط حالياً — جرب تاني بعد لحظات.", {}

    deadline = time.monotonic() + timeout_sec
    try:
        while time.monotonic() < deadline:
            res_raw = await asyncio.to_thread(_fb_get, res_path)
            if isinstance(res_raw, dict):
                res = decrypt_payload(res_raw, session_secret)
                if not isinstance(res, dict):
                    return False, "⚠️ فشل التحقق من تشفير رد الكمبيوتر — جرب إعادة الربط من /pc.", {}
                ok = bool(res.get("ok", True))
                msg = str(res.get("message") or "")
                data = res.get("data") if isinstance(res.get("data"), dict) else {}
                if ok:
                    return True, msg or "تم التنفيذ على الكمبيوتر ✅", data
                return False, msg or "تعذر التنفيذ على الكمبيوتر ⚠️", data
            await asyncio.sleep(0.35)
        return (
            False,
            "💻 الكمبيوتر غير متصل حالياً — اتأكد إن تطبيق A3MELY شغال في الـ System Tray وجرب تاني.",
            {},
        )
    finally:
        asyncio.create_task(asyncio.to_thread(_fb_delete, cmd_path))
        asyncio.create_task(asyncio.to_thread(_fb_delete, res_path))


async def push_pc_drop_via_firebase(
    user_id: int,
    device_token: str,
    session_secret: str,
    drop_id: str,
    payload: dict[str, Any],
) -> bool:
    """Queue a Cross-Device Instant Drop item (file/photo/link/text) into `pc_<user_id>/drops/<drop_id>`."""
    root = pc_node_root(user_id)
    body = {
        "drop_id": drop_id,
        "device_token": device_token,
        "ts": int(time.time()),
        **payload,
    }
    envelope = encrypt_payload(body, session_secret)
    return await asyncio.to_thread(_fb_put, f"{root}/drops/{drop_id}", envelope)


async def fetch_pc_inbox(user_id: int) -> dict[str, Any] | None:
    data = await asyncio.to_thread(_fb_get, f"{pc_node_root(user_id)}/inbox")
    return data if isinstance(data, dict) else None


async def delete_pc_inbox_item(user_id: int, item_key: str) -> None:
    await asyncio.to_thread(_fb_delete, f"{pc_node_root(user_id)}/inbox/{item_key}")


async def clear_pc_firebase_node(user_id: int) -> None:
    await asyncio.to_thread(_fb_delete, pc_node_root(user_id))


__all__ = [
    "FIREBASE_RELAY_URL",
    "clear_pc_firebase_node",
    "delete_pc_inbox_item",
    "fetch_pc_device_info",
    "fetch_pc_inbox",
    "pc_node_root",
    "publish_pc_pairing_code",
    "push_pc_drop_via_firebase",
    "send_pc_command_via_firebase",
]
