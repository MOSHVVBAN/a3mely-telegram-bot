"""Unit tests for core/db_pg.py SQLite->PostgreSQL translator and AsyncPGConnectionAdapter."""
from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from core import db as db_mod
from core.db_pg import (
    AsyncPGConnectionAdapter,
    PGRow,
    _should_append_returning_star,
    translate_sqlite_to_pg,
)


class _FakeAsyncPGConn:
    def __init__(self, fetch_result=None, exec_status="UPDATE 1"):
        self.calls: list[tuple[str, str, tuple]] = []
        self._fetch_result = fetch_result if fetch_result is not None else []
        self._exec_status = exec_status

    async def fetch(self, sql: str, *args):
        self.calls.append(("fetch", sql, args))
        return self._fetch_result

    async def execute(self, sql: str, *args):
        self.calls.append(("execute", sql, args))
        return self._exec_status

    async def executemany(self, sql: str, params_list):
        self.calls.append(("executemany", sql, tuple(params_list)))


class _FakePool:
    def __init__(self, conn: _FakeAsyncPGConn):
        self._conn = conn
        self.closed = False

    def acquire(self):
        conn = self._conn

        class _Ctx:
            async def __aenter__(self):
                return conn

            async def __aexit__(self, exc_type, exc, tb):
                return None

        return _Ctx()

    async def close(self):
        self.closed = True


class TestSQLiteToPGTranslator(unittest.TestCase):
    def test_qmark_conversion_ignores_string_literals(self):
        sql = "SELECT * FROM messages WHERE content = 'what?' AND user_id = ? AND role = ?"
        pg, noop = translate_sqlite_to_pg(sql)
        self.assertFalse(noop)
        self.assertEqual(
            pg,
            "SELECT * FROM messages WHERE content = 'what?' AND user_id = $1 AND role = $2",
        )

    def test_create_table_autoincrement_and_bigint_ids(self):
        sql = """
        CREATE TABLE IF NOT EXISTS reminders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            chat_id INTEGER NOT NULL,
            amount REAL DEFAULT 0
        )
        """
        pg, noop = translate_sqlite_to_pg(sql)
        self.assertFalse(noop)
        self.assertIn("id BIGSERIAL PRIMARY KEY", pg)
        self.assertIn("user_id BIGINT NOT NULL", pg)
        self.assertIn("chat_id BIGINT NOT NULL", pg)
        self.assertIn("amount DOUBLE PRECISION DEFAULT 0", pg)

    def test_insert_or_replace_known_tables(self):
        sql = "INSERT OR REPLACE INTO islamic_prayer_cache (cache_key, timings_json) VALUES (?, ?)"
        pg, noop = translate_sqlite_to_pg(sql)
        self.assertFalse(noop)
        self.assertEqual(
            pg,
            "INSERT INTO islamic_prayer_cache (cache_key, timings_json) VALUES ($1, $2) "
            "ON CONFLICT (cache_key) DO UPDATE SET timings_json = EXCLUDED.timings_json",
        )

    def test_insert_or_ignore(self):
        sql = "INSERT OR IGNORE INTO users (user_id, chat_id) VALUES (?, ?)"
        pg, noop = translate_sqlite_to_pg(sql)
        self.assertFalse(noop)
        self.assertEqual(
            pg,
            "INSERT INTO users (user_id, chat_id) VALUES ($1, $2) ON CONFLICT DO NOTHING",
        )

    def test_datetime_and_sqlite_master_and_pragma(self):
        pg_dt, _ = translate_sqlite_to_pg(
            "SELECT * FROM tickets WHERE created_at >= datetime('now', '-30 minutes')"
        )
        self.assertIn("(NOW() + INTERVAL '-30 minutes')", pg_dt)

        pg_sm, _ = translate_sqlite_to_pg(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='dynamic_eval_cases'"
        )
        self.assertIn("FROM pg_tables WHERE schemaname = 'public' AND tablename = 'dynamic_eval_cases'", pg_sm)

        pg_ti, noop_ti = translate_sqlite_to_pg("PRAGMA table_info(pc_sessions)")
        self.assertFalse(noop_ti)
        self.assertIn("information_schema.columns", pg_ti)
        self.assertIn("table_name = 'pc_sessions'", pg_ti)

        pg_wal, noop_wal = translate_sqlite_to_pg("PRAGMA wal_checkpoint(PASSIVE)")
        self.assertTrue(noop_wal)
        self.assertEqual(pg_wal, "")

    def test_alter_table_add_column_idempotent(self):
        pg, noop = translate_sqlite_to_pg("ALTER TABLE reminders ADD COLUMN fired_at TEXT DEFAULT NULL")
        self.assertFalse(noop)
        self.assertIn("ADD COLUMN IF NOT EXISTS fired_at", pg)

    def test_returning_star_detection(self):
        self.assertTrue(_should_append_returning_star("INSERT INTO users (user_id) VALUES ($1)"))
        self.assertFalse(_should_append_returning_star("INSERT INTO tasks (title) VALUES ($1) RETURNING id"))
        self.assertFalse(_should_append_returning_star("UPDATE tasks SET done = 1 WHERE id = $1"))


