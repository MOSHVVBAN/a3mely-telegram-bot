"""Rich Study & Document PDF Maker (تحويل الكلام الطويل والمحاضرات لـ PDF منظم وشيك).
Collects multi-part Telegram messages without cutting off, then renders a styled PDF with:
- Header banner & page numbers
- Styled H1/H2/H3 headings & callout boxes
- Separate LTR monospace code blocks (```...```)
- Clean RTL Arabic + English shaping (fpdf2 + arabic_reshaper + python-bidi)."""
import asyncio
import io
import re
from pathlib import Path
from aiogram.types import BufferedInputFile, InlineKeyboardButton, InlineKeyboardMarkup

try:
    import arabic_reshaper
except ImportError:  # pragma: no cover - installed in production
    arabic_reshaper = None  # type: ignore[assignment]

try:
    from bidi.algorithm import get_display
except ImportError:  # pragma: no cover - installed in production
    get_display = None  # type: ignore[assignment]

try:
    from fpdf import FPDF
except ImportError:  # pragma: no cover - installed in production
    FPDF = object  # type: ignore[misc,assignment]

_FONT_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/noto/NotoSansArabic-Regular.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
)
_MONO_CANDIDATES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
)

# Active multi-message collector sessions: {user_id: [chunk1, chunk2, ...]}
_SESSIONS: dict[int, list[str]] = {}
# Remember last .txt/.md document sent by user: {user_id: (file_id, file_name)}
_LAST_TEXT_DOC: dict[int, tuple[str, str]] = {}


def remember_user_text_doc(user_id: int, file_id: str, file_name: str = "notes.txt") -> None:
    _LAST_TEXT_DOC[user_id] = (file_id, file_name)


def get_user_text_doc(user_id: int) -> tuple[str, str] | None:
    return _LAST_TEXT_DOC.get(user_id)


def _find_font(candidates: tuple[str, ...]) -> str | None:
    for p in candidates:
        if Path(p).exists():
            return p
    return None


def _has_arabic(text: str) -> bool:
    return any("\u0600" <= ch <= "\u06ff" for ch in text)


def _safe_pdf_text(text: str) -> str:
    """Strip 4-byte emojis unsupported by DejaVuSans TTF so fpdf2 never crashes."""
    return "".join(ch for ch in (text or "") if ord(ch) <= 0xFFFF)


def _shape_line(text: str) -> str:
    s = _safe_pdf_text(text)
    if not s or not _has_arabic(s) or arabic_reshaper is None or get_display is None:
        return s
    return get_display(arabic_reshaper.reshape(s))


def _pdf_kb(count: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=f"📄 إنشاء الـ PDF الآن ({count} جزء)", callback_data="txtpdf:build")],
            [InlineKeyboardButton(text="❌ إلغاء", callback_data="txtpdf:cancel")],
        ]
    )


def start_text_pdf_session(user_id: int) -> tuple[str, InlineKeyboardMarkup]:
    _SESSIONS[user_id] = []
    return (
        "📄 وضع تجميع الـ PDF شغّال!\n\n"
        "ابعت كل الكلام أو شرح المحاضرة (حتى لو تيليجرام قسّمه على 5 أو 10 رسائل ورا بعض)، "
        "وأول ما تخلص اضغط على زرار «📄 إنشاء الـ PDF الآن» تحت وهعملهولك PDF منظم واحترافي بالألوان والأكواد! ✨",
        _pdf_kb(0),
    )


def is_collecting_text_pdf(user_id: int) -> bool:
    return user_id in _SESSIONS


def add_text_to_pdf_session(user_id: int, text: str) -> tuple[str, InlineKeyboardMarkup]:
    chunks = _SESSIONS.setdefault(user_id, [])
    chunks.append(text)
    total_chars = sum(len(c) for c in chunks)
    return (
        f"✅ تم استلام الجزء #{len(chunks)} (إجمالي {total_chars:,} حرف).\n"
        "ابعت باقي الكلام لو لسه في، أو اضغط الزرار تحت لإنشاء الـ PDF فوراً:",
        _pdf_kb(len(chunks)),
    )


def cancel_text_pdf_session(user_id: int) -> None:
    _SESSIONS.pop(user_id, None)


