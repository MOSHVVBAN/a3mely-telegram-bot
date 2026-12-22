"""Modular FastAPI router (`/api/web/*`) for Tasks, Reminders, Proactive Monitors & Excel Export."""
from __future__ import annotations

import asyncio
import base64
import re
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from core.web_security import enforce_rate_limit, require_authenticated_user


class TaskRequest(BaseModel):
    user_id: int = 1001
    action: str = "add"
    title: str = ""
    due_date: str = ""
    priority: str = ""
    task_id: int = 0


class ReminderRequest(BaseModel):
    action: str = "delete"
    reminder_id: int = 0


class MonitorRequest(BaseModel):
    user_id: int = 1001
    action: str = "create"
    url: str = ""
    label: str = ""
    condition: str = ""
    interval_min: int = 15
    monitor_id: int = 0


class ExportExcelRequest(BaseModel):
    title: str = ""
    content: str = ""


def _parse_markdown_table(text: str) -> tuple[list[str], list[list[str]]]:
    """Extract the first Markdown pipe table (`| a | b |`) into (headers, rows)."""
    lines = [ln.strip() for ln in str(text or "").splitlines() if ln.strip().startswith("|") and "|" in ln.strip()[1:]]
    if len(lines) < 2:
        return [], []

    def _cells(line: str) -> list[str]:
        raw = line.strip().strip("|")
        return [c.strip().replace("**", "") for c in raw.split("|")]

    headers = _cells(lines[0])
    rows: list[list[str]] = []
    for ln in lines[1:]:
        if re.match(r"^\|[\s:|\-]+\|$", ln):
            continue
        row = _cells(ln)
        if len(row) < len(headers):
            row.extend([""] * (len(headers) - len(row)))
        rows.append(row[: len(headers)])
    return headers, rows


def build_web_dashboard_router() -> APIRouter:
    router = APIRouter(prefix="/api/web", tags=["web-dashboard"])

    @router.post("/tasks")
    async def web_tasks(req: TaskRequest, request: Request) -> dict[str, Any]:
        auth_uid = require_authenticated_user(request)
        enforce_rate_limit(f"tasks:{auth_uid}", max_hits=30, window_sec=60)
        from core.db import add_task, complete_task, delete_task

        act = req.action.strip().lower()
        if act == "add" and req.title.strip():
            clean_title = req.title.strip()[:200]
            prio = req.priority.strip().lower()
            if prio == "urgent" and not clean_title.startswith("[عاجل]"):
                clean_title = f"[عاجل] {clean_title}"
            elif prio == "high" and not clean_title.startswith("[مهم]"):
                clean_title = f"[مهم] {clean_title}"
            due = req.due_date.strip().replace("T", " ")[:40]
            tid = await add_task(auth_uid, clean_title, due_date=due)
            return {"ok": True, "id": tid}
        if act == "complete" and req.task_id:
            await complete_task(auth_uid, req.task_id)
            return {"ok": True}
        if act == "delete" and req.task_id:
            await delete_task(auth_uid, req.task_id)
            return {"ok": True}
        return {"ok": False, "error": "Invalid task action"}

    @router.post("/reminders")
    async def web_reminders(req: ReminderRequest, request: Request) -> dict[str, Any]:
        auth_uid = require_authenticated_user(request)
        enforce_rate_limit(f"rem:{auth_uid}", max_hits=30, window_sec=60)
        from core.db import cancel_reminder

        if req.action.strip().lower() == "delete" and req.reminder_id:
            ok = await cancel_reminder(auth_uid, req.reminder_id)
            return {"ok": ok}
        return {"ok": False, "error": "Invalid reminder action"}

    @router.post("/monitors")
    async def web_monitors(req: MonitorRequest, request: Request) -> dict[str, Any]:
        auth_uid = require_authenticated_user(request)
        enforce_rate_limit(f"mon:{auth_uid}", max_hits=20, window_sec=60)
        from features.proactive_web_monitor import create_proactive_monitor, delete_proactive_monitor

        act = req.action.strip().lower()
        if act == "create" and req.url.strip():
            mid = create_proactive_monitor(
                auth_uid,
                auth_uid,
                req.url.strip(),
                label=req.label or req.url[:45],
                condition_text=req.condition,
                interval_min=req.interval_min,
            )
            return {"ok": True, "id": mid}
        if act == "delete" and req.monitor_id:
            ok = delete_proactive_monitor(auth_uid, req.monitor_id)
            return {"ok": ok}
        return {"ok": False, "error": "Invalid monitor action"}

    @router.post("/export-excel")
    async def web_export_excel(req: ExportExcelRequest, request: Request) -> dict[str, Any]:
        auth_uid = require_authenticated_user(request)
        enforce_rate_limit(f"xlsx:{auth_uid}", max_hits=20, window_sec=60)
        headers, rows = _parse_markdown_table(req.content)
        if not headers or not rows:
            raise HTTPException(status_code=400, detail="No table found in message")

        from core.tools_web_docs import _build_descriptive_filename
        from features.doc_exporter import build_excel_workbook_bytes

        sheet_title = (req.title or "").strip()[:45] or "جدول_بيانات"
        raw_xlsx = await asyncio.to_thread(build_excel_workbook_bytes, sheet_title, headers, rows, None)
        fname = _build_descriptive_filename(sheet_title, "xlsx")
        b64 = base64.b64encode(raw_xlsx).decode("ascii")
        return {
            "ok": True,
            "filename": fname,
            "mime": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "data_url": f"data:application/vnd.openxmlformats-officedocument.spreadsheetml.sheet;base64,{b64}",
            "size_kb": max(1, round(len(raw_xlsx) / 1024)),
        }

    return router
