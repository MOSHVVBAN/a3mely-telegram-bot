"""Storage, schema init, TTL plan cache, and config helpers for A3MELY Billing."""
from __future__ import annotations

import logging
import os
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from core.db_pg_sync import get_sync_db

_PLAN_CACHE_TTL_SEC = 60.0
_CACHE_LOCK = threading.Lock()
_PLAN_CACHE: dict[int, tuple[float, dict[str, Any]]] = {}
_INIT_DBS: set[str] = set()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _to_iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def _parse_dt(val: Any) -> datetime | None:
    if val is None or val == "":
        return None
    if isinstance(val, datetime):
        return val if val.tzinfo is not None else val.replace(tzinfo=timezone.utc)
    try:
        s = str(val).strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(s)
        return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)
    except Exception:
        return None


def _ensure_tables(conn: Any, cache_key: str) -> None:
    if cache_key in _INIT_DBS:
        return
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS billing_subscriptions (
            user_id INTEGER PRIMARY KEY,
            plan TEXT NOT NULL DEFAULT 'free',
            status TEXT NOT NULL DEFAULT 'active',
            started_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            expires_at TIMESTAMP,
            source TEXT NOT NULL DEFAULT 'manual',
            updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS payment_requests (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            plan TEXT NOT NULL DEFAULT 'pro',
            amount REAL NOT NULL DEFAULT 0,
            method TEXT NOT NULL DEFAULT 'instapay',
            sender_ref TEXT NOT NULL DEFAULT '',
            extracted_ref TEXT NOT NULL DEFAULT '',
            extracted_amount REAL,
            receipt_hash TEXT UNIQUE NOT NULL,
            receipt_url TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            reviewed_by INTEGER,
            review_note TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            reviewed_at TIMESTAMP
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS subscription_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            action TEXT NOT NULL,
            plan TEXT NOT NULL,
            duration_days INTEGER NOT NULL DEFAULT 30,
            request_id INTEGER,
            detail TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    try:
        conn.execute("ALTER TABLE payment_requests ADD COLUMN receipt_url TEXT NOT NULL DEFAULT ''")
    except Exception:
        pass
    conn.commit()
    _INIT_DBS.add(cache_key)


def _open_db(db_path: Path | str | None = None) -> Any:
    conn = get_sync_db(db_path, timeout=5.0)
    _ensure_tables(conn, str(db_path or "default"))
    return conn


def invalidate_user_plan_cache(user_id: int) -> None:
    with _CACHE_LOCK:
        _PLAN_CACHE.pop(int(user_id), None)


def clear_plan_cache() -> None:
    with _CACHE_LOCK:
        _PLAN_CACHE.clear()
    _INIT_DBS.clear()


def is_owner_user(user_id: int) -> bool:
    try:
        uid = int(user_id)
        for env_name in ("OWNER_ID", "OWNER_USER_ID", "ADMIN_USER_ID"):
            raw = os.getenv(env_name, "").strip()
            if raw and int(raw) == uid:
                return True
        from core.web_telemetry_store import is_admin_user
        if is_admin_user(uid):
            return True
    except Exception:
        pass
    return False


def get_billing_plans_config() -> dict[str, Any]:
    """Return plan limits, Pro pricing, and Egyptian transfer instructions from env vars."""
    free_5h = max(1, int(os.getenv("USER_5H_TOKEN_LIMIT", "60000")))
    free_wk = max(1, int(os.getenv("USER_WEEKLY_TOKEN_LIMIT", "500000")))
    pro_5h = max(free_5h, int(os.getenv("PRO_5H_TOKEN_LIMIT", str(free_5h * 5))))
    pro_wk = max(free_wk, int(os.getenv("PRO_WEEKLY_TOKEN_LIMIT", str(free_wk * 5))))
    try:
        pro_price = float(os.getenv("PRO_PRICE_EGP", "150").strip() or "150")
    except ValueError:
        pro_price = 150.0
    mult = round(pro_5h / free_5h, 1)
    return {
        "currency": "EGP",
        "pro_price_egp": pro_price,
        "duration_days": 30,
        "instapay_handle": os.getenv("INSTAPAY_HANDLE", "").strip(),
        "vodafone_cash_number": os.getenv("VODAFONE_CASH_NUMBER", "").strip(),
        "multiplier": mult,
        "limits": {
            "free": {"window_5h": free_5h, "weekly": free_wk},
            "pro": {"window_5h": pro_5h, "weekly": pro_wk},
        },
        "plans": [
            {
                "id": "free",
                "name": "Free",
                "price_egp": 0,
                "features": [
                    "الاستخدام اليومي والأسبوعي الأساسي",
                    "المحادثات والأدوات والتحكم في الأجهزة",
                ],
            },
            {
                "id": "pro",
                "name": "Pro",
                "price_egp": pro_price,
                "duration_days": 30,
                "features": [
                    f"رصيد استخدام أكبر {round(pro_5h / free_5h)}x في نافذة الـ 5 ساعات والأسبوع",
                    "أولوية في معالجة المهام الطويلة والتحكم التلقائي",
                    "تفعيل فوري لمدة 30 يوماً وتمديد تلقائي عند التجديد",
                ],
            },
        ],
    }


def get_user_subscription(user_id: int, *, db_path: Path | str | None = None) -> dict[str, Any]:
    """Return active subscription record with 60s in-memory TTL cache (Owner always exempt/pro)."""
    uid = int(user_id)
    now_mono = time.monotonic()
    if db_path is None:
        with _CACHE_LOCK:
            cached = _PLAN_CACHE.get(uid)
            if cached and (now_mono - cached[0]) < _PLAN_CACHE_TTL_SEC:
                return dict(cached[1])

    owner = is_owner_user(uid)
    result: dict[str, Any] = {
        "user_id": uid,
        "plan": "pro" if owner else "free",
        "status": "owner" if owner else "active",
        "expires_at": None,
        "source": "owner" if owner else "default",
        "is_owner": owner,
    }
    if not owner:
        try:
            with _open_db(db_path) as conn:
                row = conn.execute(
                    "SELECT plan, status, expires_at, source FROM billing_subscriptions WHERE user_id = ?",
                    (uid,),
                ).fetchone()
                if row:
                    plan = str(row["plan"] or "free").lower()
                    status = str(row["status"] or "active").lower()
                    exp_dt = _parse_dt(row["expires_at"])
                    if plan == "pro" and status == "active":
                        if exp_dt is None or exp_dt > _utcnow():
                            result.update({"plan": "pro", "status": "active", "expires_at": _to_iso(exp_dt), "source": str(row["source"] or "manual")})
                        else:
                            result.update({"plan": "free", "status": "expired", "expires_at": _to_iso(exp_dt), "source": str(row["source"] or "manual")})
        except Exception:
            logging.debug("get_user_subscription fallback to free for %s", uid, exc_info=True)

    if db_path is None:
        with _CACHE_LOCK:
            _PLAN_CACHE[uid] = (now_mono, dict(result))
    return result


def get_user_plan(user_id: int, *, db_path: Path | str | None = None) -> str:
    return str(get_user_subscription(user_id, db_path=db_path).get("plan") or "free")


def get_pending_payment_request(user_id: int, *, db_path: Path | str | None = None) -> dict[str, Any] | None:
    try:
        with _open_db(db_path) as conn:
            row = conn.execute(
                "SELECT id, plan, amount, method, status, created_at "
                "FROM payment_requests WHERE user_id = ? AND status = 'pending' ORDER BY id DESC LIMIT 1",
                (int(user_id),),
            ).fetchone()
            if not row:
                return None
            return {
                "id": int(row["id"]),
                "plan": str(row["plan"]),
                "amount": float(row["amount"] or 0),
                "method": str(row["method"] or ""),
                "status": str(row["status"] or "pending"),
                "created_at": str(row["created_at"] or ""),
            }
    except Exception:
        return None


def _upsert_pro_subscription(
    conn: Any,
    user_id: int,
    *,
    plan: str = "pro",
    duration_days: int = 30,
    source: str = "receipt",
    action: str = "approved",
    request_id: int | None = None,
    detail: str = "",
) -> dict[str, Any]:
    uid = int(user_id)
    now = _utcnow()
    row = conn.execute(
        "SELECT plan, status, expires_at FROM billing_subscriptions WHERE user_id = ?",
        (uid,),
    ).fetchone()
    base_dt = now
    if row and str(row["plan"]).lower() == plan and str(row["status"]).lower() == "active":
        existing_exp = _parse_dt(row["expires_at"])
        if existing_exp and existing_exp > now:
            base_dt = existing_exp

    new_exp = base_dt + timedelta(days=max(1, int(duration_days)))
    now_iso, exp_iso = _to_iso(now), _to_iso(new_exp)

    conn.execute(
        """
        INSERT INTO billing_subscriptions (user_id, plan, status, started_at, expires_at, source, updated_at)
        VALUES (?, ?, 'active', ?, ?, ?, ?)
        ON CONFLICT(user_id) DO UPDATE SET
            plan = EXCLUDED.plan, status = 'active', expires_at = EXCLUDED.expires_at,
            source = EXCLUDED.source, updated_at = EXCLUDED.updated_at
        """,
        (uid, plan, now_iso, exp_iso, source, now_iso),
    )
    conn.execute(
        "INSERT INTO subscription_logs (user_id, action, plan, duration_days, request_id, detail, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (uid, action, plan, int(duration_days), request_id, detail[:200], now_iso),
    )
    conn.commit()
    invalidate_user_plan_cache(uid)
    return {"user_id": uid, "plan": plan, "status": "active", "expires_at": exp_iso, "source": source}
