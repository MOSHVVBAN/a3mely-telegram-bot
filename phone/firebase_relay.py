"""Modular Firebase Realtime Database Relay for A3MELY Android Companion.

Allows the Hugging Face Space to be 100% PRIVATE while maintaining real-time,
high-throughput communication with paired Android devices via Firebase RTDB REST API.
"""
import asyncio
import logging
import os
import time
import requests
from requests.adapters import HTTPAdapter

FIREBASE_RELAY_URL = os.getenv(
    "FIREBASE_RELAY_URL",
    "https://zatona-503dc49d-default-rtdb.firebaseio.com/a3mely_relay",
).rstrip("/")

# Persistent HTTP keep-alive session pool — eliminates repeated TCP+TLS handshakes (~80-200ms/call)
_FB_SESSION = requests.Session()
_FB_ADAPTER = HTTPAdapter(pool_connections=16, pool_maxsize=32)
_FB_SESSION.mount("https://", _FB_ADAPTER)
_FB_SESSION.mount("http://", _FB_ADAPTER)


def _fb_put(path: str, data: dict) -> bool:
    try:
        r = _FB_SESSION.put(f"{FIREBASE_RELAY_URL}/{path}.json", json=data, timeout=8)
        return r.ok
    except Exception:
        logging.debug("Firebase PUT failed for %s", path, exc_info=True)
        return False


def _fb_get(path: str):
    try:
        r = _FB_SESSION.get(f"{FIREBASE_RELAY_URL}/{path}.json", timeout=8)
        if r.ok:
            return r.json()
    except Exception:
        logging.debug("Firebase GET failed for %s", path, exc_info=True)
    return None


def _fb_delete(path: str) -> None:
    try:
        _FB_SESSION.delete(f"{FIREBASE_RELAY_URL}/{path}.json", timeout=6)
    except Exception:
        pass


async def publish_pairing_code_to_firebase(
    code: str, user_id: int, device_token: str, expires_at: int
) -> bool:
    payload = {
        "user_id": user_id,
        "device_token": device_token,
        "expires_at": expires_at,
    }
    return await asyncio.to_thread(_fb_put, f"pair_codes/{code}", payload)


async def fetch_firebase_device_info(device_token: str) -> dict | None:
    data = await asyncio.to_thread(_fb_get, f"devices/{device_token}/info")
    return data if isinstance(data, dict) else None


async def send_command_via_firebase(
    device_token: str,
    cmd_id: str,
    action: str,
    params: dict,
    timeout_sec: float = 22.0,
) -> tuple[bool, str]:
    """Push command to Firebase RTDB and await real-time execution result from phone."""
    cmd_path = f"devices/{device_token}/cmds/{cmd_id}"
    res_path = f"devices/{device_token}/results/{cmd_id}"
    payload = {"cmd_id": cmd_id, "action": action, "params": params or {}, "ts": int(time.time())}

    t_put = time.monotonic()
    ok_put = await asyncio.to_thread(_fb_put, cmd_path, payload)
    dispatch_ms = int((time.monotonic() - t_put) * 1000)
    if not ok_put:
        return False, "⚠️ تعذر الاتصال حالياً — جرب تاني بعد لحظات."

    t0 = time.monotonic()
    deadline = t0 + timeout_sec
    try:
        while time.monotonic() < deadline:
            res = await asyncio.to_thread(_fb_get, res_path)
            if isinstance(res, dict):
                from core.voice_call_trace import record_device_relay_timing
                record_device_relay_timing(dispatch_ms, int((time.monotonic() - t0) * 1000), transport="firebase_phone")
                ok = bool(res.get("ok", True))
                msg = str(res.get("message") or "")
                if ok:
                    return True, msg or "تم التنفيذ على الموبايل ✅"
                return False, msg or "تعذر التنفيذ على الموبايل ⚠️"
            elapsed = time.monotonic() - t0
            await asyncio.sleep(0.025 if elapsed < 1.2 else (0.055 if elapsed < 4.0 else 0.10))
        return False, "📴 موبايلك مش متصل حالياً — افتح تطبيق A3MELY | اعملي على الموبايل وجرب تاني."
    finally:
        asyncio.create_task(asyncio.to_thread(_fb_delete, cmd_path))
        asyncio.create_task(asyncio.to_thread(_fb_delete, res_path))
