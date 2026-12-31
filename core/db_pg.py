"""Async PostgreSQL (asyncpg) adapter with aiosqlite-compatible interface for Supabase Transaction Pooler."""
from __future__ import annotations

import logging
import os
import re
from collections.abc import Iterator, Mapping, Sequence
from typing import Any

# Primary keys for the 5 repo tables that still issue `INSERT OR REPLACE INTO ...`.
_REPLACE_CONFLICT_KEYS: dict[str, tuple[str, ...]] = {
    "web_session_links": ("user_id", "url"),
    "web_session_read_pages": ("user_id", "canonical_key"),
    "islamic_quran": ("surah_num",),
    "islamic_prayer_cache": ("cache_key",),
    "pending_secure_logins": ("sid",),
}

_BIGINT_COL_RE = re.compile(
    r"\b(user_id|chat_id|owner_id|telegram_id|tg_id|account_id|[a-zA-Z_][a-zA-Z0-9_]*_user_id|[a-zA-Z_][a-zA-Z0-9_]*_epoch|created_at|updated_at)\s+INTEGER\b",
    re.IGNORECASE,
)
_PRAGMA_TABLE_INFO_RE = re.compile(
    r"^\s*PRAGMA\s+table_info\(\s*['\"]?([a-zA-Z_][a-zA-Z0-9_]*)['\"]?\s*\)\s*;?\s*$",
    re.IGNORECASE,
)
_SQLITE_MASTER_RE = re.compile(
    r"SELECT\s+name\s+FROM\s+sqlite_master\s+WHERE\s+type\s*=\s*'table'\s+AND\s+name\s*=\s*('[^']+'|\?)",
    re.IGNORECASE,
)
_ALTER_ADD_COL_RE = re.compile(
    r"\bALTER\s+TABLE\s+([a-zA-Z_][a-zA-Z0-9_]*)\s+ADD\s+COLUMN\s+(?!IF\s+NOT\s+EXISTS\b)",
    re.IGNORECASE,
)
_INSERT_OR_REPLACE_RE = re.compile(
    r"^\s*INSERT\s+OR\s+REPLACE\s+INTO\s+([a-zA-Z_][a-zA-Z0-9_]*)\s*\(([^)]+)\)\s*VALUES\s*\((.+)\)\s*;?\s*$",
    re.IGNORECASE | re.DOTALL,
)
_DATETIME_OFFSET_RE = re.compile(
    r"datetime\(\s*'now'\s*,\s*'([^']+)'\s*\)",
    re.IGNORECASE,
)
_DATETIME_NOW_RE = re.compile(r"datetime\(\s*'now'\s*\)", re.IGNORECASE)
_INSERT_VALUES_RE = re.compile(r"^\s*INSERT\s+INTO\s+.+\bVALUES\s*\(", re.IGNORECASE | re.DOTALL)
_HAS_RETURNING_RE = re.compile(r"\bRETURNING\b", re.IGNORECASE)
_STATUS_COUNT_RE = re.compile(r"(\d+)\s*$")


def get_database_url() -> str:
    """Return configured DATABASE_URL (empty string when running in SQLite fallback mode)."""
    return os.getenv("DATABASE_URL", "").strip()


def is_postgres_url(url: str) -> bool:
    return url.startswith(("postgres://", "postgresql://"))


def is_postgres_enabled() -> bool:
    return is_postgres_url(get_database_url())


def _replace_qmark_placeholders(sql: str, style: str = "dollar") -> str:
    """Convert SQLite `?` placeholders to PostgreSQL `$1..$n` (asyncpg) or `%s` (psycopg)."""
    out: list[str] = []
    idx = 0
    param_num = 0
    n = len(sql)
    in_single = False
    in_double = False
    escape_pct = style == "pyformat"
    while idx < n:
        ch = sql[idx]
        if ch == "'" and not in_double:
            out.append(ch)
            if in_single and idx + 1 < n and sql[idx + 1] == "'":
                out.append("'")
                idx += 2
                continue
            in_single = not in_single
        elif ch == '"' and not in_single:
            out.append(ch)
            in_double = not in_double
        elif ch == "?" and not in_single and not in_double:
            param_num += 1
            out.append("%s" if style == "pyformat" else f"${param_num}")
        elif ch == "%" and escape_pct:
            out.append("%%")
        else:
            out.append(ch)
        idx += 1
    return "".join(out)


