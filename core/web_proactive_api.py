"""FastAPI router (`/api/web/proactive/*`) for Proactive Daily Digest, Follow-Ups & Browser Push Alerts."""
from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel

from core.web_security import enforce_rate_limit, require_authenticated_user


class AckRequest(BaseModel):
    alert_id: int = 0


class DigestPrefsRequest(BaseModel):
    enabled: bool = True
    time_hhmm: str = "08:00"
    tz_name: str = "Africa/Cairo"


def build_web_proactive_router() -> APIRouter:
    router = APIRouter(prefix="/api/web/proactive", tags=["web-proactive"])

    @router.get("/alerts")
    async def get_alerts(request: Request) -> dict[str, Any]:
        auth_uid = require_authenticated_user(request)
        enforce_rate_limit(f"palerts:{auth_uid}", max_hits=30, window_sec=60)
        from features.proactive_alerts_store import evaluate_user_proactive_triggers, list_pending_alerts

        try:
            await asyncio.to_thread(evaluate_user_proactive_triggers, auth_uid)
        except Exception:
            pass
        return {"ok": True, "alerts": list_pending_alerts(auth_uid)}

    @router.post("/alerts/ack")
    async def ack_alert_route(req: AckRequest, request: Request) -> dict[str, Any]:
        auth_uid = require_authenticated_user(request)
        enforce_rate_limit(f"pack:{auth_uid}", max_hits=40, window_sec=60)
        from features.proactive_alerts_store import ack_alert

        return {"ok": ack_alert(auth_uid, req.alert_id) if req.alert_id else False}

    @router.get("/digest")
    async def get_digest(request: Request) -> dict[str, Any]:
        auth_uid = require_authenticated_user(request)
        from features.proactive_alerts_store import get_digest_prefs

        return {"ok": True, "prefs": get_digest_prefs(auth_uid)}

    @router.post("/digest")
    async def set_digest(req: DigestPrefsRequest, request: Request) -> dict[str, Any]:
        auth_uid = require_authenticated_user(request)
        enforce_rate_limit(f"pdig:{auth_uid}", max_hits=20, window_sec=60)
        from features.proactive_alerts_store import save_digest_prefs

        prefs = save_digest_prefs(auth_uid, enabled=req.enabled, time_hhmm=req.time_hhmm, tz_name=req.tz_name)
        return {"ok": True, "prefs": prefs}

    @router.post("/test-push")
    async def test_device_push(request: Request) -> dict[str, Any]:
        auth_uid = require_authenticated_user(request)
        enforce_rate_limit(f"ptest:{auth_uid}", max_hits=10, window_sec=60)
        from features.device_push_notifier import dispatch_device_push_notification

        sent = await dispatch_device_push_notification(
            auth_uid,
            "A3MELY | اعملي",
            "إشعارات الخلفية شغّالة تمام — هتوصلك على موبايلك واللاب حتى لو الموقع مقفول.",
        )
        return {"ok": True, "sent": sent}

    return router
