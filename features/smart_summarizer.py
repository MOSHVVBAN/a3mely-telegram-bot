"""Smart Summarizer for YouTube videos, PDF files, and long text/voice transcripts.
Extracts content locally (yt-dlp captions / pypdf) and produces clean Arabic bullet summaries."""
import asyncio
import io
import logging
import os
import re
import tempfile
from pathlib import Path

from google import genai
from google.genai import types

from features.summary_cache import (
    extract_video_id,
    get_cached_video_summary,
    save_video_summary_and_learn,
)

_YT_URL_RE = re.compile(
    r"(https?://(?:www\.|m\.)?(?:youtube\.com/watch\?v=[\w-]+[^\s]*|youtu\.be/[\w-]+[^\s]*|youtube\.com/shorts/[\w-]+[^\s]*))",
    re.IGNORECASE,
)

_MAX_INPUT_CHARS = 18000


def extract_youtube_url(text: str) -> str | None:
    m = _YT_URL_RE.search(text or "")
    return m.group(1) if m else None


def _clean_vtt_text(raw: str) -> str:
    """Strip WebVTT timestamps, tags, and duplicate consecutive lines."""
    lines: list[str] = []
    seen_last = ""
    for line in raw.splitlines():
        s = line.strip()
        if not s or s.startswith("WEBVTT") or s.startswith("Kind:") or s.startswith("Language:"):
            continue
        if "-->" in s or s.isdigit():
            continue
        s = re.sub(r"<[^>]+>", "", s).strip()
        if s and s != seen_last:
            lines.append(s)
            seen_last = s
    return " ".join(lines)


def _fetch_youtube_transcript_sync(url: str) -> tuple[str, str]:
    """Fetch YouTube title and transcript text using yt-dlp subtitles (no video download)."""
    import yt_dlp

    with tempfile.TemporaryDirectory() as tmpdir:
        opts = {
            "skip_download": True,
            "writesubtitles": True,
            "writeautomaticsub": True,
            "subtitleslangs": ["ar", "ar-EG", "en", "en-US"],
            "subtitlesformat": "vtt",
            "outtmpl": str(Path(tmpdir) / "%(id)s.%(ext)s"),
            "quiet": True,
            "no_warnings": True,
            "socket_timeout": 20,
        }
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=True)
            title = (info or {}).get("title", "فيديو يوتيوب")
            desc = (info or {}).get("description", "")

        vtt_files = sorted(Path(tmpdir).glob("*.vtt"))
        if vtt_files:
            # Prefer Arabic captions if available
            chosen = next((f for f in vtt_files if ".ar" in f.name), vtt_files[0])
            transcript = _clean_vtt_text(chosen.read_text(encoding="utf-8", errors="ignore"))
            if len(transcript) >= 60:
                return title, transcript[:_MAX_INPUT_CHARS]

        if desc and len(desc.strip()) >= 80:
            return title, desc.strip()[:_MAX_INPUT_CHARS]
        return title, ""


def extract_pdf_text_sync(pdf_bytes: bytes, max_pages: int = 25) -> str:
    """Extract readable text from a PDF file locally using pypdf."""
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(pdf_bytes))
    chunks: list[str] = []
    total_len = 0
    for page in reader.pages[:max_pages]:
        txt = (page.extract_text() or "").strip()
        if txt:
            chunks.append(txt)
            total_len += len(txt)
            if total_len >= _MAX_INPUT_CHARS:
                break
    return "\n\n".join(chunks)[:_MAX_INPUT_CHARS]


def _local_fallback_summary(title: str, content: str) -> str:
    """Fast extractive fallback if smart model is temporarily unavailable."""
    sentences = [s.strip() for s in re.split(r"(?<=[.!؟\n])\s+", content) if len(s.strip()) > 25]
    top = sentences[:6]
    bullets = "\n".join(f"• {s[:220]}" for s in top) if top else content[:600]
    return f"📝 ملخص سريع — {title}\n\n{bullets}"


def _summarize_with_model_sync(title: str, content: str, source_label: str) -> str:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return _local_fallback_summary(title, content)

    model_name = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    prompt = (
        f"أنت مساعد ذكي اسمك 'اعملي'. لخّص المحتوى التالي من ({source_label}: {title}) باللغة العربية الواضحة والمنظمة.\n"
        "التزم بالتنسيق ده بالظبط وبدون مقدمات طويلة:\n"
        "📌 الفكرة الرئيسية: (سطر أو سطرين)\n"
        "📝 أهم النقط:\n"
        "• (5 إلى 8 نقط مركزة ومفيدة)\n"
        "✅ خطوات عملية أو تواريخ مهمة: (لو موجودة، وإلا احذف القسم ده)\n\n"
        f"المحتوى:\n{content[:_MAX_INPUT_CHARS]}"
    )
    try:
        client = genai.Client(api_key=api_key)
        resp = client.models.generate_content(model=model_name, contents=prompt)
        out = (resp.text or "").strip()
        if out:
            return f"✨ ملخص {source_label}: {title}\n\n{out}"
    except Exception:
        logging.exception("Smart summarizer model call failed")
    return _local_fallback_summary(title, content)