def _rewrite_insert_or_replace(sql: str) -> str:
    m = _INSERT_OR_REPLACE_RE.match(sql)
    if not m:
        return re.sub(r"\bINSERT\s+OR\s+REPLACE\s+INTO\b", "INSERT INTO", sql, count=1, flags=re.IGNORECASE)
    table = m.group(1)
    cols = [c.strip() for c in m.group(2).split(",") if c.strip()]
    vals = m.group(3).strip()
    conflict_cols = _REPLACE_CONFLICT_KEYS.get(table.lower())
    if not conflict_cols:
        conflict_cols = (cols[0],) if cols else ()
    conflict_set = {c.lower() for c in conflict_cols}
    update_cols = [c for c in cols if c.lower() not in conflict_set]
    conflict_clause = ", ".join(conflict_cols)
    if update_cols:
        set_clause = ", ".join(f"{c} = EXCLUDED.{c}" for c in update_cols)
        return f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({vals}) ON CONFLICT ({conflict_clause}) DO UPDATE SET {set_clause}"
    return f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({vals}) ON CONFLICT ({conflict_clause}) DO NOTHING"


def translate_sqlite_to_pg(sql: str, *, placeholder_style: str = "dollar") -> tuple[str, bool]:
    """Translate SQLite SQL syntax to PostgreSQL. Returns (pg_sql, is_noop)."""
    stripped = sql.strip()
    if not stripped:
        return "", True

    # 1. PRAGMA statements
    m_ti = _PRAGMA_TABLE_INFO_RE.match(stripped)
    if m_ti:
        tbl = m_ti.group(1)
        pg = (
            "SELECT ordinal_position - 1 AS cid, column_name AS name, data_type AS type, "
            "CASE WHEN is_nullable = 'NO' THEN 1 ELSE 0 END AS notnull, "
            "column_default AS dflt_value, 0 AS pk "
            "FROM information_schema.columns "
            f"WHERE table_schema = 'public' AND table_name = '{tbl}' "
            "ORDER BY ordinal_position"
        )
        return pg, False
    if re.match(r"^\s*PRAGMA\b", stripped, re.IGNORECASE):
        return "", True

    # 2. FTS5 virtual tables stay on local SQLite cache in Phase 1
    if re.match(r"^\s*CREATE\s+VIRTUAL\s+TABLE\b", stripped, re.IGNORECASE):
        return "", True

    out = stripped

    # 3. sqlite_master table existence check
    out = _SQLITE_MASTER_RE.sub(
        r"SELECT tablename AS name FROM pg_tables WHERE schemaname = 'public' AND tablename = \1",
        out,
    )

    # 4. DDL translations (AUTOINCREMENT, 64-bit IDs, idempotent ALTER TABLE)
    if re.match(r"^\s*CREATE\s+TABLE\b", out, re.IGNORECASE):
        out = re.sub(
            r"\bINTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT\b",
            "BIGSERIAL PRIMARY KEY",
            out,
            flags=re.IGNORECASE,
        )
        out = re.sub(r"\bAUTOINCREMENT\b", "", out, flags=re.IGNORECASE)
        out = _BIGINT_COL_RE.sub(r"\1 BIGINT", out)
        out = re.sub(r"\bREAL\b", "DOUBLE PRECISION", out, flags=re.IGNORECASE)
        out = re.sub(r"\bDATETIME\b", "TIMESTAMPTZ", out, flags=re.IGNORECASE)
    elif re.match(r"^\s*ALTER\s+TABLE\b", out, re.IGNORECASE):
        out = _ALTER_ADD_COL_RE.sub(r"ALTER TABLE \1 ADD COLUMN IF NOT EXISTS ", out)
        out = _BIGINT_COL_RE.sub(r"\1 BIGINT", out)
        out = re.sub(r"\bDATETIME\b", "TIMESTAMPTZ", out, flags=re.IGNORECASE)

    # 5. DML translations (INSERT OR REPLACE / IGNORE, datetime, IFNULL)
    if re.match(r"^\s*INSERT\s+OR\s+REPLACE\s+INTO\b", out, re.IGNORECASE):
        out = _rewrite_insert_or_replace(out)
    elif re.match(r"^\s*INSERT\s+OR\s+IGNORE\s+INTO\b", out, re.IGNORECASE):
        out = re.sub(r"\bINSERT\s+OR\s+IGNORE\s+INTO\b", "INSERT INTO", out, count=1, flags=re.IGNORECASE)
        if not re.search(r"\bON\s+CONFLICT\b", out, re.IGNORECASE):
            out = out.rstrip("; ") + " ON CONFLICT DO NOTHING"

    out = _DATETIME_OFFSET_RE.sub(r"(NOW() + INTERVAL '\1')", out)
    out = _DATETIME_NOW_RE.sub("NOW()", out)
    out = re.sub(r"\bIFNULL\s*\(", "COALESCE(", out, flags=re.IGNORECASE)

    # 6. Placeholder conversion
    out = _replace_qmark_placeholders(out, style=placeholder_style)
    return out, False


