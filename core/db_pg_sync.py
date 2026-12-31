"""Synchronous PostgreSQL (psycopg v3) adapter with sqlite3.Connection-compatible interface.

Allows synchronous modules (web_auth, web_threads, web_api, web_share, etc.) to seamlessly
run on Supabase Transaction Pooler (port 6543, prepare_threshold=None) when DATABASE_URL is
set, while falling back to SQLite (or an isolated temp SQLite path in tests) otherwise.
"""
from __future__ import annotations

import logging
import sqlite3
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from core.db_pg import (
    PGRow,
    _HAS_RETURNING_RE,
    _should_append_returning_star,
    get_database_url,
    is_postgres_url,
    translate_sqlite_to_pg,
)

_POOL_LOCK = threading.Lock()
_SYNC_POOL: Any = None
_SYNC_POOL_DSN: str = ""


class SyncPGCursorAdapter:
    """sqlite3.Cursor-compatible wrapper backed by pre-fetched psycopg rows."""

    def __init__(
        self,
        rows: list[PGRow] | None = None,
        rowcount: int = -1,
        lastrowid: int | None = None,
    ) -> None:
        self._rows: list[PGRow] = rows or []
        self._idx: int = 0
        self.rowcount: int = rowcount
        self.lastrowid: int | None = lastrowid

    def fetchone(self) -> PGRow | None:
        if self._idx >= len(self._rows):
            return None
        row = self._rows[self._idx]
        self._idx += 1
        return row

    def fetchall(self) -> list[PGRow]:
        if self._idx == 0:
            self._idx = len(self._rows)
            return list(self._rows)
        rem = self._rows[self._idx :]
        self._idx = len(self._rows)
        return rem

    def fetchmany(self, size: int = 1) -> list[PGRow]:
        end = self._idx + max(0, size)
        chunk = self._rows[self._idx : end]
        self._idx = min(len(self._rows), end)
        return chunk

    def close(self) -> None:
        return None

    def __iter__(self):
        return iter(self.fetchall())


class SyncPGConnectionAdapter:
    """sqlite3.Connection-compatible wrapper around a psycopg_pool.ConnectionPool."""

    def __init__(self, pool: Any) -> None:
        self._pool = pool
        self.row_factory: Any = None

    def execute(self, sql: str, parameters: Sequence[Any] | None = None) -> SyncPGCursorAdapter:
        pg_sql, is_noop = translate_sqlite_to_pg(sql, placeholder_style="pyformat")
        if is_noop:
            return SyncPGCursorAdapter(rows=[], rowcount=0, lastrowid=None)

        args = tuple(parameters) if parameters is not None else None
        upper = pg_sql.lstrip().upper()
        expect_rows = upper.startswith(("SELECT", "WITH")) or bool(_HAS_RETURNING_RE.search(pg_sql))
        append_ret = (not expect_rows) and _should_append_returning_star(pg_sql)
        exec_sql = (pg_sql.rstrip("; ") + " RETURNING *") if append_ret else pg_sql

        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.execute(exec_sql, args)
                if cur.description is not None:
                    cols = [d.name for d in cur.description]
                    raw_rows = cur.fetchall()
                    rows = [PGRow(list(zip(cols, r))) for r in raw_rows]
                    last_id = self._extract_last_id(rows)
                    rc = len(rows) if (append_ret or cur.rowcount < 0) else cur.rowcount
                    return SyncPGCursorAdapter(rows=rows, rowcount=rc, lastrowid=last_id)
                return SyncPGCursorAdapter(rows=[], rowcount=cur.rowcount, lastrowid=None)

    @staticmethod
    def _extract_last_id(rows: list[PGRow]) -> int | None:
        if not rows:
            return None
        last = rows[-1]
        if "id" in last and isinstance(last["id"], int):
            return int(last["id"])
        return None

    def executemany(
        self, sql: str, seq_of_parameters: Sequence[Sequence[Any]]
    ) -> SyncPGCursorAdapter:
        pg_sql, is_noop = translate_sqlite_to_pg(sql, placeholder_style="pyformat")
        if is_noop:
            return SyncPGCursorAdapter(rows=[], rowcount=0, lastrowid=None)
        params_list = [tuple(p) for p in seq_of_parameters]
        if not params_list:
            return SyncPGCursorAdapter(rows=[], rowcount=0, lastrowid=None)
        with self._pool.connection() as conn:
            with conn.cursor() as cur:
                cur.executemany(pg_sql, params_list)
        return SyncPGCursorAdapter(rows=[], rowcount=len(params_list), lastrowid=None)

    def executescript(self, sql_script: str) -> None:
        for stmt in sql_script.split(";"):
            stmt = stmt.strip()
            if stmt:
                self.execute(stmt)

    def commit(self) -> None:
        return None

    def rollback(self) -> None:
        return None

    def close(self) -> None:
        # Shared pool stays open across per-call `with get_sync_db() as conn:` blocks.
        return None

    def __enter__(self) -> SyncPGConnectionAdapter:
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None


