"""FastAPI router (`/api/web/flags`, `/api/web/admin/*`, `/api/web/telemetry*`) for Admin Identity, Feature Flags & Telemetry."""
from __future__ import annotations

from typing import Any

import asyncio
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from core.admin_identity import (
    claim_primary_admin_once,
    get_admin_status_for_uid,
    require_admin_user,
)
from core.web_security import (
    client_ip,
    enforce_rate_limit,
    optional_authenticated_user,
    require_authenticated_user,
)


class TelemetryBatchRequest(BaseModel):
    events: list[dict[str, Any]] = []


class FlagToggleRequest(BaseModel):
    key: str
    enabled: bool = True


class AdminClaimRequest(BaseModel):
    secret: str = ""


def build_web_telemetry_router() -> APIRouter:
    router = APIRouter(prefix="/api/web", tags=["web-telemetry"])

    @router.get("/flags")
    async def get_flags() -> dict[str, Any]:
        from core.web_telemetry import get_feature_flags

        return {"ok": True, "flags": get_feature_flags()}

    @router.get("/admin/me")
    async def admin_me(request: Request) -> dict[str, Any]:
        uid = require_authenticated_user(request)
        enforce_rate_limit(f"adm_me:{uid}", max_hits=60, window_sec=60)
        return get_admin_status_for_uid(uid)

    @router.post("/admin/claim")
    async def admin_claim(req: AdminClaimRequest, request: Request) -> dict[str, Any]:
        uid = require_authenticated_user(request)
        enforce_rate_limit(f"adm_claim:{client_ip(request)}:{uid}", max_hits=10, window_sec=300)
        ok, message = claim_primary_admin_once(uid, secret=req.secret)
        if not ok:
            raise HTTPException(status_code=403, detail=message)
        return {**get_admin_status_for_uid(uid), "message": message}

    @router.post("/telemetry")
    async def post_telemetry(req: TelemetryBatchRequest, request: Request) -> dict[str, Any]:
        uid = optional_authenticated_user(request) or 0
        enforce_rate_limit(f"tel:{client_ip(request)}:{uid}", max_hits=40, window_sec=60)
        from core.web_telemetry import record_telemetry_batch

        saved = record_telemetry_batch(uid, req.events)
        return {"ok": True, "saved": saved}

    @router.get("/telemetry/admin")
    async def telemetry_admin(request: Request) -> dict[str, Any]:
        uid = require_admin_user(request)
        enforce_rate_limit(f"tel_adm:{uid}", max_hits=30, window_sec=60)
        from core.web_auth import IMMUTABLE_ADMIN_EMAIL
        from core.web_telemetry import get_telemetry_summary

        return {"ok": True, "admin_uid": uid, "admin_email": IMMUTABLE_ADMIN_EMAIL, **get_telemetry_summary()}

    @router.post("/telemetry/flag")
    async def toggle_flag(req: FlagToggleRequest, request: Request) -> dict[str, Any]:
        uid = require_admin_user(request)
        enforce_rate_limit(f"tel_flg:{uid}", max_hits=30, window_sec=60)
        from core.web_telemetry import set_feature_flag

        ok = set_feature_flag(req.key, req.enabled)
        if ok:
            try:
                from core.brain_backup import backup_db_snapshot

                asyncio.create_task(asyncio.to_thread(backup_db_snapshot))
            except Exception:
                pass
        return {"ok": ok}

    @router.post("/telemetry/errors/clear")
    async def clear_errors(request: Request) -> dict[str, Any]:
        uid = require_admin_user(request)
        enforce_rate_limit(f"tel_clr:{uid}", max_hits=10, window_sec=60)
        from core.web_telemetry import clear_telemetry_errors

        cleared = clear_telemetry_errors()
        return {"ok": True, "cleared": cleared}

    return router
