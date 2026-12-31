"""Editorial HTML->PDF Publication Builder (Gemini / Claude quality).

Generates rich, multi-page A4 RTL/LTR documents using a topic-matched color theme,
structured cover header, executive summary, stat cards, comparison tables, callout boxes,
timelines, and clean vector SVG diagrams — powered by a resilient Gemini -> Groq cascade
and rendered directly to PDF with WeasyPrint.
"""
from __future__ import annotations

import asyncio
import logging
import re

_TOPIC_THEMES: list[tuple[tuple[str, ...], dict[str, str]]] = [
    (
        ("كرة", "كورة", "رياضة", "ملعب", "fifa", "football", "soccer", "بطولة", "نادي"),
        {"accent": "#14532d", "accent2": "#15803d", "soft": "#f0fdf4", "border": "#bbf7d0"},
    ),
    (
        ("طب", "صحة", "تدخين", "مرض", "علاج", "دواء", "تغذية", "قلب", "health", "medical", "smoking"),
        {"accent": "#0c4a6e", "accent2": "#0284c7", "soft": "#f0f9ff", "border": "#bae6fd"},
    ),
    (
        ("برمجة", "كود", "ذكاء", "تقنية", "ai", "python", "react", "javascript", "sql", "web", "software"),
        {"accent": "#1e3a8a", "accent2": "#2563eb", "soft": "#eff6ff", "border": "#bfdbfe"},
    ),
    (
        ("تاريخ", "ثقافة", "حضارة", "أدب", "فلسفة", "history", "culture"),
        {"accent": "#7c2d12", "accent2": "#c2410c", "soft": "#fff7ed", "border": "#fed7aa"},
    ),
    (
        ("مالية", "اقتصاد", "استثمار", "تسويق", "بيزنس", "شركة", "خطة", "finance", "business", "marketing"),
        {"accent": "#1e293b", "accent2": "#334155", "soft": "#f8fafc", "border": "#cbd5e1"},
    ),
]
_DEFAULT_THEME = {"accent": "#1e293b", "accent2": "#334155", "soft": "#f8fafc", "border": "#cbd5e1"}


def _pick_theme(text: str) -> dict[str, str]:
    low = (text or "").lower()
    for keys, theme in _TOPIC_THEMES:
        if any(k in low for k in keys):
            return theme
    return _DEFAULT_THEME


