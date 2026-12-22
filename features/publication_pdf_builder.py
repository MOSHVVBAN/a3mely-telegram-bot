"""Editorial Publication-Grade PDF Builder (Claude / Notion quality).

Turns ANY topic request or short draft into a rich, visually designed 2–4 page RTL/LTR PDF
rendered with WeasyPrint, featuring:
- Clean editorial cover/header (NO heavy black boxes)
- Executive summary & key stat cards
- Custom inline vector `<svg>` infographics / timelines / diagrams tailored to the topic
- Styled comparison tables & callout boxes
- Deep, well-researched, accurate content (never a dry 5-line bullet stub)
"""
from __future__ import annotations

import asyncio
import logging
import re

_BASE_EDITORIAL_CSS = """
@page {
  size: A4;
  margin: 14mm 14mm 16mm 14mm;
  @bottom-center {
    content: counter(page) " / " counter(pages);
    font-family: 'Noto Sans Arabic', 'DejaVu Sans', sans-serif;
    font-size: 8.5pt;
    color: #94a3b8;
  }
}
* { box-sizing: border-box; }
body {
  direction: rtl;
  text-align: right;
  font-family: 'Noto Sans Arabic', 'DejaVu Sans', sans-serif;
  font-size: 9.8pt;
  line-height: 1.72;
  color: #1e293b;
  background: #ffffff;
  margin: 0;
  padding: 0;
  overflow-wrap: anywhere;
}
.cover-header {
  border-bottom: 2px solid #e2e8f0;
  padding-bottom: 14px;
  margin-bottom: 16px;
}
.cover-kicker {
  display: inline-block;
  font-size: 8.2pt;
  font-weight: 700;
  color: #475569;
  background: #f1f5f9;
  padding: 3px 10px;
  border-radius: 99px;
  margin-bottom: 8px;
}
.cover-title {
  font-size: 19pt;
  font-weight: 800;
  color: #0f172a;
  line-height: 1.3;
  margin: 0 0 6px 0;
}
.cover-subtitle {
  font-size: 10.2pt;
  color: #475569;
  margin: 0;
}
.exec-summary {
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-right: 3.5px solid #0f172a;
  border-radius: 10px;
  padding: 12px 15px;
  margin: 12px 0 16px 0;
  page-break-inside: avoid;
}
.stat-grid {
  display: flex;
  gap: 10px;
  margin: 14px 0 18px 0;
  page-break-inside: avoid;
}
.stat-card {
  flex: 1;
  background: #f8fafc;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  padding: 11px 12px;
  text-align: center;
}
.stat-num {
  display: block;
  font-size: 15pt;
  font-weight: 800;
  color: #0f172a;
  margin-bottom: 2px;
}
.stat-lbl {
  display: block;
  font-size: 8.3pt;
  color: #64748b;
}
h2 {
  font-size: 12.8pt;
  font-weight: 800;
  color: #0f172a;
  border-right: 3.5px solid #334155;
  padding-right: 10px;
  margin: 18px 0 8px 0;
  page-break-after: avoid;
  break-after: avoid;
}
h3 {
  font-size: 10.5pt;
  font-weight: 700;
  color: #1e293b;
  margin: 11px 0 5px 0;
  page-break-after: avoid;
  break-after: avoid;
}
p { margin: 0 0 8px 0; orphans: 3; widows: 3; }
ul, ol { margin: 4px 0 10px 0; padding-right: 20px; }
li { margin-bottom: 5px; line-height: 1.68; }
.callout {
  background: #f0fdf4;
  border: 1px solid #bbf7d0;
  border-right: 3.5px solid #16a34a;
  border-radius: 8px;
  padding: 10px 14px;
  margin: 12px 0;
  color: #14532d;
  page-break-inside: avoid;
}
.callout.warn {
  background: #fffbeb;
  border-color: #fde68a;
  border-right-color: #d97706;
  color: #78350f;
}
.callout.info {
  background: #f0f9ff;
  border-color: #bae6fd;
  border-right-color: #0284c7;
  color: #0c4a6e;
}
table {
  width: 100%;
  border-collapse: collapse;
  margin: 12px 0 16px 0;
  font-size: 8.9pt;
  page-break-inside: auto;
}
thead { display: table-header-group; }
tr { page-break-inside: avoid; }
th {
  background: #f1f5f9;
  color: #0f172a;
  font-weight: 700;
  text-align: right;
  padding: 8px 10px;
  border: 1px solid #cbd5e1;
}
td {
  padding: 7px 10px;
  border: 1px solid #e2e8f0;
  vertical-align: top;
  line-height: 1.55;
}
tr:nth-child(even) td { background: #f8fafc; }
.svg-figure {
  margin: 14px 0 16px 0;
  padding: 12px;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  background: #ffffff;
  text-align: center;
  page-break-inside: avoid;
}
.svg-caption {
  font-size: 8.3pt;
  color: #64748b;
  margin-top: 6px;
}
.timeline-item {
  display: flex;
  gap: 12px;
  align-items: flex-start;
  margin-bottom: 8px;
  padding: 8px 12px;
  border: 1px solid #e2e8f0;
  border-radius: 8px;
  background: #f8fafc;
  page-break-inside: avoid;
}
.timeline-badge {
  min-width: 78px;
  font-size: 8.3pt;
  font-weight: 700;
  color: #0f172a;
  background: #e2e8f0;
  border-radius: 6px;
  padding: 3px 8px;
  text-align: center;
}
.two-col {
  display: flex;
  gap: 12px;
  margin: 10px 0 14px 0;
  page-break-inside: avoid;
}
.col-card {
  flex: 1;
  border: 1px solid #e2e8f0;
  border-radius: 10px;
  padding: 10px 12px;
  background: #ffffff;
}
.doc-footer {
  margin-top: 18px;
  padding-top: 10px;
  border-top: 1px solid #e2e8f0;
  font-size: 8.2pt;
  color: #64748b;
  text-align: center;
}
"""