class TestAsyncPGAdapter(unittest.IsolatedAsyncioTestCase):
    async def test_insert_without_id_column_uses_returning_star_safely(self):
        fake_conn = _FakeAsyncPGConn(fetch_result=[{"user_id": 850_000_000_001, "chat_id": 850_000_000_001}])
        adapter = AsyncPGConnectionAdapter(_FakePool(fake_conn))
        cur = await adapter.execute(
            "INSERT INTO users (user_id, chat_id) VALUES (?, ?) ON CONFLICT(user_id) DO UPDATE SET chat_id = excluded.chat_id",
            (850_000_000_001, 850_000_000_001),
        )
        self.assertEqual(cur.rowcount, 1)
        self.assertIsNone(cur.lastrowid)
        self.assertTrue(fake_conn.calls[0][1].endswith("RETURNING *"))

    async def test_insert_with_id_column_populates_lastrowid(self):
        fake_conn = _FakeAsyncPGConn(fetch_result=[{"id": 42, "title": "test"}])
        adapter = AsyncPGConnectionAdapter(_FakePool(fake_conn))
        cur = await adapter.execute("INSERT INTO tasks (user_id, title) VALUES (?, ?)", (123, "test"))
        self.assertEqual(cur.lastrowid, 42)
        self.assertEqual(cur.rowcount, 1)

    async def test_pg_row_dict_and_index_access(self):
        row = PGRow({"id": 7, "title": "hello"})
        self.assertEqual(row["title"], "hello")
        self.assertEqual(row[0], 7)
        self.assertEqual(dict(row), {"id": 7, "title": "hello"})
        a, b = row
        self.assertEqual((a, b), (7, "hello"))

        dup = PGRow([("tid", "t1"), ("coalesce", 1), ("coalesce", 0)])
        tid, pinned, archived = dup
        self.assertEqual((tid, pinned, archived), ("t1", 1, 0))
        self.assertEqual(len(dup), 3)

    async def test_sqlite_fallback_when_database_url_unset(self):
        with patch.dict(os.environ, {"DATABASE_URL": ""}, clear=False):
            self.assertFalse(db_mod.is_postgres())


class TestSyncPGAdapter(unittest.TestCase):
    def test_pyformat_placeholder_and_percent_escaping(self):
        pg, noop = translate_sqlite_to_pg(
            "SELECT * FROM web_user_threads WHERE title LIKE '%foo%' AND user_id = ?",
            placeholder_style="pyformat",
        )
        self.assertFalse(noop)
        self.assertEqual(
            pg,
            "SELECT * FROM web_user_threads WHERE title LIKE '%%foo%%' AND user_id = %s",
        )

    def test_sync_adapter_custom_temp_sqlite_override_honored(self):
        import sqlite3
        import tempfile
        from core.db_pg_sync import get_sync_db

        with tempfile.TemporaryDirectory() as td:
            tmp_db = os.path.join(td, "isolated_test.db")
            with patch.dict(os.environ, {"DATABASE_URL": "postgresql://example/db"}, clear=False):
                conn = get_sync_db(tmp_db)
                self.assertIsInstance(conn, sqlite3.Connection)
                conn.close()

    def test_brain_backup_skips_when_postgres_active(self):
        import asyncio
        from core import brain_backup

        with patch.dict(os.environ, {"DATABASE_URL": "postgresql://example/db"}, clear=False):
            self.assertFalse(brain_backup.restore_db_on_startup())
            self.assertFalse(asyncio.run(brain_backup.backup_db_snapshot()))


if __name__ == "__main__":
    unittest.main()
