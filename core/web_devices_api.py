"""FastAPI router (`/api/web/devices/*`) for Telegram-free PC & Android device pairing.

Allows any Web App user (including Email+Password or guest sessions who never used
Telegram) to inspect live device status, download the Windows PC Agent (.exe) or
Android Companion (.apk), and generate 6-digit Firebase pairing codes directly.
"""
from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from core.web_security import client_ip, enforce_rate_limit, require_authenticated_user

logger = logging.getLogger("a3mely.web_devices")

PC_DOWNLOAD_PATH = "/download/a3mely-pc-agent.exe"
APK_DOWNLOAD_PATH = "/download/a3mely-companion.apk"


class PairDeviceRequest(BaseModel):
    device: str = "pc"
    device_type: str = ""
    force_new: bool = False
    auto_ticket: bool = False


def build_web_devices_router() -> APIRouter:
    router = APIRouter(prefix="/api/web/devices", tags=["web-devices"])

    @router.get("/status")
    async def devices_status(request: Request) -> dict[str, Any]:
        auth_uid = require_authenticated_user(request)
        try:
            from pc.device_orchestrator import get_devices_availability

            avail = await get_devices_availability(auth_uid)
        except Exception as exc:
            logger.warning("web devices status error: %s", exc)
            avail = {
                "pc_paired": False,
                "pc_online": False,
                "pc_name": "الكمبيوتر",
                "phone_paired": False,
                "phone_online": False,
                "phone_name": "الموبايل",
            }
        return {
            "ok": True,
            "devices": avail,
            "downloads": {
                "pc": PC_DOWNLOAD_PATH,
                "phone": APK_DOWNLOAD_PATH,
            },
        }

    @router.post("/pair")
    async def create_device_pair_code(req: PairDeviceRequest, request: Request) -> dict[str, Any]:
        auth_uid = require_authenticated_user(request)
        enforce_rate_limit(f"web_pair:{client_ip(request)}:{auth_uid}", max_hits=15, window_sec=60)
        dev = (req.device_type or req.device or "pc").strip().lower()
        if dev not in ("pc", "phone"):
            raise HTTPException(status_code=400, detail="Unsupported device type")

        try:
            if dev == "pc":
                from pc.pc_bridge import create_pc_pairing_code

                code = await create_pc_pairing_code(
                    auth_uid,
                    force_new=bool(req.force_new),
                    high_entropy_ticket=bool(req.auto_ticket),
                )
                return {
                    "ok": True,
                    "device": "pc",
                    "code": code,
                    "expires_in": 90 if req.auto_ticket else 300,
                    "download_path": PC_DOWNLOAD_PATH,
                }
            from phone.android_bridge import create_pairing_code

            code = await create_pairing_code(auth_uid, force_new=bool(req.force_new))
            return {
                "ok": True,
                "device": "phone",
                "code": code,
                "expires_in": 600,
                "download_path": APK_DOWNLOAD_PATH,
            }
        except Exception as exc:
            logger.warning("web devices pair error (%s): %s", dev, exc)
            raise HTTPException(status_code=500, detail="تعذر إنشاء كود الربط حالياً")

    return router