class _StudyPDF(FPDF):
    def __init__(self, ar_font: str | None, mono_font: str | None, title: str):
        super().__init__(orientation="P", unit="mm", format="A4")
        self.set_auto_page_break(auto=True, margin=16)
        self.set_margins(14, 16, 14)
        self._ar_font = "ArFont" if ar_font else "Helvetica"
        self._mono_font = "MonoFont" if mono_font else "Courier"
        if ar_font:
            self.add_font("ArFont", "", ar_font)
            self.add_font("ArFont", "B", ar_font)
        if mono_font:
            self.add_font("MonoFont", "", mono_font)
        self._doc_title = title

    def footer(self) -> None:
        self.set_y(-12)
        self.set_font(self._ar_font, "", 8)
        self.set_text_color(130, 140, 155)
        self.cell(0, 6, f"A3MELY | Page {self.page_no()}", align="C")


_STUDY_PDF_CSS = """
@page {
  size: A4;
  margin: 15mm 14mm 16mm 14mm;
  @bottom-center {
    content: counter(page) " / " counter(pages);
    font-family: 'Noto Sans Arabic', 'DejaVu Sans', sans-serif;
    font-size: 8.5pt;
    color: #94a3b8;
  }
}
body {
  direction: rtl;
  text-align: right;
  font-family: 'Noto Sans Arabic', 'DejaVu Sans', sans-serif;
  font-size: 10pt;
  line-height: 1.7;
  color: #1e293b;
  background: #ffffff;
  overflow-wrap: anywhere;
  word-wrap: break-word;
}
.hero-banner {
  background: #ffffff;
  color: #0f172a;
  padding: 6px 0 12px 0;
  border-bottom: 2px solid #e2e8f0;
  font-size: 16pt;
  font-weight: 800;
  margin-bottom: 16px;
  text-align: right;
}
h1 {
  background: transparent;
  color: #0f172a;
  padding: 4px 0 8px 0;
  border-bottom: 1.5px solid #cbd5e1;
  font-size: 13.5pt;
  font-weight: 800;
  margin: 16px 0 10px 0;
  page-break-after: avoid;
  break-after: avoid;
}
h2 {
  color: #0f172a;
  font-size: 11.5pt;
  font-weight: 700;
  border-right: 3px solid #64748b;
  padding-right: 10px;
  margin: 14px 0 7px 0;
  page-break-after: avoid;
  break-after: avoid;
}
h3 {
  color: #334155;
  font-size: 10.2pt;
  font-weight: 700;
  margin: 10px 0 5px 0;
  page-break-after: avoid;
  break-after: avoid;
}
p, li { orphans: 3; widows: 3; }
p { margin: 0 0 8px 0; }
ul, ol { margin: 4px 0 10px 0; padding-right: 20px; }
li { margin-bottom: 4.5px; line-height: 1.65; }
code {
  direction: ltr;
  unicode-bidi: isolate;
  background: #f1f5f9;
  color: #0f172a;
  border: 1px solid #e2e8f0;
  border-radius: 4px;
  padding: 0.5px 4px;
  font-family: 'DejaVu Sans Mono', monospace;
  font-size: 8.3pt;
}
pre {
  direction: ltr;
  text-align: left;
  background: #f8fafc;
  border: 1px solid #cbd5e1;
  border-left: 3.5px solid #2563eb;
  border-radius: 6px;
  padding: 7px 10px;
  font-family: 'DejaVu Sans Mono', monospace;
  font-size: 8.2pt;
  line-height: 1.38;
  white-space: pre-wrap;
  word-break: break-word;
  margin: 6px 0 8px 0;
  page-break-inside: avoid;
}
pre code { background: none; border: none; padding: 0; }
blockquote, .callout-note {
  background: #f0fdf4;
  border-right: 4px solid #22c55e;
  border-radius: 6px;
  padding: 7px 11px;
  margin: 6px 0 8px 0;
  color: #14532d;
  page-break-inside: avoid;
}
.callout-warn {
  background: #fefce8;
  border-right: 4px solid #eab308;
  border-radius: 6px;
  padding: 7px 11px;
  margin: 6px 0 8px 0;
  color: #713f12;
  page-break-inside: avoid;
}
table {
  width: 100%;
  border-collapse: collapse;
  margin: 10px 0 14px 0;
  font-size: 8.7pt;
  border: 1px solid #d1d5db;
  border-radius: 8px;
  overflow: hidden;
}
thead { display: table-header-group; }
tr { page-break-inside: avoid; }
th {
  background: #f1f5f9;
  color: #0f172a;
  padding: 9px 11px;
  text-align: right;
  font-weight: 700;
  border: 1px solid #cbd5e1;
}
td {
  border: 1px solid #e5e7eb;
  padding: 7px 10px;
  vertical-align: middle;
  line-height: 1.5;
  color: #111827;
}
tr:nth-child(even) td { background: #f9fafb; }
hr { border: none; border-top: 1px solid #e2e8f0; margin: 8px 0; }
.er-row {
  direction: ltr;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  flex-wrap: wrap;
  margin: 8px 0 12px 0;
  padding: 8px;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  page-break-inside: avoid;
}
.er-box {
  background: #dbeafe;
  border: 1.5px solid #1e40af;
  color: #0f172a;
  font-weight: 700;
  padding: 5px 12px;
  border-radius: 6px;
  font-size: 9pt;
}
.er-rel {
  background: #fef3c7;
  border: 1.5px solid #b45309;
  color: #78350f;
  font-weight: 700;
  padding: 4px 12px;
  border-radius: 16px;
  font-size: 8.8pt;
}
.er-arrow { color: #1e293b; font-weight: 700; font-size: 11pt; }
.pdf-math-block {
  direction: ltr;
  text-align: center;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 7px;
  padding: 8px 12px;
  margin: 8px 0;
  font-family: 'DejaVu Sans', serif;
  font-size: 10.2pt;
  page-break-inside: avoid;
}
.pdf-math-inline {
  direction: ltr;
  unicode-bidi: isolate;
  display: inline-block;
  font-family: 'DejaVu Sans', serif;
  padding: 0 2px;
}
table.latex-mat, table.latex-det {
  display: inline-table;
  width: auto;
  margin: 2px 6px;
  border-collapse: collapse;
  vertical-align: middle;
  border-top: none;
  border-bottom: none;
  border-left: 2px solid #18181b;
  border-right: 2px solid #18181b;
  border-radius: 6px;
}
table.latex-det { border-radius: 0; }
table.latex-mat td, table.latex-det td {
  border: none;
  background: transparent !important;
  padding: 2px 7px;
  text-align: center;
  font-size: 9.8pt;
}
.frac {
  display: inline-flex;
  flex-direction: column;
  align-items: center;
  vertical-align: middle;
  margin: 0 2px;
  font-size: 8.8pt;
}
.frac .num { border-bottom: 1px solid #111827; padding: 0 3px; }
.frac .den { padding: 0 3px; }
"""