def _normalize_youtube_url(url: str) -> str:
    """Convert youtu.be/shorts URLs to canonical https://www.youtube.com/watch?v=ID."""
    m = re.search(r"(?:youtu\.be/|youtube\.com/(?:watch\?v=|shorts/))([\w-]{11})", url)
    if m:
        return f"https://www.youtube.com/watch?v={m.group(1)}"
    return url


def _summarize_youtube_native_sync(url: str) -> str | None:
    """Summarize a public YouTube video directly via native video understanding (no datacenter IP block)."""
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None
    canonical = _normalize_youtube_url(url)
    model_name = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    prompt = (
        "أنت مساعد ذكي اسمك 'اعملي'. لخّص فيديو اليوتيوب ده باللغة العربية الواضحة والمنظمة.\n"
        "التزم بالتنسيق ده بالظبط وبدون مقدمات طويلة:\n"
        "🎬 عنوان وموضوع الفيديو: (سطر واحد)\n"
        "📌 الفكرة الرئيسية: (سطر أو سطرين)\n"
        "📝 أهم النقط:\n"
        "• (5 إلى 8 نقط مركزة ومفيدة جداً)\n"
        "✅ خطوات عملية أو أمثلة مهمة: (لو موجودة في الفيديو)"
    )
    try:
        client = genai.Client(api_key=api_key)
        resp = client.models.generate_content(
            model=model_name,
            contents=[
                types.Part.from_uri(file_uri=canonical, mime_type="video/mp4"),
                prompt,
            ],
        )
        out = (resp.text or "").strip()
        if out:
            return f"✨ ملخص الفيديو:\n\n{out}"
    except Exception:
        logging.exception("Native YouTube summarization failed; trying transcript fallback")
    return None


async def summarize_youtube(url: str) -> str:
    """Summarize a YouTube video (SQLite cache -> native -> yt-dlp fallback) & teach local brain."""
    vid = extract_video_id(url)
    if vid:
        cached = await get_cached_video_summary(vid)
        if cached:
            return cached

    native = await asyncio.to_thread(_summarize_youtube_native_sync, url)
    if native:
        if vid:
            await save_video_summary_and_learn(vid, native)
        return native
    try:
        title, transcript = await asyncio.to_thread(_fetch_youtube_transcript_sync, url)
    except Exception:
        logging.exception("YouTube transcript extraction failed")
        return "⚠️ مقدرتش أوصل لتفاصيل الفيديو ده حالياً، اتأكد إن الرابط شغال وعام وجرب تاني."
    if not transcript:
        return f"⚠️ الفيديو ({title}) مفيهوش ترجمة أو نص متاح أقدر ألخصه حالياً."
    res = await asyncio.to_thread(_summarize_with_model_sync, title, transcript, "فيديو يوتيوب")
    if vid:
        await save_video_summary_and_learn(vid, res)
    return res


async def summarize_pdf_bytes(pdf_bytes: bytes, filename: str = "ملف PDF") -> str:
    """Summarize a PDF document from raw bytes."""
    try:
        text = await asyncio.to_thread(extract_pdf_text_sync, pdf_bytes)
    except Exception:
        logging.exception("PDF extraction failed")
        return "⚠️ مقدرتش أقرأ ملف الـ PDF ده، ممكن يكون محمي بكلمة سر أو عبارة عن صور فقط."
    if len(text.strip()) < 40:
        return "⚠️ ملف الـ PDF ده مفيهوش نص قابل للقراءة (ممكن يكون مصوّر كصور فقط)."
    return await asyncio.to_thread(_summarize_with_model_sync, filename, text, "ملف PDF")


async def summarize_text(content: str, title: str = "النص") -> str:
    """Summarize any long text or voice transcript."""
    cleaned = (content or "").strip()
    if len(cleaned) < 40:
        return "⚠️ النص قصير جداً ومش محتاج تلخيص."
    return await asyncio.to_thread(_summarize_with_model_sync, title, cleaned, "المحتوى")
