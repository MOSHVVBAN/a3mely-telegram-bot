"""Diagram-to-Image/SVG Renderer for PDF exports (PlantUML, Mermaid, Graphviz/DOT & inline SVG).

Uses Kroki REST API (`POST https://kroki.io/{diagram_type}/{fmt}`) with a 10s timeout,
in-memory SHA-256 caching, and clean fallback reporting so the AI agent can draw real
UML, Use Case, Class, Sequence, ERD, DFD, and Flowcharts inside generated PDFs.
"""
from __future__ import annotations

import base64
import hashlib
import html as html_lib
import io
import logging
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None  # type: ignore[assignment]

KROKI_BASE_URL = "https://kroki.io"
KROKI_TIMEOUT_SEC = 10.0
_MAX_CACHE_ENTRIES = 128

_DIAGRAM_TYPE_ALIASES: dict[str, str] = {
    "plantuml": "plantuml",
    "puml": "plantuml",
    "uml": "plantuml",
    "mermaid": "mermaid",
    "dot": "graphviz",
    "graphviz": "graphviz",
}

_FENCED_DIAGRAM_RE = re.compile(
    r"```(?P<lang>plantuml|puml|uml|mermaid|dot|graphviz)\s*\n(?P<code>[\s\S]*?)\n?```",
    re.IGNORECASE,
)
_FENCED_SVG_RE = re.compile(
    r"```(?:svg|xml|html)?\s*\n?(?P<svg><svg[\s\S]*?</svg>)\s*\n?```",
    re.IGNORECASE,
)

DIAGRAM_CSS = """
.pdf-diagram {
  margin: 14px auto;
  padding: 10px 12px;
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  text-align: center;
  page-break-inside: avoid;
  break-inside: avoid;
  max-width: 100%;
}
.pdf-diagram img,
.pdf-diagram svg {
  display: block;
  margin: 0 auto;
  max-width: 100%;
  max-height: 215mm;
  width: auto;
  height: auto;
  page-break-inside: avoid;
  break-inside: avoid;
}
.pdf-diagram-caption {
  margin-top: 6px;
  font-size: 8.5pt;
  color: #64748b;
}
.pdf-diagram-error {
  direction: ltr;
  text-align: left;
  background: #fef2f2;
  border: 1px solid #fecaca;
  border-radius: 6px;
  padding: 8px 10px;
  font-family: 'DejaVu Sans Mono', monospace;
  font-size: 8.5pt;
  color: #991b1b;
  page-break-inside: avoid;
}
"""

_CACHE_LOCK = threading.Lock()
_RENDER_CACHE: dict[str, tuple[bytes, str, float]] = {}
_THREAD_LOCAL = threading.local()


@dataclass
class DiagramRenderReport:
    total_blocks: int = 0
    rendered_count: int = 0
    svg_inline_count: int = 0
    failed_blocks: list[dict[str, str]] = field(default_factory=list)

    def to_summary(self) -> str:
        if self.total_blocks == 0:
            return ""
        ok_total = self.rendered_count + self.svg_inline_count
        if not self.failed_blocks:
            return f"Diagrams rendered: {ok_total}/{self.total_blocks}"
        reasons = "; ".join(f"{b['type']}: {b['error'][:120]}" for b in self.failed_blocks[:3])
        return (
            f"Diagrams rendered: {ok_total}/{self.total_blocks} | "
            f"FAILED ({len(self.failed_blocks)}): {reasons}"
        )


def set_last_diagram_report(report: DiagramRenderReport | None) -> None:
    _THREAD_LOCAL.last_report = report


def get_last_diagram_report(*, reset: bool = False) -> DiagramRenderReport | None:
    rep = getattr(_THREAD_LOCAL, "last_report", None)
    if reset:
        _THREAD_LOCAL.last_report = None
    return rep


def has_diagram_blocks(text: str) -> bool:
    s = str(text or "")
    return bool(_FENCED_DIAGRAM_RE.search(s) or _FENCED_SVG_RE.search(s) or "<svg" in s.lower())


def _normalize_diagram_source(diagram_type: str, source: str) -> str:
    code = (source or "").strip()
    if diagram_type == "plantuml" and "@start" not in code.lower():
        code = f"@startuml\n{code}\n@enduml"
    return code