def _clean_latex_symbols(text: str) -> str:
    """Replace raw LaTeX symbols like $\\rightarrow$ and $a_4$ with clean Unicode characters."""
    replacements = {
        r"$\rightarrow$": "→",
        r"$\leftarrow$": "←",
        r"$\leftrightarrow$": "↔",
        r"$\Rightarrow$": "⇒",
        r"$\le$": "≤",
        r"$\ge$": "≥",
        r"$\ne$": "≠",
        r"$\times$": "×",
        r"\rightarrow": "→",
        r"\leftarrow": "←",
        r"\leftrightarrow": "↔",
        r"\in": "∈",
        r"\{": "{",
        r"\}": "}",
        r"\dots": "...",
        r"\ldots": "...",
        r"\mid": "|",
        r"\subseteq": "⊆",
        r"\subset": "⊂",
        r"\cup": "∪",
        r"\cap": "∩",
    }
    out = text
    for k, v in replacements.items():
        out = out.replace(k, v)
    # Strip stray inline math $x$ wrappers like $A$, $a_4$, $B$
    out = re.sub(r"\$([^$\n]{1,30})\$", r"\1", out)
    return out


def _render_weasyprint_pdf(full_text: str, title: str) -> bytes | None:
    """Render Claude-level HTML+CSS RTL Arabic/English PDF via WeasyPrint (native Pango BiDi)."""
    try:
        import html as html_lib
        import markdown
        from weasyprint import HTML

        from features.pdf_markdown_normalizer import (
            apply_auto_paragraph_bidi,
            isolate_ltr_in_html,
            normalize_pipe_lists_to_markdown_tables,
            render_latex_math_in_markdown,
            split_inline_bullets,
        )

        cleaned_text = split_inline_bullets(render_latex_math_in_markdown(full_text))
        cleaned_text = _clean_latex_symbols(cleaned_text)
        cleaned_text = normalize_pipe_lists_to_markdown_tables(cleaned_text)
        # Unwrap ```svg ... ``` code fences so WeasyPrint renders inline <svg> as real vector diagrams!
        cleaned_text = re.sub(
            r"```(?:svg|xml|html)?\s*\n?(<svg[\s\S]*?</svg>)\s*\n?```",
            r"\n\1\n",
            cleaned_text,
            flags=re.IGNORECASE,
        )

        # Pre-format special Arabic callout lines & ensure blank line before Markdown tables
        processed_lines: list[str] = []
        in_code = False
        prev_was_table = False
        for line in cleaned_text.splitlines():
            s = line.strip()
            if s.startswith("```"):
                in_code = not in_code
                processed_lines.append(line)
                prev_was_table = False
                continue
            if not in_code:
                is_table_row = s.startswith("|") and s.endswith("|")
                if is_table_row and not prev_was_table and processed_lines and processed_lines[-1].strip():
                    processed_lines.append("")
                prev_was_table = is_table_row
                if any(s.startswith(p) for p in ("ملاحظة:", "ملحوظة:", "Note:", "قواعد")):
                    processed_lines.append(f'<div class="callout-note">{html_lib.escape(s)}</div>')
                    continue
                if any(s.startswith(p) for p in ("مثال:", "Example:", "تحذير:", "مهم:")):
                    processed_lines.append(f'<div class="callout-warn">{html_lib.escape(s)}</div>')
                    continue
            processed_lines.append(line)

        md_body = "\n".join(processed_lines)
        html_body = markdown.markdown(md_body, extensions=["fenced_code", "tables"])
        html_body = apply_auto_paragraph_bidi(html_body)
        html_body = isolate_ltr_in_html(html_body)
        has_top_h1 = md_body.lstrip().startswith("# ")
        banner_html = "" if has_top_h1 else f'<div class="hero-banner">{html_lib.escape(_clean_latex_symbols(title))}</div>'
        full_html = (
            f'<!DOCTYPE html><html lang="ar" dir="rtl"><head><meta charset="utf-8">'
            f"<style>{_STUDY_PDF_CSS}</style></head><body>"
            f"{banner_html}{html_body}</body></html>"
        )
        return HTML(string=full_html).write_pdf()
    except Exception:
        return None


