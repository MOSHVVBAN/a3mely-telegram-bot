"""User-Consented Shared Folder Bridge for PC/Laptop: lets the user access files inside
their explicitly chosen work folder (`~/A3MELY_Workspace`) from Telegram."""
import asyncio
from collections import deque
import io
import secrets
import time
from aiogram.types import BufferedInputFile
from fastapi import APIRouter, File, Form, Header, HTTPException, UploadFile
from pydantic import BaseModel

from db import get_db, record_local_brain_hit

pc_router = APIRouter(prefix="/api/pc")

_pc_queues: dict[int, deque[dict]] = {}
_pc_events: dict[int, asyncio.Event] = {}
_pc_futures: dict[str, asyncio.Future] = {}


class PcPairRequest(BaseModel):
    code: str
    pc_name: str = "My Laptop"
    shared_folder: str = ""


class PcResultRequest(BaseModel):
    cmd_id: str
    ok: bool = True
    message: str = ""


async def init_pc_tables() -> None:
    db = await get_db()
    await db.execute(
        """
        CREATE TABLE IF NOT EXISTS paired_pcs (
            user_id INTEGER PRIMARY KEY,
            pc_token TEXT UNIQUE NOT NULL,
            pc_name TEXT DEFAULT 'Laptop',
            shared_folder TEXT DEFAULT '',
            last_seen INTEGER DEFAULT 0
        )
        """
    )
    # Clean any mistakenly cached '/pc' answers from KB
    try:
        bad = await (await db.execute("SELECT id FROM kb_entries WHERE answer LIKE '%/pc%'")).fetchall()
        for b in bad:
            await db.execute("DELETE FROM kb_fts WHERE rowid = ?", (b["id"],))
            await db.execute("DELETE FROM kb_entries WHERE id = ?", (b["id"],))
    except Exception:
        pass
    await db.commit()


async def get_paired_pc(user_id: int) -> dict | None:
    db = await get_db()
    row = await (
        await db.execute(
            "SELECT pc_name, shared_folder, last_seen FROM paired_pcs WHERE user_id = ?",
            (user_id,),
        )
    ).fetchone()
    if not row:
        return None
    return {
        "pc_name": row["pc_name"],
        "shared_folder": row["shared_folder"],
        "online": (int(time.time()) - int(row["last_seen"] or 0)) < 90,
    }


async def _auth_pc(authorization: str) -> int:
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing token")
    tok = authorization[7:].strip()
    db = await get_db()
    row = await (await db.execute("SELECT user_id FROM paired_pcs WHERE pc_token = ?", (tok,))).fetchone()
    if not row:
        raise HTTPException(status_code=401, detail="Invalid PC token")
    uid = int(row["user_id"])
    await db.execute("UPDATE paired_pcs SET last_seen = ? WHERE user_id = ?", (int(time.time()), uid))
    await db.commit()
    return uid


async def send_command_to_pc(user_id: int, action: str, params: dict | None = None) -> tuple[bool, str]:
    pc = await get_paired_pc(user_id)
    if not pc:
        return False, "💻 اللابتوب لسه مش مربوط! ابعت `/pc` عشان تنزل أداة الربط الخفيفة لمجلد شغلك."

    cmd_id = secrets.token_hex(8)
    fut = asyncio.get_running_loop().create_future()
    _pc_futures[cmd_id] = fut
    _pc_queues.setdefault(user_id, deque()).append({"cmd_id": cmd_id, "action": action, "params": params or {}})
    ev = _pc_events.get(user_id)
    if ev:
        ev.set()

    try:
        res: PcResultRequest = await asyncio.wait_for(fut, timeout=15.0)
        return res.ok, res.message
    except asyncio.TimeoutError:
        return False, f"💻 جهازك ({pc['pc_name']}) غير متصل حالياً — تأكد إن `a3mely_pc.py` شغال عليه."
    finally:
        _pc_futures.pop(cmd_id, None)


async def try_local_pc_command(user_id: int, norm: str, clean_raw: str, today_str: str) -> str | None:
    import re
    if norm in ("ملفات اللابتوب", "وريني ملفات اللابتوب", "ملفات الكمبيوتر", "ايه الملفات اللي علي اللابتوب", "ايه اللي ع اللاب", "اي اللي ف اللاب"):
        await record_local_brain_hit(today_str)
        _, msg = await send_command_to_pc(user_id, "list_files", {"query": ""})
        return msg

    # Browse folders naturally: "اي اللي ف فولدر E" / "اي اللي جوا EELU" / "افتح فولدر المشاريع"
    m_dir = re.match(
        r"^(?:ايه|اي|وريني|اعرض|شوفلي|افتح)\s+(?:اللي\s+)?(?:في|ف|جوا|جوه|داخل)?\s*(?:فولدر|مجلد|بارتيشن)?\s*(.+?)(?:\s+علي اللابتوب|\s+في اللابتوب)?$",
        clean_raw.strip(),
    )
    if m_dir and (any(w in norm for w in ("فولدر", "مجلد", "بارتيشن", "جوا", "جوه")) or await get_paired_pc(user_id)):
        folder_q = m_dir.group(1).strip(" ؟?!/\\:")
        # Only intercept if user has a paired PC and query looks like a folder/drive name (not a general question)
        if await get_paired_pc(user_id) and (
            any(w in norm for w in ("فولدر", "مجلد", "بارتيشن", "جوا", "جوه"))
            or re.match(r"^[A-Za-z0-9_\-\. ]{1,30}$", folder_q)
        ):
            if len(folder_q) == 1 and folder_q.isalpha():
                folder_q = ""  # Root drive selected (e.g. "فولدر E") -> list root!
            await record_local_brain_hit(today_str)
            _, msg = await send_command_to_pc(user_id, "list_files", {"query": folder_q})
            return msg

    if any(k in norm for k in ("من اللابتوب", "من الكمبيوتر", "من اللاب")) and any(
        norm.startswith(v) for v in ("هات ", "هاتلي ", "ابعت ", "ابعتلي ", "اسحب ")
    ):
        q = clean_raw
        for tok in ("هاتلي", "هات", "ابعتلي", "ابعت", "اسحب", "ملف", "من اللابتوب", "من على اللابتوب", "من الكمبيوتر", "من اللاب"):
            q = q.replace(tok, " ")
        q = " ".join(q.split()).strip()
        if q:
            await record_local_brain_hit(today_str)
            _, msg = await send_command_to_pc(user_id, "fetch_file", {"query": q})
            return msg
    return None