def _build_css(title: str, theme: dict[str, str], is_rtl: bool) -> str:
    dir_attr = "rtl" if is_rtl else "ltr"
    align = "right" if is_rtl else "left"
    side_border = "border-right" if is_rtl else "border-left"
    pad_list = "padding-right: 20px; padding-left: 0;" if is_rtl else "padding-left: 20px; padding-right: 0;"
    safe_title = title.replace('"', "'")[:65]
    page_lbl = f'"{safe_title}"'
    counter_lbl = '"صفحة " counter(page) " من " counter(pages)' if is_rtl else '"Page " counter(page) " of " counter(pages)'
    a, a2, soft, bdr = theme["accent"], theme["accent2"], theme["soft"], theme["border"]
    return f"""
@page {{
  size: A4;
  margin: 16mm 15mm 18mm 15mm;
  @bottom-right {{
    content: {page_lbl};
    font-family: 'Noto Sans Arabic', 'DejaVu Sans', sans-serif;
    font-size: 8.2pt;
    color: #64748b;
    border-top: 1px solid #e2e8f0;
    padding-top: 4px;
  }}
  @bottom-left {{
    content: {counter_lbl};
    font-family: 'Noto Sans Arabic', 'DejaVu Sans', sans-serif;
    font-size: 8.2pt;
    color: #64748b;
    border-top: 1px solid #e2e8f0;
    padding-top: 4px;
  }}
}}
* {{ box-sizing: border-box; }}
body {{
  direction: {dir_attr};
  text-align: {align};
  font-family: 'Noto Sans Arabic', 'DejaVu Sans', sans-serif;
  font-size: 10.3pt;
  line-height: 1.68;
  color: #1e293b;
  background: #ffffff;
  margin: 0;
  padding: 0;
  overflow-wrap: anywhere;
}}
.doc-header {{
  border-bottom: 3px solid {a};
  padding-bottom: 12px;
  margin-bottom: 18px;
}}
.doc-kicker {{
  font-size: 9pt;
  font-weight: 700;
  color: {a2};
  margin: 0 0 5px 0;
}}
h1 {{
  font-size: 20pt;
  font-weight: 800;
  color: #0f172a;
  margin: 0 0 6px 0;
  line-height: 1.3;
}}
.doc-subtitle {{
  font-size: 10.2pt;
  color: #475569;
  margin: 0;
}}
.exec-summary {{
  background: {soft};
  border: 1px solid {bdr};
  {side_border}: 4px solid {a};
  border-radius: 8px;
  padding: 12px 15px;
  margin: 14px 0 18px 0;
  page-break-inside: avoid;
}}
.stat-grid {{
  display: flex;
  gap: 10px;
  margin: 14px 0 18px 0;
  page-break-inside: avoid;
}}
.stat-card {{
  flex: 1;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-top: 3px solid {a};
  border-radius: 8px;
  padding: 10px 12px;
  text-align: center;
}}
.stat-num {{
  display: block;
  font-size: 14.5pt;
  font-weight: 800;
  color: {a};
  margin-bottom: 2px;
}}
.stat-lbl {{
  display: block;
  font-size: 8.2pt;
  color: #475569;
}}
h2 {{
  font-size: 13.5pt;
  font-weight: 800;
  color: {a};
  border-bottom: 1.5px solid {bdr};
  padding-bottom: 4px;
  margin: 20px 0 9px 0;
  page-break-after: avoid;
  break-after: avoid;
}}
h3 {{
  font-size: 11pt;
  font-weight: 700;
  color: #0f172a;
  margin: 13px 0 6px 0;
  page-break-after: avoid;
  break-after: avoid;
}}
p {{
  margin: 0 0 9px 0;
  text-align: justify;
  orphans: 3;
  widows: 3;
}}
ul, ol {{
  margin: 4px 0 12px 0;
  {pad_list}
}}
li {{
  margin-bottom: 6px;
  line-height: 1.65;
}}
.callout {{
  background: {soft};
  {side_border}: 4px solid {a2};
  padding: 11px 14px;
  border-radius: 6px;
  margin: 12px 0 16px 0;
  font-size: 9.9pt;
  color: #1e293b;
  page-break-inside: avoid;
}}
.callout.warn {{
  background: #fffbeb;
  {side_border}-color: #d97706;
  color: #78350f;
}}
table {{
  width: 100%;
  border-collapse: collapse;
  margin: 12px 0 16px 0;
  font-size: 9.2pt;
  overflow-wrap: break-word;
}}
thead {{ display: table-header-group; }}
tr {{ page-break-inside: avoid; }}
th, td {{
  border: 1px solid #cbd5e1;
  padding: 8px 10px;
  text-align: {align};
  vertical-align: top;
  line-height: 1.55;
}}
thead th {{
  background-color: {a};
  color: #ffffff;
  font-weight: 700;
}}
tbody tr:nth-child(even) {{
  background-color: #f8fafc;
}}
.timeline-item {{
  display: flex;
  gap: 12px;
  align-items: flex-start;
  margin-bottom: 8px;
  padding: 9px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
  page-break-inside: avoid;
}}
.timeline-badge {{
  min-width: 82px;
  font-size: 8.3pt;
  font-weight: 700;
  color: #ffffff;
  background: {a};
  border-radius: 6px;
  padding: 3px 8px;
  text-align: center;
}}
.two-col {{
  display: flex;
  gap: 12px;
  margin: 12px 0 16px 0;
  page-break-inside: avoid;
}}
.col-card {{
  flex: 1;
  border: 1px solid #cbd5e1;
  border-radius: 8px;
  padding: 10px 13px;
  background: #ffffff;
}}
.svg-figure {{
  margin: 14px 0 16px 0;
  padding: 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #ffffff;
  text-align: center;
  page-break-inside: avoid;
}}
.svg-caption {{
  font-size: 8.3pt;
  color: #64748b;
  margin-top: 6px;
}}
.page-break {{ page-break-before: always; break-before: page; }}
"""