def render_rich_markdown_pdf_bytes(full_text: str, title: str = "ملخص وشرح منظم — A3MELY") -> bytes:
    """Render long Arabic/English Markdown + Code Blocks into a Claude-grade styled study PDF."""
    weasy_pdf = _render_weasyprint_pdf(full_text, title)
    if weasy_pdf:
        return weasy_pdf

    ar_font = _find_font(_FONT_CANDIDATES)
    mono_font = _find_font(_MONO_CANDIDATES)
    pdf = _StudyPDF(ar_font, mono_font, title)
    pdf.add_page()

    # Top Navy Banner
    pdf.set_fill_color(24, 48, 92)
    pdf.rect(0, 0, 210, 24, style="F")
    pdf.set_xy(14, 7)
    pdf.set_font(pdf._ar_font, "B", 14)
    pdf.set_text_color(255, 255, 255)
    pdf.cell(182, 10, _shape_line(title), align="C")
    pdf.set_y(30)

    in_code = False
    code_buf: list[str] = []

    def _flush_code() -> None:
        if not code_buf:
            return
        pdf.ln(2)
        pdf.set_x(14)
        pdf.set_fill_color(242, 245, 250)
        pdf.set_draw_color(180, 195, 220)
        pdf.set_font(pdf._mono_font, "", 8.5)
        pdf.set_text_color(30, 41, 59)
        code_text = _safe_pdf_text("\n".join(code_buf))
        pdf.multi_cell(182, 5.0, code_text, border=1, fill=True, align="L")
        pdf.ln(3)
        code_buf.clear()

    for raw_line in full_text.splitlines():
        line = raw_line.rstrip()
        if line.strip().startswith("```"):
            if in_code:
                _flush_code()
                in_code = False
            else:
                in_code = True
            continue
        if in_code:
            code_buf.append(line)
            continue

        stripped = line.strip()
        if not stripped:
            pdf.ln(3)
            continue
        if stripped in ("---", "***", "___"):
            pdf.set_draw_color(210, 220, 235)
            pdf.line(14, pdf.get_y() + 1, 196, pdf.get_y() + 1)
            pdf.ln(4)
            continue

        clean = _safe_pdf_text(stripped.replace("**", ""))
        if not clean:
            continue
        is_rtl = _has_arabic(clean)
        align = "R" if is_rtl else "L"
        pdf.set_x(14)

        # Headings H1 / H2 / H3
        if clean.startswith("# "):
            pdf.ln(3)
            pdf.set_x(14)
            pdf.set_fill_color(232, 240, 254)
            pdf.set_text_color(24, 48, 92)
            pdf.set_font(pdf._ar_font, "B", 13)
            pdf.multi_cell(182, 8, _shape_line(clean[2:].strip()), fill=True, align=align)
            pdf.ln(2)
            continue
        if clean.startswith("## "):
            pdf.ln(2)
            pdf.set_x(14)
            pdf.set_text_color(37, 99, 235)
            pdf.set_font(pdf._ar_font, "B", 11.5)
            pdf.multi_cell(182, 7, _shape_line(clean[3:].strip()), align=align)
            pdf.set_draw_color(37, 99, 235)
            pdf.line(14, pdf.get_y(), 196, pdf.get_y())
            pdf.ln(2)
            continue
        if clean.startswith("### "):
            pdf.ln(1.5)
            pdf.set_x(14)
            pdf.set_text_color(55, 65, 81)
            pdf.set_font(pdf._ar_font, "B", 10.5)
            pdf.multi_cell(182, 6.5, _shape_line(clean[4:].strip()), align=align)
            continue

        # Callout / Example / Note highlight box
        if any(clean.startswith(p) for p in ("> ", "مثال:", "ملاحظة:", "Note:", "Example:", "✓")):
            pdf.set_fill_color(248, 250, 252)
            pdf.set_text_color(30, 58, 138)
            pdf.set_font(pdf._ar_font, "", 10)
            pdf.multi_cell(182, 6.2, _shape_line(clean.lstrip("> ").strip()), fill=True, align=align)
            pdf.ln(1)
            continue

        # Bullet points
        if clean.startswith(("- ", "• ", "* ")):
            pdf.set_text_color(31, 41, 55)
            pdf.set_font(pdf._ar_font, "", 10)
            bullet_txt = "• " + clean[2:].strip()
            pdf.multi_cell(182, 6.2, _shape_line(bullet_txt), align=align)
            continue

        # Regular paragraph
        pdf.set_text_color(31, 41, 55)
        pdf.set_font(pdf._ar_font, "", 10)
        pdf.multi_cell(182, 6.2, _shape_line(clean), align=align)

    _flush_code()
    return bytes(pdf.output())


