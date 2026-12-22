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
