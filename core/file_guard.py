"""Strict uploaded-file security guard: blocks malware, spoofed files, scripts, archives, and image bombs."""
import io
import os
from PIL import Image

# Protect Pillow against pixel-header decompression bombs (e.g., 500MP crafted PNG/JPEG)
Image.MAX_IMAGE_PIXELS = 25_000_000

BLOCKED_EXTENSIONS = frozenset(
    {
        ".exe", ".msi", ".bat", ".cmd", ".sh", ".bash", ".zsh", ".ps1", ".vbs",
        ".js", ".mjs", ".cjs", ".jar", ".apk", ".dex", ".scr", ".pif", ".com",
        ".dll", ".so", ".dylib", ".elf", ".bin", ".php", ".py", ".rb", ".pl",
        ".html", ".htm", ".xhtml", ".svg", ".xml", ".hta", ".lnk", ".reg",
        ".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz", ".iso", ".img",
        ".docm", ".xlsm", ".pptm",
    }
)

ALLOWED_DOC_EXTENSIONS = frozenset({".pdf", ".txt", ".md", ".csv", ".jpg", ".jpeg", ".png", ".webp"})
BLOCKED_MIMES = frozenset(
    {
        "image/svg+xml", "text/html", "application/xhtml+xml", "text/javascript",
        "application/javascript", "application/x-msdownload", "application/x-executable",
        "application/x-sh", "application/vnd.android.package-archive", "application/zip",
    }
)

_MALICIOUS_MAGIC = (
    b"MZ",            # Windows PE / EXE / DLL
    b"\x7fELF",       # Linux ELF binary
    b"\xca\xfe\xba\xbe",  # Mach-O / Java class
    b"#!/",           # Shell / script shebang
    b"PK\x03\x04",    # ZIP / APK / JAR / Office macro archive
)


def validate_incoming_document_meta(
    file_name: str | None, mime_type: str | None, file_size: int | None, max_bytes: int = 5 * 1024 * 1024
) -> tuple[bool, str]:
    """Validate filename, extension, MIME type, and size BEFORE downloading from Telegram."""
    if file_size and file_size > max_bytes:
        return False, f"🛡️ حجم الملف أكبر من الحد المسموح ({max_bytes // (1024 * 1024)} ميجا)."

    raw_name = (file_name or "").strip()
    if ".." in raw_name or "/" in raw_name or "\\" in raw_name:
        return False, "🛡️ اسم الملف غير آمن وتم رفضه للحماية."

    ext = os.path.splitext(raw_name.lower())[1]
    mime_low = (mime_type or "").lower().strip()

    if ext in BLOCKED_EXTENSIONS or mime_low in BLOCKED_MIMES:
        return False, "🛡️ تم رفض الملف لحماية النظام: هذا النوع من الملفات غير مسموح به."

    if ext and ext not in ALLOWED_DOC_EXTENSIONS:
        return False, "🛡️ مسموح فقط بملفات PDF والصور (JPG/PNG/WEBP) والملفات النصية (.txt / .md)."

    is_plain_text_ext = ext in (".txt", ".md", ".csv") and mime_low in ("", "application/octet-stream")
    if not is_plain_text_ext and (not mime_low or not mime_low.startswith(("application/pdf", "image/", "text/"))):
        return False, "🛡️ نوع الملف غير مدعوم أو غير آمن. ابعت PDF أو صورة أو ملف نصي فقط."

    return True, ""


def validate_downloaded_file_bytes(raw_bytes: bytes, file_name: str | None, mime_type: str | None) -> tuple[bool, str]:
    """Inspect actual magic bytes & verify images/PDFs after download to stop disguised malware & bombs."""
    if not raw_bytes:
        return False, "🛡️ الملف فاضي."

    head = raw_bytes[:512]
    head_low = head.lower()

    for sig in _MALICIOUS_MAGIC:
        if raw_bytes.startswith(sig):
            return False, "🛡️ تم حظر الملف تلقائياً: محتوى تنفيذي أو مضغوط غير مسموح به."

    if b"<script" in head_low or b"<svg" in head_low or b"<!doctype html" in head_low:
        return False, "🛡️ تم حظر الملف تلقائياً: يحتوي على أكواد ويب/سكربت غير مسموح بها."

    ext = os.path.splitext((file_name or "").lower())[1]
    mime_low = (mime_type or "").lower().strip()

    if ext == ".pdf" or mime_low == "application/pdf":
        if not raw_bytes[:16].lstrip().startswith(b"%PDF-"):
            return False, "🛡️ الملف ده مش PDF حقيقي (صيغة تالفة أو مزيفة) وتم رفضه للحماية."

    if mime_low.startswith("image/") or ext in (".jpg", ".jpeg", ".png", ".webp"):
        try:
            with Image.open(io.BytesIO(raw_bytes)) as img:
                img.verify()
        except Exception:
            return False, "🛡️ الصورة تالفة أو تتجاوز الأبعاد الآمنة المسموح بها وتم رفضها للحماية."

    return True, ""
