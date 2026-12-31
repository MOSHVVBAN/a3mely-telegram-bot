"""Zero-dependency tests for clean Arabic reminder text (day plurals + human dates)."""
from __future__ import annotations

import ast
import pathlib
import unittest
from datetime import datetime

ROOT = pathlib.Path(__file__).resolve().parent.parent
_WANTED = {"_ARABIC_MONTHS", "format_arabic_days", "format_arabic_date"}


def _load_helpers() -> dict:
    tree = ast.parse((ROOT / "features" / "exam_reminders.py").read_text(encoding="utf-8"))
    nodes = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in _WANTED:
            nodes.append(node)
        elif isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id in _WANTED for t in node.targets
        ):
            nodes.append(node)
    ns: dict = {"datetime": datetime}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "exam_reminders_helpers", "exec"), ns)
    return ns


class TestReminderFormat(unittest.TestCase):
    def setUp(self) -> None:
        self.ns = _load_helpers()

    def test_arabic_day_pluralization(self) -> None:
        f = self.ns["format_arabic_days"]
        self.assertEqual(f(1), "يوم")
        self.assertEqual(f(2), "يومين")
        self.assertEqual(f(3), "3 أيام")
        self.assertEqual(f(10), "10 أيام")
        self.assertEqual(f(11), "11 يوماً")
        self.assertEqual(f(30), "30 يوماً")

    def test_human_arabic_date(self) -> None:
        f = self.ns["format_arabic_date"]
        self.assertEqual(f("2027-01-05"), "5 يناير")
        self.assertEqual(f("2027-12-31"), "31 ديسمبر")
        self.assertEqual(f("bad"), "bad")

    def test_no_emoji_or_duplicate_prefix_in_sources(self) -> None:
        exam_src = (ROOT / "features" / "exam_reminders.py").read_text(encoding="utf-8")
        self.assertNotIn("📚 تذكير مذاكرة", exam_src)
        sched_src = (ROOT / "core" / "scheduler.py").read_text(encoding="utf-8")
        self.assertNotIn('title=f"تذكير: {kind_tag}"', sched_src)


if __name__ == "__main__":
    unittest.main()
