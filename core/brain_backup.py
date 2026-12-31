"""Automatic persistent backup & restore of `a3mely.db` to a private Hugging Face Dataset
so learned knowledge, slang patterns, and paired phones survive every Space restart."""
import asyncio
import logging
import os
import shutil
import sqlite3
import uuid
from pathlib import Path

from huggingface_hub import HfApi, hf_hub_download

from core.db import DB_PATH, get_db, is_postgres

DATASET_REPO = os.getenv("BRAIN_BACKUP_REPO", "moshvvban/a3mely-brain-db")
_BACKUP_LOCK = asyncio.Lock()


def _get_hf_token() -> str:
    return os.getenv("HF_STORAGE_TOKEN", "").strip()


def restore_db_on_startup() -> bool:
    """Download latest `a3mely.db` snapshot from private HF Dataset before opening SQLite."""
    if is_postgres():
        logging.info("PostgreSQL active (DATABASE_URL set); skipping SQLite HF Dataset restore.")
        return False
    token = _get_hf_token()
    if not token:
        return False
    api = HfApi(token=token)
    try:
        api.create_repo(repo_id=DATASET_REPO, repo_type="dataset", private=True, exist_ok=True)
    except Exception:
        pass
    for remote_name in ("a3mely.db", "instinct.db"):
        try:
            downloaded = hf_hub_download(
                repo_id=DATASET_REPO,
                filename=remote_name,
                repo_type="dataset",
                token=token,
            )
            if downloaded and Path(downloaded).exists() and Path(downloaded).stat().st_size > 4096:
                shutil.copy2(downloaded, DB_PATH)
                logging.info("Restored self-learning DB (%d bytes) from %s/%s", DB_PATH.stat().st_size, DATASET_REPO, remote_name)
                return True
        except Exception as exc:
            logging.info("Remote DB snapshot %s not found (%s)", remote_name, exc)
    return False


async def backup_db_snapshot() -> bool:
    """Create a safe SQLite online backup copy and upload it to the private HF Dataset."""
    if is_postgres():
        logging.debug("PostgreSQL active (DATABASE_URL set); skipping SQLite HF Dataset backup.")
        return False
    token = _get_hf_token()
    if not token or not DB_PATH.exists():
        return False
    async with _BACKUP_LOCK:
        snap_path = DB_PATH.parent / f"a3mely_snapshot_{uuid.uuid4().hex[:8]}.db"
        try:
            db = await get_db()
            try:
                await db.execute("PRAGMA wal_checkpoint(PASSIVE)")
            except Exception as ckpt_exc:
                logging.debug("Skipping passive WAL checkpoint before snapshot (%s)", ckpt_exc)

            def _make_atomic_snapshot() -> None:
                with sqlite3.connect(str(DB_PATH), timeout=30) as src, sqlite3.connect(str(snap_path)) as dst:
                    src.execute("PRAGMA busy_timeout = 30000")
                    src.backup(dst, pages=100, sleep=0.05)

            await asyncio.to_thread(_make_atomic_snapshot)

            def _upload() -> None:
                api = HfApi(token=token)
                api.create_repo(repo_id=DATASET_REPO, repo_type="dataset", private=True, exist_ok=True)
                api.upload_file(
                    path_or_fileobj=str(snap_path),
                    path_in_repo="a3mely.db",
                    repo_id=DATASET_REPO,
                    repo_type="dataset",
                    commit_message="Auto-sync self-learning brain DB",
                )

            await asyncio.to_thread(_upload)
            return True
        except Exception:
            logging.exception("DB snapshot upload failed")
            return False
        finally:
            snap_path.unlink(missing_ok=True)


async def periodic_backup_loop(interval_sec: int = 300) -> None:
    """Background task backing up learned knowledge & paired devices every 5 minutes."""
    last_mtime = 0.0
    while True:
        await asyncio.sleep(interval_sec)
        try:
            wal_path = Path(f"{DB_PATH}-wal")
            mtime = max(
                DB_PATH.stat().st_mtime if DB_PATH.exists() else 0.0,
                wal_path.stat().st_mtime if wal_path.exists() else 0.0,
            )
            if mtime > last_mtime:
                if await backup_db_snapshot():
                    last_mtime = mtime
        except Exception:
            pass