_EDITORIAL_SYSTEM_PROMPT = """You are a world-class editorial publication author and HTML document designer.
Write a COMPREHENSIVE, deeply informative, beautifully structured HTML body fragment (inner HTML ONLY — NO <!DOCTYPE>, <html>, <head>, <body>, <style>, or <script> tags, NO markdown fences!) that WeasyPrint will render into a multi-page A4 PDF.

STRICT QUALITY BAR:
1. DEPTH & LENGTH: This MUST be a genuinely comprehensive guide/report (**3 to 6 full A4 pages**, rich paragraphs, real facts, real examples, detailed explanations — NEVER a shallow 1-page summary or 5-line bullet stub!).
2. ACCURACY: Use accurate terminology, names, dates, and scientific/historical facts. NEVER invent fake statistics or double parentheses like `((FIFA))`.
3. STRUCTURE & VISUALS: Use the built-in CSS classes naturally:
   - `.doc-header` containing `.doc-kicker`, `<h1>`, and `.doc-subtitle`
   - `.exec-summary` (rich overview paragraph)
   - `.stat-grid` with 3–4 `.stat-card` boxes (`.stat-num` + `.stat-lbl`)
   - Multiple numbered `<h2>` chapters (6–8 chapters covering history/background, fundamentals/rules, deep-dive details, comparisons, real examples, practical tips, summary/future outlook)
   - `<h3>`, detailed `<p>` paragraphs, and `<ul><li>` lists where EVERY item has a bold lead-in + real explanation sentence
   - **At least 2 rich `<table>` tables** with `<thead><tr><th>...</th></tr></thead><tbody>...</tbody>`
   - `.callout` and `.callout.warn` boxes for core principles & key notes
   - `.timeline-item` (with `.timeline-badge`) for chronological history, stages, or step-by-step plans
   - `.two-col` with two `.col-card` boxes where comparisons help
   - **Real Technical Diagrams (UML, Use Case, Class, Sequence, ERD, DFD, Flowcharts):** Whenever a diagram helps, emit a fenced ```plantuml, ```mermaid, or ```dot code block directly in your output — our renderer automatically converts it via Kroki into a crisp embedded diagram image! (Avoid raw `<svg>` containing Arabic text because WeasyPrint disconnects Arabic ligatures inside SVG `<text>`.)
4. Language: Write in fluent, polished Modern Standard Arabic (or English if requested in English).
5. Output ONLY valid, closed HTML fragment tags."""


def _strip_html_fences(raw: str) -> str:
    s = (raw or "").strip()
    s = re.sub(r"^```(?:html)?\s*\n?", "", s, flags=re.I)
    s = re.sub(r"\n?```\s*$", "", s)
    s = re.sub(r"<!DOCTYPE[^>]*>", "", s, flags=re.I)
    s = re.sub(r"<head[\s\S]*?</head>", "", s, flags=re.I)
    s = re.sub(r"<style[\s\S]*?</style>", "", s, flags=re.I)
    s = re.sub(r"<script[\s\S]*?</script>", "", s, flags=re.I)
    m = re.search(r"<body[^>]*>([\s\S]*)</body>", s, flags=re.I)
    if m:
        s = m.group(1)
    # Clean accidental doubled parentheses emitted by smaller models
    s = re.sub(r"\(\(([^()]+)\)\)", r"(\1)", s)
    # Strip any <svg> (or its .svg-figure wrapper) containing Arabic text because WeasyPrint disconnects Arabic ligatures inside SVG <text>
    def _drop_arabic_svg(match: re.Match) -> str:
        blk = match.group(0)
        return "" if re.search(r"[\u0600-\u06FF]", blk) else blk

    s = re.sub(r'<div[^>]*class="[^"]*svg-figure[^"]*"[^>]*>[\s\S]*?<svg[\s\S]*?</svg>[\s\S]*?</div>', _drop_arabic_svg, s, flags=re.I)
    s = re.sub(r"<svg[\s\S]*?</svg>", _drop_arabic_svg, s, flags=re.I)
    return s.strip()


