"""Modular Smart Video Montage Studio (100% local ffmpeg + faster-whisper, $0 API)."""
import asyncio
import os
import re
import tempfile
from pathlib import Path
from aiogram import Bot
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup

from core.db import record_local_brain_hit

MAX_VIDEO_BYTES = 20 * 1024 * 1024  # Telegram Bot API download limit
_last_video: dict[int, str] = {}


def remember_user_video(user_id: int, file_id: str) -> None:
    _last_video[user_id] = file_id


def get_user_video(user_id: int) -> str | None:
    return _last_video.get(user_id)


def build_montage_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🎵 استخراج الصوت (MP3)", callback_data="vm:mp3"),
                InlineKeyboardButton(text="🔇 كتم الصوت", callback_data="vm:mute"),
            ],
            [
                InlineKeyboardButton(text="⚡ تسريع 1.5x", callback_data="vm:fast"),
                InlineKeyboardButton(text="🐢 تبطيء 0.75x", callback_data="vm:slow"),
            ],
            [
                InlineKeyboardButton(text="📦 ضغط الحجم", callback_data="vm:compress"),
                InlineKeyboardButton(text="📱 مقاس ريلز (9:16)", callback_data="vm:reels"),
            ],
            [
                InlineKeyboardButton(text="🎞️ تحويل لـ GIF", callback_data="vm:gif"),
                InlineKeyboardButton(text="✂️ قص السكتات (Jump Cut)", callback_data="vm:jumpcut"),
            ],
        ]
    )


async def _run_ffmpeg(args: list[str], timeout_sec: float = 90.0) -> bool:
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-y", "-hide_banner", "-loglevel", "error", *args,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        await asyncio.wait_for(proc.communicate(), timeout=timeout_sec)
        return proc.returncode == 0
    except asyncio.TimeoutError:
        proc.kill()
        return False


def _fmt_srt_time(sec: float) -> str:
    ms = int((sec - int(sec)) * 1000)
    s = int(sec)
    h, rem = divmod(s, 3600)
    m, sec_i = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{sec_i:02d},{ms:03d}"


def _build_srt_sync(audio_path: str) -> str:
    from voice.local_stt import _get_whisper_model

    model = _get_whisper_model()
    segments, _ = model.transcribe(
        audio_path,
        language="ar",
        beam_size=1,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 400},
    )
    lines: list[str] = []
    for idx, seg in enumerate(segments, start=1):
        txt = (seg.text or "").strip()
        if not txt:
            continue
        lines.append(f"{idx}\n{_fmt_srt_time(seg.start)} --> {_fmt_srt_time(seg.end)}\n{txt}\n")
    return "\n".join(lines).strip()


async def _remove_silences_ffmpeg(in_path: str, out_path: str) -> bool:
    """Detect silences (>0.55s below -32dB) and cut them cleanly (Jump Cut)."""
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-i", in_path, "-af", "silencedetect=noise=-32dB:d=0.55", "-f", "null", "-",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
    )
    _, err = await asyncio.wait_for(proc.communicate(), timeout=60.0)
    log = err.decode("utf-8", errors="ignore")

    starts = [float(x) for x in re.findall(r"silence_start:\s*([\d.]+)", log)]
    ends = [float(x) for x in re.findall(r"silence_end:\s*([\d.]+)", log)]
    dur_m = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", log)
    total_dur = (int(dur_m.group(1)) * 3600 + int(dur_m.group(2)) * 60 + float(dur_m.group(3))) if dur_m else 0.0
    if not starts or total_dur <= 0:
        return False

    keep: list[tuple[float, float]] = []
    cur = 0.0
    for i, s_start in enumerate(starts):
        if s_start - cur > 0.15:
            keep.append((cur, min(s_start + 0.08, total_dur)))
        cur = ends[i] - 0.05 if i < len(ends) else total_dur
    if total_dur - cur > 0.15:
        keep.append((max(0.0, cur), total_dur))
    if not keep or len(keep) > 45:
        return False

    v_expr = "+".join(f"between(t,{a:.2f},{b:.2f})" for a, b in keep)
    fc = f"[0:v]select='{v_expr}',setpts=N/FRAME_RATE/TB[v];[0:a]aselect='{v_expr}',asetpts=N/SR/TB[a]"
    return await _run_ffmpeg(["-i", in_path, "-filter_complex", fc, "-map", "[v]", "-map", "[a]", "-preset", "ultrafast", out_path])


