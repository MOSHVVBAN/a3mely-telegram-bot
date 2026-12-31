"""Firebase Realtime Database Relay ($0) for A3MELY Windows PC Companion.

Uses the exact same Firebase RTDB instance & security rules as Android:
    a3mely_relay/pair_codes/<6-digit-code>       (with device_type='pc')
    a3mely_relay/devices/<pc_device_token>/...   (token format: pc_<user_id>_<random>)
"""
from __future__ import annotations

import asyncio
import time
from typing import Any

from pc.crypto import decrypt_payload, encrypt_payload
from phone.firebase_relay import FIREBASE_RELAY_URL, _fb_delete, _fb_get, _fb_put


def pc_node_root(device_token: str) -> str:
    """Canonical Firebase RTDB node path for a paired PC device token."""
    return f"devices/{device_token.strip()}"


async def publish_pc_pairing_code(
    code: str,
    user_id: int,
    device_token: str,
    session_secret: str,
    expires_at: int,
    *,
    is_ticket: bool = False,
) -> bool:
    payload = {
        "user_id": int(user_id),
        "device_token": device_token,
        "session_secret": session_secret,
        "device_type": "pc",
        "node_path": pc_node_root(device_token),
        "expires_at": int(expires_at),
    }
    fb_path = f"pair_tickets/{code}" if is_ticket else f"pair_codes/{code}"
    return await asyncio.to_thread(_fb_put, fb_path, payload)


async def fetch_pc_device_info(device_token: str) -> dict[str, Any] | None:
    if not device_token:
        return None
    data = await asyncio.to_thread(_fb_get, f"{pc_node_root(device_token)}/info")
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
    """Push an authenticated command to `devices/<pc_device_token>/cmds/<cmd_id>` and await result."""
    root = pc_node_root(device_token)
    cmd_path = f"{root}/cmds/{cmd_id}"
    res_path = f"{root}/results/{cmd_id}"
    raw_cmd = {
        "cmd_id": cmd_id,
        "user_id": int(user_id),
        "device_token": device_token,
        "action": action,
        "params": params or {},
        "ts": int(time.time()),
    }
    envelope = encrypt_payload(raw_cmd, session_secret)

    t_put = time.monotonic()
    ok_put = await asyncio.to_thread(_fb_put, cmd_path, envelope)
    dispatch_ms = int((time.monotonic() - t_put) * 1000)
    if not ok_put:
        return False, "⚠️ تعذر الاتصال بسحابة الربط حالياً — جرب تاني بعد لحظات.", {}

    t0 = time.monotonic()
    deadline = t0 + timeout_sec
    try:
        while time.monotonic() < deadline:
            res_raw = await asyncio.to_thread(_fb_get, res_path)
            if isinstance(res_raw, dict):
                from core.voice_call_trace import record_device_relay_timing
                record_device_relay_timing(dispatch_ms, int((time.monotonic() - t0) * 1000), transport="firebase_pc")
                res = decrypt_payload(res_raw, session_secret)
                if not isinstance(res, dict):
                    return False, "⚠️ فشل التحقق من تشفير رد الكمبيوتر — جرب إعادة الربط من /pc.", {}
                ok = bool(res.get("ok", True))
                msg = str(res.get("message") or "")
                data = res.get("data") if isinstance(res.get("data"), dict) else {}
                if ok:
                    return True, msg or "تم التنفيذ على الكمبيوتر ✅", data
                return False, msg or "تعذر التنفيذ على الكمبيوتر ⚠️", data
            elapsed = time.monotonic() - t0
            await asyncio.sleep(0.025 if elapsed < 1.2 else (0.06 if elapsed < 4.0 else 0.12))
        return (
            False,
            "💻 الكمبيوتر غير متصل حالياً — اتأكد إن تطبيق اعملي شغال على الكمبيوتر وجرب تاني.",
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
    """Queue a Cross-Device Instant Drop item (file/photo/link/text) into `devices/<tok>/drops/<drop_id>`."""
    root = pc_node_root(device_token)
    body = {
        "drop_id": drop_id,
        "user_id": int(user_id),
        "device_token": device_token,
        "ts": int(time.time()),
        **payload,
    }
    envelope = encrypt_payload(body, session_secret)
    return await asyncio.to_thread(_fb_put, f"{root}/drops/{drop_id}", envelope)


async def fetch_pc_inbox(device_token: str) -> dict[str, Any] | None:
    if not device_token:
        return None
    data = await asyncio.to_thread(_fb_get, f"{pc_node_root(device_token)}/inbox")
    return data if isinstance(data, dict) else None


async def delete_pc_inbox_item(device_token: str, item_key: str) -> None:
    if not device_token:
        return
    await asyncio.to_thread(_fb_delete, f"{pc_node_root(device_token)}/inbox/{item_key}")


async def clear_pc_firebase_node(device_token: str) -> None:
    if not device_token:
        return
    await asyncio.to_thread(_fb_delete, pc_node_root(device_token))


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
