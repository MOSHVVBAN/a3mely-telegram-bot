"""Modular Social Video Downloader (TikTok, Instagram Reels, YouTube Shorts, FB) via yt-dlp ($0 API)."""
import asyncio
import os
import re
import tempfile
from pathlib import Path

from aiogram import Bot
from aiogram.types import BufferedInputFile

from core.db import record_local_brain_hit
from features.video_montage import remember_user_video

_URL_RE = re.compile(
    r"(https?://(?:www\.|m\.|vm\.|vt\.)?(?:tiktok\.com|instagram\.com/(?:reel|reels|p)|youtube\.com/shorts|youtu\.be|fb\.watch|facebook\.com/reel)/\S+)",
    flags=re.IGNORECASE,
)


def _download_sync(url: str, out_dir: str) -> str | None:
    import yt_dlp

    out_tmpl = str(Path(out_dir) / "video.%(ext)s")
    opts = {
        "outtmpl": out_tmpl,
        "format": "mp4[filesize<48M]/best[ext=mp4][filesize<48M]/best[filesize<48M]/best",
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "merge_output_format": "mp4",
        "socket_timeout": 15,
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([url])
        for f in Path(out_dir).glob("video.*"):
            if f.stat().st_size > 5000:
                return str(f)
    except Exception:
        return None
    return None


async def try_local_video_download(
    bot: Bot | None, user_id: int, chat_id: int, clean_raw: str, today_str: str
) -> str | None:
    """Runs BEFORE the http:// filter so TikTok/Reels/Shorts links download instantly at $0 API cost."""
    m = _URL_RE.search(clean_raw)
    if not m or bot is None:
        return None
    url = m.group(1).strip()
    await record_local_brain_hit(today_str)
    status = await bot.send_message(chat_id=chat_id, text="📥 جاري تحميل الفيديو بدون علامة مائية... ثواني! ⚡")
    try:
        with tempfile.TemporaryDirectory(prefix="a3mely_dl_") as tmp:
            vid_path = await asyncio.wait_for(asyncio.to_thread(_download_sync, url, tmp), timeout=45.0)
            if not vid_path or not os.path.exists(vid_path):
                return "⚠️ تعذر تحميل الفيديو من الرابط ده (ممكن يكون حساب خاص أو محذوف)."
            size_mb = Path(vid_path).stat().st_size / (1024 * 1024)
            if size_mb > 49.5:
                return "⚠️ حجم الفيديو أكبر من حد تليجرام (50 ميجا)."
            sent = await bot.send_video(
                chat_id=chat_id,
                video=BufferedInputFile(Path(vid_path).read_bytes(), filename="a3mely_download.mp4"),
                caption="✅ تم تحميل الفيديو بنجاح بدون علامة مائية! 🎬",
            )
            if sent.video:
                remember_user_video(user_id, sent.video.file_id)
            return "__QR_SENT__"
    except asyncio.TimeoutError:
        return "⚠️ التحميل أخذ وقت طويل، جرب رابط تاني."
    finally:
        try:
            await status.delete()
        except Exception:
            pass
