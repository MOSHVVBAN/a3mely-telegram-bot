"""Lightweight server-side PCM16 VAD & multi-tier STT for A3MELY Study Room fallback mode.

Processes 16kHz mono Int16 PCM base64 chunks streamed from `audio-engine.js`:
1. Energy-based VAD (`StudyPcmVadBuffer`) with pre-roll & barge-in detection.
2. Fast Egyptian Arabic + English academic transcription:
   Groq `whisper-large-v3-turbo` -> Gemini REST audio -> local `faster-whisper`.
"""
from __future__ import annotations

import array
import base64
import io
import logging
import math
import os
import re
import time
import wave
from collections import deque

import requests

logger = logging.getLogger("a3mely.study_stt")

_SAMPLE_RATE = 16000
_BYTES_PER_SEC = _SAMPLE_RATE * 2  # 16-bit mono PCM
_SPEECH_RMS_THRESHOLD = float(os.getenv("STUDY_VAD_RMS", "520"))
_SILENCE_END_SEC = float(os.getenv("STUDY_VAD_SILENCE_SEC", "0.85"))
_MIN_SPEECH_SEC = float(os.getenv("STUDY_VAD_MIN_SPEECH_SEC", "0.35"))
_MAX_UTTERANCE_SEC = float(os.getenv("STUDY_VAD_MAX_SEC", "18.0"))
_GROQ_STT_URL = "https://api.groq.com/openai/v1/audio/transcriptions"

# Common Whisper hallucinations on near-silent/noisy clips
_HALLUCINATION_PATTERNS = (
    r"^شكر(?:اً|ا|ً)?(?:\s*(?:لك|لكم|للمشاهدة|على المشاهدة|جزيلا|جزيلاً))?[\s.!؟،]*$",
    r"^ترجمة\s+.*$",
    r"^اشتركوا?\s+في\s+القناة.*$",
    r"^لا\s+تنسو?ا?\s+الاعجاب.*$",
    r"^thank\s+you(\s+for\s+watching)?[\s.!]*$",
    r"^thanks?(\s+for\s+watching)?[\s.!]*$",
    r"^subtitles?\s+by.*$",
    r"^[.\s،,!؟?…\-_]+$",
)
_HALLUCINATION_RE = [re.compile(p, re.IGNORECASE) for p in _HALLUCINATION_PATTERNS]


def compute_pcm16_rms(pcm_bytes: bytes) -> float:
    """Compute RMS amplitude (0..32768) of a 16-bit little-endian mono PCM buffer."""
    n_samples = len(pcm_bytes) // 2
    if n_samples <= 0:
        return 0.0
    samples = array.array("h")
    samples.frombytes(pcm_bytes[: n_samples * 2])
    acc = 0
    for s in samples:
        acc += s * s
    return math.sqrt(acc / n_samples)


