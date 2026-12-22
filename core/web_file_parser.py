"""Single-source parser for Web App uploaded files (Images, PDF, Word .docx, Excel .xlsx, CSV, TXT).

Extracts readable text for the AI agent (with zero extra heavy deps for .docx via stdlib
zipfile + ElementTree) and falls back to native Gemini multimodal bytes for images & scanned PDFs.
"""
from __future__ import annotations

import io
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

_MAX_EXTRACTED_CHARS = 28_000


def _extract_pdf_text(raw_bytes: bytes) -> str:
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(raw_bytes))
        pages: list[str] = []
        for idx, page in enumerate(reader.pages[:40], 1):
            txt = (page.extract_text() or "").strip()
            if txt:
                pages.append(f"[Page {idx}]\n{txt}")
            if sum(len(p) for p in pages) >= _MAX_EXTRACTED_CHARS:
                break
        return "\n\n".join(pages)[:_MAX_EXTRACTED_CHARS].strip()
    except Exception:
        return ""


def _extract_docx_text(raw_bytes: bytes) -> str:
    try:
        with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
            xml_bytes = zf.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
        ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        paras: list[str] = []
        for p in root.iter(f"{ns}p"):
            runs = [t.text for t in p.iter(f"{ns}t") if t.text]
            line = "".join(runs).strip()
            if line:
                paras.append(line)
        return "\n".join(paras)[:_MAX_EXTRACTED_CHARS].strip()
    except Exception:
        return ""


def _extract_xlsx_text(raw_bytes: bytes) -> str:
    try:
        import openpyxl

        wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), read_only=True, data_only=True)
        out: list[str] = []
        for sheet_name in wb.sheetnames[:8]:
            ws = wb[sheet_name]
            rows_txt: list[str] = [f"### Sheet: {sheet_name}"]
            for r_idx, row in enumerate(ws.iter_rows(values_only=True), 1):
                if r_idx > 200:
                    rows_txt.append("... (truncated)")
                    break
                vals = [str(v).strip() if v is not None else "" for v in row]
                if any(vals):
                    rows_txt.append(" | ".join(vals))
            out.append("\n".join(rows_txt))
        wb.close()
        return "\n\n".join(out)[:_MAX_EXTRACTED_CHARS].strip()
    except Exception:
        return ""


def extract_uploaded_file_for_agent(
    raw_bytes: bytes,
    filename: str = "",
    mime: str = "",
) -> tuple[str, bytes | None, str | None]:
    """Return `(extracted_text, media_bytes, media_mime)` for `run_agent`.

    - Images -> passed as native multimodal bytes.
    - PDF -> extracted text via pypdf; falls back to native `application/pdf` bytes for scanned PDFs.
    - Word `.docx`, Excel `.xlsx`, `.csv`, `.txt`, `.md`, `.json` -> clean extracted text.
    """
    if not raw_bytes:
        return "", None, None

    clean_mime = (mime or "").split(";")[0].strip().lower()
    ext = Path(filename or "").suffix.lower()

    if clean_mime.startswith("image/") or ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".heic"):
        return "", raw_bytes, (clean_mime or "image/jpeg")

    if ext == ".pdf" or clean_mime == "application/pdf":
        txt = _extract_pdf_text(raw_bytes)
        if len(txt) >= 60:
            return txt, None, None
        return "", raw_bytes, "application/pdf"

    if ext == ".docx" or "wordprocessingml" in clean_mime:
        txt = _extract_docx_text(raw_bytes)
        if txt:
            return txt, None, None

    if ext in (".xlsx", ".xlsm") or "spreadsheetml" in clean_mime:
        txt = _extract_xlsx_text(raw_bytes)
        if txt:
            return txt, None, None

    if ext in (".csv", ".txt", ".md", ".json", ".xml", ".html", ".py", ".js", ".ts", ".css") or clean_mime.startswith("text/"):
        try:
            return raw_bytes.decode("utf-8", errors="ignore")[:_MAX_EXTRACTED_CHARS].strip(), None, None
        except Exception:
            pass

    return "", raw_bytes, (clean_mime or "application/octet-stream")