_EDITORIAL_SYSTEM_PROMPT = """You are a senior editorial publication designer and subject-matter expert.
Generate a BEAUTIFUL, comprehensive, publication-grade HTML fragment (body inner HTML ONLY — NO <html>, <head>, <body>, <style>, or <script> tags, NO markdown code fences!) for WeasyPrint PDF rendering.

DESIGN & DEPTH RULES:
1. Language & Accuracy: Match the user's language (rich, clear, natural Modern Standard Arabic for Arabic requests; proper technical/medical terms spelled accurately — e.g. فارينيكلين Varenicline, بوبروبيون Bupropion, بدائل النيكوتين NRT). Never invent fake citations.
2. Clean Editorial Aesthetic: Light, airy, modern Notion/Stripe/WHO-report feel. Use the available CSS classes:
   - `.cover-header`, `.cover-kicker`, `.cover-title`, `.cover-subtitle`
   - `.exec-summary` (rich 3–4 sentence overview)
   - `.stat-grid` with 3 `.stat-card` items (`.stat-num` + `.stat-lbl`) — use realistic, well-known facts only
   - `<h2>`, `<h3>`, `<p>`, `<ul><li>` (every bullet on its own `<li>` with meaningful explanation — NEVER 3-word stubs!)
   - `.two-col` with two `.col-card` boxes when comparing sides/categories
   - `<table><thead><tr><th>...</th></tr></thead><tbody>...</tbody></table>` (at least 1 rich comparison/summary table!)
   - `.timeline-item` with `.timeline-badge` for stages, timelines, or action steps (e.g. recovery timeline, phased plan)
   - `.callout`, `.callout.warn`, `.callout.info` for key takeaways, warnings, or expert tips
   - At least 1 clean, valid inline `<svg viewBox="0 0 640 160" width="100%">` visual diagram/chart inside `.svg-figure` with `.svg-caption` (simple clean shapes, soft palette `#0f172a`, `#334155`, `#0284c7`, `#16a34a`, `#f59e0b`, `#e2e8f0`, crisp labels with `font-family="Noto Sans Arabic, DejaVu Sans, sans-serif"` and NO overlapping text!).
   - `.doc-footer` closing line.
3. True Substance: Aim for a genuinely rich, well-paced 2–4 page report that feels crafted by a human designer and expert — NOT a thin 1-page list!
4. Keep HTML clean and strictly valid (close every tag). Output ONLY the HTML fragment."""


def _strip_html_fences(raw: str) -> str:
    s = (raw or "").strip()
    s = re.sub(r"^```(?:html)?\s*\n?", "", s, flags=re.I)
    s = re.sub(r"\n?```\s*$", "", s)
    # Remove any accidental full-document wrapper tags
    s = re.sub(r"<!DOCTYPE[^>]*>", "", s, flags=re.I)
    s = re.sub(r"<head[\s\S]*?</head>", "", s, flags=re.I)
    s = re.sub(r"<style[\s\S]*?</style>", "", s, flags=re.I)
    s = re.sub(r"<script[\s\S]*?</script>", "", s, flags=re.I)
    m = re.search(r"<body[^>]*>([\s\S]*)</body>", s, flags=re.I)
    if m:
        s = m.group(1)
    return s.strip()


def _generate_editorial_html_sync(title: str, user_request: str, draft_text: str) -> str | None:
    from core.groq_client import groq_chat_sync

    prompt = (
        f"Title: {title}\n"
        f"User request: {user_request or title}\n"
        f"Reference draft / notes (expand deeply, fact-check wording, enrich with visuals & tables):\n"
        f"{(draft_text or '')[:6000]}"
    )
    raw = groq_chat_sync(
        user_prompt=prompt,
        system_prompt=_EDITORIAL_SYSTEM_PROMPT,
        model="llama-3.3-70b-versatile",
        temperature=0.35,
        max_tokens=7200,
        record_trace=False,
    )
    if not raw:
        return None
    frag = _strip_html_fences(raw)
    if len(frag) < 800 or ("<h2" not in frag.lower() and "<table" not in frag.lower()):
        return None
    return frag


def _render_weasyprint_sync(body_html: str, is_rtl: bool = True) -> bytes:
    from weasyprint import HTML

    dir_attr = "rtl" if is_rtl else "ltr"
    align = "right" if is_rtl else "left"
    full_html = (
        f'<!DOCTYPE html><html lang="{"ar" if is_rtl else "en"}" dir="{dir_attr}">'
        f"<head><meta charset=\"utf-8\"><style>{_BASE_EDITORIAL_CSS}"
        f"body{{direction:{dir_attr};text-align:{align};}}</style></head>"
        f"<body>{body_html}</body></html>"
    )
    return HTML(string=full_html).write_pdf()


async def build_editorial_pdf_bytes(
    *,
    title: str,
    user_request: str = "",
    draft_text: str = "",
) -> bytes | None:
    """Generate a rich, visual, publication-grade PDF using AI editorial HTML + WeasyPrint.

    Returns `None` on failure so callers can gracefully fall back to the fast markdown PDF path.
    """
    try:
        frag = await asyncio.wait_for(
            asyncio.to_thread(_generate_editorial_html_sync, title, user_request, draft_text),
            timeout=38.0,
        )
        if not frag:
            return None
        is_rtl = bool(re.search(r"[\u0600-\u06FF]", f"{title} {user_request} {draft_text}"))
        return await asyncio.to_thread(_render_weasyprint_sync, frag, is_rtl)
    except Exception:
        logging.exception("Editorial PDF generation failed; falling back to standard renderer")
        return None
