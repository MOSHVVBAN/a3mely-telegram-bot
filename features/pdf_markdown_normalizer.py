"""Modular Markdown table & BiDi normalizer for WeasyPrint PDF rendering.

1. Automatically upgrades pipe-separated structured lists (e.g. exam schedules like
   `1. Database | التاريخ: 03/01/2027 | الوقت: 4:30 PM - 6:30 PM | اللجنة: R01`)
   into real Markdown tables so WeasyPrint renders a crisp grid with headers.
2. Isolates LTR spans (time ranges, dates, paths, English phrases) inside HTML text
   nodes so Pango BiDi never scrambles `4:30 PM - 6:30 PM` or `Beni Suef/floor01/R01`.
"""
from __future__ import annotations

import re

_NUM_PREFIX_RE = re.compile(r"^\s*(?:[-•*]\s*|\d+[\.\)\-]\s*)")
_KV_RE = re.compile(r"^([^:：]{2,28})[:：]\s*(.+)$")
_TAG_SPLIT_RE = re.compile(r"(<[^>]+>)")
_ARABIC_CHAR_RE = re.compile(r"[\u0600-\u06FF]")
_BLOCK_DIR_RE = re.compile(r"<(p|li|h[1-4]|blockquote)(\b[^>]*)>([\s\S]*?)</\1>", re.I)
_LATEX_ENV_RE = re.compile(
    r"\\begin\{(pmatrix|bmatrix|vmatrix|matrix|cases)\}([\s\S]*?)\\end\{\1\}",
    re.I,
)
_LTR_RUN_RE = re.compile(
    r"(https?://[^\s<]+|"
    r"\b\d{1,2}:\d{2}\s*(?:AM|PM|am|pm)?\s*[-–]\s*\d{1,2}:\d{2}\s*(?:AM|PM|am|pm)?\b|"
    r"\b\d{1,4}[/.-]\d{1,2}(?:[/.-]\d{1,4})?\b|"
    r"[A-Za-z][A-Za-z0-9_./:@#+\- ]*[A-Za-z0-9)_/])"
)


def _is_pipe_record(line: str) -> bool:
    s = line.strip()
    if not s or s.startswith(("```", "#", ">")):
        return False
    if s.startswith("|") and s.endswith("|"):
        return False
    return s.count("|") >= 2


def _convert_pipe_block_to_md_table(block: list[str]) -> list[str]:
    parsed_rows: list[list[tuple[str | None, str]]] = []
    for line in block:
        clean = _NUM_PREFIX_RE.sub("", line.strip()).replace("**", "")
        cells = [c.strip() for c in clean.split("|") if c.strip()]
        row_items: list[tuple[str | None, str]] = []
        for c in cells:
            m = _KV_RE.match(c)
            if m:
                row_items.append((m.group(1).strip(), m.group(2).strip()))
            else:
                row_items.append((None, c))
        if row_items:
            parsed_rows.append(row_items)

    if len(parsed_rows) < 2:
        return block

    col_count = max(len(r) for r in parsed_rows)
    if col_count < 2 or col_count > 8:
        return block

    headers: list[str] = []
    for idx in range(col_count):
        found_key = next((r[idx][0] for r in parsed_rows if idx < len(r) and r[idx][0]), None)
        if found_key:
            headers.append(found_key)
        elif idx == 0:
            headers.append("البند / المادة")
        else:
            headers.append(f"العمود {idx + 1}")

    md_lines = [
        "",
        "| # | " + " | ".join(h.replace("|", "/") for h in headers) + " |",
        "|---" * (col_count + 1) + "|",
    ]
    for r_i, r in enumerate(parsed_rows, 1):
        vals = [(r[c][1] if c < len(r) else "—").replace("|", "/") for c in range(col_count)]
        md_lines.append(f"| {r_i} | " + " | ".join(vals) + " |")
    md_lines.append("")
    return md_lines


def normalize_pipe_lists_to_markdown_tables(text: str) -> str:
    """Convert consecutive pipe-delimited list rows into proper Markdown tables."""
    lines = (text or "").splitlines()
    out: list[str] = []
    buf: list[str] = []
    in_code = False

    def _flush() -> None:
        if not buf:
            return
        if len(buf) >= 2:
            out.extend(_convert_pipe_block_to_md_table(buf))
        else:
            out.extend(buf)
        buf.clear()

    for line in lines:
        if line.strip().startswith("```"):
            _flush()
            in_code = not in_code
            out.append(line)
            continue
        if not in_code and _is_pipe_record(line):
            buf.append(line)
            continue
        _flush()
        out.append(line)
    _flush()
    return "\n".join(out)