def pcm16_to_wav_bytes(pcm_bytes: bytes, sample_rate: int = _SAMPLE_RATE) -> bytes:
    """Wrap raw 16kHz mono Int16 PCM bytes in a standard WAV container."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)
    return buf.getvalue()


def is_stt_hallucination(text: str) -> bool:
    clean = (text or "").strip()
    if len(clean) < 2:
        return True
    return any(rx.match(clean) for rx in _HALLUCINATION_RE)


class StudyPcmVadBuffer:
    """Incremental energy-based VAD accumulator for 16kHz Int16 PCM chunks."""

    def __init__(
        self,
        *,
        rms_threshold: float = _SPEECH_RMS_THRESHOLD,
        silence_end_sec: float = _SILENCE_END_SEC,
        min_speech_sec: float = _MIN_SPEECH_SEC,
        max_utterance_sec: float = _MAX_UTTERANCE_SEC,
    ) -> None:
        self.rms_threshold = rms_threshold
        self.silence_end_sec = silence_end_sec
        self.min_speech_sec = min_speech_sec
        self.max_utterance_sec = max_utterance_sec

        self._preroll: deque[bytes] = deque(maxlen=4)
        self._chunks: list[bytes] = []
        self._in_speech = False
        self._barge_in_sent = False
        self._speech_bytes = 0
        self._total_bytes = 0
        self._silence_bytes = 0
        self._last_voice_ts = 0.0

    def reset(self) -> None:
        self._preroll.clear()
        self._chunks.clear()
        self._in_speech = False
        self._barge_in_sent = False
        self._speech_bytes = 0
        self._total_bytes = 0
        self._silence_bytes = 0

    def feed_base64(self, b64_data: str) -> tuple[bool, bytes | None]:
        """Feed a base64 PCM16 chunk. Returns `(speech_started_now, completed_pcm_or_None)`."""
        if not b64_data:
            return False, None
        try:
            pcm = base64.b64decode(b64_data)
        except Exception:
            return False, None
        return self.feed_pcm(pcm)

    def feed_pcm(self, pcm: bytes) -> tuple[bool, bytes | None]:
        """Feed raw PCM16 bytes. Returns `(speech_started_now, completed_pcm_or_None)`."""
        if not pcm:
            return False, None
        rms = compute_pcm16_rms(pcm)
        is_voice = rms >= self.rms_threshold
        started_now = False

        if not self._in_speech:
            if is_voice:
                self._in_speech = True
                self._barge_in_sent = False
                self._chunks = list(self._preroll)
                self._chunks.append(pcm)
                self._speech_bytes = len(pcm)
                self._total_bytes = sum(len(c) for c in self._chunks)
                self._silence_bytes = 0
                self._last_voice_ts = time.monotonic()
                if self._speech_bytes >= int(0.18 * _BYTES_PER_SEC):
                    self._barge_in_sent = True
                    started_now = True
            else:
                self._preroll.append(pcm)
            return started_now, None

        self._chunks.append(pcm)
        self._total_bytes += len(pcm)
        if is_voice:
            self._speech_bytes += len(pcm)
            self._silence_bytes = 0
            self._last_voice_ts = time.monotonic()
            if not self._barge_in_sent and self._speech_bytes >= int(0.18 * _BYTES_PER_SEC):
                self._barge_in_sent = True
                started_now = True
        else:
            self._silence_bytes += len(pcm)

        silence_sec = self._silence_bytes / _BYTES_PER_SEC
        total_sec = self._total_bytes / _BYTES_PER_SEC
        if silence_sec >= self.silence_end_sec or total_sec >= self.max_utterance_sec:
            speech_sec = self._speech_bytes / _BYTES_PER_SEC
            completed = b"".join(self._chunks) if speech_sec >= self.min_speech_sec else None
            self.reset()
            return started_now, completed
        return started_now, None


def _transcribe_groq_whisper_sync(wav_bytes: bytes, prompt: str | None = None) -> str:
    from core.api_key_pool import get_groq_api_key

    api_key = get_groq_api_key()
    if not api_key:
        return ""
    try:
        resp = requests.post(
            _GROQ_STT_URL,
            headers={"Authorization": f"Bearer {api_key}"},
            data={
                "model": os.getenv("STUDY_STT_GROQ_MODEL", "whisper-large-v3-turbo"),
                "language": "ar",
                "prompt": prompt or "جلسة مذاكرة باللهجة المصرية مع مصطلحات علمية وإنجليزية.",
                "response_format": "json",
                "temperature": "0",
            },
            files={"file": ("speech.wav", wav_bytes, "audio/wav")},
            timeout=12,
        )
        if resp.ok:
            from core.api_usage_tracker import record_api_call

            record_api_call("groq_stt", ok=True)
            txt = str((resp.json() or {}).get("text") or "").strip()
            if txt and not is_stt_hallucination(txt):
                return txt
        else:
            from core.api_usage_tracker import record_api_call

            record_api_call("groq_stt", ok=False, detail=f"status={resp.status_code}")
            logger.warning("Groq Whisper status %s: %s", resp.status_code, resp.text[:140])
    except Exception as exc:
        logger.warning("Groq Whisper STT failed: %s", exc)
    return ""


_STT_GENAI_CLIENT = None
_STT_GENAI_KEY = ""


def _transcribe_gemini_audio_sync(wav_bytes: bytes) -> str:
    global _STT_GENAI_CLIENT, _STT_GENAI_KEY
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return ""
    try:
        from google import genai
        from google.genai import types

        if _STT_GENAI_CLIENT is None or _STT_GENAI_KEY != api_key:
            _STT_GENAI_CLIENT = genai.Client(api_key=api_key)
            _STT_GENAI_KEY = api_key
        client = _STT_GENAI_CLIENT
        model_name = os.getenv("GEMINI_VISION_MODEL", "gemini-3.5-flash-lite").strip() or "gemini-3.5-flash-lite"
        resp = client.models.generate_content(
            model=model_name,
            contents=[
                types.Part.from_bytes(data=wav_bytes, mime_type="audio/wav"),
                "فرّغ كلام الطالب في التسجيل بدقة وحرفية (بالعربي المصري مع الحفاظ على أي مصطلحات إنجليزية كما قيلت). لو الصوت صمت أو ضوضاء بدون كلام مفهوم ارجع بنص فارغ فقط.",
            ],
            config=types.GenerateContentConfig(
                temperature=0.0,
                max_output_tokens=200,
                automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            ),
        )
        txt = (getattr(resp, "text", None) or "").strip()
        if txt and not is_stt_hallucination(txt):
            return txt
    except Exception as exc:
        logger.warning("Gemini audio STT failed: %s", exc)
    return ""


def transcribe_pcm16_sync(pcm_bytes: bytes, prompt: str | None = None) -> str:
    """Transcribe a completed 16kHz Int16 PCM utterance (Self-Hosted Whisper if enabled -> Groq -> Gemini -> Local)."""
    if not pcm_bytes or len(pcm_bytes) < int(0.20 * _BYTES_PER_SEC):
        return ""
    wav_bytes = pcm16_to_wav_bytes(pcm_bytes)

    try:
        from core.self_hosted_models import transcribe_wav_self_hosted_sync

        self_txt = transcribe_wav_self_hosted_sync(wav_bytes)
        if self_txt and not is_stt_hallucination(self_txt):
            return self_txt
    except Exception:
        pass

    txt = _transcribe_groq_whisper_sync(wav_bytes, prompt=prompt)
    if txt:
        return txt

    txt = _transcribe_gemini_audio_sync(wav_bytes)
    if txt:
        return txt

    try:
        from voice.local_stt import _transcribe_sync

        local_txt = (_transcribe_sync(wav_bytes) or "").strip()
        if local_txt and not is_stt_hallucination(local_txt):
            return local_txt
    except Exception as exc:
        logger.warning("Local Whisper STT fallback failed: %s", exc)
    return ""
