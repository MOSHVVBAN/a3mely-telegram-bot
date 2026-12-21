"""Persistent Lexmount Cloud Browser Contexts (SQLite) & Warm Live Session Pool.

Preserves full browser state (`cookies`, `localStorage`, `sessionStorage`, `IndexedDB`)
per `(user_id, root_host)` across turns and Hugging Face Space restarts, while keeping
live sessions warm for ~90s so multi-step ReAct turns (`open -> click -> fill -> read`)
execute in ~0.4s on the exact same live tab!
"""
from __future__ import annotations

import asyncio
import logging
import sqlite3
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

_DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "a3mely.db"
_WARM_IDLE_TTL_SEC = 90.0

# Key: (user_id, root_host) -> {"sid": str, "ctx_id": str, "last_used": float, "close_task": asyncio.Task | None}
_WARM_SESSIONS: dict[tuple[int, str], dict[str, Any]] = {}
_SESSION_LOCKS: dict[tuple[int, str], asyncio.Lock] = {}
_CONTEXT_UNSUPPORTED = False


def root_host_for_url(url: str) -> str:
    host = (urlparse((url or "").strip()).hostname or "").lower().strip()
    if not host:
        return ""
    if host.endswith(".vercel.app") or host.endswith(".netlify.app") or host.endswith(".github.io"):
        return host
    parts = host.split(".")
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def _connect_db() -> sqlite3.Connection:
    conn = sqlite3.connect(str(_DEFAULT_DB_PATH), timeout=5.0)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=5000")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS lexmount_contexts (
            user_id INTEGER NOT NULL,
            root_host TEXT NOT NULL,
            context_id TEXT NOT NULL,
            updated_at REAL NOT NULL,
            PRIMARY KEY (user_id, root_host)
        )
        """
    )
    return conn


def get_saved_lexmount_context_id(user_id: int, root_host: str) -> str:
    if not user_id or not root_host:
        return ""
    try:
        with _connect_db() as conn:
            row = conn.execute(
                "SELECT context_id FROM lexmount_contexts WHERE user_id = ? AND root_host = ?",
                (int(user_id), root_host),
            ).fetchone()
            return str(row[0]) if row and row[0] else ""
    except Exception:
        return ""


def save_lexmount_context_id(user_id: int, root_host: str, context_id: str) -> None:
    if not user_id or not root_host or not context_id:
        return
    try:
        with _connect_db() as conn:
            conn.execute(
                """
                INSERT INTO lexmount_contexts (user_id, root_host, context_id, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id, root_host) DO UPDATE SET
                    context_id = excluded.context_id,
                    updated_at = excluded.updated_at
                """,
                (int(user_id), root_host, context_id, time.time()),
            )
            conn.commit()
    except Exception:
        pass


def delete_saved_lexmount_context_id(user_id: int, root_host: str) -> None:
    if not user_id or not root_host:
        return
    try:
        with _connect_db() as conn:
            conn.execute(
                "DELETE FROM lexmount_contexts WHERE user_id = ? AND root_host = ?",
                (int(user_id), root_host),
            )
            conn.commit()
    except Exception:
        pass


def _get_lock(key: tuple[int, str]) -> asyncio.Lock:
    lock = _SESSION_LOCKS.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _SESSION_LOCKS[key] = lock
    return lock


def _schedule_idle_close(key: tuple[int, str], run_cli_fn) -> None:
    rec = _WARM_SESSIONS.get(key)
    if not rec:
        return
    old_task = rec.get("close_task")
    if old_task and not old_task.done():
        old_task.cancel()

    async def _auto_closer() -> None:
        try:
            await asyncio.sleep(_WARM_IDLE_TTL_SEC)
            cur = _WARM_SESSIONS.get(key)
            if not cur:
                return
            if time.time() - float(cur.get("last_used") or 0) >= (_WARM_IDLE_TTL_SEC - 1.0):
                _WARM_SESSIONS.pop(key, None)
                sid = str(cur.get("sid") or "")
                if sid:
                    await run_cli_fn("session", "close", "--session-id", sid, timeout_sec=14.0)
        except asyncio.CancelledError:
            return
        except Exception:
            pass

    try:
        rec["close_task"] = asyncio.create_task(_auto_closer())
    except RuntimeError:
        pass


async def acquire_user_lexmount_session(user_id: int, url: str, run_cli_fn) -> tuple[str, bool]:
    """Return `(session_id, is_reused_warm)` backed by a persistent cloud Context (or warm 10m session).
    If `user_id == 0`, creates a temporary stateless session (caller should close it)."""
    global _CONTEXT_UNSUPPORTED
    rh = root_host_for_url(url)
    if not user_id or not rh:
        created = await run_cli_fn("session", "create", "--timeout-seconds", "300", timeout_sec=22.0)
        sid = str((created.get("data") or {}).get("session_id") or "")
        return sid, False

    key = (int(user_id), rh)
    async with _get_lock(key):
        existing = _WARM_SESSIONS.get(key)
        if existing and existing.get("sid"):
            existing["last_used"] = time.time()
            _schedule_idle_close(key, run_cli_fn)
            return str(existing["sid"]), True

        ctx_id = ""
        if not _CONTEXT_UNSUPPORTED:
            ctx_id = get_saved_lexmount_context_id(int(user_id), rh)
            if not ctx_id:
                ctx_res = await run_cli_fn(
                    "context", "create", "--description", f"a3mely:{int(user_id)}:{rh}", timeout_sec=18.0
                )
                if "CAPABILITY_NOT_ALLOWED" in str(ctx_res.get("message") or ctx_res.get("error") or ""):
                    _CONTEXT_UNSUPPORTED = True
                else:
                    ctx_id = str((ctx_res.get("data") or {}).get("context_id") or (ctx_res.get("data") or {}).get("id") or "")
                    if ctx_id:
                        save_lexmount_context_id(int(user_id), rh, ctx_id)

        create_args = ["session", "create", "--timeout-seconds", "600"]
        if ctx_id:
            create_args.extend(["--context-id", ctx_id, "--context-mode", "read_write", "--weak-lock"])
        created = await run_cli_fn(*create_args, timeout_sec=24.0)
        if not created.get("ok") and ctx_id:
            logging.warning("Lexmount context session failed for %s (%s); using warm session.", rh, ctx_id)
            delete_saved_lexmount_context_id(int(user_id), rh)
            created = await run_cli_fn("session", "create", "--timeout-seconds", "600", timeout_sec=22.0)
            ctx_id = ""

        sid = str((created.get("data") or {}).get("session_id") or "")
        if sid:
            _WARM_SESSIONS[key] = {
                "sid": sid,
                "ctx_id": ctx_id,
                "last_used": time.time(),
                "close_task": None,
            }
            _schedule_idle_close(key, run_cli_fn)
        return sid, False


async def touch_or_close_session(user_id: int, url: str, sid: str, run_cli_fn, *, force_close: bool = False) -> None:
    """Keep persistent user session warm (auto-closing after idle TTL to flush `read_write` context),
    or close immediately when stateless (`user_id == 0`) or `force_close=True`."""
    rh = root_host_for_url(url)
    if not sid:
        return
    if not user_id or not rh or force_close:
        if user_id and rh:
            rec = _WARM_SESSIONS.pop((int(user_id), rh), None)
            if rec and rec.get("close_task") and not rec["close_task"].done():
                rec["close_task"].cancel()
        try:
            await run_cli_fn("session", "close", "--session-id", sid, timeout_sec=14.0)
        except Exception:
            pass
        return

    key = (int(user_id), rh)
    rec = _WARM_SESSIONS.get(key)
    if rec and rec.get("sid") == sid:
        rec["last_used"] = time.time()
        _schedule_idle_close(key, run_cli_fn)


def get_active_warm_host_for_user(user_id: int) -> str:
    """Return the most recently used warm `root_host` for `user_id` (if any)."""
    best_host = ""
    best_ts = 0.0
    for (uid, rh), rec in list(_WARM_SESSIONS.items()):
        if uid == int(user_id) and float(rec.get("last_used") or 0) > best_ts:
            best_ts = float(rec.get("last_used") or 0)
            best_host = rh
    return best_host