def _generate_via_gemini_sync(prompt: str) -> str | None:
    try:
        from google.genai import types
        from core.agent_runtime.helpers import get_genai_client

        client = get_genai_client()
        for model_name in ("gemini-4-hydrogen", "gemini-4-carbon", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite"):
            try:
                cfg = types.GenerateContentConfig(
                    system_instruction=_EDITORIAL_SYSTEM_PROMPT,
                    temperature=0.35,
                    max_output_tokens=16000,
                )
                resp = client.models.generate_content(model=model_name, contents=prompt, config=cfg)
                txt = (getattr(resp, "text", None) or "").strip()
                if len(txt) >= 1200:
                    return txt
            except Exception as exc:
                logging.warning("Editorial PDF Gemini model %s failed: %s", model_name, exc)
                continue
    except Exception as exc:
        logging.warning("Editorial PDF Gemini init failed: %s", exc)
    return None


def _generate_via_groq_sync(prompt: str) -> str | None:
    from core.groq_client import groq_chat_sync

    for model_name in ("openai/gpt-oss-120b", "llama-3.3-70b-versatile"):
        try:
            raw = groq_chat_sync(
                user_prompt=prompt,
                system_prompt=_EDITORIAL_SYSTEM_PROMPT,
                model=model_name,
                temperature=0.35,
                max_tokens=8000,
                record_trace=False,
            )
            if raw and len(raw.strip()) >= 1200:
                return raw
        except Exception as exc:
            logging.warning("Editorial PDF Groq model %s failed: %s", model_name, exc)
    return None


def _extract_requested_pages(text: str) -> int:
    m = re.search(r"(\d{1,2})\s*(?:صفح|ورق|pages?)", str(text or ""), re.I)
    if not m:
        return 0
    return max(0, min(15, int(m.group(1))))


def _generate_editorial_html_sync(title: str, user_request: str, draft_text: str) -> str | None:
    req_pages = _extract_requested_pages(f"{title} {user_request}")
    if req_pages >= 5:
        p1_prompt = (
            f"Title: {title}\nUser request: {user_request or title}\n"
            f"Write PART 1 OF 2 (first half of a comprehensive {req_pages}-page publication): "
            "include `.doc-header`, `.exec-summary`, `.stat-grid`, and Chapters 1–4 with deep paragraphs, "
            "bullet lists, `.timeline-item` or `.two-col`, and at least 1 rich `<table>`. "
            "Do NOT write a conclusion yet.\n"
            f"Reference notes:\n{(draft_text or '')[:4000]}"
        )
        p2_prompt = (
            f"Title: {title}\nUser request: {user_request or title}\n"
            f"Write PART 2 OF 2 (second half continuing directly from Chapter 5 onward of the {req_pages}-page publication): "
            "NO `.doc-header`! Start immediately with `<div class=\"page-break\"></div>` then Chapters 5–8 "
            "with deep detailed sections, at least 1 rich `<table>`, `.callout` boxes, practical steps/examples, "
            "and a thorough closing summary.\n"
            f"Reference notes:\n{(draft_text or '')[:3000]}"
        )
        r1 = _generate_via_gemini_sync(p1_prompt) or _generate_via_groq_sync(p1_prompt)
        r2 = _generate_via_gemini_sync(p2_prompt) or _generate_via_groq_sync(p2_prompt)
        if r1 and r2:
            frag = f"{_strip_html_fences(r1)}\n{_strip_html_fences(r2)}"
            if len(frag) >= 1500:
                return frag

    prompt = (
        f"Title: {title}\n"
        f"User request: {user_request or title}\n"
        f"Optional draft notes (expand into a rich 3–6 page comprehensive publication with real depth, "
        f"2+ tables, timelines, stat cards, and callouts):\n{(draft_text or '')[:5000]}"
    )
    raw = _generate_via_gemini_sync(prompt) or _generate_via_groq_sync(prompt)
    if not raw:
        return None
    frag = _strip_html_fences(raw)
    if len(frag) < 900 or ("<h2" not in frag.lower() and "<table" not in frag.lower()):
        return None
    return frag


def _render_weasyprint_sync(title: str, body_html: str, is_rtl: bool = True) -> bytes:
    from weasyprint import HTML
    from features.diagram_renderer import DIAGRAM_CSS, render_diagrams_in_text

    body_with_diagrams, _ = render_diagrams_in_text(body_html)
    theme = _pick_theme(f"{title} {body_with_diagrams[:600]}")
    css = _build_css(title, theme, is_rtl) + "\n" + DIAGRAM_CSS
    dir_attr = "rtl" if is_rtl else "ltr"
    lang = "ar" if is_rtl else "en"
    full_html = (
        f'<!DOCTYPE html><html lang="{lang}" dir="{dir_attr}">'
        f'<head><meta charset="utf-8"><title>{title}</title><style>{css}</style></head>'
        f"<body>{body_with_diagrams}</body></html>"
    )
    return HTML(string=full_html).write_pdf()


async def build_editorial_pdf_bytes(
    *,
    title: str,
    user_request: str = "",
    draft_text: str = "",
) -> bytes | None:
    """Generate a rich, multi-page, topic-themed PDF via Gemini -> Groq cascade + WeasyPrint."""
    try:
        editorial_timeout = 150.0 if len(draft_text or "") > 4000 else 110.0
        frag = await asyncio.wait_for(
            asyncio.to_thread(_generate_editorial_html_sync, title, user_request, draft_text),
            timeout=editorial_timeout,
        )
        if not frag:
            return None
        is_rtl = bool(re.search(r"[\u0600-\u06FF]", f"{title} {user_request} {draft_text}"))
        return await asyncio.to_thread(_render_weasyprint_sync, title, frag, is_rtl)
    except Exception:
        logging.exception("Editorial PDF generation failed; falling back to standard renderer")
        return None
