"""Compact 8-Line User Dossier builder (Zero-API, Zero Prompt Bloat).

Synthesizes a crisp, always-accurate <= 8 line summary of the user (name, role/work,
saved websites/stores, active proactive monitors, and top persistent facts) from SQLite
so the AI always understands who the user is without injecting noisy memory dumps.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

_DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "a3mely.db"


def _query_dossier_rows(user_id: int) -> dict[str, Any]:
    from core.db_pg import is_postgres_enabled
    from core.db_pg_sync import get_sync_db
    out: dict[str, Any] = {"profile": {}, "hosts": [], "monitors": [], "facts": []}
    if not is_postgres_enabled() and not _DEFAULT_DB_PATH.is_file():
        return out
    try:
        with get_sync_db(_DEFAULT_DB_PATH, timeout=3.0) as conn:
            conn.row_factory = sqlite3.Row
            # Saved encrypted login hosts (e.g. elaser-iota.vercel.app) — hostnames ONLY, zero secrets!
            try:
                rows = conn.execute(
                    "SELECT root_host FROM web_login_creds WHERE user_id = ? ORDER BY updated_at DESC LIMIT 5",
                    (int(user_id),),
                ).fetchall()
                out["hosts"] = [str(r["root_host"]) for r in rows if r["root_host"]]
            except Exception:
                pass
            # Active proactive monitors
            try:
                rows = conn.execute(
                    "SELECT label, url, interval_min FROM proactive_monitors WHERE user_id = ? AND active = 1 ORDER BY id DESC LIMIT 3",
                    (int(user_id),),
                ).fetchall()
                raw_mons = [f"{r['label'] or r['url']} ({r['interval_min']}m)" for r in rows]
                out["monitors"] = list(dict.fromkeys(raw_mons))
            except Exception:
                pass
            # Smart profile core fields
            try:
                row = conn.execute(
                    "SELECT full_name, job_title, skills, university, city FROM user_smart_profiles WHERE user_id = ?",
                    (int(user_id),),
                ).fetchone()
                if row:
                    out["profile"] = {k: str(row[k] or "").strip() for k in row.keys() if row[k]}
            except Exception:
                pass
            # Top 3 most recent user facts
            try:
                rows = conn.execute(
                    "SELECT fact FROM memories WHERE user_id = ? ORDER BY id DESC LIMIT 3",
                    (int(user_id),),
                ).fetchall()
                out["facts"] = [str(r["fact"]).strip()[:220] for r in rows if r["fact"]]
            except Exception:
                pass
    except Exception:
        pass
    return out


def build_compact_user_dossier(user_id: int, user_first_name: str = "") -> str:
    """Return a concise <= 8-line user dossier block for the system prompt."""
    data = _query_dossier_rows(user_id)
    prof = data["profile"]
    lines: list[str] = []

    name = prof.get("full_name") or user_first_name.strip()
    role = prof.get("job_title") or ""
    loc = prof.get("city") or ""
    if name or role or loc:
        bits = [b for b in (name, role, loc) if b]
        lines.append("• User: " + " | ".join(bits))
    if prof.get("university"):
        lines.append(f"• Education: {prof['university'][:90]}")
    if prof.get("skills"):
        lines.append(f"• Skills: {prof['skills'][:130]}")
    if data["hosts"]:
        lines.append("• Connected Sites (auto-login ready): " + ", ".join(data["hosts"]))
    if data["monitors"]:
        lines.append("• Active Proactive Monitors: " + ", ".join(data["monitors"]))
    for f in data["facts"][:3]:
        lines.append(f"• Note: {f}")

    if not lines:
        return ""
    return "Compact User Dossier (authoritative summary):\n" + "\n".join(lines[:8])
