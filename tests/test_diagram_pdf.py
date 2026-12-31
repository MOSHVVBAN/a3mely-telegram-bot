"""Unit tests for PDF Diagram Rendering (PlantUML, Mermaid, DOT, inline SVG), PDF inspection & Thread Upload Memory."""
from __future__ import annotations

import unittest
from unittest.mock import MagicMock, patch

from features import diagram_renderer as dr

# Minimal valid 1x1 PNG bytes for offline mocked Kroki responses
_TINY_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
    b"\x08\x02\x00\x00\x00\x90wS\xde\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0"
    b"\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0\x00\x00\x00\x00IEND\xaeB`\x82"
)


class TestDiagramRendererAndPdf(unittest.TestCase):
    def setUp(self):
        dr._RENDER_CACHE.clear()
        dr.set_last_diagram_report(None)

    def test_plantuml_mermaid_dot_and_svg_rendered_with_caching(self):
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.content = _TINY_PNG
        mock_resp.text = ""

        sample_md = (
            "# Software Engineering Report\n\n"
            "```plantuml\n"
            "User -> System: Login\n"
            "```\n\n"
            "```mermaid\n"
            "graph TD\n"
            "  A[Start] --> B[End]\n"
            "```\n\n"
            "```dot\n"
            "digraph G { A -> B; }\n"
            "```\n\n"
            "```svg\n"
            "<svg viewBox='0 0 10 10'><circle cx='5' cy='5' r='4'/></svg>\n"
            "```\n"
        )

        with patch.object(dr.requests, "post", return_value=mock_resp) as mock_post:
            out, rep = dr.render_diagrams_in_text(sample_md)
            self.assertEqual(rep.total_blocks, 4)
            self.assertEqual(rep.rendered_count, 3)
            self.assertEqual(rep.svg_inline_count, 1)
            self.assertEqual(rep.failed_blocks, [])
            self.assertIn('data-diagram="plantuml"', out)
            self.assertIn('data-diagram="mermaid"', out)
            self.assertIn('data-diagram="graphviz"', out)
            self.assertIn('data-diagram="svg"', out)
            self.assertIn("data:image/png;base64,", out)
            self.assertEqual(mock_post.call_count, 3)

            # Second render hits in-memory SHA-256 cache (zero extra HTTP calls)
            _, rep2 = dr.render_diagrams_in_text(sample_md)
            self.assertEqual(rep2.rendered_count, 3)
            self.assertEqual(mock_post.call_count, 3)

    def test_kroki_syntax_error_reports_failure_gracefully(self):
        bad_resp = MagicMock()
        bad_resp.status_code = 400
        bad_resp.content = b"Syntax error in mermaid"
        bad_resp.text = "Syntax error in mermaid"

        md = "```mermaid\ngraph INVALID >>>\n```"
        with patch.object(dr.requests, "post", return_value=bad_resp):
            out, rep = dr.render_diagrams_in_text(md)
            self.assertEqual(rep.total_blocks, 1)
            self.assertEqual(rep.rendered_count, 0)
            self.assertEqual(len(rep.failed_blocks), 1)
            self.assertIn("FAILED (1)", rep.to_summary())
            self.assertIn("pdf-diagram-error", out)

    def test_inspect_pdf_bytes_counts_pages(self):
        fake_pdf = b"%PDF-1.4\n1 0 obj << /Type /Page >> endobj\n2 0 obj << /Type /Page >> endobj\n%%EOF"
        meta = dr.inspect_pdf_bytes(fake_pdf)
        self.assertEqual(meta["pages"], 2)
        self.assertGreater(meta["size_kb"], 0.0)

    def test_thread_document_memory_preserves_six_lectures_across_turns(self):
        from core.web_uploads import (
            _THREAD_DOCS,
            get_thread_documents_context,
            list_thread_documents,
            remember_thread_document,
        )

        _THREAD_DOCS.clear()
        uid = 800_555_000_111
        tid = "thread_sw_lectures"
        for i in range(1, 7):
            remember_thread_document(uid, tid, f"SW-Week0{i}.pdf", f"Content of Software Engineering Week {i}")

        docs = list_thread_documents(uid, tid)
        self.assertEqual(len(docs), 6)
        ctx = get_thread_documents_context(uid, tid)
        for i in range(1, 7):
            self.assertIn(f"SW-Week0{i}.pdf", ctx)
            self.assertIn(f"Week {i}", ctx)


if __name__ == "__main__":
    unittest.main()