def isolate_ltr_in_html(html_body: str) -> str:
    """Wrap inline LTR runs (times, dates, English/paths) in isolated `<span dir="ltr">`."""
    parts = _TAG_SPLIT_RE.split(html_body or "")
    out: list[str] = []
    skip_depth = 0
    for part in parts:
        if not part:
            continue
        if part.startswith("<"):
            low = part.lower()
            if low.startswith(("<pre", "<code", "<style", "<svg", "<script")):
                skip_depth += 1
            elif low.startswith(("</pre", "</code", "</style", "</svg", "</script")) and skip_depth > 0:
                skip_depth -= 1
            out.append(part)
            continue
        if skip_depth > 0:
            out.append(part)
            continue
        wrapped = _LTR_RUN_RE.sub(
            lambda m: f'<span dir="ltr" style="unicode-bidi:isolate;display:inline-block;">{m.group(0)}</span>',
            part,
        )
        out.append(wrapped)
    return "".join(out)


def _format_math_expr(expr: str) -> str:
    """Convert inline/block LaTeX math (matrices, fractions, sub/superscripts) into clean HTML."""
    s = (expr or "").strip()

    def _mat_repl(m: re.Match) -> str:
        env = m.group(1).lower()
        body = m.group(2).strip()
        rows_raw = [r.strip() for r in re.split(r"\\\\", body) if r.strip()]
        cls = "latex-det" if env == "vmatrix" else "latex-mat"
        trs = []
        for r in rows_raw:
            cells = [c.strip() for c in r.split("&")]
            tds = "".join(f"<td>{c}</td>" for c in cells)
            trs.append(f"<tr>{tds}</tr>")
        return f'<table class="{cls}" dir="ltr"><tbody>{"".join(trs)}</tbody></table>'

    s = _LATEX_ENV_RE.sub(_mat_repl, s)
    # Fractions \frac{a}{b} -> (a)/(b) or stacked HTML
    for _ in range(3):
        s_new = re.sub(
            r"\\frac\{([^{}]+)\}\{([^{}]+)\}",
            r'<span class="frac"><span class="num">\1</span><span class="den">\2</span></span>',
            s,
        )
        if s_new == s:
            break
        s = s_new
    # Common LaTeX commands (longer sequences MUST come before shorter prefixes like \cdots before \cdot!)
    for k, v in (
        (r"\cdots", "⋯"), (r"\vdots", "⋮"), (r"\ddots", "⋱"),
        (r"\ldots", "…"), (r"\dots", "…"),
        (r"\qquad", "   "), (r"\quad", "  "),
        (r"\Rightarrow", "⇒"), (r"\Leftarrow", "⇐"), (r"\Leftrightarrow", "⇔"),
        (r"\rightarrow", "→"), (r"\leftarrow", "←"), (r"\leftrightarrow", "↔"),
        (r"\notin", "∉"), (r"\in", "∈"), (r"\subseteq", "⊆"), (r"\subset", "⊂"),
        (r"\cup", "∪"), (r"\cap", "∩"), (r"\forall", "∀"), (r"\exists", "∃"),
        (r"\times", "×"), (r"\cdot", "·"), (r"\div", "÷"), (r"\pm", "±"), (r"\mp", "∓"),
        (r"\leq", "≤"), (r"\le", "≤"), (r"\geq", "≥"), (r"\ge", "≥"),
        (r"\neq", "≠"), (r"\ne", "≠"), (r"\approx", "≈"), (r"\equiv", "≡"), (r"\sim", "∼"),
        (r"\infty", "∞"), (r"\partial", "∂"), (r"\nabla", "∇"),
        (r"\alpha", "α"), (r"\beta", "β"), (r"\gamma", "γ"), (r"\delta", "δ"),
        (r"\epsilon", "ε"), (r"\theta", "θ"), (r"\lambda", "λ"), (r"\mu", "μ"),
        (r"\pi", "π"), (r"\rho", "ρ"), (r"\sigma", "σ"), (r"\phi", "φ"), (r"\omega", "ω"),
        (r"\Delta", "Δ"), (r"\Sigma", "Σ"), (r"\Omega", "Ω"), (r"\Theta", "Θ"),
        (r"\sum", "∑"), (r"\prod", "∏"), (r"\int", "∫"), (r"\sqrt", "√"),
        (r"\det", "det"), (r"\left", ""), (r"\right", ""), (r"\,", " "), (r"\;", " "),
    ):
        s = s.replace(k, v)
    # Subscripts & superscripts
    s = re.sub(r"√\{([^{}]+)\}", r"√(\1)", s)
    s = re.sub(r"_\{([^{}]+)\}", r"<sub>\1</sub>", s)
    s = re.sub(r"_([A-Za-z0-9]+)", r"<sub>\1</sub>", s)
    s = re.sub(r"\^\{([^{}]+)\}", r"<sup>\1</sup>", s)
    s = re.sub(r"\^([A-Za-z0-9]+)", r"<sup>\1</sup>", s)
    s = re.sub(r"\\(?:text|mathbf|mathrm|overline|bar|hat|vec)\{([^{}]+)\}", r"\1", s)
    return s


