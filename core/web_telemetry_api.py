"""FastAPI router (`/api/web/flags`, `/api/web/telemetry*`) for Feature Flags & Telemetry."""
from __future__ import annotations

import os
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from core.web_security import client_ip, enforce_rate_limit, optional_authenticated_user, require_authenticated_user


class TelemetryBatchRequest(BaseModel):
    events: list[dict[str, Any]] = []


class FlagToggleRequest(BaseModel):
    key: str
    enabled: bool = True


async def _is_admin_user(user_id: int) -> bool:
    raw = os.getenv("OWNER_USER_ID", "") + "," + os.getenv("ADMIN_USER_IDS", "")
    ids = {int(x.strip()) for x in raw.split(",") if x.strip().isdigit()}
    if int(user_id) in ids:
        return True
    try:
        from core.web_auth import is_immutable_admin_uid

        if is_immutable_admin_uid(int(user_id)):
            return True
    except Exception:
        pass
    try:
        from features.owner_bridge import is_verified_owner_async

        return bool(await is_verified_owner_async(int(user_id), None))
    except Exception:
        return False


def build_web_telemetry_router() -> APIRouter:
    router = APIRouter(prefix="/api/web", tags=["web-telemetry"])

    @router.get("/flags")
    async def get_flags() -> dict[str, Any]:
        from core.web_telemetry import get_feature_flags

        return {"ok": True, "flags": get_feature_flags()}

    @router.post("/telemetry")
    async def post_telemetry(req: TelemetryBatchRequest, request: Request) -> dict[str, Any]:
        uid = optional_authenticated_user(request) or 0
        enforce_rate_limit(f"tel:{client_ip(request)}:{uid}", max_hits=40, window_sec=60)
        from core.web_telemetry import record_telemetry_batch

        saved = record_telemetry_batch(uid, req.events)
        return {"ok": True, "saved": saved}

    @router.get("/telemetry/admin")
    async def telemetry_admin(request: Request) -> dict[str, Any]:
        uid = require_authenticated_user(request)
        enforce_rate_limit(f"tel_adm:{uid}", max_hits=30, window_sec=60)
        if not await _is_admin_user(uid):
            raise HTTPException(status_code=403, detail="Admin access required")
        from core.web_auth import IMMUTABLE_ADMIN_EMAIL
        from core.web_telemetry import get_telemetry_summary

        return {"ok": True, "admin_email": IMMUTABLE_ADMIN_EMAIL, **get_telemetry_summary()}

    @router.post("/telemetry/flag")
    async def toggle_flag(req: FlagToggleRequest, request: Request) -> dict[str, Any]:
        uid = require_authenticated_user(request)
        enforce_rate_limit(f"tel_flg:{uid}", max_hits=30, window_sec=60)
        if not await _is_admin_user(uid):
            raise HTTPException(status_code=403, detail="Admin access required")
        from core.web_telemetry import set_feature_flag

        ok = set_feature_flag(req.key, req.enabled)
        return {"ok": ok}

    @router.post("/telemetry/errors/clear")
    async def clear_errors(request: Request) -> dict[str, Any]:
        uid = require_authenticated_user(request)
        enforce_rate_limit(f"tel_clr:{uid}", max_hits=10, window_sec=60)
        if not await _is_admin_user(uid):
            raise HTTPException(status_code=403, detail="Admin access required")
        from core.web_telemetry import clear_telemetry_errors

        cleared = clear_telemetry_errors()
        return {"ok": True, "cleared": cleared}

    return router
