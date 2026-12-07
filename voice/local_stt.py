"""Modular Local Speech-to-Text (`faster-whisper` int8) so voice notes route through `local_brain` at $0 API cost."""
import asyncio
import io
import logging
import os

_whisper_model = None


def _get_whisper_model():
    global _whisper_model
    if _whisper_model is None:
        from faster_whisper import WhisperModel

        model_size = os.getenv("LOCAL_WHISPER_MODEL", "base")
        _whisper_model = WhisperModel(model_size, device="cpu", compute_type="int8", cpu_threads=4)
    return _whisper_model


def _transcribe_sync(audio_bytes: bytes) -> str:
    model = _get_whisper_model()
    segments, _info = model.transcribe(
        io.BytesIO(audio_bytes),
        language="ar",
        beam_size=2,
        vad_filter=False,
        initial_prompt="اعملي، عايزك تعملي CV، PDF، QR، منبه، مصاريف، مواقيت الصلاة، أذكار.",
    )
    return " ".join(seg.text.strip() for seg in segments if seg.text).strip()


async def transcribe_audio_bytes_local(audio_bytes: bytes) -> str:
    """Transcribe Telegram OGG/MP3 voice bytes locally on CPU. Returns '' on error for safe fallback."""
    if not audio_bytes:
        return ""
    try:
        return await asyncio.to_thread(_transcribe_sync, audio_bytes)
    except Exception:
        logging.exception("Local STT failed; falling back to multimodal agent")
        return ""