class PGRow:
    """Row wrapper matching sqlite3.Row / aiosqlite.Row.

    - `iter(row)` and tuple unpacking yield column VALUES (identical to sqlite3.Row).
    - `dict(row)` uses `.keys()` + `row[k]` to produce `{col: val}`.
    - Supports `row['col']`, `row[0]`, `row.get('col')`, `'col' in row`, and `len(row)`.
    """

    __slots__ = ("_keys", "_values", "_data")

    def __init__(self, record: Any) -> None:
        if isinstance(record, list):
            # Sequence of (col_name, value) pairs (preserves duplicate unnamed cols like coalesce)
            self._keys = tuple(k for k, _ in record)
            self._values = tuple(v for _, v in record)
            self._data = dict(record)
        else:
            self._keys = tuple(record.keys())
            self._values = tuple(record[i] for i in range(len(self._keys))) if not isinstance(record, dict) else tuple(record.values())
            self._data = dict(zip(self._keys, self._values))

    def keys(self) -> tuple[str, ...]:
        return self._keys

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def __contains__(self, key: object) -> bool:
        return key in self._data

    def __getitem__(self, key: str | int | slice) -> Any:
        if isinstance(key, (int, slice)):
            return self._values[key]
        return self._data[key]

    def __iter__(self) -> Iterator[Any]:
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)

    def __repr__(self) -> str:
        return f"PGRow({self._data!r})"


class AsyncPGCursorAdapter:
    """aiosqlite.Cursor-compatible wrapper backed by pre-fetched asyncpg records."""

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

    async def fetchone(self) -> PGRow | None:
        if self._idx >= len(self._rows):
            return None
        row = self._rows[self._idx]
        self._idx += 1
        return row

    async def fetchall(self) -> list[PGRow]:
        if self._idx == 0:
            self._idx = len(self._rows)
            return list(self._rows)
        rem = self._rows[self._idx :]
        self._idx = len(self._rows)
        return rem

    async def fetchmany(self, size: int = 1) -> list[PGRow]:
        end = self._idx + max(0, size)
        chunk = self._rows[self._idx : end]
        self._idx = min(len(self._rows), end)
        return chunk

    async def close(self) -> None:
        return None

    async def __aenter__(self) -> AsyncPGCursorAdapter:
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None


class _ExecuteAwaitable:
    """Supports both `cur = await db.execute(...)` and `async with db.execute(...) as cur:`."""

    def __init__(self, coro: Any) -> None:
        self._coro = coro
        self._cursor: AsyncPGCursorAdapter | None = None

    def __await__(self) -> Any:
        return self._coro.__await__()

    async def __aenter__(self) -> AsyncPGCursorAdapter:
        self._cursor = await self._coro
        return self._cursor

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        if self._cursor is not None:
            await self._cursor.close()


def _parse_rowcount(status: str) -> int:
    m = _STATUS_COUNT_RE.search(status or "")
    return int(m.group(1)) if m else -1


def _should_append_returning_star(pg_sql: str) -> bool:
    """Append RETURNING * only on INSERT ... VALUES without an existing RETURNING clause.

    Using RETURNING * (instead of RETURNING id) is safe on tables that have no `id` column
    (such as `users` and `global_usage`), while still populating `cursor.lastrowid` whenever
    an integer `id` column exists.
    """
    if _HAS_RETURNING_RE.search(pg_sql):
        return False
    return bool(_INSERT_VALUES_RE.match(pg_sql))