def register_pc_routes(bot_state: dict) -> APIRouter:
    @pc_router.post("/pair")
    def pair_pc(req: PcPairRequest):
        loop = bot_state.get("loop")
        if loop is None:
            raise HTTPException(status_code=503, detail="Starting")

        async def _do():
            now = int(time.time())
            db = await get_db()
            row = await (
                await db.execute("SELECT user_id FROM pairing_codes WHERE code = ? AND expires_at >= ?", (req.code.strip(), now))
            ).fetchone()
            if not row:
                return None
            uid = int(row["user_id"])
            tok = secrets.token_urlsafe(32)
            await db.execute("DELETE FROM pairing_codes WHERE code = ?", (req.code.strip(),))
            await db.execute(
                """
                INSERT INTO paired_pcs (user_id, pc_token, pc_name, shared_folder, last_seen)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    pc_token = excluded.pc_token,
                    pc_name = excluded.pc_name,
                    shared_folder = excluded.shared_folder,
                    last_seen = excluded.last_seen
                """,
                (uid, tok, req.pc_name[:60], req.shared_folder[:200], now),
            )
            await db.commit()
            if bot_state.get("bot"):
                await bot_state["bot"].send_message(
                    chat_id=uid,
                    text=f"💻 تم ربط اللابتوب ({req.pc_name}) بنجاح!\n📂 مجلد العمل المشترك: `{req.shared_folder}`\nدلوقتي تقدر تطلب أي ملف منه في أي وقت!",
                )
            return tok

        tok = asyncio.run_coroutine_threadsafe(_do(), loop).result(timeout=10)
        if not tok:
            raise HTTPException(status_code=400, detail="Invalid code")
        return {"ok": True, "pc_token": tok}

    @pc_router.get("/poll")
    def poll_pc(authorization: str = Header(default="")):
        loop = bot_state.get("loop")

        async def _do():
            uid = await _auth_pc(authorization)
            q = _pc_queues.setdefault(uid, deque())
            if not q:
                ev = _pc_events.setdefault(uid, asyncio.Event())
                ev.clear()
                try:
                    await asyncio.wait_for(ev.wait(), timeout=38.0)
                except asyncio.TimeoutError:
                    pass
            items = []
            while q and len(items) < 5:
                items.append(q.popleft())
            return {"commands": items}

        return asyncio.run_coroutine_threadsafe(_do(), loop).result(timeout=28)

    @pc_router.post("/result")
    def report_pc_result(req: PcResultRequest, authorization: str = Header(default="")):
        loop = bot_state.get("loop")

        async def _do():
            await _auth_pc(authorization)
            fut = _pc_futures.get(req.cmd_id)
            if fut and not fut.done():
                fut.set_result(req)
            return {"ok": True}

        return asyncio.run_coroutine_threadsafe(_do(), loop).result(timeout=10)

    @pc_router.post("/upload_file")
    async def upload_pc_file(
        cmd_id: str = Form(...),
        file: UploadFile = File(...),
        authorization: str = Header(default=""),
    ):
        loop = bot_state.get("loop")
        raw_bytes = await file.read()
        if len(raw_bytes) > 25 * 1024 * 1024:
            raise HTTPException(status_code=413, detail="File exceeds 25MB limit")

        async def _send():
            uid = await _auth_pc(authorization)
            if bot_state.get("bot"):
                doc = BufferedInputFile(raw_bytes, filename=file.filename or "file")
                await bot_state["bot"].send_document(
                    chat_id=uid,
                    document=doc,
                    caption=f"💻 ملف مسحوب من مجلد عمل اللابتوب: {file.filename}",
                )
            fut = _pc_futures.get(cmd_id)
            if fut and not fut.done():
                fut.set_result(PcResultRequest(cmd_id=cmd_id, ok=True, message=f"تم إرسال الملف «{file.filename}» للشات ✅"))

        await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(_send(), loop))
        return {"ok": True}

    return pc_router
