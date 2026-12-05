"""Automatic persistent backup & restore of `instinct.db` to a private Hugging Face Dataset
so learned knowledge, slang patterns, and paired phones survive every Space restart."""
import asyncio
import logging
import os
import shutil
from pathlib import Path

from huggingface_hub import HfApi, hf_hub_download

from db import DB_PATH, get_db

DATASET_REPO = os.getenv("BRAIN_BACKUP_REPO", "moshvvban/a3mely-brain-db")


def _get_hf_token() -> str:
    return os.getenv("HF_STORAGE_TOKEN", "").strip()


def restore_db_on_startup() -> bool:
    """Download latest `instinct.db` snapshot from private HF Dataset before opening SQLite."""
    token = _get_hf_token()
    if not token:
        return False
    try:
        api = HfApi(token=token)
        api.create_repo(repo_id=DATASET_REPO, repo_type="dataset", private=True, exist_ok=True)
        downloaded = hf_hub_download(
            repo_id=DATASET_REPO,
            filename="instinct.db",
            repo_type="dataset",
            token=token,
        )
        if downloaded and Path(downloaded).exists() and Path(downloaded).stat().st_size > 4096:
            shutil.copy2(downloaded, DB_PATH)
            logging.info("Restored self-learning DB (%d bytes) from %s", DB_PATH.stat().st_size, DATASET_REPO)
            return True
    except Exception as exc:
        logging.info("No existing remote DB snapshot yet (%s)", exc)
    return False


async def backup_db_snapshot() -> bool:
    """Create a safe SQLite online backup copy and upload it to the private HF Dataset."""
    token = _get_hf_token()
    if not token or not DB_PATH.exists():
        return False
    snap_path = DB_PATH.parent / "instinct_snapshot.db"
    try:
        db = await get_db()
        await db.execute("PRAGMA wal_checkpoint(PASSIVE)")
        shutil.copy2(DB_PATH, snap_path)

        def _upload() -> None:
            api = HfApi(token=token)
            api.create_repo(repo_id=DATASET_REPO, repo_type="dataset", private=True, exist_ok=True)
            api.upload_file(
                path_or_fileobj=str(snap_path),
                path_in_repo="instinct.db",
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