def render_diagram_via_kroki(
    diagram_type: str,
    source: str,
    *,
    output_format: str = "png",
    timeout: float = KROKI_TIMEOUT_SEC,
) -> tuple[bytes | None, str, str]:
    """Render a PlantUML/Mermaid/Graphviz diagram via Kroki REST API.

    Returns `(content_bytes, mime_type, error_message)`.
    """
    dtype = _DIAGRAM_TYPE_ALIASES.get((diagram_type or "").strip().lower())
    if not dtype:
        return None, "", f"Unsupported diagram type: {diagram_type}"
    fmt = "svg" if (output_format or "").strip().lower() == "svg" else "png"
    mime = "image/svg+xml" if fmt == "svg" else "image/png"
    code = _normalize_diagram_source(dtype, source)
    if not code:
        return None, "", "Empty diagram code"

    cache_key = hashlib.sha256(f"{dtype}:{fmt}:{code}".encode("utf-8")).hexdigest()
    with _CACHE_LOCK:
        cached = _RENDER_CACHE.get(cache_key)
        if cached:
            return cached[0], cached[1], ""

    if requests is None:
        return None, "", "requests library is not installed"

    url = f"{KROKI_BASE_URL}/{dtype}/{fmt}"
    try:
        resp = requests.post(
            url,
            data=code.encode("utf-8"),
            headers={"Content-Type": "text/plain; charset=utf-8", "Accept": mime},
            timeout=timeout,
        )
        if resp.status_code != 200 or not resp.content:
            err_snip = (resp.text or "").strip().replace("\n", " ")[:180]
            return None, "", f"Kroki HTTP {resp.status_code}: {err_snip or 'render error'}"
        raw = resp.content
        if fmt == "png" and not raw.startswith(b"\x89PNG"):
            return None, "", "Kroki did not return a valid PNG image"
        if fmt == "svg" and b"<svg" not in raw[:500].lower():
            return None, "", "Kroki did not return a valid SVG document"
    except Exception as exc:
        logging.warning("Kroki render failed (%s/%s): %s", dtype, fmt, exc)
        return None, "", str(exc)[:180]

    with _CACHE_LOCK:
        if len(_RENDER_CACHE) >= _MAX_CACHE_ENTRIES:
            oldest_k = min(_RENDER_CACHE.items(), key=lambda kv: kv[1][2])[0]
            _RENDER_CACHE.pop(oldest_k, None)
        _RENDER_CACHE[cache_key] = (raw, mime, time.time())
    return raw, mime, ""


def _build_diagram_figure_html(data_bytes: bytes, mime: str, diagram_type: str) -> str:
    if mime == "image/svg+xml":
        svg_txt = data_bytes.decode("utf-8", errors="ignore").strip()
        svg_txt = re.sub(r"<\?xml[^>]*\?>", "", svg_txt, flags=re.IGNORECASE).strip()
        return f'\n<figure class="pdf-diagram" data-diagram="{diagram_type}">{svg_txt}</figure>\n'
    b64 = base64.b64encode(data_bytes).decode("ascii")
    return (
        f'\n<figure class="pdf-diagram" data-diagram="{diagram_type}">'
        f'<img src="data:{mime};base64,{b64}" alt="{html_lib.escape(diagram_type)} diagram" />'
        f"</figure>\n"
    )


def render_diagrams_in_text(
    text: str,
    *,
    output_format: str = "png",
    timeout: float = KROKI_TIMEOUT_SEC,
) -> tuple[str, DiagramRenderReport]:
    """Replace fenced `plantuml`/`mermaid`/`dot`/`graphviz` and `svg` blocks with PDF-ready figures."""
    report = DiagramRenderReport()
    src = str(text or "")

    def _replace_svg_fence(match: re.Match[str]) -> str:
        svg_body = (match.group("svg") or "").strip()
        report.total_blocks += 1
        report.svg_inline_count += 1
        return f'\n<figure class="pdf-diagram" data-diagram="svg">{svg_body}</figure>\n'

    out = _FENCED_SVG_RE.sub(_replace_svg_fence, src)

    def _replace_diagram_fence(match: re.Match[str]) -> str:
        lang = (match.group("lang") or "").strip().lower()
        code = (match.group("code") or "").strip()
        dtype = _DIAGRAM_TYPE_ALIASES.get(lang, lang)
        report.total_blocks += 1
        data, mime, err = render_diagram_via_kroki(dtype, code, output_format=output_format, timeout=timeout)
        if data and not err:
            report.rendered_count += 1
            return _build_diagram_figure_html(data, mime, dtype)
        report.failed_blocks.append({"type": dtype, "error": err or "render failed"})
        safe_code = html_lib.escape(code[:1200])
        safe_err = html_lib.escape(err or "render failed")
        return (
            f'\n<div class="pdf-diagram-error">'
            f"<strong>Diagram render fallback ({html_lib.escape(dtype)}):</strong> {safe_err}"
            f"<pre>{safe_code}</pre></div>\n"
        )

    out = _FENCED_DIAGRAM_RE.sub(_replace_diagram_fence, out)
    set_last_diagram_report(report)
    return out, report


def inspect_pdf_bytes(pdf_bytes: bytes) -> dict[str, Any]:
    """Quick post-export verification returning page count and file size in KB."""
    size_kb = round(len(pdf_bytes or b"") / 1024.0, 1)
    pages = 0
    if not pdf_bytes:
        return {"pages": 0, "size_kb": 0.0}
    try:
        from pypdf import PdfReader

        pages = len(PdfReader(io.BytesIO(pdf_bytes)).pages)
    except Exception:
        try:
            import fitz  # PyMuPDF

            with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
                pages = doc.page_count
        except Exception:
            pages = len(re.findall(rb"/Type\s*/Page\b", pdf_bytes))
    return {"pages": int(pages), "size_kb": size_kb}