async def process_video_action(
    bot: Bot, chat_id: int, file_id: str, action: str, start_ts: str = "", end_ts: str = ""
) -> str:
    """Download Telegram video, apply ffmpeg/whisper montage action, and send result."""
    with tempfile.TemporaryDirectory(prefix="a3mely_vm_") as tmp:
        in_path = str(Path(tmp) / "input.mp4")
        file_info = await bot.get_file(file_id)
        await bot.download_file(file_info.file_path, destination=in_path)

        if action == "mp3":
            out_path = str(Path(tmp) / "audio.mp3")
            ok = await _run_ffmpeg(["-i", in_path, "-vn", "-b:a", "192k", out_path])
            if not ok or not os.path.exists(out_path):
                return "⚠️ تعذر استخراج الصوت (تأكد إن الفيديو فيه صوت)."
            await bot.send_audio(
                chat_id=chat_id,
                audio=BufferedInputFile(Path(out_path).read_bytes(), filename="a3mely_audio.mp3"),
                caption="🎵 تم استخراج الصوت بجودة عالية ✅",
            )
            return "__VM_DONE__"

        if action == "srt":
            wav_path = str(Path(tmp) / "audio.wav")
            ok = await _run_ffmpeg(["-i", in_path, "-vn", "-ar", "16000", "-ac", "1", wav_path])
            if not ok:
                return "⚠️ تعذر استخراج الصوت للترجمة."
            srt_text = await asyncio.to_thread(_build_srt_sync, wav_path)
            if not srt_text:
                return "⚠️ لم يتم رصد كلام واضح في الفيديو."
            await bot.send_document(
                chat_id=chat_id,
                document=BufferedInputFile(srt_text.encode("utf-8"), filename="a3mely_subtitles.srt"),
                caption="📝 ملف الترجمة بالتوقيت (.srt) جاهز لـ CapCut أو Premiere ✅",
            )
            return "__VM_DONE__"

        if action == "gif":
            out_path = str(Path(tmp) / "out.gif")
            ok = await _run_ffmpeg(["-i", in_path, "-t", "12", "-vf", "fps=12,scale=480:-1:flags=lanczos", out_path])
            if not ok or not os.path.exists(out_path):
                return "⚠️ تعذر تحويل الفيديو لـ GIF."
            await bot.send_animation(
                chat_id=chat_id,
                animation=BufferedInputFile(Path(out_path).read_bytes(), filename="a3mely.gif"),
                caption="🎞️ تم التحويل لـ GIF بنجاح ✅",
            )
            return "__VM_DONE__"

        out_path = str(Path(tmp) / "output.mp4")
        caption = "🎬 تم التعديل بنجاح ✅"
        if action == "mute":
            ok = await _run_ffmpeg(["-i", in_path, "-c:v", "copy", "-an", out_path])
            caption = "🔇 تم كتم صوت الفيديو بنجاح ✅"
        elif action == "fast":
            ok = await _run_ffmpeg([
                "-i", in_path, "-filter_complex", "[0:v]setpts=0.6667*PTS[v];[0:a]atempo=1.5[a]",
                "-map", "[v]", "-map", "[a]", "-preset", "ultrafast", out_path,
            ])
            if not ok:
                ok = await _run_ffmpeg(["-i", in_path, "-vf", "setpts=0.6667*PTS", "-an", "-preset", "ultrafast", out_path])
            caption = "⚡ تم تسريع الفيديو 1.5x ✅"
        elif action == "slow":
            ok = await _run_ffmpeg([
                "-i", in_path, "-filter_complex", "[0:v]setpts=1.3333*PTS[v];[0:a]atempo=0.75[a]",
                "-map", "[v]", "-map", "[a]", "-preset", "ultrafast", out_path,
            ])
            if not ok:
                ok = await _run_ffmpeg(["-i", in_path, "-vf", "setpts=1.3333*PTS", "-an", "-preset", "ultrafast", out_path])
            caption = "🐢 تم تبطيء الفيديو 0.75x ✅"
        elif action == "compress":
            ok = await _run_ffmpeg(["-i", in_path, "-vcodec", "libx264", "-crf", "28", "-preset", "veryfast", "-acodec", "aac", "-b:a", "96k", out_path])
            caption = "📦 تم ضغط حجم الفيديو بنجاح ✅"
        elif action == "reels":
            ok = await _run_ffmpeg(["-i", in_path, "-vf", "crop='min(iw,ih*9/16)':'min(ih,iw*16/9)',scale=720:1280", "-preset", "ultrafast", "-c:a", "copy", out_path])
            caption = "📱 تم تحويل الفيديو لمقاس Reels / TikTok (9:16) ✅"
        elif action == "trim" and start_ts and end_ts:
            ok = await _run_ffmpeg(["-ss", start_ts, "-to", end_ts, "-i", in_path, "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", out_path])
            caption = f"✂️ تم قص الفيديو من {start_ts} إلى {end_ts} ✅"
        elif action == "jumpcut":
            ok = await _remove_silences_ffmpeg(in_path, out_path)
            if not ok:
                return "✨ الفيديو ده مفيهوش سكتات طويلة واضحة تتقص!"
            caption = "✂️ تم قص السكتات والصمت تلقائياً (Jump Cut) ✅"
        else:
            return "أمر مونتاج غير معروف."

        if not ok or not os.path.exists(out_path):
            return "⚠️ تعذر معالجة الفيديو، جرب فيديو أصغر أو صيغة MP4."
        await bot.send_video(
            chat_id=chat_id,
            video=BufferedInputFile(Path(out_path).read_bytes(), filename="a3mely_edited.mp4"),
            caption=caption,
        )
        return "__VM_DONE__"


