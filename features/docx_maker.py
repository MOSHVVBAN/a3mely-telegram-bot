"""Zero-dependency Arabic RTL Word (.docx) generator using Python stdlib zipfile + OOXML.

Produces real `.docx` files compatible with Microsoft Word, Google Docs & LibreOffice
with proper RTL paragraph direction (`<w:bidi/>`), styled headings, bold inline runs,
bullet lists, and numbered lists.
"""
from __future__ import annotations

import io
import re
import zipfile
from xml.sax.saxutils import escape

_ARABIC_RE = re.compile(r"[\u0600-\u06FF]")
_BOLD_RE = re.compile(r"\*\*(.+?)\*\*")

_CONTENT_TYPES_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
  <Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>
</Types>"""

_RELS_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/>
</Relationships>"""

_DOC_RELS_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/>
</Relationships>"""

_STYLES_XML = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:docDefaults>
    <w:rPrDefault>
      <w:rPr>
        <w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:cs="Arial"/>
        <w:sz w:val="22"/>
        <w:szCs w:val="22"/>
        <w:color w:val="18181B"/>
      </w:rPr>
    </w:rPrDefault>
    <w:pPrDefault>
      <w:pPr>
        <w:spacing w:after="120" w:line="320" w:lineRule="auto"/>
      </w:pPr>
    </w:pPrDefault>
  </w:docDefaults>
  <w:style w:type="paragraph" w:default="1" w:styleId="Normal">
    <w:name w:val="Normal"/>
  </w:style>
</w:styles>"""


def _xml_text(s: str) -> str:
    return escape(str(s or "")).replace('"', "&quot;")


def _build_runs(text: str, *, bold: bool = False, size_half_pt: int = 22, color: str = "18181B", rtl: bool = True) -> str:
    parts: list[str] = []
    pos = 0
    for m in _BOLD_RE.finditer(text):
        if m.start() > pos:
            seg = text[pos : m.start()]
            parts.append((seg, bold))
        parts.append((m.group(1), True))
        pos = m.end()
    if pos < len(text):
        parts.append((text[pos:], bold))
    if not parts:
        parts.append((text, bold))

    out: list[str] = []
    rtl_tag = "<w:rtl/>" if rtl else ""
    for seg, is_b in parts:
        b_tag = "<w:b/><w:bCs/>" if is_b else ""
        out.append(
            f"<w:r><w:rPr>"
            f'<w:rFonts w:ascii="Arial" w:hAnsi="Arial" w:cs="Arial"/>'
            f"{b_tag}{rtl_tag}"
            f'<w:color w:val="{color}"/>'
            f'<w:sz w:val="{size_half_pt}"/><w:szCs w:val="{size_half_pt}"/>'
            f"</w:rPr>"
            f'<w:t xml:space="preserve">{_xml_text(seg)}</w:t></w:r>'
        )
    return "".join(out)


def _para(
    text: str,
    *,
    bold: bool = False,
    size_half_pt: int = 22,
    color: str = "18181B",
    space_before: int = 0,
    space_after: int = 120,
    indent_right: int = 0,
    bottom_border: bool = False,
    align: str = "",
) -> str:
    is_rtl = bool(_ARABIC_RE.search(text)) or not re.search(r"[A-Za-z]", text)
    bidi = "<w:bidi/>" if is_rtl else ""
    jc = f'<w:jc w:val="{align}"/>' if align else ('<w:jc w:val="right"/>' if is_rtl else '<w:jc w:val="left"/>')
    ind = f'<w:ind w:left="{indent_right}"/>' if (indent_right and not is_rtl) else (f'<w:ind w:right="{indent_right}"/>' if indent_right else "")
    bdr = (
        '<w:pBdr><w:bottom w:val="single" w:sz="8" w:space="6" w:color="18181B"/></w:pBdr>'
        if bottom_border
        else ""
    )
    runs = _build_runs(text, bold=bold, size_half_pt=size_half_pt, color=color, rtl=is_rtl)
    return (
        f"<w:p><w:pPr>{bidi}{jc}{ind}{bdr}"
        f'<w:spacing w:before="{space_before}" w:after="{space_after}" w:line="320" w:lineRule="auto"/>'
        f"</w:pPr>{runs}</w:p>"
    )


def build_docx_bytes(title: str, content: str) -> bytes:
    """Build a styled RTL/LTR Word (`.docx`) document in memory and return its bytes."""
    clean_title = (title or "مستند").strip()
    from features.pdf_markdown_normalizer import split_inline_bullets

    normalized = split_inline_bullets(str(content or ""))
    body_parts: list[str] = [
        _para(clean_title, bold=True, size_half_pt=36, color="18181B", space_after=160, bottom_border=True)
    ]

    for raw_ln in normalized.splitlines():
        ln = raw_ln.strip()
        if not ln:
            continue
        if ln.startswith("### "):
            body_parts.append(_para(ln[4:].strip(), bold=True, size_half_pt=25, color="27272A", space_before=160, space_after=80))
        elif ln.startswith("## "):
            body_parts.append(_para(ln[3:].strip(), bold=True, size_half_pt=28, color="18181B", space_before=220, space_after=100))
        elif ln.startswith("# "):
            body_parts.append(_para(ln[2:].strip(), bold=True, size_half_pt=32, color="18181B", space_before=240, space_after=120))
        elif re.match(r"^[-*•]\s+", ln):
            item = re.sub(r"^[-*•]\s+", "", ln).strip()
            body_parts.append(_para(f"• {item}", size_half_pt=22, space_after=70, indent_right=320))
        elif re.match(r"^\d+[.)]\s+", ln):
            body_parts.append(_para(ln, size_half_pt=22, space_after=70, indent_right=320))
        else:
            body_parts.append(_para(ln, size_half_pt=22, space_after=110))

    doc_xml = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body>"
        + "".join(body_parts)
        + '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="1134" w:right="1134" w:bottom="1134" w:left="1134"/></w:sectPr>'
        "</w:body></w:document>"
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("[Content_Types].xml", _CONTENT_TYPES_XML)
        zf.writestr("_rels/.rels", _RELS_XML)
        zf.writestr("word/_rels/document.xml.rels", _DOC_RELS_XML)
        zf.writestr("word/styles.xml", _STYLES_XML)
        zf.writestr("word/document.xml", doc_xml)
    return buf.getvalue()