def render_latex_math_in_markdown(text: str) -> str:
    """Convert `$$...$$`, `\\[...\\]`, `$...$`, and `\\(...\\)` LaTeX into clean LTR HTML."""
    s = text or ""
    s = re.sub(r"\\\[([\s\S]*?)\\\]", lambda m: f"$${m.group(1).strip()}$$", s)
    s = re.sub(r"\\\(([^\n]+?)\\\)", lambda m: f"${m.group(1).strip()}$", s)

    def _block_math(m: re.Match) -> str:
        inner = _format_math_expr(m.group(1))
        return f'\n\n<div class="pdf-math-block" dir="ltr">{inner}</div>\n\n'

    s = re.sub(r"\$\$([\s\S]*?)\$\$", _block_math, s)

    def _inline_math(m: re.Match) -> str:
        inner = _format_math_expr(m.group(1))
        return f'<span class="pdf-math-inline" dir="ltr">{inner}</span>'

    s = re.sub(r"\$(?!\s)([^$\n]+?)(?<!\s)\$", _inline_math, s)
    return s


def split_inline_bullets(text: str) -> str:
    """Break collapsed inline bullets (`intro: • A • B • C`) onto separate Markdown list lines."""
    out: list[str] = []
    in_code = False
    for raw_ln in str(text or "").splitlines():
        if raw_ln.strip().startswith("```"):
            in_code = not in_code
            out.append(raw_ln)
            continue
        if in_code or "•" not in raw_ln or raw_ln.strip().startswith("|"):
            out.append(raw_ln)
            continue
        parts = [p.strip() for p in re.split(r"\s*•\s+", raw_ln) if p.strip()]
        if len(parts) <= 1:
            out.append(raw_ln)
            continue
        lead = parts[0]
        if lead.startswith(("-", "*", "#")):
            out.append(lead)
        else:
            out.append(lead)
            out.append("")
        for item in parts[1:]:
            out.append(f"- {item}")
    return "\n".join(out)


def apply_auto_paragraph_bidi(html_body: str) -> str:
    """Set explicit `dir="ltr"` on English-only paragraphs/headings/items inside RTL PDFs,
    and mark short colon-ending lead lines with `break-after: avoid` so topics never split."""

    def _repl(m: re.Match) -> str:
        tag, attrs, inner = m.group(1), m.group(2), m.group(3)
        if "dir=" in attrs.lower():
            return m.group(0)
        plain = re.sub(r"<[^>]+>", "", inner).strip()
        keep_next = "page-break-after:avoid;break-after:avoid;" if (plain.endswith((":", "：")) and len(plain) <= 120) else ""
        if not _ARABIC_CHAR_RE.search(plain) and re.search(r"[A-Za-z]", plain):
            return f'<{tag}{attrs} dir="ltr" style="text-align:left;{keep_next}">{inner}</{tag}>'
        return f'<{tag}{attrs} dir="rtl" style="text-align:right;{keep_next}">{inner}</{tag}>'

    return _BLOCK_DIR_RE.sub(_repl, html_body or "")