def _get_or_create_sync_pool(dsn: str) -> Any:
    global _SYNC_POOL, _SYNC_POOL_DSN
    with _POOL_LOCK:
        if _SYNC_POOL is not None and _SYNC_POOL_DSN == dsn:
            return _SYNC_POOL
        if _SYNC_POOL is not None:
            try:
                _SYNC_POOL.close()
            except Exception:
                pass
            _SYNC_POOL = None
        try:
            from psycopg_pool import ConnectionPool  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "psycopg[binary] and psycopg_pool are required when DATABASE_URL is set."
            ) from exc

        conn_kwargs: dict[str, Any] = {
            "autocommit": True,
            "prepare_threshold": None,  # Mandatory for Supabase Transaction Pooler (port 6543)
        }
        if "sslmode=" not in dsn.lower():
            conn_kwargs["sslmode"] = "require"

        _SYNC_POOL = ConnectionPool(
            conninfo=dsn,
            min_size=1,
            max_size=8,
            kwargs=conn_kwargs,
            open=True,
        )
        _SYNC_POOL_DSN = dsn
        logging.info("Connected sync psycopg_pool to PostgreSQL (prepare_threshold=None)")
        return _SYNC_POOL


def close_sync_db() -> None:
    """Close the shared synchronous PostgreSQL pool cleanly on shutdown."""
    global _SYNC_POOL, _SYNC_POOL_DSN
    with _POOL_LOCK:
        if _SYNC_POOL is not None:
            try:
                _SYNC_POOL.close()
            except Exception:
                pass
            _SYNC_POOL = None
            _SYNC_POOL_DSN = ""


def _is_custom_sqlite_override(db_path: Path | str | None) -> bool:
    if db_path is None:
        return False
    default_db = Path(__file__).resolve().parent.parent / "a3mely.db"
    try:
        return Path(db_path).resolve() != default_db.resolve()
    except Exception:
        return str(db_path) != str(default_db)


def get_sync_db(db_path: Path | str | None = None, timeout: float = 5.0) -> Any:
    """Return a SyncPGConnectionAdapter when DATABASE_URL is set, else a WAL sqlite3.Connection.

    If `db_path` explicitly points to a non-default file (e.g. a temp SQLite file in unit tests),
    always honor that SQLite path directly so tests remain isolated.
    """
    if not _is_custom_sqlite_override(db_path):
        dsn = get_database_url()
        if is_postgres_url(dsn):
            return SyncPGConnectionAdapter(_get_or_create_sync_pool(dsn))

    target = Path(db_path) if db_path is not None else (Path(__file__).resolve().parent.parent / "a3mely.db")
    conn = sqlite3.connect(str(target), timeout=timeout)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
    except Exception:
        pass
    return conn
