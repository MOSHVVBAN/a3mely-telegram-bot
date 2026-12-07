"""Modular Voice-to-Voice natural Egyptian Arabic TTS using Microsoft Edge Neural Voices (`edge-tts`)."""
import re
from aiogram import Bot
from aiogram.types import BufferedInputFile

VOICE_AR_EG = "ar-EG-ShakirNeural"
VOICE_EN = "en-US-AndrewNeural"


def _clean_for_speech(text: str) -> str:
    """Strip URLs, markdown, and emojis so neural TTS reads naturally."""
    t = re.sub(r"https?://\S+", "", text or "")
    t = re.sub(r"[*_`~#\[\](){}<>|•]", " ", t)
    # Remove emoji ranges
    t = re.sub(
        r"[\U0001F300-\U0001FAFF\U00002600-\U000027BF\uFE0F\u200D]+",
        " ",
        t,
    )
    t = re.sub(r"\s+", " ", t).strip()
    return t[:520]


def _pick_voice(text: str) -> str:
    ar_chars = sum(1 for ch in text if "\u0600" <= ch <= "\u06FF")
    return VOICE_AR_EG if ar_chars >= 4 else VOICE_EN


async def synthesize_speech_bytes(text: str) -> bytes | None:
    clean = _clean_for_speech(text)
    if len(clean) < 2:
        return None
    try:
        import edge_tts

        voice = _pick_voice(clean)
        comm = edge_tts.Communicate(clean, voice=voice, rate="+4%")
        chunks: list[bytes] = []
        async for chunk in comm.stream():
            if chunk.get("type") == "audio" and chunk.get("data"):
                chunks.append(chunk["data"])
        return b"".join(chunks) if chunks else None
    except Exception:
        return None


async def send_voice_reply_if_possible(bot: Bot, chat_id: int, reply_text: str) -> bool:
    """Synthesize and send a natural voice note reply; falls back to send_audio if send_voice rejects MP3."""
    audio = await synthesize_speech_bytes(reply_text)
    if not audio:
        return False
    try:
        await bot.send_voice(
            chat_id=chat_id,
            voice=BufferedInputFile(audio, filename="a3mely_voice.ogg"),
        )
        return True
    except Exception:
        try:
            await bot.send_audio(
                chat_id=chat_id,
                audio=BufferedInputFile(audio, filename="a3mely_voice.mp3"),
                title="اعملي — رد صوتي",
            )
            return True
        except Exception:
            return False
