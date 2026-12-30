"""Modular FastAPI router (`/api/web/*`) for Tasks, Reminders, Monitors, PDF/Excel Export & Share Links."""
from __future__ import annotations

import asyncio
import base64
import re
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from core.web_security import client_ip, enforce_rate_limit, require_authenticated_user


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


class ExportPdfRequest(BaseModel):
    title: str = ""
    content: str = ""


class ShareThreadRequest(BaseModel):
    title: str = ""
    messages: list[dict[str, Any]] = []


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


def _build_personalized_suggestions(
    tasks: list[dict],
    reminders: list[dict],
    monitors: list[dict],
    dossier: str,
) -> list[str]:
    """Generate 4 contextual, personalized quick prompts based on this specific user's real state."""
    out: list[str] = []
    for r in reminders:
        txt = str(r.get("text") or "")
        if any(k in txt for k in ("امتحان", "مذاكرة", "كويز", "Final", "Quiz", "Midterm")):
            m = re.search(r"«([^»]{3,45})»", txt)
            subj = m.group(1).strip() if m else ""
            out.append(f"ساعدني أراجع لـ {subj} واعمل كويز سريع" if subj else "رتّب خطة مراجعة سريعة لامتحاناتي القادمة")
            break
    for ln in (dossier or "").splitlines():
        if "المواقع المربوطة:" in ln:
            host = ln.split(":", 1)[1].split(",")[0].strip()
            if host:
                out.append(f"ادخل على {host} واعرض أحدث التحديثات")
            break
    if monitors:
        lbl = str(monitors[0].get("label") or "").strip()[:36]
        out.append(f"افحص آخر تحديث في {lbl}" if lbl else "اعرض ملخص آخر نتائج المراقبات النشطة")
    if tasks or reminders:
        out.append("رتّب أولويات مهامي ومواعيدي اليوم")
    for d in (
        "لخّص ملف PDF أو مستند واستخرج أهم النقاط",
        "ابحث عن أحدث الأخبار والمعلومات من الويب",
        "ساعدني في تنظيم خطة يومي ومهامي",
        "اكتب مسودة رسالة أو تقرير احترافي",
    ):
        if len(out) >= 4:
            break
        if d not in out:
            out.append(d)
    return out[:4]


def build_web_dashboard_router() -> APIRouter:
    router = APIRouter(prefix="/api/web", tags=["web-dashboard"])

    @router.get("/dashboard")
    async def web_dashboard(request: Request, user_name: str = "") -> dict[str, Any]:
        user_id = require_authenticated_user(request)
        enforce_rate_limit(f"dash:{user_id}", max_hits=40, window_sec=60)
        from core.db import get_tasks, get_user_active_reminders
        from features.proactive_web_monitor import list_proactive_monitors
        from features.user_dossier import build_compact_user_dossier

        tasks, reminders, monitors, dossier = [], [], [], ""
        try:
            tasks = [dict(t) for t in await get_tasks(user_id, include_done=False)]
        except Exception:
            pass
        try:
            reminders = [dict(r) for r in await get_user_active_reminders(user_id)]
        except Exception:
            pass
        try:
            monitors = list_proactive_monitors(user_id)
        except Exception:
            pass
        try:
            raw_d = build_compact_user_dossier(user_id, user_first_name=user_name)
            if raw_d:
                clean_lines: list[str] = []
                for ln in raw_d.splitlines():
                    if ln.startswith("Compact User Dossier"):
                        continue
                    if ln.startswith("• Note:"):
                        note_body = ln.split(":", 1)[1].strip()
                        if note_body.lower().startswith("user ") or "- not " in note_body.lower():
                            continue
                    if ln.startswith("• Connected Sites"):
                        hosts = [
                            h.strip()
                            for h in ln.split(":", 1)[1].split(",")
                            if h.strip() and h.strip().lower() not in ("vercel.app", "netlify.app", "hf.space", "github.io")
                        ]
                        if not hosts:
                            continue
                        clean_lines.append("• المواقع المربوطة: " + ", ".join(hosts))
                        continue
                    clean_lines.append(ln)
                dossier = (
                    "\n".join(clean_lines)
                    .replace("• User:", "• الاسم:")
                    .replace("• Education:", "• الدراسة:")
                    .replace("• Skills:", "• المهارات:")
                    .replace("• Active Proactive Monitors:", "• المراقبات النشطة:")
                    .replace("• Note:", "• ملاحظة:")
                )
        except Exception:
            pass
        from core.web_auth import get_account_identity

        account = get_account_identity(user_id, fallback_name=user_name)
        return {
            "ok": True,
            "account": account,
            "tasks": tasks[:30],
            "reminders": reminders[:20],
            "monitors": monitors[:20],
            "dossier": dossier,
            "suggestions": _build_personalized_suggestions(tasks, reminders, monitors, dossier),
        }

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

    @router.post("/export-pdf")
    async def web_export_pdf(req: ExportPdfRequest, request: Request) -> dict[str, Any]:
        auth_uid = require_authenticated_user(request)
        enforce_rate_limit(f"pdf:{auth_uid}", max_hits=20, window_sec=60)
        body = (req.content or "").strip()
        if not body:
            raise HTTPException(status_code=400, detail="Empty content")

        from core.tools_web_docs import _build_descriptive_filename
        from features.rich_pdf_maker import build_full_lecture_pdf_bytes, derive_document_title

        title = (req.title or "").strip() or derive_document_title(body, fallback="ملخص_A3MELY")
        raw_pdf, resolved_title = await build_full_lecture_pdf_bytes(
            body, title=title, allow_ai_structuring=False
        )
        fname = _build_descriptive_filename(resolved_title, "pdf")
        b64 = base64.b64encode(raw_pdf).decode("ascii")
        return {
            "ok": True,
            "filename": fname,
            "mime": "application/pdf",
            "data_url": f"data:application/pdf;base64,{b64}",
            "size_kb": max(1, round(len(raw_pdf) / 1024)),
        }

    @router.post("/share")
    async def web_share_create(req: ShareThreadRequest, request: Request) -> dict[str, Any]:
        auth_uid = require_authenticated_user(request)
        enforce_rate_limit(f"share:{auth_uid}", max_hits=15, window_sec=60)
        if not req.messages:
            raise HTTPException(status_code=400, detail="Empty conversation")
        from core.web_share import create_shared_thread

        sid = create_shared_thread(req.title, req.messages)
        return {"ok": True, "share_id": sid}

    @router.get("/share/{share_id}")
    async def web_share_get(share_id: str, request: Request) -> dict[str, Any]:
        enforce_rate_limit(f"share_get:{client_ip(request)}", max_hits=40, window_sec=60)
        from core.web_share import get_shared_thread

        data = get_shared_thread(share_id)
        if not data:
            raise HTTPException(status_code=404, detail="Shared conversation not found")
        return {"ok": True, **data}

    return router