class AsyncPGConnectionAdapter:
    """aiosqlite.Connection-compatible wrapper around an asyncpg Pool (PgBouncer-safe)."""

    def __init__(self, pool: Any) -> None:
        self._pool = pool

    def execute(self, sql: str, parameters: Sequence[Any] | None = None) -> _ExecuteAwaitable:
        return _ExecuteAwaitable(self._execute_impl(sql, parameters))

    async def _execute_impl(
        self, sql: str, parameters: Sequence[Any] | None = None
    ) -> AsyncPGCursorAdapter:
        pg_sql, is_noop = translate_sqlite_to_pg(sql)
        if is_noop:
            return AsyncPGCursorAdapter(rows=[], rowcount=0, lastrowid=None)

        args = tuple(parameters) if parameters is not None else ()
        upper = pg_sql.lstrip().upper()

        async with self._pool.acquire() as conn:
            # Query returning rows: SELECT / WITH / explicit RETURNING
            if upper.startswith(("SELECT", "WITH")) or _HAS_RETURNING_RE.search(pg_sql):
                records = await conn.fetch(pg_sql, *args)
                rows = [PGRow(r) for r in records]
                last_id = self._extract_last_id(rows)
                return AsyncPGCursorAdapter(rows=rows, rowcount=len(rows), lastrowid=last_id)

            # Single-row INSERT ... VALUES -> safe RETURNING * for lastrowid & rowcount
            if _should_append_returning_star(pg_sql):
                ret_sql = pg_sql.rstrip("; ") + " RETURNING *"
                records = await conn.fetch(ret_sql, *args)
                rows = [PGRow(r) for r in records]
                last_id = self._extract_last_id(rows)
                return AsyncPGCursorAdapter(rows=rows, rowcount=len(rows), lastrowid=last_id)

            status = await conn.execute(pg_sql, *args)
            return AsyncPGCursorAdapter(rows=[], rowcount=_parse_rowcount(status), lastrowid=None)

    @staticmethod
    def _extract_last_id(rows: list[PGRow]) -> int | None:
        if not rows:
            return None
        last = rows[-1]
        if "id" in last and isinstance(last["id"], int):
            return int(last["id"])
        return None

    async def executemany(self, sql: str, seq_of_parameters: Sequence[Sequence[Any]]) -> AsyncPGCursorAdapter:
        pg_sql, is_noop = translate_sqlite_to_pg(sql)
        if is_noop:
            return AsyncPGCursorAdapter(rows=[], rowcount=0, lastrowid=None)
        params_list = [tuple(p) for p in seq_of_parameters]
        if not params_list:
            return AsyncPGCursorAdapter(rows=[], rowcount=0, lastrowid=None)
        async with self._pool.acquire() as conn:
            await conn.executemany(pg_sql, params_list)
        return AsyncPGCursorAdapter(rows=[], rowcount=len(params_list), lastrowid=None)

    async def executescript(self, sql_script: str) -> None:
        for stmt in sql_script.split(";"):
            stmt = stmt.strip()
            if stmt:
                await self._execute_impl(stmt)

    async def commit(self) -> None:
        # Pool queries execute in autocommit mode (best practice for PgBouncer Transaction Pooler).
        return None

    async def rollback(self) -> None:
        return None

    async def close(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None

    async def __aenter__(self) -> AsyncPGConnectionAdapter:
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        return None


async def create_pg_adapter(dsn: str) -> AsyncPGConnectionAdapter:
    """Create an asyncpg connection pool configured for Supabase Transaction Pooler."""
    try:
        import asyncpg  # type: ignore[import-not-found]
    except ImportError as exc:
        raise RuntimeError(
            "asyncpg is required when DATABASE_URL is set. Install it with `pip install asyncpg`."
        ) from exc

    ssl_opt: str | bool = False if "sslmode=disable" in dsn.lower() else "require"
    pool = await asyncpg.create_pool(
        dsn=dsn,
        min_size=1,
        max_size=10,
        command_timeout=30.0,
        statement_cache_size=0,  # Mandatory for Supabase Transaction Pooler (PgBouncer port 6543)
        ssl=ssl_opt,
    )
    logging.info("Connected to PostgreSQL via asyncpg pool (statement_cache_size=0)")
    return AsyncPGConnectionAdapter(pool)