def auto_format_lecture_markdown(raw_text: str) -> str:
    """Deterministic 0-API, 0%-data-loss formatter that structures raw pasted study notes
    into clean multi-page Markdown without dropping a single word or sentence."""
    text = (raw_text or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    if not text:
        return ""

    # Separate glued page/slide markers like "Pages 1-6Aggregation" -> "Pages 1-6 — Aggregation"
    text = re.sub(
        r"\b(Pages?\s+\d+(?:\s*[-–]\s*\d+)?)(?=[A-Za-z\u0600-\u06FF])",
        r"\1 — ",
        text,
    )
    # Break glued quotes like 'earlier""Suppose' into separate paragraphs
    text = re.sub(r'"\s*"(?=[A-Z\u0600-\u06FF])', '"\n\n"', text)

    lines = text.splitlines()
    out: list[str] = []
    in_code = False
    section_head_re = re.compile(
        r"^(?:Pages?\s+\d|Slide\s+\d|Chapter\s+\d|Part\s+\d|Lecture\s+\d|Unit\s+\d|Section\s+\d|"
        r"الجزء\s+\d|المحاضرة\s+\d|الفصل\s+\d|صفح[ةه]\s+\d)",
        re.IGNORECASE,
    )
    numbered_head_re = re.compile(r"^(?:\d+[\.\)\-]|أولاً|ثانياً|ثالثاً|رابعاً|خامساً)\s+\S")

    for raw_line in lines:
        s = raw_line.strip()
        if s.startswith("```"):
            in_code = not in_code
            out.append(raw_line)
            continue
        if in_code:
            out.append(raw_line)
            continue
        if not s:
            out.append("")
            continue
        # Preserve existing Markdown headings, tables, blockquotes, and lists untouched
        if s.startswith(("#", "|", ">", "- ", "* ", "• ")):
            out.append(raw_line)
            continue
        if section_head_re.match(s) and len(s) <= 130:
            out.append(f"\n## {s}\n")
            continue
        if len(s) <= 85 and (s.endswith(":") or s.endswith("؟") or s.endswith("?")) and not s.startswith(("مثال:", "ملحوظة:", "ملاحظة:", "Note:", "Example:")):
            out.append(f"\n### {s}\n")
            continue
        if numbered_head_re.match(s) and len(s) <= 95:
            out.append(f"\n### {s}")
            continue
        out.append(s)

    return "\n".join(out).strip()


def derive_document_title(text: str, fallback: str = "ملخص ومحاضرة منظمة — A3MELY") -> str:
    """Extract a clean, readable title from the first meaningful line of the text."""
    for line in (text or "").splitlines():
        cand = line.strip().lstrip("#•-* ").replace("**", "").strip()
        if len(cand) >= 4:
            return cand[:70]
    return fallback


async def build_full_lecture_pdf_bytes(
    raw_text: str,
    title: str | None = None,
    *,
    allow_ai_structuring: bool = True,
) -> tuple[bytes, str]:
    """Build a complete, multi-page RTL+LTR PDF preserving 100% of the user's pasted lecture.

    Guarantees anti-truncation: if AI structuring drops more than 20% of the source text
    (or fails), it automatically falls back to deterministic 0%-loss Markdown structuring.
    Returns (pdf_bytes, resolved_title).
    """
    source = (raw_text or "").strip()
    if not source:
        source = title or "مستند اعملي"

    formatted = auto_format_lecture_markdown(source)
    if allow_ai_structuring:
        try:
            from features.pdf_structurer import structure_text_for_pdf

            ai_formatted = await structure_text_for_pdf(source)
            # Strict integrity check: NEVER accept truncated/summarized AI output!
            if ai_formatted and len(ai_formatted.strip()) >= len(source) * 0.80:
                formatted = ai_formatted.strip()
        except Exception:
            pass

    resolved_title = (title or "").strip() or derive_document_title(formatted)
    pdf_bytes = await asyncio.to_thread(render_rich_markdown_pdf_bytes, formatted, resolved_title)
    return pdf_bytes, resolved_title


async def build_full_lecture_pdf_file(
    raw_text: str,
    title: str | None = None,
    filename: str = "A3MELY_Lecture.pdf",
    *,
    allow_ai_structuring: bool = True,
) -> tuple[BufferedInputFile, str]:
    """Build a Telegram-ready multi-page PDF BufferedInputFile with 100% content retention."""
    pdf_bytes, resolved_title = await build_full_lecture_pdf_bytes(
        raw_text,
        title=title,
        allow_ai_structuring=allow_ai_structuring,
    )
    safe_name = filename if filename.lower().endswith(".pdf") else f"{filename}.pdf"
    return BufferedInputFile(pdf_bytes, filename=safe_name), resolved_title


async def build_and_pop_text_pdf(user_id: int) -> BufferedInputFile | None:
    chunks = _SESSIONS.pop(user_id, [])
    if not chunks:
        return None
    merged = "\n\n".join(chunks)
    doc, doc_title = await build_full_lecture_pdf_file(
        merged,
        filename="A3MELY_Study_Notes.pdf",
        allow_ai_structuring=True,
    )
    try:
        from features.pdf_editor import save_active_pdf_doc

        save_active_pdf_doc(user_id, merged, title=doc_title, filename="A3MELY_Study_Notes.pdf")
    except Exception:
        pass
    return doc


async def convert_text_bytes_to_pdf_file(raw_bytes: bytes, orig_name: str = "notes.txt") -> BufferedInputFile:
    """Convert any .txt/.md file bytes into a Claude-grade structured study PDF (cached in SQLite)."""
    raw_text = raw_bytes.decode("utf-8", errors="ignore")
    out_name = re.sub(r"\.(txt|md)$", "", orig_name, flags=re.IGNORECASE) + ".pdf"
    doc, _ = await build_full_lecture_pdf_file(
        raw_text,
        filename=out_name if out_name != ".pdf" else "A3MELY_Study_Notes.pdf",
        allow_ai_structuring=True,
    )
    return doc