async def try_local_video_trim(
    bot: Bot | None, user_id: int, chat_id: int, norm: str, today_str: str
) -> str | None:
    if any(k in norm for k in ("قص السكتات", "شيل السكتات", "احذف السكتات", "حذف الصمت", "قص الصمت", "jump cut")):
        if bot is None:
            return None
        fid = get_user_video(user_id)
        if not fid:
            return "🎬 ابعت الفيديو الأول، وبعدها اكتبلي «قص السكتات» أو اضغط زرار «✂️ قص السكتات تلقائياً»!"
        await record_local_brain_hit(today_str)
        res = await process_video_action(bot, chat_id, fid, "jumpcut")
        return "__QR_SENT__" if res == "__VM_DONE__" else res
    if any(k in norm for k in ("مونتاج", "تعديل فيديو", "تظبطلي فيديو", "تضبطلي فيديو", "تعدل فيديو", "اعمل مونتاج")):
        await record_local_brain_hit(today_str)
        return (
            "🎬 أيوة طبعاً! استوديو المونتاج جاهز — ابعتلي الفيديو هنا (لحد 20 ميجا) وهتظهرلك كل الأدوات فوراً:\n\n"
            "• 🎵 استخراج الصوت (MP3) أو 🔇 كتم الصوت\n"
            "• ⚡ تسريع / 🐢 تبطيء / 📦 ضغط الحجم\n"
            "• 📱 مقاس ريلز (9:16) / 🎞️ تحويل لـ GIF\n"
            "• 📝 ملف ترجمة بالتوقيت (SRT) / ✂️ قص بالثانية (مثلاً: قص من 0:05 لـ 0:20) 🚀"
        )
    m = re.search(r"قص(?:\s+الفيديو)?\s+من\s+(\d{1,2}:\d{2}(?::\d{2})?)\s+(?:الي|ل|لحد|حتى)\s+(\d{1,2}:\d{2}(?::\d{2})?)", norm)
    if not m or bot is None:
        return None
    fid = get_user_video(user_id)
    if not fid:
        return "🎬 ابعت الفيديو الأول، وبعدها اكتبلي: «قص من 0:05 لـ 0:20»!"
    await record_local_brain_hit(today_str)
    res = await process_video_action(bot, chat_id, fid, "trim", start_ts=m.group(1), end_ts=m.group(2))
    return "__QR_SENT__" if res == "__VM_DONE__" else res
